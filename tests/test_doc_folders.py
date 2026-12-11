"""Document folders (app/doc_folders.py): the office makes its own folders with a name, for the whole company or one
home, and puts files in them; a home's folder only takes that home's files; deleting a folder keeps the files."""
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


class DocumentFolderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.clients = []

    def tearDown(self):
        for c in self.clients:
            c.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email, portal=None):
        c = TestClient(app)
        self.clients.append(c)
        h = {'X-Krein-Portal': portal} if portal else {}
        r = c.post('/api/login', headers=h, json={'email': email, 'password': 'KreinDemo!2026'})
        self.assertEqual(r.status_code, 200, r.text)
        c.headers.update(h)
        c.headers['X-CSRF-Token'] = r.json()['csrf']
        return c

    def folder_of(self, doc_id):
        with db.connect() as conn:
            return conn.execute('SELECT folder_id FROM documents WHERE id=?', (doc_id,)).fetchone()[0]

    def test_folders(self):
        m = self.login('manager@krein.local')
        with db.connect() as conn:
            homes = [r[0] for r in conn.execute('SELECT id FROM properties WHERE company_id=1 ORDER BY id LIMIT 2')]
        up = lambda pid, **form: m.post(f'/api/properties/{pid}/documents', data={'kind': 'General', **form}, files={'file': ('photo.pdf', PDF, 'application/pdf')})
        # a folder for the whole company and one for a home
        company = m.post('/api/document-folders', json={'company_id': 1, 'name': '  Insurance  2026 '})
        self.assertEqual(company.status_code, 200, company.text)
        home = m.post('/api/document-folders', json={'company_id': 1, 'name': 'Water damage', 'property_id': homes[0]}).json()['id']
        self.assertEqual(m.post('/api/document-folders', json={'company_id': 1, 'name': 'water DAMAGE', 'property_id': homes[0]}).status_code, 409)
        self.assertEqual(m.post('/api/document-folders', json={'company_id': 1, 'name': ''}).status_code, 422)
        names = {f['name'] for f in m.get('/api/data?company_id=1').json()['document_folders']}
        self.assertEqual(names, {'Insurance 2026', 'Water damage'})
        # upload straight into the home's folder; a file of another home does not fit in it
        a = up(homes[0], folder_id=str(home)).json()['id']
        self.assertEqual(self.folder_of(a), home)
        self.assertEqual(up(homes[1], folder_id=str(home)).status_code, 422)
        b = up(homes[1]).json()['id']
        self.assertEqual(m.post('/api/documents/move-to-folder', json={'company_id': 1, 'document_ids': [b], 'folder_id': home}).status_code, 422)
        # any file fits in a company folder; moving out empties folder_id
        cf = company.json()['id']
        self.assertEqual(m.post('/api/documents/move-to-folder', json={'company_id': 1, 'document_ids': [a, b], 'folder_id': cf}).status_code, 200)
        self.assertEqual((self.folder_of(a), self.folder_of(b)), (cf, cf))
        m.post('/api/documents/move-to-folder', json={'company_id': 1, 'document_ids': [b], 'folder_id': None})
        self.assertIsNone(self.folder_of(b))
        # rename, and delete: the files stay
        self.assertEqual(m.post(f'/api/document-folders/{cf}', json={'name': 'Insurance'}).status_code, 200)
        self.assertEqual(m.delete(f'/api/document-folders/{cf}').json()['files'], 1)
        self.assertIsNone(self.folder_of(a))
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM documents WHERE id IN (?,?)', (a, b)).fetchone()[0], 2)
        # a tenant cannot make folders
        t = self.login('tenant@krein.local', portal='tenant')
        self.assertIn(t.post('/api/document-folders', json={'company_id': 1, 'name': 'Mine'}).status_code, (401, 403))


if __name__ == '__main__':
    unittest.main()
