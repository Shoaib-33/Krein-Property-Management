"""A tenant's repair report is a request: nothing starts (deadlines, contractor, status changes) until staff approve it;
a declined request is closed with the reason the tenant sees, and goes back for review if the tenant reopens it."""
import base64
import contextlib
import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app
from manage import demo

PASSWORD = 'KreinDemo!2026'
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


class RepairReviewTests(unittest.TestCase):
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
        self.tenant = self.login('tenant@krein.local', portal='tenant')
        self.contract = self.tenant.get('/api/tenant/data').json()['contracts'][0]['id']

    def tearDown(self):
        for c in self.clients:
            c.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def login(self, email, password=PASSWORD, portal=None):
        c = TestClient(app)
        self.clients.append(c)
        h = {'X-Krein-Portal': portal} if portal else {}
        r = c.post('/api/login', headers=h, json={'email': email, 'password': password})
        self.assertEqual(r.status_code, 200, r.text)
        c.headers.update(h)
        c.headers['X-CSRF-Token'] = r.json()['csrf']
        return c

    def report(self, title='Dripping tap', urgency='Routine'):
        r = self.tenant.post('/api/tenant/repairs', data={'contract_id': self.contract, 'title': title, 'description': 'It drips.', 'urgency': urgency})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()['status'], 'requested')
        return r.json()['id']

    def repair(self, rid):
        with db.connect() as conn:
            return dict(conn.execute('SELECT * FROM repairs WHERE id=?', (rid,)).fetchone())

    def tasks(self, rid):
        with db.connect() as conn:
            return [(t['title'], t['status']) for t in conn.execute('SELECT title,status FROM tasks WHERE title LIKE ?', (f'%#{rid}%',))]

    def test_a_report_waits_for_review(self):
        rid = self.report()
        r = self.repair(rid)
        self.assertEqual((r['status'], r['review']), ('requested', 'pending'))
        self.assertEqual(self.tasks(rid), [(f'Approve or decline repair request #{rid}: Dripping tap', 'open')])   # no day-35 task yet
        # nothing can start before the review
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'planned'}).status_code, 409)
        self.assertEqual(self.manager.post('/api/work-orders', json={'repair_id': rid, 'contractor_id': 1, 'scope': 'Fix'}).status_code, 409)
        # the tenant sees it as a request; staff can still ask a question in the meantime
        seen = next(x for x in self.tenant.get('/api/tenant/data').json()['repairs'] if x['id'] == rid)
        self.assertEqual((seen['status'], seen['review']), ('requested', 'pending'))
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/update', json={'message': 'Is it the kitchen tap?', 'tenant_visible': True}).status_code, 200)
        # a tenant cannot review their own request
        self.assertIn(self.tenant.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'}).status_code, (401, 403, 404))

    def test_approve_starts_the_repair(self):
        rid = self.report(urgency='Routine')
        r = self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve', 'urgency': 'Urgent', 'note': 'A plumber will call you.'})
        self.assertEqual(r.status_code, 200, r.text)
        rep = self.repair(rid)
        self.assertEqual((rep['status'], rep['review'], rep['urgency']), ('received', 'approved', 'Urgent'))
        self.assertIsNotNone(rep['responded_at'])
        self.assertGreater(rep['due_date'], rep['reported_on'])                       # the resolve-by date starts now
        titles = dict(self.tasks(rid))
        self.assertEqual(titles[f'Approve or decline repair request #{rid}: Dripping tap'], 'done')
        self.assertIn(f'Review day-35 repair #{rid}', titles)
        updates = self.tenant.get('/api/tenant/data').json()['repair_updates']
        self.assertTrue(any(u['message'].startswith('Repair request approved') for u in updates if u['repair_id'] == rid))
        # now it is a normal repair, and it is not reviewed twice
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'triaged'}).status_code, 200)
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'decline', 'note': 'Not needed.'}).status_code, 409)

    def test_decline_needs_a_reason_and_can_be_reopened(self):
        rid = self.report(title='Light bulb')
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'decline'}).status_code, 422)
        r = self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'decline', 'note': 'A light bulb is a small repair for the tenant.'})
        self.assertEqual(r.status_code, 200, r.text)
        rep = self.repair(rid)
        self.assertEqual((rep['status'], rep['review'], rep['review_note']), ('closed', 'declined', 'A light bulb is a small repair for the tenant.'))
        seen = next(x for x in self.tenant.get('/api/tenant/data').json()['repairs'] if x['id'] == rid)
        self.assertEqual(seen['review_note'], 'A light bulb is a small repair for the tenant.')
        # the tenant disagrees: it goes back to staff for review, not straight to work
        r = self.tenant.post(f'/api/tenant/repairs/{rid}/follow-up', json={'message': 'The fitting is broken, not the bulb.', 'reopen': True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((self.repair(rid)['status'], self.repair(rid)['review']), ('requested', 'pending'))
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'}).status_code, 200)

    def test_staff_made_repairs_need_no_review(self):
        r = self.manager.post('/api/records/repairs', json={'company_id': 1, 'contract_id': self.contract, 'title': 'Boiler service', 'category': 'Heating',
                                                             'urgency': 'Routine', 'reported_on': '2026-11-01', 'description': 'Yearly service', 'written': True})
        self.assertEqual(r.status_code, 200, r.text)
        rep = self.repair(r.json()['id'])
        self.assertEqual((rep['status'], rep['review']), ('received', ''))
        self.assertEqual(self.manager.post(f"/api/repairs/{rep['id']}/review", json={'decision': 'approve'}).status_code, 409)

    def test_appointment_on_the_board(self):
        """The repair board: Waiting for contractor saves the date (and who goes) on the repair, and it shows in the calendar."""
        rid = self.report('Boiler makes noise')
        self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'})
        when = (date.today() + timedelta(days=3)).isoformat()
        r = self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'planned', 'appointment_at': when + 'T09:30', 'assigned_to': 'Plumber Jansen'})
        self.assertEqual(r.status_code, 200, r.text)
        rep = self.repair(rid)
        self.assertEqual((rep['status'], rep['appointment_at'], rep['assigned_to']), ('planned', when + 'T09:30', 'Plumber Jansen'))
        events = self.manager.get(f'/api/calendar?company_id=1&start={date.today().isoformat()}&end={(date.today() + timedelta(days=10)).isoformat()}').json()['events']
        visit = [x for x in events if x['key'] == f'repair-visit-{rid}']
        self.assertEqual((visit[0]['date'], visit[0]['time'], visit[0]['type']), (when, '09:30', 'appointment'))
        # a wrong date is refused; moving on keeps the appointment; an empty value clears it
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'planned', 'appointment_at': 'tomorrow'}).status_code, 422)
        self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'in progress'})
        self.assertEqual(self.repair(rid)['appointment_at'], when + 'T09:30')
        self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'planned', 'appointment_at': ''})
        self.assertIsNone(self.repair(rid)['appointment_at'])

    def test_waiting_for_the_tenant_and_back(self):
        """Waiting for tenant needs a question, which the tenant reads; the answer moves the repair back to In progress."""
        rid = self.report('Window does not close')
        self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'})
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'waiting tenant'}).status_code, 422)
        self.assertEqual(self.repair(rid)['status'], 'received')
        r = self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'waiting tenant', 'tenant_message': 'Can you send a photo of the hinge?'})
        self.assertEqual(r.status_code, 200, r.text)
        seen = self.tenant.get('/api/tenant/data').json()
        self.assertEqual(next(x for x in seen['repairs'] if x['id'] == rid)['status'], 'waiting tenant')
        self.assertIn('Can you send a photo of the hinge?', [u['message'] for u in seen['repair_updates'] if u['repair_id'] == rid])
        self.assertTrue(any('photo of the hinge' in n['body'] for n in seen['notifications']))
        self.tenant.post(f'/api/tenant/repairs/{rid}/follow-up', json={'message': 'The hinge is rusty.'})
        self.assertEqual(self.repair(rid)['status'], 'in progress')

    def test_waiting_for_a_contractor(self):
        """A contractor without a date waits; the appointment makes it scheduled, and taking the job away puts it back to New."""
        rid = self.report('Leaking roof')
        self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'})
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'waiting contractor', 'assigned_to': 'Roofer', 'appointment_at': ''}).status_code, 200)
        self.assertEqual((self.repair(rid)['status'], self.repair(rid)['assigned_to']), ('waiting contractor', 'Roofer'))
        with db.connect() as conn:
            cid = conn.execute('SELECT id FROM contractors WHERE active=1 AND agreement_document_id IS NOT NULL').fetchone()[0]
        job = self.manager.post('/api/work-orders', json={'repair_id': rid, 'contractor_id': cid, 'scope': 'Find the leak', 'trade': 'Roofer'})
        self.assertEqual(job.status_code, 200, job.text)
        self.assertEqual(self.repair(rid)['status'], 'waiting contractor')
        contractor = self.login('contractor@krein.local', portal='contractor')
        when = (date.today() + timedelta(days=4)).isoformat() + 'T10:00'
        r = contractor.post(f"/api/contractor/jobs/{job.json()['id']}/update", json={'status': 'scheduled', 'scheduled_for': when, 'note': 'I will come by.'})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.repair(rid)['status'], 'planned')
        self.manager.post(f"/api/work-orders/{job.json()['id']}/cancel", json={'reason': 'Other contractor'})
        self.assertEqual(self.repair(rid)['status'], 'triaged')


    def photos(self, n):
        return [('photos', (f'damage{i}.png', PNG, 'image/png')) for i in range(n)]

    def notes_for_tenant(self):
        with db.connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM notifications n JOIN portal_accounts a ON a.user_id=n.user_id WHERE n.title='Repair update'").fetchone()[0]

    def test_staff_add_photos_of_the_damage(self):
        """Several photos at once; the tenant sees them and gets one message, not one per photo. Only photos, at most 5."""
        rid = self.report('Crack in the wall')
        self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'})
        before = self.notes_for_tenant()
        r = self.manager.post(f'/api/repairs/{rid}/photos', files=self.photos(3), data={'tenant_visible': '1'})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()['added'], 3)
        self.assertEqual(self.notes_for_tenant(), before + 1)
        seen = self.tenant.get('/api/tenant/data').json()
        mine = [u for u in seen['repair_updates'] if u['repair_id'] == rid and u['message'] == 'Photo of the damage']
        self.assertEqual(len(mine), 3)
        shared = {d['id'] for d in seen['documents']}
        self.assertTrue(all(u['document_id'] in shared for u in mine))
        self.assertEqual(self.tenant.get(f'/api/tenant/documents/{mine[0]["document_id"]}/file').status_code, 200)
        # only for the team: the tenant does not see them and gets no message
        self.manager.post(f'/api/repairs/{rid}/photos', files=self.photos(1))
        self.assertEqual(self.notes_for_tenant(), before + 1)
        self.assertEqual(len([u for u in self.tenant.get('/api/tenant/data').json()['repair_updates'] if u['repair_id'] == rid and u['message'] == 'Photo of the damage']), 3)
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/photos', files=self.photos(6)).status_code, 422)
        self.assertEqual(self.manager.post(f'/api/repairs/{rid}/photos', files=[('photos', ('a.pdf', b'%PDF-1.4 x', 'application/pdf'))]).status_code, 422)
        self.assertEqual(self.tenant.post(f'/api/repairs/{rid}/photos', files=self.photos(1)).status_code, 403)

    def test_tenant_adds_photos_later(self):
        """The tenant sends the photo we asked for: it is on the repair, staff get a message, and the repair goes on."""
        rid = self.report('Window does not close')
        self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'})
        self.manager.post(f'/api/repairs/{rid}/status', json={'status': 'waiting tenant', 'tenant_message': 'Can you send a photo of the hinge?'})
        r = self.tenant.post(f'/api/tenant/repairs/{rid}/photos', files=self.photos(2))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.repair(rid)['status'], 'in progress')
        with db.connect() as conn:
            rows = conn.execute("SELECT document_id FROM repair_updates WHERE repair_id=? AND message='Photo from the tenant'", (rid,)).fetchall()
            staff_note = conn.execute("SELECT COUNT(*) FROM notifications WHERE title='New photos for a repair'").fetchone()[0]
        self.assertEqual(len(rows), 2)
        self.assertGreater(staff_note, 0)
        self.assertEqual(self.manager.get(f'/api/documents/{rows[0][0]}/file').status_code, 200)
        # a finished repair takes no new photos; another tenant's repair is not reachable
        with db.connect() as conn:
            conn.execute("UPDATE repairs SET status='closed' WHERE id=?", (rid,)); conn.commit()
        self.assertEqual(self.tenant.post(f'/api/tenant/repairs/{rid}/photos', files=self.photos(1)).status_code, 409)
        self.assertEqual(self.tenant.post('/api/tenant/repairs/999999/photos', files=self.photos(1)).status_code, 404)

    def test_viewing_a_repair_photo_is_not_logged_each_time(self):
        rid = self.report('Mould')
        self.manager.post(f'/api/repairs/{rid}/review', json={'decision': 'approve'})
        self.manager.post(f'/api/repairs/{rid}/photos', files=self.photos(1), data={'tenant_visible': '1'})
        with db.connect() as conn:
            doc = conn.execute("SELECT document_id FROM repair_updates WHERE repair_id=? AND document_id IS NOT NULL", (rid,)).fetchone()[0]
            count = lambda: conn.execute("SELECT COUNT(*) FROM audit WHERE entity='document' AND entity_id=? AND action IN ('viewed','downloaded')", (doc,)).fetchone()[0]
            self.manager.get(f'/api/documents/{doc}/file'); self.tenant.get(f'/api/tenant/documents/{doc}/file')
            self.assertEqual(count(), 0)
            self.manager.get(f'/api/documents/{doc}/file?download=1')
            self.assertEqual(count(), 1)


if __name__ == '__main__':
    unittest.main()
