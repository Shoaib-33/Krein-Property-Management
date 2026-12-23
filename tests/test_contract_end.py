"""Ending a contract with invoices after the end date: an admin credits them in the same step (app/contract_end.py)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app, invoice_balance, issue_month
from manage import demo


class ContractEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.admin, self.manager = self.login('admin@krein.local'), self.login('manager@krein.local')
        # a contract of 1000 + 100 a month from 1 January 2025, with sent invoices for April, May and June and a draft for July
        with db.transaction() as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM properties WHERE company_id=1")]
            busy = {r[0] for r in conn.execute("SELECT property_id FROM contracts")}
            home = next((i for i in ids if i not in busy), None) or conn.execute("INSERT INTO properties(company_id,name,address,city,postcode,created_at) VALUES(1,'End 1','End 1','Utrecht','3500AA','2025-01-01')").lastrowid
            tenant = conn.execute("INSERT INTO tenants(company_id,name,email,phone,language,created_at) VALUES(1,'End Tenant','end@example.com','','nl','2025-01-01')").lastrowid
            self.c = conn.execute("INSERT INTO contracts(company_id,property_id,tenant_id,signed_on,start_date,deposit_cents,status,created_at) VALUES(1,?,?,'2025-01-01','2025-01-01',0,'active','2025-01-01')", (home, tenant)).lastrowid
            conn.execute("INSERT INTO rent_versions(company_id,contract_id,effective_from,basic_cents,service_cents,created_at,created_by) VALUES(1,?,'2025-01-01',100000,10000,'2025-01-01',1)", (self.c,))
            for period in ('2025-04', '2025-05', '2025-06'):
                issue_month(conn, 1, period, 1, only_contracts={self.c}, draft=True)
            conn.execute('UPDATE invoices SET released_at=? WHERE contract_id=?', (db.now(), self.c))
            issue_month(conn, 1, '2025-07', 1, only_contracts={self.c}, draft=True)

    def tearDown(self):
        self.admin.close(); self.manager.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email):
        c = TestClient(app)
        c.headers['X-CSRF-Token'] = c.post('/api/login', json={'email': email, 'password': 'KreinDemo!2026'}).json()['csrf']
        return c

    def invoices(self):
        with db.connect() as conn:
            return {r['period']: {**dict(r), 'balance': invoice_balance(conn, r['id'])} for r in conn.execute('SELECT * FROM invoices WHERE contract_id=?', (self.c,))}

    def pay(self, period, cents):
        with db.transaction() as conn:
            inv = conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period=?', (self.c, period)).fetchone()[0]
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(1,?,?,'payment',?,1,?,'paid')", (self.c, inv, -cents, db.now()))

    def check(self, client, end):
        return client.get(f'/api/contracts/{self.c}/end-check?end_date={end}').json()

    def end(self, client, end, **extra):
        return client.post(f'/api/contracts/{self.c}/end', json={'end_date': end, 'reason': 'New tenant', **extra})

    def test_admin_credits_in_one_step(self):
        from app.main import process_overdue_invoices
        self.pay('2025-04', 110000)   # April was paid in full; the tenant left on the 29th, one day short
        process_overdue_invoices(1)   # arrears cases are open for the unpaid months
        r = self.check(self.admin, '2025-04-29')
        self.assertEqual([(i['period'], i['action'], i['cents'], i['over_cents']) for i in r['items']],
                         [('2025-04', 'settle', 0, 3667), ('2025-05', 'credit', 110000, 0), ('2025-06', 'credit', 110000, 0), ('2025-07', 'remove', 110000, 0)])
        self.assertTrue(r['can_credit'])
        self.assertEqual(self.end(self.admin, '2025-04-29').status_code, 409)                      # not without the list
        self.assertEqual(self.end(self.admin, '2025-04-29', credit_invoices=True, credit_total=1).status_code, 409)
        done = self.end(self.admin, '2025-04-29', credit_invoices=True, credit_total=r['total_cents'])
        self.assertEqual(done.status_code, 200, done.text)
        inv = self.invoices()
        self.assertEqual(sorted(inv), ['2025-04', '2025-05', '2025-06'])   # the draft is gone
        self.assertEqual([inv[p]['balance'] for p in sorted(inv)], [0, 0, 0])
        with db.connect() as conn:
            c = conn.execute('SELECT end_date,status FROM contracts WHERE id=?', (self.c,)).fetchone()
            self.assertEqual((c[0], c[1]), ('2025-04-29', 'ended'))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM arrears_cases WHERE contract_id=? AND status IN ('open','paused')", (self.c,)).fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks WHERE contract_id=? AND title LIKE 'Settle %'", (self.c,)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM credit_notes n JOIN invoices i ON i.id=n.invoice_id WHERE i.contract_id=? AND n.status='approved'", (self.c,)).fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM record_deletion").fetchone()[0], 0)

    def test_rent_before_the_end_date_stays_due(self):
        r = self.check(self.admin, '2025-05-20')
        self.assertEqual(self.end(self.admin, '2025-05-20', credit_invoices=True, credit_total=r['total_cents']).status_code, 200)
        inv = self.invoices()
        self.assertEqual(inv['2025-04']['balance'], 110000)
        self.assertEqual(inv['2025-05']['balance'], 110000 - round(110000 * 11 / 31))
        self.assertEqual(inv['2025-06']['balance'], 0)

    def test_draft_of_the_last_month_is_made_again(self):
        r = self.check(self.admin, '2025-07-10')
        self.assertEqual([i['action'] for i in r['items']], ['remove'])
        self.assertEqual(self.end(self.admin, '2025-07-10', credit_invoices=True, credit_total=r['total_cents']).status_code, 200)
        july = self.invoices()['2025-07']
        self.assertEqual((july['total_cents'], july['released_at'], json.loads(july['snapshot'])['to']), (35484, None, '2025-07-10'))

    def test_a_paid_month_stops_it_and_nothing_changes(self):
        self.pay('2025-06', 50000)
        r = self.check(self.admin, '2025-04-30')
        self.assertIn('2025-06', r['stop'])
        self.assertEqual(self.end(self.admin, '2025-04-30', credit_invoices=True, credit_total=r['total_cents']).status_code, 409)
        self.assertEqual(self.invoices()['2025-05']['balance'], 110000)

    def test_only_an_admin(self):
        r = self.check(self.manager, '2025-04-30')
        self.assertFalse(r['can_credit'])
        self.assertEqual(self.end(self.manager, '2025-04-30', credit_invoices=True, credit_total=r['total_cents']).status_code, 403)
        self.assertEqual(self.end(self.manager, '2025-04-30').status_code, 409)
        self.assertEqual(len(self.invoices()), 4)

    def test_a_draft_after_the_end_date_does_not_block_anyone(self):
        # boss, 23-12-2026: the drafts made ahead (next month) blocked ending a contract until they were sent and credited
        r = self.check(self.manager, '2025-06-30')
        self.assertEqual([i['action'] for i in r['items']], ['remove'])
        done = self.end(self.manager, '2025-06-30')
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(sorted(self.invoices()), ['2025-04', '2025-05', '2025-06'])

    def edit(self, client, end):
        return client.post(f'/api/contracts/{self.c}/edit', json={'end_date': end, 'deposit': '0', 'basic_rent': '1000', 'service_charge': '100'})

    def test_edit_end_date_removes_a_draft_after_it(self):
        r = self.edit(self.manager, '2025-06-30')
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(sorted(self.invoices()), ['2025-04', '2025-05', '2025-06'])

    def test_edit_end_date_in_the_drafted_month_makes_it_again(self):
        self.assertEqual(self.edit(self.manager, '2025-07-10').status_code, 200)
        july = self.invoices()['2025-07']
        self.assertEqual((july['released_at'], json.loads(july['snapshot'])['to']), (None, '2025-07-10'))

    def test_edit_end_date_before_a_sent_invoice_still_stops(self):
        r = self.edit(self.manager, '2025-04-30')
        self.assertEqual(r.status_code, 409)
        self.assertIn('End contract', r.json()['detail'])
        self.assertEqual(len(self.invoices()), 4)   # the draft stays too: nothing changed

    def test_edit_end_date_with_a_draft_that_has_extra_lines_stops(self):
        with db.transaction() as conn:
            row = conn.execute("SELECT id,snapshot FROM invoices WHERE contract_id=? AND period='2025-07'", (self.c,)).fetchone()
            snap = {**json.loads(row['snapshot']), 'extra_items': [{'description': 'Settlement 2024', 'amount_cents': 5000}]}
            conn.execute('UPDATE invoices SET snapshot=? WHERE id=?', (json.dumps(snap), row['id']))
        r = self.edit(self.manager, '2025-06-30')
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn('extra lines', r.json()['detail'])
        self.assertIn('2025-07', self.invoices())

    def test_a_year_end_settlement_on_the_invoice_stays(self):
        with db.transaction() as conn:
            row = conn.execute("SELECT id,snapshot FROM invoices WHERE contract_id=? AND period='2025-06'", (self.c,)).fetchone()
            snap = {**json.loads(row['snapshot']), 'extra_items': [{'description': 'Settlement 2024', 'amount_cents': 5000}]}
            conn.execute('UPDATE invoices SET total_cents=115000,snapshot=? WHERE id=?', (json.dumps(snap), row['id']))
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(1,?,?,'adjustment',5000,1,?,'x')", (self.c, row['id'], db.now()))
        r = self.check(self.admin, '2025-05-31')
        self.assertEqual(self.end(self.admin, '2025-05-31', credit_invoices=True, credit_total=r['total_cents']).status_code, 200)
        self.assertEqual(self.invoices()['2025-06']['balance'], 5000)

    def test_a_discount_line_is_not_a_payment(self):
        with db.transaction() as conn:
            row = conn.execute("SELECT id,snapshot FROM invoices WHERE contract_id=? AND period='2025-06'", (self.c,)).fetchone()
            snap = {**json.loads(row['snapshot']), 'extra_items': [{'description': 'Discount', 'amount_cents': -5000}]}
            conn.execute('UPDATE invoices SET total_cents=105000,snapshot=? WHERE id=?', (json.dumps(snap), row['id']))
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(1,?,?,'adjustment',-5000,1,?,'x')", (self.c, row['id'], db.now()))
        r = self.check(self.admin, '2025-05-31')
        self.assertIsNone(r['stop'])
        self.assertEqual(self.end(self.admin, '2025-05-31', credit_invoices=True, credit_total=r['total_cents']).status_code, 200)
        self.assertEqual(self.invoices()['2025-06']['balance'], 0)
        self.assertEqual(self.end(self.manager, '2025-05-31').status_code, 409)   # already ended, not blocked by the invoice again


if __name__ == '__main__':
    unittest.main()
