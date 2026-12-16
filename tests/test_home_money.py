"""The home page: what the tenant has to pay, the last payment and the photos of the home (app/property_file.py)."""
import base64
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app
from manage import demo

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


class HomeMoneyTests(unittest.TestCase):
    def setUp(self):
        self.original_dir = db.DATA_DIR
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.client = TestClient(app)
        self.login('manager')
        with db.connect() as conn:
            self.contract = dict(conn.execute("SELECT c.* FROM contracts c JOIN invoices i ON i.contract_id=c.id WHERE c.status='active' AND i.released_at IS NOT NULL ORDER BY c.id LIMIT 1").fetchone())
        self.pid = self.contract['property_id']

    def tearDown(self):
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, who):
        self.client.cookies.clear()
        r = self.client.post('/api/login', json={'email': who + '@krein.local', 'password': 'KreinDemo!2026'})
        self.client.headers['X-CSRF-Token'] = r.json()['csrf']

    def file(self):
        r = self.client.get(f'/api/properties/{self.pid}/file')
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ledger(self, kind, cents, invoice):
        with db.transaction() as conn:
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(?,?,?,?,?,1,?,'')",
                         (self.contract['company_id'], self.contract['id'], invoice, kind, cents, db.now()))

    def test_balance_and_last_payment_come_from_the_ledger(self):
        before = self.file()['money']
        with db.connect() as conn:
            expected = sum(max(0, r[0]) for r in conn.execute('SELECT COALESCE(SUM(l.amount_cents),0) FROM invoices i LEFT JOIN ledger l ON l.invoice_id=i.id WHERE i.contract_id=? AND i.released_at IS NOT NULL GROUP BY i.id', (self.contract['id'],)))
        self.assertEqual(before['open_cents'], expected)
        inv = before['invoices'][0]
        self.ledger('charge', 5000, inv['id'])
        self.ledger('payment', -2000, inv['id'])
        after = self.file()['money']
        self.assertEqual(after['last']['amount_cents'], 2000)
        self.assertEqual(sum(i['balance_cents'] for i in after['invoices']), sum(i['balance_cents'] for i in before['invoices']) + 3000)
        self.assertLessEqual(after['overdue_cents'], after['open_cents'])

    def test_next_payment_uses_the_temporary_rent(self):
        nxt = self.file()['money']['next']
        self.assertTrue(nxt)
        with db.transaction() as conn:
            cols = {r[1] for r in conn.execute('PRAGMA table_info(rent_overrides)')}
            row = {'company_id': self.contract['company_id'], 'contract_id': self.contract['id'], 'starts_on': nxt['period'] + '-01', 'ends_on': None, 'basic_cents': 10000,
                   'service_cents': 500, 'reason': 'Other', 'note': '', 'created_by': 1, 'created_at': db.now()}
            row = {k: v for k, v in row.items() if k in cols}
            conn.execute(f"INSERT INTO rent_overrides({','.join(row)}) VALUES({','.join('?' for _ in row)})", tuple(row.values()))
        self.assertEqual(self.file()['money']['next']['amount_cents'], 10500)

    def test_a_draft_invoice_is_the_next_payment_until_it_is_sent(self):
        from app.schedule import payment_schedule
        nxt = self.file()['money']['next']
        with db.transaction() as conn:
            have = conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period=?', (self.contract['id'], nxt['period'])).fetchone()
            self.assertIsNone(have)
            conn.execute("INSERT INTO invoices(company_id,contract_id,number,period,due_date,basic_cents,service_cents,total_cents,snapshot,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (self.contract['company_id'], self.contract['id'], 'DRAFT-T', nxt['period'], nxt['date'], 12300, 0, 12300, "{}", db.now()))
            contract = dict(conn.execute('SELECT * FROM contracts WHERE id=?', (self.contract['id'],)).fetchone())
        draft = self.file()['money']['next']
        self.assertEqual((draft['period'], draft['date'], draft['amount_cents'], draft['draft']), (nxt['period'], nxt['date'], 12300, True))
        with db.connect() as conn:   # the tenant's portal: the same date, the agreed rent, nothing about a draft
            own = payment_schedule(conn, contract, staff=False)['next']
            self.assertEqual((own['date'], own['amount_cents'], 'draft' in own), (nxt['date'], nxt['amount_cents'], False))
        with db.transaction() as conn:
            conn.execute("UPDATE invoices SET released_at=? WHERE number='DRAFT-T'", (db.now(),))
        self.assertGreater(self.file()['money']['next']['period'], nxt['period'])

    def test_coming_and_earlier_tenants_are_kept_apart(self):
        inv = self.file()['money']['invoices'][0]
        self.ledger('charge', 5000, inv['id'])
        owed = self.file()['money']['open_cents']
        from app.property_file import home_money
        with db.connect() as conn:
            coming = home_money(conn, [{**self.contract, 'start_date': '2099-01-01', 'end_date': None}], '2026-12-16')
            ended = home_money(conn, [{**self.contract, 'end_date': '2021-01-01', 'status': 'ended'}], '2026-12-16')
        self.assertEqual((coming['contract_id'], coming['open_cents'], coming['earlier_cents']), (None, owed, 0))
        self.assertEqual((ended['contract_id'], ended['open_cents'], ended['earlier_cents']), (None, 0, owed))

    def test_a_discount_is_not_a_payment(self):
        inv = self.file()['money']['invoices'][0]
        self.ledger('charge', -1000, inv['id'])
        self.assertEqual(self.file()['money']['invoices'][0]['paid_cents'], inv['paid_cents'])

    def test_photos_stay_apart_from_the_documents(self):
        url = f'/api/properties/{self.pid}/photos'
        self.assertEqual(self.client.post(url, files={'file': ('a.pdf', b'%PDF-1.4\nx', 'application/pdf')}).status_code, 422)
        docs = len(self.file()['documents'])
        r = self.client.post(url, files={'file': ('front.png', PNG, 'image/png')})
        self.assertEqual(r.status_code, 200, r.text)
        f = self.file()
        self.assertEqual([x['name'] for x in f['photos']], ['front.png'])
        self.assertEqual(len(f['documents']), docs)
        shown = self.client.get(f"/api/documents/{r.json()['id']}/file")
        self.assertEqual((shown.status_code, shown.headers['content-type']), (200, 'image/png'))
        self.assertEqual(self.client.delete(f"/api/documents/{r.json()['id']}").status_code, 200)
        self.assertEqual(self.file()['photos'], [])

    def test_tenant_gets_nothing(self):
        self.login('tenant')
        self.assertIn(self.client.get(f'/api/properties/{self.pid}/file').status_code, (403, 404))
        self.assertIn(self.client.post(f'/api/properties/{self.pid}/photos', files={'file': ('a.png', PNG, 'image/png')}).status_code, (403, 404))

    def test_money_is_only_for_the_money_roles(self):
        with db.transaction() as conn:
            conn.execute("UPDATE memberships SET role='property' WHERE user_id=(SELECT id FROM users WHERE email='finance@krein.local')")
        self.login('finance')
        self.assertIsNone(self.file()['money'])


if __name__ == '__main__':
    unittest.main()
