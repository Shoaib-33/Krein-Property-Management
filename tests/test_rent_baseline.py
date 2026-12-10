import contextlib
import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from app import db
from app.main import app, issue_month, process_overdue_invoices
from app.rent_baseline import title_key, candidates, address_key
from manage import demo

MONTHS = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober', 'november', 'december']


def workbook(blocks):
    """A rent workbook like the landlord's: per home a title row, a row of years, column heads, then per month a month
    row and three extra rows; each year has four columns (month, due, date, paid)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    years = [2025, 2026]
    for title, paid in blocks:
        ws.append([None, title])
        ws.append([None] + sum(([y, None, None, None, None] for y in years), []))
        ws.append([None] + ['Huurmaand', 'Te betalen', 'Datum', 'Betaald', None] * len(years))
        for m in range(12):
            row = [None]
            for y in years:
                p = paid.get((y, m + 1))
                row += [MONTHS[m], 1150, datetime(y, m + 1, 2) if p else None, p, None]
            ws.append(row)
            for _ in range(3):
                ws.append([None])
        ws.append([None, 'Totaal'])
        ws.append([None, 'Verschil'])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class RentBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_dir = db.DATA_DIR

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db.DATA_DIR = Path(self.temp.name)
        with contextlib.redirect_stdout(io.StringIO()):
            demo()
        self.client = TestClient(app)
        r = self.client.post('/api/login', json={'email': 'finance@krein.local', 'password': 'KreinDemo!2026'})
        self.client.headers['X-CSRF-Token'] = r.json()['csrf']

    def tearDown(self):
        self.client.close()
        db.DATA_DIR = self.original_dir
        self.temp.cleanup()

    def test_addresses_match_per_unit(self):
        homes = [{'id': 1, 'key': address_key('Gijsingstraat 26-B K1')}, {'id': 2, 'key': address_key('Gijsingstraat 26-B K2')},
                 {'id': 3, 'key': address_key('Burghardt van den Berghstraat 57-K1')}, {'id': 4, 'key': address_key('Achterpad 2A')}]
        best = lambda t: candidates(title_key(t), homes)[0]
        self.assertEqual(best('Gijsingstraat 26 B01 — K2 — Rotterdam  |  appartement')[1], 2)
        self.assertEqual(best('Burghardt van de Bergstraat 57 — K1 — Nijmegen  |  overig')[1], 3)   # 'van de Berg' / 'van den Bergh'
        self.assertEqual(best('Achterpad 2 A — Werkhoven  |  appartement'), (1.0, 4))
        self.assertIsNone(title_key('Panden onbekend bij NL Vastgoedbeheer'))

    def test_preview_and_save_the_starting_point(self):
        raw = workbook([('Spaarndammerstraat 52 B — Amsterdam  |  appartement', {(2026, 10): 1150, (2026, 11): 1150}),
                        ('Vondelstraat 93 C — Amsterdam  |  appartement', {(2025, 12): 1150}),
                        ('Alteveer 23 — K1 — Velp  |  woonhuis', {})])
        r = self.client.post('/api/rent-baseline/preview', data={'company_id': '1'}, files={'file': ('huur.xlsx', raw, 'application/octet-stream')})
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()['items']
        self.assertEqual(len(items), 3)
        west, park, velp = items
        self.assertEqual((west['property_id'], west['sure'], west['last_period'], west['last_paid_cents'], west['expected_cents'], west['last_paid_on']),
                         (5, True, '2026-11', 115000, 115000, '2026-11-02'))
        self.assertEqual((park['property_id'], park['last_period']), (3, '2025-12'))
        self.assertIsNone(velp['property_id'])
        self.assertTrue(west['tenant'] and west['contract_id'])
        self.assertIn(6, [h['id'] for h in r.json()['not_in_workbook']])
        # nothing saved yet
        self.assertEqual(self.client.get('/api/rent-baseline?company_id=1').json()['items'], [])
        body = {'company_id': 1, 'items': [{k: x[k] for k in ('property_id', 'title', 'expected_cents', 'last_period', 'last_paid_on', 'last_paid_cents')} for x in (west, park)]}
        self.assertEqual(self.client.post('/api/rent-baseline', json={'company_id': 1, 'items': [body['items'][0], body['items'][0]]}).status_code, 422)
        self.assertEqual(self.client.post('/api/rent-baseline', json=body).json(), {'saved': 2})
        self.assertEqual(self.client.post('/api/rent-baseline', json=body).json(), {'saved': 2})     # again: replaced, not doubled
        saved = self.client.get('/api/rent-baseline?company_id=1').json()['items']
        self.assertEqual(sorted((s['property_id'], s['last_period']) for s in saved), [(3, '2025-12'), (5, '2026-11')])
        with db.connect() as conn:   # a record only: no invoice, payment or message
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ledger WHERE kind='payment' AND note LIKE '%workbook%'").fetchone()[0], 0)
        bad = self.client.post('/api/rent-baseline/preview', data={'company_id': '1'}, files={'file': ('x.xlsx', b'not excel', 'application/octet-stream')})
        self.assertEqual(bad.status_code, 422)
        tenant = TestClient(app)
        tenant.post('/api/login', json={'email': 'tenant@krein.local', 'password': 'KreinDemo!2026'}, headers={'X-Krein-Portal': 'tenant'})
        self.assertIn(tenant.get('/api/rent-baseline?company_id=1', headers={'X-Krein-Portal': 'tenant'}).status_code, (401, 403))

    def test_release_without_telling_the_tenant(self):
        with db.transaction() as conn:
            issue_month(conn, 1, '2026-01', 1)
            conn.execute("UPDATE invoices SET released_at=NULL WHERE period='2026-01'")
            conn.execute("DELETE FROM outbound_email_jobs")
            ids = [r[0] for r in conn.execute("SELECT id FROM invoices WHERE period='2026-01'")]
            portal_before = conn.execute('SELECT COUNT(*) FROM portal_messages').fetchone()[0]
        r = self.client.post('/api/invoices/release', json={'company_id': 1, 'period': '2026-01', 'quiet': True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()['released'], r.json()['quiet']), (len(ids), True))
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM invoices WHERE period='2026-01' AND released_at IS NOT NULL AND quiet=1").fetchone()[0], len(ids))
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM outbound_email_jobs').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM portal_messages').fetchone()[0], portal_before)
        process_overdue_invoices(1)   # long overdue, but no reminder to the tenant
        with db.connect() as conn:
            marks = ','.join('?' for _ in ids)
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM outbound_email_jobs WHERE invoice_id IN ({marks})", ids).fetchone()[0], 0)
            self.assertTrue(conn.execute(f'SELECT COUNT(*) FROM arrears_cases WHERE invoice_id IN ({marks})', ids).fetchone()[0])   # the office still sees it
        listed = self.client.get('/api/invoices?company_id=1&period=2026-01').json()['items']
        self.assertTrue(all(i['quiet'] and i['email_note'] == 'Marked as sent without telling the tenant' for i in listed if i['balance_cents'] > 0))


if __name__ == '__main__':
    unittest.main()
