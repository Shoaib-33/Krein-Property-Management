"""A temporary rent for a home (app/rent_override.py): the monthly invoices use it instead of the contract rent, only for
its days; it can be stopped; the contract's own rent history is never changed."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app, issue_month
from manage import demo


class RentOverrideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.client = TestClient(app)
        with db.connect() as conn:
            c = conn.execute("SELECT * FROM contracts WHERE company_id=1 AND status='active' AND start_date<='2026-01-01' AND (end_date IS NULL OR end_date>='2027-12-31') ORDER BY id LIMIT 1").fetchone()
            self.cid, self.pid = c['id'], c['property_id']
            v = conn.execute("SELECT basic_cents,service_cents FROM rent_versions WHERE contract_id=? ORDER BY effective_from DESC LIMIT 1", (self.cid,)).fetchone()
            self.contract_total = v[0] + v[1]
            self.versions = conn.execute('SELECT COUNT(*) FROM rent_versions WHERE contract_id=?', (self.cid,)).fetchone()[0]

    def tearDown(self):
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email):
        r = self.client.post('/api/login', json={'email': email, 'password': 'KreinDemo!2026'})
        self.assertEqual(r.status_code, 200, r.text)
        return {'X-CSRF-Token': r.json()['csrf']}

    def invoice_total(self, period):
        with db.transaction() as conn:
            issue_month(conn, 1, period, 1, only_contracts={self.cid}, draft=True)
            return conn.execute('SELECT basic_cents+service_cents,snapshot FROM invoices WHERE contract_id=? AND period=?', (self.cid, period)).fetchone()

    def test_invoices_use_the_temporary_rent_for_its_days(self):
        h = self.login('finance@krein.local')
        body = {'starts_on': '2027-02-01', 'ends_on': '2027-03-15', 'basic_rent': '700.00', 'service_charge': '50.00', 'reason': 'Huurcommissie case', 'note': 'Case 2027-123'}
        r = self.client.post(f'/api/contracts/{self.cid}/rent-overrides', headers=h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        oid = r.json()['id']
        # wrong input
        for bad, code in (({'reason': 'Because'}, 422), ({'ends_on': '2027-01-01'}, 422), ({'basic_rent': '0', 'service_charge': '0'}, 422),
                          ({'starts_on': '2027-03-01', 'ends_on': ''}, 409), ({'starts_on': '1990-01-01', 'ends_on': '1990-02-01'}, 422)):
            self.assertEqual(self.client.post(f'/api/contracts/{self.cid}/rent-overrides', headers=h, json={**body, **bad}).status_code, code, bad)
        self.assertEqual(self.invoice_total('2027-01')[0], self.contract_total)          # before: the contract rent
        total, snap = self.invoice_total('2027-02')
        self.assertEqual(total, 75000)                                                    # the whole month: the temporary rent
        self.assertIn('Huurcommissie case', snap)
        march = self.invoice_total('2027-03')[0]                                          # 15 days temporary, 16 days contract
        self.assertAlmostEqual(march, round(75000 * 15 / 31) + round(self.contract_total * 16 / 31), delta=2)
        self.assertEqual(self.invoice_total('2027-04')[0], self.contract_total)          # after: the contract rent again
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM rent_versions WHERE contract_id=?', (self.cid,)).fetchone()[0], self.versions)
        # the home page shows it
        f = self.client.get(f'/api/properties/{self.pid}/file', headers=h).json()
        self.assertEqual([t['id'] for t in f['rent']['temporary']], [oid])
        # stop it early, then remove it with a day before it starts
        r = self.client.post(f'/api/rent-overrides/{oid}/stop', headers=h, json={'ends_on': '2027-02-28'})
        self.assertEqual(r.json(), {'removed': False, 'ends_on': '2027-02-28'})
        self.assertEqual(self.client.post(f'/api/rent-overrides/{oid}/stop', headers=h, json={'ends_on': '2027-03-10'}).status_code, 422)
        self.assertEqual(self.client.post(f'/api/rent-overrides/{oid}/stop', headers=h, json={'ends_on': '2027-01-31'}).json()['removed'], True)

    def test_open_ended_and_who_may_set_it(self):
        h = self.login('manager@krein.local')
        r = self.client.post(f'/api/contracts/{self.cid}/rent-overrides', headers=h,
                             json={'starts_on': '2027-05-01', 'basic_rent': '800', 'service_charge': '0', 'reason': 'Agreement with the tenant'})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.invoice_total('2028-01')[0], 80000)                         # no end: it runs until it is stopped
        tenant = TestClient(app)
        t = tenant.post('/api/login', json={'email': 'tenant@krein.local', 'password': 'KreinDemo!2026'}, headers={'X-Krein-Portal': 'tenant'})
        th = {'X-Krein-Portal': 'tenant', 'X-CSRF-Token': t.json().get('csrf', '')}
        self.assertIn(tenant.post(f'/api/rent-overrides/{r.json()["id"]}/stop', headers=th, json={'ends_on': '2027-06-30'}).status_code, (401, 403))
        self.assertIn(tenant.post(f'/api/contracts/{self.cid}/rent-overrides', headers=th, json={}).status_code, (401, 403))


if __name__ == '__main__':
    unittest.main()
