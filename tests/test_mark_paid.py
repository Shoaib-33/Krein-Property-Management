"""Mark an invoice as paid by hand, take it back, and the bank statement that shows the same payment later (app/manual_paid.py)."""
import contextlib
import io
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.clock import local_today
from app.main import app
from manage import demo
from test_banking import KNOWN_IBAN, camt


class MarkPaidTests(unittest.TestCase):
    def setUp(self):
        self.original_dir = db.DATA_DIR
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.clients = []
        self.admin, self.manager, self.finance = (self.login(w) for w in ('admin', 'manager', 'finance'))
        with db.transaction() as conn:
            conn.execute('UPDATE invoices SET released_at=COALESCE(released_at,?)', (db.now(),))
            conn.execute("UPDATE payment_proofs SET status='rejected' WHERE status='pending'")
        self.inv = self.admin.get('/api/bank/open-invoices?company_id=1').json()[0]
        self.today = local_today()

    def tearDown(self):
        for c in self.clients:
            c.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, who):
        c = TestClient(app)
        self.clients.append(c)
        r = c.post('/api/login', json={'email': who + '@krein.local', 'password': 'KreinDemo!2026'})
        self.assertEqual(r.status_code, 200, r.text)
        c.headers['X-CSRF-Token'] = r.json()['csrf']
        return c

    def body(self, **kw):
        return {'amount': f"{self.inv['balance_cents'] / 100:.2f}", 'paid_on': self.today.isoformat(), 'method': 'Bank transfer', 'note': '', 'receipt_confirmed': True, **kw}

    def pay(self, client=None, **kw):
        return (client or self.admin).post(f"/api/invoices/{self.inv['id']}/paid", json=self.body(**kw))

    def balance(self, invoice=None):
        with db.connect() as conn:
            return conn.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE invoice_id=?', (invoice or self.inv['id'],)).fetchone()[0]

    def total(self):
        with db.connect() as conn:
            return conn.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE contract_id=?', (self.inv['contract_id'],)).fetchone()[0]

    def second_month(self, due='2099-01-01'):
        """The same tenant's next invoice, for the same amount and already sent: the one a late bank line must not pay."""
        with db.transaction() as conn:
            i = conn.execute("INSERT INTO invoices(company_id,contract_id,number,period,due_date,basic_cents,service_cents,total_cents,snapshot,created_at,released_at) VALUES(1,?,'NEXT-1',?,?,?,0,?,'{}',?,?)",
                             (self.inv['contract_id'], '2099-01', due, self.inv['balance_cents'], self.inv['balance_cents'], db.now(), db.now())).lastrowid
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_at,note) VALUES(1,?,?,'charge',?,?,'')", (self.inv['contract_id'], i, self.inv['balance_cents'], db.now()))
        return i

    def known_account(self):
        with db.transaction() as conn:
            conn.execute('DELETE FROM tenant_bank_accounts WHERE iban=?', (KNOWN_IBAN,))
            conn.execute("INSERT INTO tenant_bank_accounts(company_id,tenant_id,iban,holder,source,created_at) VALUES(1,?,?,'','staff',?)", (self.inv['tenant_id'], KNOWN_IBAN, db.now()))

    def statement(self, day, mode='auto', iban=KNOWN_IBAN, name='Someone', ref='R1', text='rent'):
        raw = camt([(f"{self.inv['balance_cents'] / 100:.2f}", 'CRDT', name, iban, text, ref)], booked=day.isoformat())
        r = self.admin.post('/api/bank/import', data={'company_id': 1, 'mode': mode}, files={'file': ('s.xml', raw, 'application/xml')})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_paid_changes_the_balance_and_the_home(self):
        day = (self.today - timedelta(days=3)).isoformat()
        r = self.pay(paid_on=day, method='Cash')
        self.assertEqual((r.status_code, r.json()['open_cents']), (200, 0), r.text)
        self.assertEqual(self.balance(), 0)
        with db.connect() as conn:
            c = conn.execute('SELECT property_id,tenant_id FROM contracts WHERE id=?', (self.inv['contract_id'],)).fetchone()
        p = next(x for x in self.admin.get(f'/api/properties/{c[0]}/file').json()['money']['payments'] if x['id'] == r.json()['id'])
        self.assertEqual((p['paid_on'], p['method'], p['can_undo']), (day, 'Cash', 1))
        t = next(x for x in self.admin.get(f'/api/tenants/{c[1]}/file').json()['payments'] if x['id'] == r.json()['id'])
        self.assertEqual((t['date'], t['can_undo']), (day, True))
        self.assertEqual(self.pay().status_code, 409)   # already paid

    def test_part_and_refusals(self):
        self.assertEqual(self.pay(self.finance).status_code, 403)
        self.assertEqual(self.pay(self.manager).status_code, 403)
        self.assertEqual(self.pay(receipt_confirmed=False).status_code, 422)
        self.assertEqual(self.pay(paid_on=(self.today + timedelta(days=1)).isoformat()).status_code, 422)
        self.assertEqual(self.pay(amount=f"{self.inv['balance_cents'] / 100 + 1:.2f}").status_code, 409)
        self.assertEqual(self.balance(), self.inv['balance_cents'])
        self.assertEqual(self.pay(amount='10.00').json()['open_cents'], self.inv['balance_cents'] - 1000)
        with db.transaction() as conn:
            conn.execute('UPDATE invoices SET released_at=NULL WHERE id=?', (self.inv['id'],))
        self.assertEqual(self.pay(amount='10.00').status_code, 409)

    def test_take_back(self):
        pid = self.pay().json()['id']
        self.assertEqual(self.manager.post(f'/api/payments/{pid}/undo', json={'note': 'x'}).status_code, 403)
        self.assertEqual(self.admin.post(f'/api/payments/{pid}/undo', json={}).status_code, 422)
        self.assertEqual(self.admin.post(f'/api/payments/{pid}/undo', json={'note': 'Wrong tenant'}).status_code, 200)
        self.assertEqual(self.balance(), self.inv['balance_cents'])
        self.assertEqual(self.admin.post(f'/api/payments/{pid}/undo', json={'note': 'again'}).status_code, 409)
        self.assertEqual(self.pay().status_code, 200)   # and it can be marked again

    def test_the_bank_line_is_linked_not_booked_twice(self):
        self.known_account()
        nxt = self.second_month()
        pid = self.pay().json()['id']
        before = self.total()
        self.assertEqual(self.statement(self.today - timedelta(days=1))['booked'], 1)
        self.assertEqual((self.balance(), self.balance(nxt), self.total()), (0, self.inv['balance_cents'], before))
        self.assertEqual(self.admin.post(f'/api/payments/{pid}/undo', json={'note': 'x'}).status_code, 409)   # the bank confirms it
        with db.connect() as conn:
            line = conn.execute('SELECT line_id FROM bank_bookings WHERE ledger_id=?', (pid,)).fetchone()[0]
        self.assertEqual(self.manager.post(f'/api/bank/lines/{line}/undo', json={'note': 'x'}).status_code, 200)   # only the link goes
        self.assertEqual((self.balance(), self.total()), (0, before))
        self.assertEqual(self.admin.post(f'/api/bank/lines/{line}/confirm', json={'invoice_id': self.inv['id']}).json().get('linked'), True)
        self.assertEqual((self.balance(), self.total()), (0, before))

    def test_a_second_payment_of_the_same_amount_is_booked(self):
        self.known_account()
        nxt = self.second_month((self.today + timedelta(days=30)).isoformat())   # a real next month: a payment never pays a month far ahead
        self.pay()
        self.statement(self.today, ref='A')
        self.statement(self.today + timedelta(days=1), ref='B')
        self.assertEqual((self.balance(), self.balance(nxt)), (0, 0))   # the first is linked, the second pays the next month

    def test_next_month_is_not_taken_for_the_marked_payment(self):
        self.known_account()
        nxt = self.second_month((self.today + timedelta(days=30)).isoformat())
        self.pay()
        self.statement(self.today + timedelta(days=20))
        self.assertEqual(self.balance(nxt), 0)

    def due(self, day):
        with db.transaction() as conn:
            conn.execute('UPDATE invoices SET due_date=? WHERE id=?', (day.isoformat(), self.inv['id']))

    def test_a_transfer_is_never_the_cash_payment(self):
        self.known_account()
        nxt = self.second_month((self.today + timedelta(days=5)).isoformat())
        self.pay(method='Cash')
        self.statement(self.today + timedelta(days=3))
        self.assertEqual(self.balance(nxt), 0)

    def test_a_month_marked_late_does_not_take_the_next_rent(self):
        self.known_account()
        self.due(self.today - timedelta(days=40))
        nxt = self.second_month((self.today - timedelta(days=9)).isoformat())
        self.pay(paid_on=(self.today - timedelta(days=38)).isoformat())
        self.statement(self.today - timedelta(days=9))   # the next month's rent, already on the account before the click
        self.assertEqual(self.balance(nxt), 0)

    def test_in_doubt_a_person_chooses(self):
        self.known_account()
        self.due(self.today - timedelta(days=32))
        nxt = self.second_month((self.today - timedelta(days=1)).isoformat())
        self.pay()   # marked today with today's date: the line below can be either month
        self.assertEqual(self.statement(self.today - timedelta(days=1))['booked'], 0)
        line = self.admin.get('/api/bank/lines?company_id=1').json()['items'][0]
        self.assertEqual(line['status'], 'suggested')
        self.assertIn('marked as paid by hand', line['reason'])
        self.assertEqual(self.admin.post(f"/api/bank/lines/{line['id']}/confirm", json={'invoice_id': nxt}).status_code, 200)
        self.assertEqual((self.balance(), self.balance(nxt)), (0, 0))

    def test_review_mode_and_name_only(self):
        self.known_account()
        self.second_month()
        self.pay()
        before = self.total()
        self.assertEqual(self.statement(self.today, mode='review')['to_approve'], 1)
        self.assertEqual(self.admin.post('/api/bank/approve-all', json={'company_id': 1}).json()['approved'], 1)
        self.assertEqual(self.total(), before)

    def test_name_only_waits_for_a_person_and_confirm_links(self):
        self.second_month()
        self.pay()
        before = self.total()
        self.statement(self.today, iban='', name=self.inv['tenant_name'])
        line = self.admin.get('/api/bank/lines?company_id=1').json()['items'][0]
        self.assertEqual((line['status'], line['invoice_id']), ('suggested', self.inv['id']))
        self.assertIn('marked as paid by hand', line['reason'])
        self.assertTrue(self.admin.post(f"/api/bank/lines/{line['id']}/confirm", json={'invoice_id': line['invoice_id']}).json()['linked'])
        self.assertEqual(self.total(), before)

    def test_a_waiting_receipt_must_be_checked_first(self):
        with db.transaction() as conn:
            conn.execute("UPDATE payment_proofs SET status='pending',invoice_id=? WHERE id=(SELECT MIN(id) FROM payment_proofs)", (self.inv['id'],))
        r = self.pay()
        self.assertEqual(r.status_code, 409)
        self.assertIn('receipt', r.json()['detail'])

    def test_a_waiting_bank_match_must_be_approved_instead(self):
        self.known_account()
        self.statement(self.today, mode='review')
        r = self.pay()
        self.assertEqual(r.status_code, 409)
        self.assertIn('bank statement', r.json()['detail'])


if __name__ == '__main__':
    unittest.main()
