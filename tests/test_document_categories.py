"""Documents in categories: a document can be filed on a home from the Documents page, the list knows its home, and the
home's upload accepts the new types (an invoice only from the finance team and managers)."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app
from manage import demo

PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


class DocumentCategoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email):
        r = self.client.post('/api/login', json={'email': email, 'password': 'KreinDemo!2026'})
        self.assertEqual(r.status_code, 200, r.text)
        return {'X-CSRF-Token': r.json()['csrf']}

    def test_upload_on_a_home_and_list(self):
        h = self.login('manager@krein.local')
        with db.connect() as conn:
            c = dict(conn.execute("SELECT id,property_id FROM contracts WHERE company_id=1 AND status='active' ORDER BY id LIMIT 1").fetchone())
            other = conn.execute('SELECT id FROM properties WHERE company_id=1 AND id<>? LIMIT 1', (c['property_id'],)).fetchone()[0]
        up = lambda **form: self.client.post('/api/documents', headers=h, data={'company_id': '1', **form}, files={'file': ('energielabel.pdf', PDF, 'application/pdf')})
        r = up(kind='Energy label', property_id=str(c['property_id']))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(up(kind='General', property_id=str(other), contract_id=str(c['id'])).status_code, 422)   # tenancy of another home
        boot = self.client.get('/api/data?company_id=1', headers=h)
        self.assertEqual(boot.status_code, 200, boot.text)
        doc = next(d for d in boot.json()['documents'] if d['id'] == r.json()['id'])
        self.assertEqual((doc['property_id'], doc['kind']), (c['property_id'], 'Energy label'))
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT property_id FROM documents WHERE id=?', (r.json()['id'],)).fetchone()[0], c['property_id'])

    def test_home_upload_types(self):
        with db.connect() as conn:
            pid = conn.execute('SELECT id FROM properties WHERE company_id=1 LIMIT 1').fetchone()[0]
            has_property_role = conn.execute("SELECT u.email FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=1 AND m.role='property'").fetchone()
        h = self.login('manager@krein.local')
        up = lambda headers, kind: self.client.post(f'/api/properties/{pid}/documents', headers=headers, data={'kind': kind}, files={'file': ('offerte.pdf', PDF, 'application/pdf')})
        for kind in ('Quote', 'Permit', 'Sustainability report', 'supplier invoice'):
            self.assertEqual(up(h, kind).status_code, 200, kind)
        with db.connect() as conn:
            kinds = {r[0] for r in conn.execute('SELECT kind FROM documents WHERE property_id=?', (pid,))}
        self.assertTrue({'Quote', 'Permit', 'Sustainability report', 'supplier invoice'} <= kinds)
        if has_property_role:
            p = self.login(has_property_role[0])
            self.assertEqual(up(p, 'supplier invoice').status_code, 403)

    def test_remove_a_certificate_but_keep_evidence(self):
        h = self.login('manager@krein.local')
        with db.connect() as conn:
            c = dict(conn.execute("SELECT id,property_id FROM contracts WHERE company_id=1 AND status='active' ORDER BY id LIMIT 1").fetchone())
        r = self.client.post(f"/api/properties/{c['property_id']}/energy-label", headers=h, data={'label': 'B', 'issued_on': '2024-01-01'}, files={'file': ('label.pdf', PDF, 'application/pdf')})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            doc = conn.execute('SELECT energy_label_doc_id FROM properties WHERE id=?', (c['property_id'],)).fetchone()[0]
        self.assertTrue(doc)
        r = self.client.delete(f'/api/documents/{doc}', headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            home = conn.execute('SELECT energy_label,energy_label_doc_id FROM properties WHERE id=?', (c['property_id'],)).fetchone()
            self.assertEqual((home[0], home[1]), ('B', None))   # the label itself stays
        # a file that proves a deposit stays, and the message says what it belongs to
        proof = self.client.post('/api/documents', headers=h, data={'company_id': '1', 'kind': 'deposit evidence', 'contract_id': str(c['id'])}, files={'file': ('borg.pdf', PDF, 'application/pdf')}).json()['id']
        with db.transaction() as conn:
            conn.execute("INSERT INTO deposit_events(company_id,contract_id,kind,amount_cents,status,reason,document_id,created_by,created_at) VALUES(1,?,'received',100,'approved','x',?,1,?)", (c['id'], proof, db.now()))
        r = self.client.delete(f'/api/documents/{proof}', headers=h)
        self.assertEqual(r.status_code, 409)
        self.assertIn('a deposit', r.json()['detail'])


    def test_office_documents_up_to_25_mb(self):
        """Office documents may be 25 MB (scanned contracts); other uploads keep 10 MB."""
        h = self.login('manager@krein.local')
        with db.connect() as conn:
            pid = conn.execute('SELECT id FROM properties WHERE company_id=1 LIMIT 1').fetchone()[0]
            inv = conn.execute("SELECT i.id FROM invoices i JOIN contracts c ON c.id=i.contract_id WHERE c.company_id=1 LIMIT 1").fetchone()
        big = PDF + b'0' * (12 * 1024 * 1024)
        r = self.client.post('/api/documents', headers=h, data={'company_id': '1', 'kind': 'General'}, files={'file': ('scan.pdf', big, 'application/pdf')})
        self.assertEqual(r.status_code, 200, r.text[:200])
        r = self.client.post(f'/api/properties/{pid}/documents', headers=h, data={'kind': 'General'}, files={'file': ('scan.pdf', big, 'application/pdf')})
        self.assertEqual(r.status_code, 200, r.text[:200])
        too_big = PDF + b'0' * (25 * 1024 * 1024)
        r = self.client.post('/api/documents', headers=h, data={'company_id': '1', 'kind': 'General'}, files={'file': ('scan.pdf', too_big, 'application/pdf')})
        self.assertEqual(r.status_code, 422)
        self.assertIn('larger than 25 MB', r.json()['detail'])
        if inv:   # a payment receipt still stops at 10 MB
            r = self.client.post(f'/api/invoices/{inv[0]}/proof', headers=h, data={'amount': '1', 'paid_on': '2026-12-01', 'method': 'Bank transfer'}, files={'file': ('receipt.pdf', big, 'application/pdf')})
            self.assertIn(r.status_code, (413, 422), r.text[:200])
            self.assertNotEqual(r.status_code, 200)

    def test_id_and_income_papers_are_for_admins_and_managers_only(self):
        """ID copies and payslips (type "Tenant ID & income"): only admins and managers upload, open and see them; never shared."""
        m = self.login('manager@krein.local')
        with db.connect() as conn:
            c = dict(conn.execute("SELECT id,property_id FROM contracts WHERE company_id=1 AND status='active' ORDER BY id LIMIT 1").fetchone())
        r = self.client.post(f"/api/properties/{c['property_id']}/documents", headers=m, data={'kind': 'Tenant ID & income'}, files={'file': ('paspoort.pdf', PDF, 'application/pdf')})
        self.assertEqual(r.status_code, 200, r.text)
        doc = r.json()['id']
        self.assertEqual(self.client.get(f'/api/documents/{doc}/file', headers=m).status_code, 200)
        self.assertIn(doc, [d['id'] for d in self.client.get('/api/data?company_id=1', headers=m).json()['documents']])
        self.assertIn(doc, [d['id'] for d in self.client.get(f"/api/properties/{c['property_id']}/file", headers=m).json()['documents']])
        self.assertEqual(self.client.post(f'/api/documents/{doc}/share', headers=m, json={'contract_id': c['id']}).status_code, 422)
        # the finance team handles money, but not ID papers
        self.client.post('/api/logout', headers=m)
        f = self.login('finance@krein.local')
        self.assertEqual(self.client.get(f'/api/documents/{doc}/file', headers=f).status_code, 403)
        self.assertNotIn(doc, [d['id'] for d in self.client.get('/api/data?company_id=1', headers=f).json()['documents']])
        r = self.client.post('/api/documents', headers=f, data={'company_id': '1', 'kind': 'Tenant ID & income'}, files={'file': ('loonstrook.pdf', PDF, 'application/pdf')})
        self.assertEqual(r.status_code, 403)

    def test_id_papers_hidden_from_property_staff_and_inspectors(self):
        from app.security import password_hash
        m = self.login('manager@krein.local')
        with db.connect() as conn:
            pid = conn.execute("SELECT property_id FROM contracts WHERE company_id=1 AND status='active' ORDER BY id LIMIT 1").fetchone()[0]
        doc = self.client.post(f'/api/properties/{pid}/documents', headers=m, data={'kind': 'Tenant ID & income'}, files={'file': ('loonstrook.pdf', PDF, 'application/pdf')}).json()['id']
        self.client.post('/api/logout', headers=m)
        with db.transaction() as conn:
            for email, role in (('prop@example.com', 'property'), ('insp@example.com', 'inspector')):
                uid = conn.execute('INSERT INTO users(name,email,password_hash) VALUES(?,?,?)', (role, email, password_hash('KreinDemo!2026'))).lastrowid
                conn.execute('INSERT INTO memberships(user_id,company_id,role) VALUES(?,?,?)', (uid, 1, role))
                if role == 'inspector':
                    conn.execute('INSERT INTO inspector_assignments(user_id,company_id,property_id,assigned_by,assigned_at) VALUES(?,?,?,?,?)', (uid, 1, pid, 1, db.now()))
        for email in ('prop@example.com', 'insp@example.com'):
            h = self.login(email)
            self.assertEqual(self.client.get(f'/api/documents/{doc}/file', headers=h).status_code, 403, email)
            self.assertNotIn(doc, [d['id'] for d in self.client.get('/api/data?company_id=1', headers=h).json().get('documents', [])], email)
            home = self.client.get(f'/api/properties/{pid}/file', headers=h)
            if home.status_code == 200:
                self.assertNotIn(doc, [d['id'] for d in home.json()['documents']], email)
            self.client.post('/api/logout', headers=h)

if __name__ == '__main__':
    unittest.main()
