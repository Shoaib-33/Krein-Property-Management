"""Edit or delete a contract from the home's Contracts tab (app/contract_edit.py)."""
import contextlib
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app
from manage import demo

PASSWORD = 'KreinDemo!2026'
PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


class ContractEditTests(unittest.TestCase):
    def setUp(self):
        self.original_dir = db.DATA_DIR
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.clients = []
        self.manager = self.login('manager@krein.local')

    def tearDown(self):
        for c in self.clients:
            c.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email):
        c = TestClient(app)
        self.clients.append(c)
        r = c.post('/api/login', json={'email': email, 'password': PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        c.headers['X-CSRF-Token'] = r.json()['csrf']
        return c

    def new_contract(self):
        """A contract on a new home, recorded by hand (as the boss does), with its signed PDF."""
        pid = self.manager.post('/api/records/properties', json={'company_id': 1, 'name': 'Dijk 9', 'address': 'Dijk 9', 'city': 'Delft', 'kind': 'House',
                                                                 'area': 80, 'rooms': 4, 'energy_label': 'B'}).json()['id']
        with db.transaction() as conn:
            tid = conn.execute("INSERT INTO tenants(company_id,name,email,phone,created_at) VALUES(1,'C. Test','c@example.com','0612345678',?)", (db.now(),)).lastrowid
        doc = self.manager.post('/api/documents', data={'company_id': '1', 'kind': 'Contract'}, files={'file': ('huurovereenkomst.pdf', PDF, 'application/pdf')}).json()['id']
        r = self.manager.post('/api/contracts/manual', json={'company_id': 1, 'property_id': pid, 'tenant_id': tid, 'signed_on': '2023-03-15', 'start_date': '2023-04-01',
                                                            'basic_rent': '1150', 'service_charge': '200', 'deposit': '0', 'document_id': doc, 'confirm_signed': True})
        self.assertEqual(r.status_code, 200, r.text)
        return pid, r.json()['id'], doc

    def test_edit_end_date_deposit_and_rent(self):
        pid, cid, _ = self.new_contract()
        r = self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '2099-12-23', 'deposit': '2400', 'basic_rent': '1150', 'service_charge': '200'})
        self.assertEqual(r.status_code, 200, r.text)
        c = next(x for x in self.manager.get(f'/api/properties/{pid}/file').json()['contracts'] if x['id'] == cid)
        self.assertEqual((c['end_date'], c['status'], c['deposit_cents'], c['basic_cents']), ('2099-12-23', 'notice given', 240000, 115000))
        # a different rent is a new rent from a date; the earlier rent stays in the history
        r = self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '', 'deposit': '2400', 'basic_rent': '1200', 'service_charge': '150', 'rent_from': '2025-07-01'})
        self.assertEqual(r.status_code, 200, r.text)
        c = next(x for x in self.manager.get(f'/api/properties/{pid}/file').json()['contracts'] if x['id'] == cid)
        self.assertEqual((c['end_date'], c['status'], c['basic_cents'], c['service_cents']), (None, 'active', 120000, 15000))
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM rent_versions WHERE contract_id=?', (cid,)).fetchone()[0], 2)
        bad = self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '2020-01-01', 'deposit': '0', 'basic_rent': '1200', 'service_charge': '150'})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(self.login('tenant@krein.local').post(f'/api/contracts/{cid}/edit', json={}).status_code, 403)

    def test_change_the_rent_without_a_date_and_correct_it(self):
        """The boss: changing the rent needed a date and sometimes gave a red error; then "the edited rent does not save"
        (it only started after the last invoiced month, so the old rent kept showing). Now: from this month, and the
        invoices from then on get the new amount unless a payment is booked on them."""
        from app.clock import local_today
        from app.main import insert, invoice_balance, issue_month
        pid, cid, _ = self.new_contract()
        today = local_today()
        months = [date(today.year + (today.month - 1 + n) // 12, (today.month - 1 + n) % 12 + 1, 1).strftime('%Y-%m') for n in range(3)]
        with db.transaction() as conn:
            issue_month(conn, 1, months[0], 1, only_contracts={cid}, draft=True)    # a draft
            issue_month(conn, 1, months[1], 1, only_contracts={cid})                # sent to the tenant
            issue_month(conn, 1, months[2], 1, only_contracts={cid}, draft=True)
            paid = conn.execute('SELECT id,number FROM invoices WHERE contract_id=? AND period=?', (cid, months[2])).fetchone()
            insert(conn, 'ledger', {'company_id': 1, 'contract_id': cid, 'invoice_id': paid['id'], 'kind': 'payment', 'amount_cents': -5000, 'created_by': 1, 'created_at': db.now(), 'note': 'part'})
        edit = lambda **k: self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '', 'deposit': '0', 'service_charge': '200', **k})

        def history():
            with db.connect() as conn:
                return [tuple(r) for r in conn.execute('SELECT effective_from,basic_cents FROM rent_versions WHERE contract_id=? ORDER BY effective_from', (cid,))]

        def basics():
            with db.connect() as conn:
                return [r[0] for r in conn.execute('SELECT basic_cents FROM invoices WHERE contract_id=? ORDER BY period', (cid,))]
        # no date: from this month; the draft and the sent invoice get the new rent, the one with a payment keeps its amount
        r = edit(basic_rent='1200')
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual((d['rent_from'], d['corrected'], len(d['updated']), d['kept']), (months[0] + '-01', False, 2, [paid['number']]))
        self.assertEqual(basics(), [120000, 120000, 115000])
        with db.connect() as conn:
            first = conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period=?', (cid, months[0])).fetchone()[0]
            self.assertEqual(invoice_balance(conn, first), 120000 + 20000)   # the ledger follows the new amount
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM invoice_revisions WHERE invoice_id=?', (first,)).fetchone()[0], 1)
        # the same date again: a correction of that rent, not a red error; the invoices follow again
        r = edit(basic_rent='1210', rent_from=months[0] + '-01')
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()['corrected'])
        self.assertEqual(history(), [('2023-04-01', 115000), (months[0] + '-01', 121000)])
        self.assertEqual(basics(), [121000, 121000, 115000])
        with db.connect() as conn:
            log = conn.execute("SELECT payload FROM audit WHERE entity='contract' AND entity_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()[0]
        self.assertIn('120000', log)   # the corrected amount stays in the audit log
        # a lower rent on the invoice with a payment: a credit note for the difference, the payment stays
        r = edit(basic_rent='1100', rent_from=months[0] + '-01')
        self.assertEqual((r.status_code, r.json()['kept']), (200, []))
        self.assertIn(paid['number'], r.json()['updated'])
        with db.connect() as conn:
            self.assertEqual(invoice_balance(conn, paid['id']), 115000 + 20000 - 5000 - 5000)   # 50 euro less than the old rent
            self.assertEqual(conn.execute("SELECT amount_cents,status FROM credit_notes WHERE invoice_id=?", (paid['id'],)).fetchone()[:], (5000, 'approved'))
        r = edit(basic_rent='1100', rent_from=months[0] + '-01')   # saved again: no second credit
        self.assertNotIn(paid['number'], r.json()['updated'])
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM credit_notes WHERE invoice_id=?", (paid['id'],)).fetchone()[0], 1)
        # a date before the tenancy started means its start: here that corrects the first rent
        r = edit(basic_rent='1210', service_charge='150', rent_from='2020-01-01')
        self.assertEqual((r.status_code, r.json()['rent_from']), (200, '2023-04-01'))
        self.assertEqual(history(), [('2023-04-01', 121000), (months[0] + '-01', 110000)])

    def test_delete_a_contract_entered_by_mistake_keeps_its_document(self):
        pid, cid, doc = self.new_contract()
        r = self.manager.post(f'/api/contracts/{cid}/delete', json={})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM contracts WHERE id=?', (cid,)).fetchone())
            d = conn.execute('SELECT contract_id,property_id FROM documents WHERE id=?', (doc,)).fetchone()
        self.assertEqual((d['contract_id'], d['property_id']), (None, pid))   # the signed PDF stays with the home

    def test_a_contract_with_history_cannot_be_deleted(self):
        with db.connect() as conn:
            cid = conn.execute('SELECT contract_id FROM invoices WHERE released_at IS NOT NULL LIMIT 1').fetchone()[0]
        r = self.manager.post(f'/api/contracts/{cid}/delete', json={})
        self.assertEqual(r.status_code, 409)
        self.assertIn('End the tenancy', r.json()['detail'])


    def test_rent_paid_at_the_end_of_the_month(self):
        """Some contracts say the rent is paid at the end of the month for that month: the invoice is due on the last day."""
        from app.main import issue_month
        from app.schedule import payment_schedule
        pid, cid, _ = self.new_contract()
        with db.transaction() as conn:
            issue_month(conn, 1, '2027-02', 1, only_contracts={cid}, draft=True)
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT due_date FROM invoices WHERE contract_id=? AND period='2027-02'", (cid,)).fetchone()[0], '2027-02-01')
        r = self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '', 'deposit': '0', 'basic_rent': '1150', 'service_charge': '200', 'pay_at_end': True})
        self.assertEqual(r.status_code, 200, r.text)
        c = next(x for x in self.manager.get(f'/api/properties/{pid}/file').json()['contracts'] if x['id'] == cid)
        self.assertEqual(c['pay_at_end'], 1)
        with db.transaction() as conn:
            # the draft not sent yet follows; a new month is due on its last day
            self.assertEqual(conn.execute("SELECT due_date FROM invoices WHERE contract_id=? AND period='2027-02'", (cid,)).fetchone()[0], '2027-02-28')
            issue_month(conn, 1, '2027-03', 1, only_contracts={cid}, draft=True)
            self.assertEqual(conn.execute("SELECT due_date FROM invoices WHERE contract_id=? AND period='2027-03'", (cid,)).fetchone()[0], '2027-03-31')
            contract = conn.execute('SELECT * FROM contracts WHERE id=?', (cid,)).fetchone()
            from datetime import date
            nxt = payment_schedule(conn, contract, today=date(2027, 4, 2))['next']
            self.assertEqual(nxt['date'], '2027-04-30')
        # back to paying in advance
        r = self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '', 'deposit': '0', 'basic_rent': '1150', 'service_charge': '200', 'pay_at_end': False})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT due_date FROM invoices WHERE contract_id=? AND period='2027-03'", (cid,)).fetchone()[0], '2027-03-01')

    def test_service_costs_fixed_in_the_rent_are_not_settled(self):
        """The contract says whether the service costs are an advance settled every year (default) or fixed in the rent (all-in)."""
        pid, cid, _ = self.new_contract()
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT service_settled FROM contracts WHERE id=?', (cid,)).fetchone()[0], 1)   # the default
        edit = lambda settled: self.manager.post(f'/api/contracts/{cid}/edit', json={'end_date': '', 'deposit': '0', 'basic_rent': '1150', 'service_charge': '200', 'service_settled': settled})
        self.assertEqual(edit('0').status_code, 200)
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT service_settled FROM contracts WHERE id=?', (cid,)).fetchone()[0], 0)
        cost = self.manager.post('/api/records/cost_lines', json={'company_id': 1, 'property_id': pid, 'entry_method': 'manual', 'year': 2025, 'category': 'Cleaning', 'supplier': 'Schoon BV', 'amount': '240.00'})
        self.assertEqual(cost.status_code, 200, cost.text)
        r = self.manager.post('/api/settlements', json={'property_id': pid, 'year': 2025})
        self.assertEqual(r.status_code, 422, r.text)   # the only tenancy has fixed service costs: nothing to settle
        self.assertIn('fixed service costs', r.json()['detail'])
        self.manager.post(f'/api/properties/{pid}/utilities', json={'kind': 'gas', 'tenant_arranges': False, 'advance': '50'})
        u = self.manager.post(f'/api/properties/{pid}/utility-statements', json={'year': 2025, 'contract_id': cid, 'lines': [{'kind': 'gas', 'actual': '700', 'advances': '600'}]})
        self.assertEqual(u.status_code, 422, u.text)
        self.assertIn('fixed service costs', u.json()['detail'])
        # back to an advance: the settlement is made, with this tenancy in it
        self.assertEqual(edit('1').status_code, 200)
        r = self.manager.post('/api/settlements', json={'property_id': pid, 'year': 2025})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            import json
            snap = json.loads(conn.execute('SELECT snapshot FROM settlements WHERE id=?', (r.json()['id'],)).fetchone()[0])
        self.assertEqual([l['contract_id'] for l in snap['lines']], [cid])
        self.assertEqual(snap['fixed_service'], [])

    def test_a_new_contract_with_fixed_service_costs(self):
        pid = self.manager.post('/api/records/properties', json={'company_id': 1, 'name': 'Dijk 11', 'address': 'Dijk 11', 'city': 'Delft', 'kind': 'Room', 'area': 15, 'rooms': 1}).json()['id']
        with db.transaction() as conn:
            tid = conn.execute("INSERT INTO tenants(company_id,name,email,phone,created_at) VALUES(1,'D. Test','d@example.com','0612345679',?)", (db.now(),)).lastrowid
        doc = self.manager.post('/api/documents', data={'company_id': '1', 'kind': 'Contract'}, files={'file': ('huurovereenkomst.pdf', PDF, 'application/pdf')}).json()['id']
        r = self.manager.post('/api/contracts/manual', json={'company_id': 1, 'property_id': pid, 'tenant_id': tid, 'signed_on': '2026-12-01', 'start_date': '2026-12-01',
                                                            'basic_rent': '700', 'service_charge': '100', 'service_settled': '0', 'deposit': '0', 'document_id': doc, 'confirm_signed': True})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT service_settled FROM contracts WHERE id=?', (r.json()['id'],)).fetchone()[0], 0)

if __name__ == '__main__':
    unittest.main()
