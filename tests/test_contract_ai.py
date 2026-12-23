"""The AI that reads the rental contract to say who is responsible (app/contract_ai.py). The AI itself is faked: no contract
leaves the machine in a test."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import contract_ai, db
from app.main import app
from manage import demo

PDF = b'%PDF-1.4 fake contract'


class ContractAITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        with db.transaction() as conn:
            self.c = conn.execute("SELECT id FROM contracts WHERE company_id=1 AND status='active' ORDER BY id LIMIT 1").fetchone()[0]
            self.other = conn.execute("SELECT id FROM contracts WHERE company_id=1 AND status='active' AND id<>? ORDER BY id LIMIT 1", (self.c,)).fetchone()[0]
        self.env = mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'test-key'})
        self.env.start()
        self.sent = []
        self.reply = '{"who": "tenant", "answer": "Small repair.", "basis": "contract", "article": "Art. 9", "quote": "De huurder verzorgt kleine herstellingen.", "page": 3}'
        self.ai = mock.patch.object(contract_ai, '_ask', lambda system, q, pdf=None, name='': (self.sent.append((system, q, pdf, name)), self.reply)[1])
        self.ai.start()
        self.manager = self.login('manager@krein.local')

    def tearDown(self):
        self.ai.stop()
        self.env.stop()
        self.manager.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email):
        c = TestClient(app)
        c.headers['X-CSRF-Token'] = c.post('/api/login', json={'email': email, 'password': 'KreinDemo!2026'}).json()['csrf']
        return c

    def add_pdf(self, contract_id, kind='Contract', shared=False):
        (db.DATA_DIR / 'uploads').mkdir(exist_ok=True)
        key = f'test-{contract_id}-{kind}.pdf'
        (db.DATA_DIR / 'uploads' / key).write_bytes(PDF)
        with db.transaction() as conn:
            doc = conn.execute("INSERT INTO documents(company_id,contract_id,name,kind,mime,size,sha256,file_key,created_at) VALUES(1,?,?,?,'application/pdf',?,'x',?,'2026-01-01')",
                               (None if shared else contract_id, 'Huurovereenkomst.pdf', kind, len(PDF), key)).lastrowid
            if shared:
                conn.execute("INSERT INTO shared_documents(company_id,contract_id,document_id,shared_by,shared_at) VALUES(1,?,?,1,'2026-01-01')", (contract_id, doc))
        return doc

    def ask(self, client=None, contract_id=None, question='The kitchen tap drips. Who pays?'):
        return (client or self.manager).post(f'/api/contracts/{contract_id or self.c}/responsibility', json={'question': question, 'lang': 'nl'})

    def test_reads_the_contract_pdf_and_answers_with_the_article(self):
        doc = self.add_pdf(self.c)
        r = self.ask()
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out['who'], out['basis'], out['article'], out['page'], out['document']['id'], out['contract_found']), ('tenant', 'contract', 'Art. 9', 3, doc, True))
        system, question, pdf, name = self.sent[0]
        self.assertEqual(pdf, PDF)
        self.assertIn('Besluit kleine herstellingen', system)   # the general rules always go along
        self.assertIn('Dutch', system)
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit WHERE action='contract_ai_asked' AND entity_id=?", (self.c,)).fetchone()[0], 1)

    def test_a_contract_shared_with_the_tenancy_counts_but_not_other_documents(self):
        self.add_pdf(self.c, kind='Tenant ID & income')
        self.add_pdf(self.c, shared=True)
        self.assertEqual(self.ask().json()['contract_found'], True)
        self.assertTrue(all(s[2] == PDF for s in self.sent))

    def test_without_a_contract_pdf_it_uses_the_general_rules(self):
        self.add_pdf(self.c, kind='Tenant ID & income')   # never sent: not a contract
        out = self.ask().json()
        self.assertEqual((out['contract_found'], out['basis'], out['article'], out['quote'], out['document']), (False, 'general_rules', '', '', None))
        self.assertIsNone(self.sent[0][2])
        self.assertIn('NO contract PDF', self.sent[0][0])

    def test_the_homes_recorded_responsibilities_go_along(self):
        with db.transaction() as conn:
            home = conn.execute('SELECT property_id FROM contracts WHERE id=?', (self.c,)).fetchone()[0]
            conn.execute("INSERT INTO property_responsibilities(company_id,property_id,subject,scope,party,clause,created_at) VALUES(1,?,'Heating','Up to the thermostat','vve','art. 12','2026-01-01')", (home,))
        self.reply = '{"who": "vve", "answer": "The VvE.", "basis": "recorded"}'
        out = self.ask().json()
        self.assertEqual((out['who'], out['basis'], out['recorded']), ('vve', 'recorded', 1))
        self.assertIn('Heating (Up to the thermostat): vve', self.sent[0][0])

    def test_contact_details_are_masked(self):
        self.ask(question='Tenant jan@example.com says the boiler is broken, call 0612345678')
        self.assertNotIn('jan@example.com', self.sent[0][1])
        self.assertNotIn('0612345678', self.sent[0][1])

    def test_a_reply_that_is_not_json_still_gives_an_answer(self):
        self.add_pdf(self.c)
        self.reply = 'The landlord pays for the boiler.'
        out = self.ask().json()
        self.assertEqual((out['who'], out['basis']), ('unclear', 'general_rules'))
        self.assertIn('landlord', out['answer'])

    def test_ai_down_or_not_set_up(self):
        self.reply = None
        self.assertEqual(self.ask().status_code, 502)
        self.env.stop()
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': '', 'GEMINI_API_KEY': ''}):
            self.assertEqual(self.ask().status_code, 503)
        self.env.start()

    def test_staff_only(self):
        for email in ('tenant@krein.local', 'contractor@krein.local', 'owner@krein.local'):
            c = self.login(email)
            self.assertIn(self.ask(c).status_code, (403, 404), email)
            c.close()
        self.assertEqual(self.sent, [])

    def test_another_companys_contract(self):
        with db.transaction() as conn:   # a tenancy of the demo's second company, where the manager has no access
            home = conn.execute("INSERT INTO properties(company_id,name,address,city,postcode,created_at) VALUES(2,'Other 1','Other 1','Utrecht','3500AA','2025-01-01')").lastrowid
            tenant = conn.execute("INSERT INTO tenants(company_id,name,email,phone,language,created_at) VALUES(2,'Other Tenant','other@example.com','','nl','2025-01-01')").lastrowid
            other = conn.execute("INSERT INTO contracts(company_id,property_id,tenant_id,signed_on,start_date,deposit_cents,status,created_at) VALUES(2,?,?,'2025-01-01','2025-01-01',0,'active','2025-01-01')", (home, tenant)).lastrowid
            member = conn.execute("SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id WHERE u.email='manager@krein.local' AND m.company_id=2").fetchone()
        if member:
            self.skipTest('the demo manager is also in the second company')
        self.assertIn(self.ask(contract_id=other).status_code, (403, 404))
        self.assertEqual(self.sent, [])

    def test_an_empty_question(self):
        self.assertEqual(self.ask(question=' ').status_code, 422)


if __name__ == '__main__':
    unittest.main()
