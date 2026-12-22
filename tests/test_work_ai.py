"""Ask the AI on Maintenance & tasks (app/work_ai.py): the AI only fills in a draft repair or team task; the draft is checked
against the homes and the team, nothing is saved, and no tenant details go to the AI. The AI itself is replaced by a fake here."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import calendar_ai, db
from app.clock import local_today
from app.main import app
from manage import demo

PASSWORD = 'KreinDemo!2026'


class WorkAiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.clients = []
        self.client = self.login('manager@krein.local')
        with db.connect() as conn:
            self.home = dict(conn.execute('SELECT id,name FROM properties WHERE company_id=1 ORDER BY id LIMIT 1').fetchone())
            self.tenants = [r[0] for r in conn.execute('SELECT name FROM tenants WHERE company_id=1')]
            self.repairs = conn.execute('SELECT COUNT(*) FROM repairs').fetchone()[0]
        self.people = self.client.get('/api/team-tasks?company_id=1').json()['people']
        self.env = mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'test-key'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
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

    def ask(self, answer, message='Leaking tap at the first home, urgent', client=None):
        seen = {}

        def fake(system, history, msg, model=None, max_tokens=700):
            seen.update(system=system, message=msg, model=model)
            return answer if isinstance(answer, str) else json.dumps(answer)
        with mock.patch.object(calendar_ai, '_complete', fake):
            r = (client or self.client).post('/api/work/ai', json={'company_id': 1, 'message': message, 'lang': 'en'})
        return r, seen

    def test_a_repair_draft_is_checked_and_not_saved(self):
        r, seen = self.ask({'reply': 'Filled in a repair.', 'repair': {'title': 'Leaking tap', 'property_id': self.home['id'], 'category': 'Plumbing',
                                                                       'urgency': 'Urgent', 'description': 'Kitchen tap drips', 'assigned_to': ''}, 'task': None})
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertIsNone(d['task'])
        self.assertEqual((d['repair']['title'], d['repair']['property_id'], d['repair']['property_name'], d['repair']['category'], d['repair']['urgency']),
                         ('Leaking tap', self.home['id'], self.home['name'], 'Plumbing', 'Urgent'))
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM repairs').fetchone()[0], self.repairs)   # only a suggestion
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM team_tasks').fetchone()[0], 0)
        self.assertIn(local_today().isoformat(), seen['system'])
        self.assertIn(self.home['name'], seen['system'])
        self.assertFalse([n for n in self.tenants if n and n in seen['system']])   # no tenant names
        self.assertEqual(seen['model'], 'google/gemini-2.5-flash')   # a stronger model than the portal's default

    def test_the_usual_model_answers_when_the_stronger_one_does_not(self):
        models = []

        def fake(system, history, msg, model=None, max_tokens=700):
            models.append(model)
            return None if model else json.dumps({'reply': 'From the usual model.'})
        with mock.patch.object(calendar_ai, '_complete', fake):
            r = self.client.post('/api/work/ai', json={'company_id': 1, 'message': 'What is open?', 'lang': 'en'})
        self.assertEqual((r.status_code, r.json()['reply'], models), (200, 'From the usual model.', ['google/gemini-2.5-flash', None]))

    def test_a_task_draft_keeps_only_known_people_homes_and_days(self):
        day = (local_today() + timedelta(days=4)).isoformat()
        who = self.people[0]
        r, _ = self.ask({'reply': 'ok', 'repair': None, 'task': {'title': 'Call the painter', 'note': '', 'assignee_id': who['id'], 'due_date': day,
                                                                  'property_id': self.home['id']}}, message='Call the painter')
        t = r.json()['task']
        self.assertEqual((t['assignee_id'], t['assignee_name'], t['due_date'], t['property_name']), (who['id'], who['name'], day, self.home['name']))
        r, _ = self.ask({'reply': 'ok', 'task': {'title': 'X', 'assignee_id': 99999, 'due_date': 'Friday', 'property_id': 99999}})
        t = r.json()['task']
        self.assertEqual((t['assignee_id'], t['due_date'], t['property_id']), (None, '', None))
        r, _ = self.ask({'reply': 'ok', 'repair': {'title': 'Mould', 'category': 'Fungus', 'urgency': 'Now'}})
        self.assertEqual((r.json()['repair']['category'], r.json()['repair']['urgency']), ('General', 'Routine'))

    def test_a_question_gets_an_answer_without_a_draft_and_open_work_is_shown(self):
        self.client.post('/api/team-tasks', json={'company_id': 1, 'title': 'Order new keys', 'assignee_id': self.people[0]['id']})
        r, seen = self.ask({'reply': 'One task is open.', 'repair': None, 'task': None}, message='What is still open?')
        self.assertEqual(r.json(), {'reply': 'One task is open.', 'repair': None, 'task': None, 'model': 'google/gemini-2.5-flash'})
        self.assertIn('Order new keys', seen['system'])
        r, _ = self.ask('not json at all')
        self.assertEqual((r.json()['repair'], r.json()['task']), (None, None))

    def test_the_server_fixes_weekdays_the_person_and_emergencies(self):
        from app.work_ai import weekday_date
        today = local_today()
        friday = next(today + timedelta(days=n) for n in range(1, 8) if (today + timedelta(days=n)).weekday() == 4)
        self.assertEqual(weekday_date('Bel de schilder voor vrijdag', today), friday.isoformat())
        self.assertEqual(weekday_date('Call the painter next week Friday', today), (today + timedelta(days=7 - today.weekday() + 4)).isoformat())
        self.assertIsNone(weekday_date('Maandag of vrijdag', today))
        wrong = (friday - timedelta(days=2)).isoformat()   # the AI picked the wrong day and nobody
        r, _ = self.ask({'reply': 'ok', 'task': {'title': 'Schilder bellen', 'due_date': wrong, 'assignee_id': None}}, message='Bel de schilder voor vrijdag, ik doe het')
        t = r.json()['task']
        me = next(p['id'] for p in self.people if p['name'] == self.client.get('/api/me').json()['name'])
        self.assertEqual((t['due_date'], t['assignee_id']), (friday.isoformat(), me))
        self.assertEqual(r.json()['reply'], 'Here is the task. Check it below and save it.')   # not the AI's sentence with its wrong day
        r, _ = self.ask({'reply': 'ok', 'task': {'title': 'Ik heb een vraag', 'assignee_id': None}}, message='Ik heb een vraag over de sleutels')
        self.assertIsNone(r.json()['task']['assignee_id'])
        r, _ = self.ask({'reply': 'ok', 'repair': {'title': 'Gaslucht', 'property_id': self.home['id'], 'category': 'Electrical', 'urgency': 'Urgent'}},
                        message='Gaslucht in de hal')
        self.assertEqual((r.json()['repair']['urgency'], r.json()['repair']['category']), ('Emergency', 'Heating'))

    def test_only_the_team_may_ask(self):
        tenant = self.login('tenant@krein.local')
        r, _ = self.ask({'reply': 'x'}, client=tenant)
        self.assertEqual(r.status_code, 403)
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': '', 'GEMINI_API_KEY': ''}):
            r, _ = self.ask({'reply': 'x'})
        self.assertEqual(r.status_code, 503)


if __name__ == '__main__':
    unittest.main()
