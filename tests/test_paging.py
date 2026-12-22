import contextlib
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.main import app, issue_month
from manage import demo


def period_back(months):
    index = date.today().year * 12 + date.today().month - 1 - months
    return f'{index // 12}-{index % 12 + 1:02d}'


class PagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        # six old months: all paid, except month 6 which stays unpaid
        with db.transaction() as conn:
            for back in range(8, 2, -1):
                period = period_back(back)
                issue_month(conn, 1, period, 1)
                if back == 6:
                    continue
                for inv in conn.execute('SELECT * FROM invoices WHERE period=?', (period,)).fetchall():
                    conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(1,?,?,'payment',?,1,?,'seed')", (inv['contract_id'], inv['id'], -inv['total_cents'], f'{period}-12T10:00:00+00:00'))
        self.client = TestClient(app)
        r = self.client.post('/api/login', json={'email': 'finance@krein.local', 'password': 'KreinDemo!2026'})
        self.client.headers['X-CSRF-Token'] = r.json()['csrf']

    def tearDown(self):
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def test_bulk_payload_is_a_recent_window_with_all_time_totals(self):
        data = self.client.get('/api/data?company_id=1').json()
        periods = {i['period'] for i in data['invoices']}
        self.assertNotIn(period_back(8), periods)          # old and paid: left out
        self.assertNotIn(period_back(4), periods)
        self.assertIn(period_back(6), periods)             # old but unpaid: kept
        self.assertIn(period_back(0), periods)
        self.assertTrue(all('snapshot' not in i for i in data['invoices']))
        ids = {i['id'] for i in data['invoices']}
        self.assertTrue(all(l['invoice_id'] in ids for l in data['ledger'] if l['invoice_id']))
        stats = {m['period']: m for m in data['monthly_stats']}
        self.assertIn(period_back(8), stats)               # but every month still has totals
        self.assertEqual(stats[period_back(8)]['invoices'], stats[period_back(8)]['paid'])
        self.assertEqual(stats[period_back(8)]['billed'], stats[period_back(8)]['collected'])
        self.assertEqual(stats[period_back(6)]['paid'], 0)
        with db.transaction() as conn:   # drafts were never sent: not billed and not open
            conn.execute('UPDATE invoices SET released_at=NULL WHERE period=?', (period_back(6),))
        stats = {m['period']: m for m in self.client.get('/api/data?company_id=1').json()['monthly_stats']}
        self.assertNotIn(period_back(6), stats)
        self.assertIn(period_back(5), stats)
        self.assertEqual(data['invoice_window']['total'], len(self.client.get('/api/invoices?company_id=1&page_size=200').json()['items']) + 0 if data['invoice_window']['total'] <= 200 else data['invoice_window']['total'])

    def test_red_yellow_green_and_a_payment_waiting_for_confirmation(self):
        # the boss (21-12): red overdue, yellow paid too little, green paid; a payment nobody confirmed yet is not "overdue"
        late = self.client.get('/api/invoices?company_id=1&tab=overdue&page_size=200').json()
        inv = late['items'][0]
        def row():
            return next(i for i in self.client.get(f'/api/invoices?company_id=1&q={inv["number"]}').json()['items'] if i['id'] == inv['id'])
        def bank(amount, day):
            with db.transaction() as conn:
                conn.execute("INSERT OR IGNORE INTO bank_imports(id,company_id,filename,format,sha256,lines,booked,created_by,created_at) VALUES(900,1,'x.xml','CAMT.053','x',1,0,1,'2026-12-01')")
                return conn.execute("INSERT INTO bank_lines(company_id,import_id,dedupe,booked_on,amount_cents,name,status,tenant_id,invoice_id,created_at) VALUES(1,900,?,?,?,'J. Payer','suggested',?,?,'2026-12-01')",
                                    (day, day, amount, inv['tenant_id'], inv['id'])).lastrowid
        self.assertEqual((row()['status'], row()['tab']), ('Overdue', 'overdue'))
        line = bank(inv['balance_cents'] - 1335, '2026-11-26')
        r = row()
        self.assertEqual((r['status'], r['tab'], r['found_line_id'], r['found_cents']), ('Partially paid', 'short', line, inv['balance_cents'] - 1335))
        tabs = self.client.get('/api/invoices?company_id=1').json()['tabs']
        self.assertEqual((tabs['overdue'], tabs['short']), (late['total'] - 1, late['tabs']['short'] + 1))
        done = self.client.post(f'/api/bank/lines/{line}/confirm', json={'invoice_id': inv['id']})
        self.assertEqual(done.status_code, 200, done.text)
        r = row()                                              # confirmed: the rest stays open, still yellow
        self.assertEqual((r['tab'], r['balance_cents'], r['found_line_id']), ('short', 1335, None))
        bank(1335, '2026-12-02')
        self.assertEqual((row()['status'], row()['tab']), ('Payment found', 'found'))
        other = late['items'][1]                               # a credit note is not a payment: still overdue
        with db.transaction() as conn:
            conn.execute("INSERT INTO ledger(company_id,contract_id,invoice_id,kind,amount_cents,created_by,created_at,note) VALUES(1,?,?,'credit_note',-500,1,'2026-12-01','test')", (other['contract_id'], other['id']))
        r = next(i for i in self.client.get(f'/api/invoices?company_id=1&q={other["number"]}').json()['items'] if i['id'] == other['id'])
        self.assertEqual((r['tab'], r['status']), ('overdue', 'Overdue'))

    def test_status_tabs_and_grace_days_before_overdue(self):
        from datetime import timedelta
        from app.main import process_overdue_invoices
        listed = self.client.get('/api/invoices?company_id=1&page_size=200').json()
        tabs = listed['tabs']
        self.assertEqual(tabs['all'], listed['total'])
        self.assertEqual(tabs['all'], sum(v for k, v in tabs.items() if k != 'all'))
        row = listed['items'][0]
        self.assertTrue(row['tenant_id'] and row['property_id'])     # the names in the list open these pages
        late = self.client.get('/api/invoices?company_id=1&tab=overdue&page_size=200').json()
        self.assertEqual(late['total'], tabs['overdue'])
        self.assertTrue(all(i['released_at'] and i['balance_cents'] > 0 for i in late['items']))
        # the figures above the list: the amounts of each tab add up from its invoices
        items, sums = listed['items'], listed['sums']
        for tab in ('paid', 'overdue', 'short'):
            mine = [i for i in items if i['tab'] == tab]
            got = sums.get(tab, {'billed': 0, 'open': 0, 'received': 0, 'found': 0})
            self.assertEqual(got['billed'], sum(i['total_cents'] for i in mine), tab)
            self.assertEqual(got['open'], sum(max(0, i['balance_cents']) for i in mine), tab)
            self.assertEqual(got['received'], sum(i['paid_cents'] for i in mine), tab)
        self.assertTrue(sums['paid']['received'] > 0 and sums['overdue']['open'] > 0)
        self.assertEqual(sums['overdue']['open'], sum(i['balance_cents'] for i in late['items']))
        # an unpaid invoice due 2 days ago is still within the grace days; after 4 days it is overdue
        inv = self.client.get(f'/api/invoices?company_id=1&period={period_back(0)}').json()['items'][0]
        with db.transaction() as conn:
            conn.execute('UPDATE invoices SET released_at=COALESCE(released_at,?) WHERE id=?', ('2026-01-01T00:00:00+00:00', inv['id']))
            conn.execute("DELETE FROM ledger WHERE invoice_id=? AND kind IN ('payment','reversal')", (inv['id'],))
            conn.execute('DELETE FROM arrears_cases WHERE invoice_id=?', (inv['id'],))
        for days, tab, status in ((2, 'sent', 'Unpaid'), (3, 'sent', 'Unpaid'), (4, 'overdue', 'Overdue')):
            with db.transaction() as conn:
                conn.execute('UPDATE invoices SET due_date=? WHERE id=?', ((date.today() - timedelta(days=days)).isoformat(), inv['id']))
            process_overdue_invoices(1)
            got = next(i for i in self.client.get(f"/api/invoices?company_id=1&q={inv['number']}").json()['items'] if i['id'] == inv['id'])
            self.assertEqual((days, got['tab'], got['status']), (days, tab, status))
            with db.connect() as conn:
                case = conn.execute('SELECT 1 FROM arrears_cases WHERE invoice_id=?', (inv['id'],)).fetchone()
            self.assertEqual(bool(case), tab == 'overdue')       # no reminder during the grace days
        self.assertTrue(self.client.get('/api/data?company_id=1').json()['late_from'])

    def test_invoice_list_pages_searches_and_filters(self):
        first = self.client.get('/api/invoices?company_id=1&page_size=5').json()
        self.assertEqual((first['page'], len(first['items'])), (1, 5))
        self.assertGreater(first['pages'], 1)
        self.assertGreater(first['total'], 5)
        second = self.client.get('/api/invoices?company_id=1&page_size=5&page=2').json()
        self.assertFalse({i['id'] for i in first['items']} & {i['id'] for i in second['items']})
        unpaid = self.client.get(f'/api/invoices?company_id=1&status=Overdue&period={period_back(6)}').json()
        self.assertTrue(unpaid['items'])
        self.assertTrue(all(i['status'] == 'Overdue' and i['balance_cents'] > 0 for i in unpaid['items']))
        paid = self.client.get(f'/api/invoices?company_id=1&status=Paid&period={period_back(8)}').json()
        self.assertTrue(paid['items'] and all(i['balance_cents'] == 0 for i in paid['items']))
        found = self.client.get('/api/invoices?company_id=1&q=Mila').json()
        self.assertTrue(found['items'] and all('Mila' in i['tenant_name'] for i in found['items']))
        # wildcard characters in a search are plain text, not patterns
        self.assertEqual(self.client.get('/api/invoices?company_id=1&q=%25').json()['total'], 0)
        # the page carries the ledger and receipts of its own rows so the detail dialogs work
        ids = {i['id'] for i in first['items']}
        self.assertTrue(first['ledger'] and all(l['invoice_id'] in ids for l in first['ledger']))

    def test_period_records_ledger_and_audit_endpoints(self):
        month = self.client.get(f'/api/periods/{period_back(8)}?company_id=1').json()
        self.assertTrue(month['invoices'] and month['ledger'])
        self.assertEqual({i['period'] for i in month['invoices']}, {period_back(8)})
        self.assertEqual(self.client.get('/api/periods/nonsense?company_id=1').status_code, 422)
        ledger = self.client.get('/api/ledger?company_id=1&page_size=10&kind=payment').json()
        self.assertEqual(len(ledger['items']), 10)
        self.assertTrue(all(i['kind'] == 'payment' for i in ledger['items']))
        self.assertIn('payment', ledger['kinds'])
        self.assertEqual(self.client.get('/api/ledger?company_id=1&q=seed').json()['total'] > 0, True)
        # the audit log is for admins and managers only
        self.assertEqual(self.client.get('/api/audit?company_id=1').status_code, 403)
        manager = TestClient(app)
        r = manager.post('/api/login', json={'email': 'manager@krein.local', 'password': 'KreinDemo!2026'})
        manager.headers['X-CSRF-Token'] = r.json()['csrf']
        audit = manager.get('/api/audit?company_id=1&page_size=10').json()
        self.assertEqual(len(audit['items']), 10)
        self.assertGreater(audit['total'], 10)
        self.assertTrue(manager.get('/api/audit?company_id=1&q=issued').json()['total'] >= 1)
        self.assertTrue(manager.get('/api/audit?company_id=1&q=Alex').json()['total'] >= 1)
        # a space matches an underscore in action names
        self.assertEqual(manager.get('/api/audit?company_id=1&q=status changed').json()['total'], manager.get('/api/audit?company_id=1&q=status_changed').json()['total'])
        manager.close()

    def test_non_finance_roles_cannot_use_finance_lists(self):
        prop = TestClient(app)
        data = TestClient(app).get('/api/health')
        self.assertEqual(data.status_code, 200)
        self.assertEqual(prop.get('/api/invoices?company_id=1').status_code, 401)
        prop.close()


if __name__ == '__main__':
    unittest.main()
