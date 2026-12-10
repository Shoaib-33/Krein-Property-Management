"""The structured inspection report (app/inspection_report.py): saving room by room, photos of this inspection only,
the checks before finalizing, the PDF and sharing it with the tenant."""
import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.clock import local_today
from app.main import app
from manage import demo

PASSWORD = 'KreinDemo!2026'


def jpeg():
    b = io.BytesIO()
    Image.new('RGB', (64, 48), (120, 160, 140)).save(b, 'JPEG')
    return b.getvalue()


def signature():
    b = io.BytesIO()
    Image.new('RGBA', (120, 40), (0, 0, 0, 0)).save(b, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(b.getvalue()).decode()


class InspectionReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.clients = []
        self.manager = self.login('manager@krein.local')
        with db.connect() as conn:
            self.contract = dict(conn.execute("SELECT c.* FROM contracts c JOIN portal_accounts a ON a.tenant_id=c.tenant_id JOIN users u ON u.id=a.user_id WHERE u.email='tenant@krein.local'").fetchone())
        r = self.manager.post('/api/records/inspections', json={'company_id': 1, 'contract_id': self.contract['id'], 'kind': 'Move-in', 'inspected_on': local_today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        self.inspection = r.json()['id']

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

    def photo(self, inspection=None):
        r = self.manager.post(f'/api/inspections/{inspection or self.inspection}/photos', files={'file': ('p.jpg', jpeg(), 'image/jpeg')})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()['id']

    def full_report(self, photo):
        t = self.manager.get('/api/inspections/template').json()
        living = next(r for r in t['rooms'] if r['type'] == 'living')
        return {'rooms': [{'id': 'a', 'type': 'living', 'name': 'Woonkamer', 'checks': {k: 'yes' for k in living['checks']} | {'walls_clean': 'no'},
                           'remarks': 'Licht en ruim', 'photos': [photo],
                           'findings': [{'text': 'Gat in de muur bij de deur', 'action': True, 'who': 'landlord', 'photos': [photo]}]}],
                'meters': {'elec_low': {'value': '12345', 'photos': [photo]}, 'feed_in': 'no'},
                'install': {'smoke': 'yes', 'boiler_service': '2025'}, 'keys': {'front': 2, 'mailbox': 1},
                'summary': {'condition': 'good', 'impression': 'Nette woning', 'next_steps': 'Gat laten dichten', 'actions': [{'text': 'Rookmelder testen', 'who': 'tenant'}]},
                'unknown': 'dropped'}

    def test_report_is_saved_cleaned_and_only_takes_photos_of_this_inspection(self):
        photo = self.photo()
        other = self.manager.post('/api/records/inspections', json={'company_id': 1, 'contract_id': self.contract['id'], 'kind': 'Periodic', 'inspected_on': local_today().isoformat()}).json()['id']
        foreign = self.photo(other)
        report = self.full_report(photo)
        report['rooms'][0]['photos'].append(foreign)
        r = self.manager.post(f'/api/inspections/{self.inspection}/report', json={'report': report})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()['missing'], [])
        with db.connect() as conn:
            saved = json.loads(conn.execute('SELECT report FROM inspections WHERE id=?', (self.inspection,)).fetchone()[0])
        self.assertEqual(saved['rooms'][0]['photos'], [photo])
        self.assertNotIn('unknown', saved)
        # photos stay out of the document lists
        docs = self.manager.get('/api/data?company_id=1').json()['documents']
        self.assertFalse([d for d in docs if d['kind'] == 'Inspection photo'])

    def test_finalize_needs_a_complete_report_then_makes_and_shares_the_pdf(self):
        r = self.manager.post(f'/api/inspections/{self.inspection}/report', json={'report': {'rooms': [{'type': 'kitchen', 'checks': {'floor': 'yes'}}]}})
        self.assertTrue(r.json()['missing'])
        r = self.manager.post(f'/api/inspections/{self.inspection}/finalize', json={'signature_name': 'Inspecteur'})
        self.assertEqual(r.status_code, 422, r.text)
        photo = self.photo()
        self.manager.post(f'/api/inspections/{self.inspection}/report', json={'report': self.full_report(photo)})
        preview = self.manager.get(f'/api/inspections/{self.inspection}/preview')
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.content.startswith(b'%PDF'))
        bad = self.manager.post(f'/api/inspections/{self.inspection}/finalize', json={'signature_name': 'Inspecteur', 'tenant_name': 'Huurder', 'tenant_signature': {}})
        self.assertEqual(bad.status_code, 422, bad.text)   # an unreadable signature is never taken as "tenant not present"
        r = self.manager.post(f'/api/inspections/{self.inspection}/finalize', json={'signature_name': 'Inspecteur', 'tenant_name': 'Huurder', 'tenant_signature': signature()})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as conn:
            row = conn.execute('SELECT status,document_id,report FROM inspections WHERE id=?', (self.inspection,)).fetchone()
            self.assertEqual(row['status'], 'final')
            self.assertTrue(conn.execute('SELECT 1 FROM shared_documents WHERE document_id=? AND revoked=0', (row['document_id'],)).fetchone())
        self.assertEqual(json.loads(row['report'])['tenant_sign']['name'], 'Huurder')
        # final: no more changes or photos
        self.assertEqual(self.manager.post(f'/api/inspections/{self.inspection}/report', json={'report': self.full_report(photo)}).status_code, 409)
        self.assertEqual(self.manager.post(f'/api/inspections/{self.inspection}/photos/{photo}/remove').status_code, 409)
        tenant = TestClient(app)
        self.clients.append(tenant)
        login = tenant.post('/api/login', headers={'X-Krein-Portal': 'tenant'}, json={'email': 'tenant@krein.local', 'password': PASSWORD})
        r = tenant.get(f"/api/tenant/documents/{row['document_id']}/file", headers={'X-Krein-Portal': 'tenant', 'X-CSRF-Token': login.json()['csrf']})
        self.assertEqual(r.status_code, 200, r.text)

    def test_photo_remove_and_only_images(self):
        photo = self.photo()
        r = self.manager.post(f'/api/inspections/{self.inspection}/photos', files={'file': ('x.pdf', b'%PDF-1.4\n%%EOF\n', 'application/pdf')})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.manager.post(f'/api/inspections/{self.inspection}/photos/{photo}/remove').status_code, 200)
        with db.connect() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM documents WHERE id=?', (photo,)).fetchone())

    def test_old_style_inspection_still_needs_an_attachment(self):
        r = self.manager.post(f'/api/inspections/{self.inspection}/finalize', json={'signature_name': 'Inspecteur'})
        self.assertEqual(r.status_code, 422)


if __name__ == '__main__':
    unittest.main()
