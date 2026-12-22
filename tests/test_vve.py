"""VvE's (owners' associations): add, edit, remove and restore, their documents, and who may do what (app/vve.py)."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app
from manage import demo

PASSWORD = 'KreinDemo!2026'
PDF = b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'


class VveTests(unittest.TestCase):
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

    def test_a_vve_with_its_building_documents_and_meeting(self):
        homes = [p['id'] for p in self.manager.get('/api/data?company_id=1').json()['properties'][:2]]
        bid = self.manager.post('/api/buildings', json={'company_id': 1, 'name': 'Sterrelaan 64', 'address': 'Sterrelaan 64', 'city': 'Hilversum', 'property_ids': homes}).json()['id']
        r = self.manager.post('/api/vves', json={'company_id': 1, 'name': 'VvE Sterrelaan 64', 'building_id': bid, 'manager': '', 'contribution': '312,50', 'meeting_date': '2026-12-18'})
        self.assertEqual(r.status_code, 200, r.text)
        vid = r.json()['id']
        # minutes on the VvE itself, a budget filed on a home of the building: both count for the VvE
        up = self.manager.post(f'/api/vves/{vid}/documents', data={'kind': 'VvE minutes'}, files={'file': ('notulen.pdf', PDF, 'application/pdf')})
        self.assertEqual(up.status_code, 200, up.text)
        home = self.manager.post(f'/api/properties/{homes[0]}/documents', data={'kind': 'VvE budget'}, files={'file': ('begroting.pdf', PDF, 'application/pdf')})
        self.assertEqual(home.status_code, 200, home.text)
        out = self.manager.get('/api/vves?company_id=1').json()
        v = out['vves'][0]
        self.assertEqual((v['name'], v['contribution_cents'], v['meeting_date'], v['homes'], v['documents'], v['building_name']), ('VvE Sterrelaan 64', 31250, '2026-12-18', 2, 2, 'Sterrelaan 64'))
        self.assertEqual(out['latest']['VvE minutes']['vve_name'], 'VvE Sterrelaan 64')
        self.assertEqual(out['latest']['VvE budget']['name'], 'begroting.pdf')
        self.assertIsNone(out['latest']['MJOP'])
        self.assertEqual(self.manager.get(f'/api/documents/{up.json()["id"]}/file').status_code, 200)
        self.assertEqual(len(self.manager.get(f'/api/vves/{vid}/documents').json()), 2)
        # edit, then remove and restore; deleting the building keeps the VvE
        self.assertEqual(self.manager.post(f'/api/vves/{vid}', json={'name': 'VvE Sterrelaan', 'building_id': bid, 'manager': 'Externe beheerder', 'contribution': '1.234,56'}).status_code, 200)
        v = self.manager.get('/api/vves?company_id=1').json()['vves'][0]
        self.assertEqual((v['name'], v['manager'], v['contribution_cents'], v['meeting_date']), ('VvE Sterrelaan', 'Externe beheerder', 123456, None))
        self.manager.post(f'/api/vves/{vid}/remove', json={})
        self.assertTrue(self.manager.get('/api/vves?company_id=1').json()['vves'][0]['archived_at'])
        self.manager.post(f'/api/vves/{vid}/remove', json={'restore': True})
        self.assertIsNone(self.manager.get('/api/vves?company_id=1').json()['vves'][0]['archived_at'])
        self.assertEqual(self.manager.post(f'/api/buildings/{bid}/delete').status_code, 200)
        v = self.manager.get('/api/vves?company_id=1').json()['vves'][0]
        self.assertEqual((v['name'], v['building_id'], v['documents']), ('VvE Sterrelaan', None, 1))

    def test_checks_and_roles(self):
        self.assertEqual(self.manager.post('/api/vves', json={'company_id': 1, 'name': ''}).status_code, 422)
        self.assertEqual(self.manager.post('/api/vves', json={'company_id': 1, 'name': 'VvE X', 'contribution': 'veel'}).status_code, 422)
        self.assertEqual(self.manager.post('/api/vves', json={'company_id': 1, 'name': 'VvE X', 'meeting_date': '18-12-2026'}).status_code, 422)
        vid = self.manager.post('/api/vves', json={'company_id': 1, 'name': 'VvE X'}).json()['id']
        finance = self.login('finance@krein.local')
        self.assertEqual(finance.get('/api/vves?company_id=1').status_code, 200)   # finance sees them
        self.assertEqual(finance.post(f'/api/vves/{vid}', json={'name': 'Y'}).status_code, 403)   # but does not change them
        tenant = TestClient(app)
        self.clients.append(tenant)
        r = tenant.post('/api/login', headers={'X-Krein-Portal': 'tenant'}, json={'email': 'tenant@krein.local', 'password': PASSWORD})
        tenant.headers.update({'X-Krein-Portal': 'tenant', 'X-CSRF-Token': r.json()['csrf']})
        self.assertIn(tenant.get('/api/vves?company_id=1').status_code, (401, 403))


if __name__ == '__main__':
    unittest.main()
