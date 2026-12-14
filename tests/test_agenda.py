"""The calendar (app/agenda.py): every dated item in one list, the private subscription link for Google Calendar or
Outlook, and the reminders 7, 3 and 1 days before a date."""
import contextlib
import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app import agenda, db
from app.clock import local_today
from app.main import app
from manage import demo


class AgendaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.client = TestClient(app)
        self.today = local_today()

    def tearDown(self):
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email, portal=None):
        headers = {'X-Krein-Portal': portal} if portal else {}
        r = self.client.post('/api/login', json={'email': email, 'password': 'KreinDemo!2026'}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return dict(headers, **{'X-CSRF-Token': r.json()['csrf']})

    def day(self, n):
        return (self.today + timedelta(days=n)).isoformat()

    def add_case(self, h, **extra):
        with db.connect() as conn:
            pid = conn.execute("SELECT property_id FROM contracts WHERE company_id=1 AND status='active' ORDER BY id LIMIT 1").fetchone()[0]
        body = {'subject': 'Huurcommissie hearing', 'kind': 'Huurcommissie', 'status': 'waiting', 'priority': 'high', 'next_deadline': self.day(3)}
        body.update(extra)
        r = self.client.post(f'/api/properties/{pid}/cases', headers=h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return pid, r.json()['id']

    def test_calendar_lists_dates_with_their_home(self):
        h = self.login('manager@krein.local')
        pid, kid = self.add_case(h)
        r = self.client.get(f'/api/calendar?company_id=1&start={self.day(-40)}&end={self.day(330)}&scope=all', headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()['events']
        case = next(x for x in items if x['key'] == f'case-{kid}')
        self.assertEqual((case['type'], case['date'], case['property_id'], case['case_id']), ('case', self.day(3), pid, kid))
        self.assertTrue(case['place'])
        types = {x['type'] for x in items}
        self.assertNotIn('indexation_letter', types)       # no 'may go up from' date set: no rent increase reminders
        self.assertNotIn('indexation', types)
        self.assertEqual([x['date'] for x in items], sorted(x['date'] for x in items))
        self.assertEqual(self.client.get('/api/calendar?company_id=1&start=2026-01-01&end=2028-01-01', headers=h).status_code, 422)
        tenant = self.login('tenant@krein.local', 'tenant')
        self.assertIn(self.client.get('/api/calendar?company_id=1', headers=tenant).status_code, (401, 403))

    def test_rent_increase_reminder_from_the_contracts_own_date(self):
        h = self.login('manager@krein.local')
        with db.connect() as conn:
            cid = conn.execute("SELECT id FROM contracts WHERE company_id=1 AND status='active' AND end_date IS NULL ORDER BY id LIMIT 1").fetchone()[0]
        when = (self.today + timedelta(days=100)).isoformat()
        self.assertEqual(self.client.post(f'/api/contracts/{cid}/type', headers=h, json={'contract_type': 'free', 'increase_from': 'soon'}).status_code, 422)
        r = self.client.post(f'/api/contracts/{cid}/type', headers=h, json={'contract_type': 'free', 'increase_from': when})
        self.assertEqual(r.status_code, 200, r.text)
        start, end = self.today, self.today + timedelta(days=200)
        items = self.client.get(f'/api/calendar?company_id=1&start={start.isoformat()}&end={end.isoformat()}&scope=all', headers=h).json()['events']
        mine = [x for x in items if x['type'].startswith('indexation') and x.get('contract_id') == cid]
        self.assertEqual([x['type'] for x in mine], ['indexation_letter'])        # one reminder in this year, none on the date itself
        letter = mine[0]['date']
        self.assertTrue(letter < when and (date.fromisoformat(when) - date.fromisoformat(letter)).days in range(58, 63))   # 2 months before
        later = self.client.get(f"/api/calendar?company_id=1&start={(self.today + timedelta(days=330)).isoformat()}&end={(self.today + timedelta(days=330 + 100)).isoformat()}&scope=all", headers=h).json()['events']
        self.assertTrue(any(x['type'] == 'indexation_letter' and x.get('contract_id') == cid for x in later))   # and again the next year
        self.client.post(f'/api/contracts/{cid}/type', headers=h, json={'contract_type': 'free', 'increase_from': ''})
        items = self.client.get(f'/api/calendar?company_id=1&start={start.isoformat()}&end={end.isoformat()}&scope=all', headers=h).json()['events']
        self.assertFalse([x for x in items if x['type'].startswith('indexation')])

    def test_notice_three_months_before_a_contract_ends(self):
        h = self.login('manager@krein.local')
        notice = self.today + timedelta(days=2)
        ends = agenda._shift(notice, months=3)
        with db.transaction() as conn:
            cid = conn.execute("SELECT id FROM contracts WHERE company_id=1 AND status='active' AND end_date IS NULL ORDER BY id LIMIT 1").fetchone()[0]
            conn.execute('UPDATE contracts SET end_date=? WHERE id=?', (ends.isoformat(), cid))
        items = self.client.get(f'/api/calendar?company_id=1&start={self.day(0)}&end={self.day(120)}&scope=all', headers=h).json()['events']
        mine = {x['type']: x for x in items if x.get('contract_id') == cid and x['type'].startswith('contract')}
        self.assertEqual(mine['contract_notice']['date'], notice.isoformat())
        self.assertEqual(mine['contract']['date'], ends.isoformat())
        self.assertIn('extend it or tell the tenant', mine['contract_notice']['title'])
        self.assertFalse(mine['contract_notice']['done'])
        # the reminders 7, 3 and 1 days before the notice date, to the team
        with db.transaction() as conn:
            digest = agenda.reminders_for_company(conn, 1)
        lines = [en for user in digest.values() for _, en in user]
        self.assertTrue(any('Notice before a contract ends in 2 days' in x for x in lines), lines)
        self.assertTrue(any('Melding einde contract over 2 dagen' in nl for user in digest.values() for nl, _ in user))
        # the tenant gave notice: the home becomes vacant
        with db.transaction() as conn:
            conn.execute("UPDATE contracts SET status='notice given' WHERE id=?", (cid,))
        items = self.client.get(f'/api/calendar?company_id=1&start={self.day(0)}&end={self.day(120)}&scope=all', headers=h).json()['events']
        x = next(x for x in items if x.get('contract_id') == cid and x['type'] == 'contract_notice')
        self.assertIn('becomes vacant', x['title'])
        # a next contract for the home: done
        with db.transaction() as conn:
            c = conn.execute('SELECT * FROM contracts WHERE id=?', (cid,)).fetchone()
            conn.execute("INSERT INTO contracts(company_id,property_id,tenant_id,signed_on,start_date,status,deposit_cents,created_at) VALUES(1,?,?,?,?,'active',0,?)",
                         (c['property_id'], c['tenant_id'], self.day(0), (ends + timedelta(days=1)).isoformat(), db.now()))
        items = self.client.get(f'/api/calendar?company_id=1&start={self.day(0)}&end={self.day(120)}&scope=all', headers=h).json()['events']
        self.assertTrue(next(x for x in items if x.get('contract_id') == cid and x['type'] == 'contract_notice')['done'])

    def test_subscription_link(self):
        h = self.login('manager@krein.local')
        self.add_case(h, subject='Reply to the Huurcommissie, see notes', assignee_id='')
        path = self.client.post('/api/calendar/feed', headers=h, json={'company_id': 1}).json()['path']
        self.assertTrue(self.client.get('/api/calendar?company_id=1', headers=h).json()['feed'])
        r = TestClient(app).get(path)                          # Google fetches it without a session
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.headers['content-type'].startswith('text/calendar'))
        text = r.text
        self.assertTrue(text.startswith('BEGIN:VCALENDAR\r\n') and text.endswith('END:VCALENDAR\r\n'))
        flat = text.replace('\r\n ', '')
        self.assertNotIn('Reply to the Huurcommissie', flat)   # a deadline is not an appointment: not in the link
        self.assertIn('SUMMARY:Appointment:', flat)
        self.assertIn('\\, ', flat)                             # commas escaped
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split('\r\n')))
        with db.connect() as conn:
            names = [r[0] for r in conn.execute('SELECT name FROM tenants WHERE company_id=1')]
        self.assertFalse([n for n in names if n and n in text])   # no tenant names outside the software
        # a new link replaces the old one; stopping it ends it
        newer = self.client.post('/api/calendar/feed', headers=h, json={'company_id': 1}).json()['path']
        self.assertEqual(TestClient(app).get(path).status_code, 404)
        self.client.delete('/api/calendar/feed?company_id=1', headers=h)
        self.assertEqual(TestClient(app).get(newer).status_code, 404)

    def test_reminders_once_to_the_responsible_person(self):
        h = self.login('manager@krein.local')
        with db.connect() as conn:
            admin = conn.execute("SELECT id FROM users WHERE email='admin@krein.local'").fetchone()[0]
        _, kid = self.add_case(h, assignee_id=admin, next_deadline=self.day(2))
        with db.transaction() as conn:
            digest = agenda.reminders_for_company(conn, 1)
        self.assertTrue(any('Huurcommissie hearing' in line for _, line in digest.get(admin, [])))
        with db.transaction() as conn:
            again = agenda.reminders_for_company(conn, 1)
        self.assertFalse(any('Huurcommissie hearing' in line for _, line in again.get(admin, [])))   # sent once
        with db.connect() as conn:
            rows = conn.execute("SELECT title FROM notifications WHERE user_id=? AND target='calendar' AND body LIKE 'Huurcommissie hearing%'", (admin,)).fetchall()
        self.assertEqual([r[0] for r in rows], ['Case deadline in 2 days'])
        # tomorrow it is 1 day away: the last reminder
        with db.transaction() as conn:
            later = agenda.reminders_for_company(conn, 1, self.today + timedelta(days=1))
        self.assertTrue(any('Case deadline tomorrow' in line for _, line in later.get(admin, [])))
        self.assertEqual(agenda.send_deadline_reminders() >= 0, True)   # runs for every company without email set up

    def test_overview_to_the_company_mailbox(self):
        """Besides each person's own reminders, one overview of every company's dates goes to the company address."""
        import os
        from unittest import mock
        h = self.login('manager@krein.local')
        self.add_case(h, next_deadline=self.day(2))
        env = {'KREIN_SMTP_HOST': 'smtp.example.com', 'KREIN_SMTP_FROM': 'beheer@pandtbeheer.nl', 'KREIN_SMTP_USERNAME': 'u',
               'KREIN_SMTP_PASSWORD': 'p', 'KREIN_PUBLIC_URL': 'https://app.example.com'}
        sent = []
        with mock.patch.dict(os.environ, env), mock.patch('app.email_delivery.send_plain', side_effect=lambda to, subject, body, *a, **k: sent.append((to, subject, body))):
            self.assertEqual(agenda.company_inbox(), 'beheer@pandtbeheer.nl')
            agenda.send_deadline_reminders()
        overview = [x for x in sent if x[0] == 'beheer@pandtbeheer.nl']
        self.assertEqual(len(overview), 1)
        self.assertEqual(overview[0][1], 'Deadlines binnenkort / Deadlines coming up – alle bedrijven / all companies')
        body = overview[0][2]
        self.assertLess(body.index('Deze datums komen eraan'), body.index('These dates are coming up'))   # Dutch first, English below
        self.assertIn('Deadline zaak over 2 dagen', body)
        self.assertIn('Case deadline in 2 days', body)
        self.assertIn('Huurcommissie hearing', overview[0][2])
        self.assertIn('Krein Residential BV', overview[0][2])
        self.assertTrue(any(x[0] != 'beheer@pandtbeheer.nl' for x in sent))      # the personal reminders still go out
        with mock.patch.dict(os.environ, {**env, 'KREIN_REMINDER_COPY_TO': '0'}):
            self.assertEqual(agenda.company_inbox(), '')

    def test_email_choice(self):
        h = self.login('manager@krein.local')
        self.assertTrue(self.client.get('/api/calendar?company_id=1', headers=h).json()['email_reminders'])
        self.client.post('/api/calendar/email-reminders', headers=h, json={'company_id': 1, 'on': False})
        self.assertFalse(self.client.get('/api/calendar?company_id=1', headers=h).json()['email_reminders'])


    def test_calendar_page_shows_only_appointments(self):
        h = self.login('manager@krein.local')
        pid, kid = self.add_case(h)
        q = f'/api/calendar?company_id=1&start={self.day(-40)}&end={self.day(330)}'
        page = self.client.get(q, headers=h).json()['events']
        self.assertTrue(page)                                   # the demo has contractor appointments
        self.assertEqual({x['type'] for x in page} - {'appointment', 'inspection'}, set())
        everything = self.client.get(q + '&scope=all', headers=h).json()['events']
        self.assertIn(f'case-{kid}', {x['key'] for x in everything})   # the dashboard still gets the deadlines
        self.assertNotIn(f'case-{kid}', {x['key'] for x in page})

    def test_own_appointments_added_by_hand(self):
        h = self.login('manager@krein.local')
        cal = lambda: self.client.get(f'/api/calendar?company_id=1&start={self.day(0)}&end={self.day(30)}', headers=h).json()
        people = cal()['people']
        self.assertTrue(people)
        with db.connect() as conn:
            pid = conn.execute('SELECT id FROM properties WHERE company_id=1 ORDER BY id LIMIT 1').fetchone()[0]
            other = conn.execute('SELECT id FROM properties WHERE company_id<>1 ORDER BY id LIMIT 1').fetchone()
        body = {'company_id': 1, 'title': 'Viewing, with a new tenant', 'date': self.day(2), 'start': '10:00', 'end': '11:30',
                'property_id': pid, 'owner_id': people[0]['id'], 'location': '', 'notes': 'Bring the keys'}
        r = self.client.post('/api/appointments', headers=h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        aid = r.json()['id']
        x = next(x for x in cal()['events'] if x.get('appointment_id') == aid)
        self.assertEqual((x['type'], x['date'], x['time'], x['end_time'], x['property_id'], x['owner_id'], x['own']),
                         ('appointment', self.day(2), '10:00', '11:30', pid, people[0]['id'], True))
        self.assertTrue(x['place'])
        # wrong input is refused
        for bad in ({'title': ''}, {'start': '25:00'}, {'end': '09:00'}, {'date': 'tomorrow'}, {'owner_id': 999999}):
            self.assertEqual(self.client.post('/api/appointments', headers=h, json={**body, **bad}).status_code, 422, bad)
        if other:
            self.assertEqual(self.client.post('/api/appointments', headers=h, json={**body, 'property_id': other[0]}).status_code, 400)
        # all day, no home
        r = self.client.post('/api/appointments', headers=h, json={'company_id': 1, 'title': 'Team day', 'date': self.day(3), 'all_day': True, 'location': 'Office'})
        self.assertEqual(r.status_code, 200, r.text)
        team = next(x for x in cal()['events'] if x.get('appointment_id') == r.json()['id'])
        self.assertEqual((team['time'], team['place']), ('', 'Office'))
        # no reminders for the team's own appointments
        with db.connect() as conn:
            lines = []
            agenda.reminders_for_company(conn, 1, collect=lines)
        self.assertFalse([l for l in lines if 'Viewing' in l[1] or 'Team day' in l[1]])
        # the Google/Outlook link has it with its end time, without the notes
        path = self.client.post('/api/calendar/feed', headers=h, json={'company_id': 1}).json()['path']
        text = TestClient(app).get(path).text.replace('\r\n ', '')
        self.assertIn('SUMMARY:Viewing\\, with a new tenant', text)
        self.assertIn(f"DTEND;TZID=Europe/Amsterdam:{self.day(2).replace('-', '')}T113000", text)
        self.assertNotIn('Bring the keys', text)
        # change and delete; a tenant cannot
        self.assertEqual(self.client.post(f'/api/appointments/{aid}', headers=h, json={**body, 'start': '14:00', 'end': ''}).status_code, 200)
        x = next(x for x in cal()['events'] if x.get('appointment_id') == aid)
        self.assertEqual((x['time'], x['end_time']), ('14:00', ''))
        tenant = self.login('tenant@krein.local', 'tenant')
        self.assertIn(self.client.delete(f'/api/appointments/{aid}', headers=tenant).status_code, (401, 403))
        self.assertEqual(self.client.delete(f'/api/appointments/{aid}', headers=h).status_code, 200)
        self.assertFalse([x for x in cal()['events'] if x.get('appointment_id') == aid])

if __name__ == '__main__':
    unittest.main()
