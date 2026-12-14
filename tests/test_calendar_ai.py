"""Ask the AI on the Calendar page (app/calendar_ai.py): the AI only suggests; its draft appointment is checked against the
team and the homes, nothing is saved, and no tenant details go to the AI. The AI itself is replaced by a fake here."""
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


class CalendarAiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.client = TestClient(app)
        r = self.client.post('/api/login', json={'email': 'manager@krein.local', 'password': 'KreinDemo!2026'})
        self.h = {'X-CSRF-Token': r.json()['csrf']}
        with db.connect() as conn:
            self.home = dict(conn.execute('SELECT id,name FROM properties WHERE company_id=1 ORDER BY id LIMIT 1').fetchone())
            self.tenants = [r[0] for r in conn.execute('SELECT name FROM tenants WHERE company_id=1')]
        self.people = self.client.get('/api/calendar?company_id=1', headers=self.h).json()['people']
        self.env = mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': 'test-key'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def ask(self, answer, message='Tuesday 10:00 viewing with Daan'):
        seen = {}

        def fake(system, history, msg):
            seen.update(system=system, message=msg)
            return answer if isinstance(answer, str) else json.dumps(answer)
        with mock.patch.object(calendar_ai, '_complete', fake):
            r = self.client.post('/api/calendar/ai', headers=self.h, json={'company_id': 1, 'message': message, 'lang': 'en'})
        return r, seen

    def test_a_draft_appointment_is_checked_and_not_saved(self):
        day = (local_today() + timedelta(days=3)).isoformat()
        owner = self.people[0]['id']
        r, seen = self.ask({'reply': 'Planned it.', 'appointment': {'title': 'Viewing', 'date': day, 'start': '10:00', 'end': '',
                                                                    'all_day': False, 'owner_id': owner, 'property_id': self.home['id'], 'location': ''}})
        self.assertEqual(r.status_code, 200, r.text)
        a = r.json()['appointment']
        self.assertEqual((a['date'], a['start'], a['end'], a['owner_id'], a['property_id'], a['property_name']),
                         (day, '10:00', '', owner, self.home['id'], self.home['name']))
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM appointments').fetchone()[0], 0)   # only a suggestion
        # what the AI was told: the date, the team and the homes; no tenant names
        self.assertIn(local_today().isoformat(), seen['system'])
        thursday = next(local_today() + timedelta(days=n) for n in range(1, 8) if (local_today() + timedelta(days=n)).weekday() == 3)
        self.assertIn(f'Thursday {thursday.isoformat()}', seen['system'])   # the weekdays are given, the AI does not count
        self.assertIn(self.home['name'], seen['system'])
        self.assertFalse([n for n in self.tenants if n and n in seen['system']])

    def test_unknown_people_homes_and_bad_times_are_dropped(self):
        day = (local_today() + timedelta(days=1)).isoformat()
        r, _ = self.ask({'reply': 'ok', 'appointment': {'title': 'X', 'date': day, 'start': '09:00', 'end': '08:00', 'owner_id': 99999, 'property_id': 99999}})
        a = r.json()['appointment']
        self.assertEqual((a['owner_id'], a['property_id'], a['end']), (None, None, ''))
        r, _ = self.ask({'reply': 'What time?', 'appointment': {'title': 'X', 'date': day, 'start': 'morning'}})
        self.assertEqual(r.json(), {'reply': 'What time?', 'appointment': None})
        r, _ = self.ask({'reply': 'Nothing planned today.', 'appointment': None}, 'What is on today?')
        self.assertEqual(r.json()['reply'], 'Nothing planned today.')
        r, _ = self.ask('not json at all')                     # a plain answer is shown as it is
        self.assertEqual(r.json(), {'reply': 'not json at all', 'appointment': None})

    def test_contact_details_are_masked_and_access(self):
        _, seen = self.ask({'reply': 'ok', 'appointment': None}, 'Call jan@example.com on 06 12345678 about it')
        self.assertNotIn('jan@example.com', seen['message'])
        self.assertNotIn('12345678', seen['message'])
        with mock.patch.object(calendar_ai, '_complete', lambda *a: None):
            self.assertEqual(self.client.post('/api/calendar/ai', headers=self.h, json={'company_id': 1, 'message': 'hi'}).status_code, 502)
        self.assertEqual(self.client.post('/api/calendar/ai', headers=self.h, json={'company_id': 1, 'message': ''}).status_code, 422)
        with mock.patch.dict(os.environ, {'OPENROUTER_API_KEY': '', 'GEMINI_API_KEY': ''}):
            self.assertEqual(self.client.post('/api/calendar/ai', headers=self.h, json={'company_id': 1, 'message': 'hi'}).status_code, 503)
            self.assertFalse(self.client.get('/api/calendar?company_id=1', headers=self.h).json()['ai'])
        tenant = TestClient(app)
        t = tenant.post('/api/login', json={'email': 'tenant@krein.local', 'password': 'KreinDemo!2026'}, headers={'X-Krein-Portal': 'tenant'})
        th = {'X-Krein-Portal': 'tenant', 'X-CSRF-Token': t.json().get('csrf', '')}
        self.assertIn(tenant.post('/api/calendar/ai', headers=th, json={'company_id': 1, 'message': 'hi'}).status_code, (401, 403))


if __name__ == '__main__':
    unittest.main()
