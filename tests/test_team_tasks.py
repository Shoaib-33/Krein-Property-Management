"""Team tasks: the team's own small jobs on a second board under Maintenance & tasks (app/team_tasks.py)."""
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


class TeamTaskTests(unittest.TestCase):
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

    def board(self, client=None):
        r = (client or self.manager).get('/api/team-tasks?company_id=1')
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_add_move_edit_and_delete_a_task(self):
        people = self.board()['people']
        me = next(p['id'] for p in people if p['name'])
        with db.connect() as conn:
            home = conn.execute('SELECT id FROM properties WHERE company_id=1 LIMIT 1').fetchone()[0]
        r = self.manager.post('/api/team-tasks', json={'company_id': 1, 'title': '  Order a new   key ', 'assignee_id': me, 'property_id': home, 'due_date': '2027-01-10'})
        self.assertEqual(r.status_code, 200, r.text)
        tid = r.json()['id']
        t = next(x for x in self.board()['tasks'] if x['id'] == tid)
        self.assertEqual((t['title'], t['status'], t['assignee_id'], t['property_id'], t['due_date']), ('Order a new key', 'todo', me, home, '2027-01-10'))
        self.assertTrue(t['assignee_name'] and t['property_name'])
        # moving: only the column changes; Done records when
        for status in ('doing', 'waiting', 'done'):
            self.assertEqual(self.manager.post(f'/api/team-tasks/{tid}', json={'status': status}).status_code, 200)
        t = next(x for x in self.board()['tasks'] if x['id'] == tid)
        self.assertEqual((t['status'], t['title'], t['assignee_id']), ('done', 'Order a new key', me))
        self.assertTrue(t['done_at'])
        self.assertEqual(self.manager.post(f'/api/team-tasks/{tid}', json={'status': 'todo', 'note': 'Two keys', 'assignee_id': ''}).status_code, 200)
        t = next(x for x in self.board()['tasks'] if x['id'] == tid)
        self.assertEqual((t['status'], t['done_at'], t['note'], t['assignee_id']), ('todo', None, 'Two keys', None))
        # refused: no title, an unknown column, someone outside the team, a home of another company
        self.assertEqual(self.manager.post('/api/team-tasks', json={'company_id': 1, 'title': ' '}).status_code, 422)
        self.assertEqual(self.manager.post(f'/api/team-tasks/{tid}', json={'status': 'archived'}).status_code, 422)
        with db.connect() as conn:
            outsider = conn.execute("SELECT id FROM users WHERE email='tenant@krein.local'").fetchone()[0]
            other_home = conn.execute('SELECT id FROM properties WHERE company_id<>1 LIMIT 1').fetchone()
        self.assertEqual(self.manager.post(f'/api/team-tasks/{tid}', json={'assignee_id': outsider}).status_code, 422)
        if other_home:
            self.assertEqual(self.manager.post(f'/api/team-tasks/{tid}', json={'property_id': other_home[0]}).status_code, 400)
        self.assertEqual(self.manager.delete(f'/api/team-tasks/{tid}').status_code, 200)
        self.assertFalse(any(x['id'] == tid for x in self.board()['tasks']))
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit WHERE entity='team_task' AND entity_id=?", (tid,)).fetchone()[0], 6)   # added, 3 moves, 1 edit, deleted (refused changes leave no trace)

    def test_only_the_team_sees_the_board_and_old_done_tasks_leave_it(self):
        tid = self.manager.post('/api/team-tasks', json={'company_id': 1, 'title': 'Call the VvE'}).json()['id']
        old = self.manager.post('/api/team-tasks', json={'company_id': 1, 'title': 'Old job', 'status': 'done'}).json()['id']
        with db.transaction() as conn:
            conn.execute("UPDATE team_tasks SET done_at='2020-01-01T10:00:00' WHERE id=?", (old,))
        b = self.board()
        self.assertTrue(any(x['id'] == tid for x in b['tasks']))
        self.assertFalse(any(x['id'] == old for x in b['tasks']))
        self.assertEqual(b['older_done'], 1)
        self.assertEqual(self.login('finance@krein.local').get('/api/team-tasks?company_id=1').status_code, 200)
        tenant = self.login('tenant@krein.local')
        self.assertEqual(tenant.get('/api/team-tasks?company_id=1').status_code, 403)
        self.assertEqual(tenant.post(f'/api/team-tasks/{tid}', json={'status': 'done'}).status_code, 403)
        self.assertEqual(self.login('contractor@krein.local').get('/api/team-tasks?company_id=1').status_code, 403)
