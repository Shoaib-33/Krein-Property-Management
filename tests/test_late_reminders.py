import contextlib
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import db, email_delivery
from app.main import app, issue_month
from manage import demo

SMTP = {'host': 'smtp.test', 'port': 587, 'sender': 'beheer@example.test', 'public_url': 'https://example.test',
        'username': '', 'password': '', 'timeout': 5, 'starttls': False, 'ssl': False}


def period_back(months):
    index = date.today().year * 12 + date.today().month - 1 - months
    return f'{index // 12}-{index % 12 + 1:02d}'


class LateReminderTests(unittest.TestCase):
    """The "remind all late tenants" button: preview first, then one reminder per late invoice, never twice in a row."""

    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        with db.transaction() as conn:
            issue_month(conn, 1, period_back(2), 1)
            self.late = [dict(r) for r in conn.execute('SELECT * FROM invoices WHERE period=? AND released_at IS NOT NULL ORDER BY id', (period_back(2),))]
            conn.execute('UPDATE invoices SET quiet=0 WHERE period=?', (period_back(2),))
        self.assertGreaterEqual(len(self.late), 3)
        self.client = TestClient(app)
        r = self.client.post('/api/login', json={'email': 'finance@krein.local', 'password': 'KreinDemo!2026'})
        self.client.headers['X-CSRF-Token'] = r.json()['csrf']
        self.smtp = mock.patch.object(email_delivery, 'smtp_settings', lambda *a, **k: SMTP)
        self.smtp.start()
        self.kick = mock.patch.object(email_delivery, 'kick', lambda: None)   # nothing is really sent
        self.kick.start()

    def tearDown(self):
        self.kick.stop()
        self.smtp.stop()
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def call(self, send):
        r = self.client.post('/api/finance/remind-late', json={'company_id': 1, 'send': send})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def jobs(self, invoice_id):
        with db.connect() as conn:
            return [dict(j) for j in conn.execute("SELECT * FROM outbound_email_jobs WHERE invoice_id=? AND kind LIKE 'overdue%'", (invoice_id,))]

    def test_preview_sends_nothing(self):
        out = self.call(False)
        self.assertFalse(out['sent'])
        self.assertGreater(out['reminders'], 0)
        self.assertEqual(self.jobs(self.late[0]['id']), [])

    def test_send_queues_one_reminder_per_late_invoice_and_not_twice(self):
        first = self.call(True)
        self.assertGreater(first['reminders'], 0)
        ids = [r['invoice_id'] for r in first['rows'] if not r['reason']]
        self.assertTrue(all(self.jobs(i) for i in ids))
        self.assertEqual(self.jobs(ids[0])[0]['kind'], 'overdue_followup')   # two months late: the second reminder text
        again = self.call(True)                                              # double click / pressed again today
        self.assertEqual(again['reminders'], 0)
        self.assertTrue(all(r['reason'] == 'recent' for r in again['rows'] if r['invoice_id'] in ids))

    def test_a_reminder_sent_days_ago_goes_out_again(self):
        self.call(True)
        inv = self.late[0]['id']
        with db.transaction() as conn:
            conn.execute("UPDATE outbound_email_jobs SET status='sent',sent_at='2020-01-01T00:00:00+00:00' WHERE invoice_id=?", (inv,))
        out = self.call(True)
        self.assertIn(inv, [r['invoice_id'] for r in out['rows'] if not r['reason']])
        self.assertTrue(all(j['status'] == 'queued' for j in self.jobs(inv)))

    def test_left_out_quiet_paused_payment_waiting_and_no_email(self):
        a, b, c, d = (self.late + self.late)[:4] if len(self.late) < 4 else self.late[:4]
        with db.transaction() as conn:
            conn.execute('UPDATE invoices SET quiet=1 WHERE id=?', (a['id'],))
            conn.execute("INSERT INTO arrears_cases(company_id,contract_id,invoice_id,status,paused_until,created_at,updated_at) VALUES(1,?,?,'paused','2099-01-01','x','x')", (b['contract_id'], b['id']))
            conn.execute("UPDATE tenants SET email='' WHERE id=(SELECT tenant_id FROM contracts WHERE id=?)", (c['contract_id'],))
            conn.execute('DELETE FROM contract_tenants WHERE contract_id=?', (c['contract_id'],))
        reasons = {r['invoice_id']: r['reason'] for r in self.call(True)['rows']}
        self.assertEqual(reasons[a['id']], 'quiet')
        self.assertEqual(reasons[b['id']], 'paused')
        if c['id'] not in (a['id'], b['id']):
            self.assertEqual(reasons[c['id']], 'no_email')
        for x in (a, b):
            self.assertEqual(self.jobs(x['id']), [])

    def test_paid_invoices_are_not_late(self):
        inv = self.late[0]
        with db.transaction() as conn:
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(1,?,?,'payment',?,1,'2026-01-01T00:00:00+00:00','')", (inv['contract_id'], inv['id'], -inv['total_cents']))
        self.assertNotIn(inv['id'], [r['invoice_id'] for r in self.call(False)['rows']])

    def test_without_email_set_up_nothing_is_sent(self):
        self.smtp.stop()
        with mock.patch.object(email_delivery, 'smtp_settings', lambda *a, **k: None):
            self.assertFalse(self.call(False)['email_ready'])
            r = self.client.post('/api/finance/remind-late', json={'company_id': 1, 'send': True})
            self.assertEqual(r.status_code, 409)
        self.smtp.start()

    def test_tenant_cannot_use_it(self):
        c = TestClient(app)
        r = c.post('/api/login', json={'email': 'tenant@krein.local', 'password': 'KreinDemo!2026'})
        c.headers['X-CSRF-Token'] = r.json()['csrf']
        self.assertEqual(c.post('/api/finance/remind-late', json={'company_id': 1, 'send': True}).status_code, 403)
        c.close()


if __name__ == '__main__':
    unittest.main()
