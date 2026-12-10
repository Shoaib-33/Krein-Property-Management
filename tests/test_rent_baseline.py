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


    def test_iban_from_the_starting_point_is_saved_to_the_tenant(self):
        raw = workbook([('Spaarndammerstraat 52 B — Amsterdam  |  appartement', {(2026, 11): 1150})])
        west = self.client.post('/api/rent-baseline/preview', data={'company_id': '1'}, files={'file': ('h.xlsx', raw, 'application/octet-stream')}).json()['items'][0]
        row = {k: west[k] for k in ('property_id', 'title', 'expected_cents', 'last_period', 'last_paid_on', 'last_paid_cents')}
        self.assertEqual(self.client.post('/api/rent-baseline', json={'company_id': 1, 'items': [{**row, 'iban': 'NL00 BANK 1234'}]}).status_code, 422)
        self.assertEqual(self.client.post('/api/rent-baseline', json={'company_id': 1, 'items': [{**row, 'iban': 'nl91 abna 0417 1643 00', 'last_paid_cents': 100000}]}).json(), {'saved': 1})
        with db.connect() as conn:
            tid = conn.execute("SELECT tenant_id FROM contracts WHERE property_id=5 AND status IN ('active','notice given')").fetchone()[0]
            self.assertTrue(conn.execute("SELECT 1 FROM tenant_bank_accounts WHERE tenant_id=? AND iban='NL91ABNA0417164300'", (tid,)).fetchone())
        saved = self.client.get('/api/rent-baseline?company_id=1').json()['items'][0]
        self.assertEqual((saved['iban'], saved['last_paid_cents']), ('NL91ABNA0417164300', 100000))   # the corrected amount
        again = self.client.post('/api/rent-baseline/preview', data={'company_id': '1'}, files={'file': ('h.xlsx', raw, 'application/octet-stream')}).json()['items'][0]
        self.assertEqual(again['iban'], 'NL91ABNA0417164300')   # shown again on a second import

    def test_matching_order_and_not_paid_list(self):
        from app.banking import match
        from datetime import date, timedelta
        with db.transaction() as conn:
            issue_month(conn, 1, '2026-01', 1)
            conn.execute("UPDATE invoices SET released_at=COALESCE(released_at,'2026-01-01T00:00:00+00:00') WHERE period='2026-01'")
            inv = {r['contract_id']: dict(r) for r in conn.execute("SELECT i.*,c.property_id,t.name FROM invoices i JOIN contracts c ON c.id=i.contract_id JOIN tenants t ON t.id=c.tenant_id WHERE i.period='2026-01'")}
            conn.execute('DELETE FROM tenant_bank_accounts')
            opens = {r[0]: r[1] for r in conn.execute("SELECT i.contract_id,(SELECT COALESCE(SUM(amount_cents),0) FROM ledger l WHERE l.invoice_id=i.id) FROM invoices i WHERE i.period='2026-01'")}
        one = next(c for c, v in inv.items() if opens[c] > 0 and sum(1 for x in opens.values() if x == opens[c]) == 1)
        name = inv[one]['name']
        line = lambda **k: {'booked_on': '2026-01-05', 'amount_cents': 1, 'name': '', 'iban': '', 'description': '', **k}
        with db.connect() as conn:
            st, tid, alloc, why = match(conn, 1, line(name=name.upper(), amount_cents=123))          # the name alone
            self.assertEqual((st, alloc[0][0]['contract_id']), ('suggested', one)); self.assertIn('name', why)
            st, tid, alloc, why = match(conn, 1, line(name='Somebody Else', amount_cents=opens[one]))   # the amount alone
            self.assertEqual((st, alloc[0][0]['contract_id']), ('suggested', one)); self.assertIn('amount', why)
            addr = conn.execute('SELECT address FROM properties WHERE id=?', (inv[one]['property_id'],)).fetchone()[0]
            st, tid, alloc, why = match(conn, 1, line(name='X', amount_cents=777, description=f'huur januari {addr}'))   # the address in the description
            self.assertEqual((st, alloc[0][0]['contract_id']), ('suggested', one)); self.assertIn('address', why)
            self.assertEqual(match(conn, 1, line(name='Nobody', amount_cents=999))[0], 'unmatched')
        r = self.client.get('/api/bank/not-paid?company_id=1&period=2026-01').json()
        self.assertEqual(r['period'], '2026-01')
        self.assertIn(one, [x['contract_id'] for x in r['unpaid'] + r['partly']])
        self.assertTrue(all(x['balance_cents'] > 0 for x in r['unpaid'] + r['partly']))

    def test_match_again_after_quiet_release_books_without_telling_the_tenant(self):
        from unittest import mock
        with db.transaction() as conn:
            issue_month(conn, 1, '2026-01', 1)
            conn.execute("UPDATE invoices SET released_at=NULL WHERE period='2026-01'")   # still drafts when the statement comes in
            conn.execute('DELETE FROM tenant_bank_accounts')
            inv = dict(conn.execute("SELECT i.*,c.tenant_id,t.name FROM invoices i JOIN contracts c ON c.id=i.contract_id JOIN tenants t ON t.id=c.tenant_id "
                                    "WHERE i.period='2026-01' AND (SELECT COALESCE(SUM(amount_cents),0) FROM ledger l WHERE l.invoice_id=i.id)>0 ORDER BY i.id LIMIT 1").fetchone())
            conn.execute("INSERT INTO tenant_bank_accounts(company_id,tenant_id,iban,holder,source,created_at) VALUES(1,?,?,?,'staff','2026-01-01')", (inv['tenant_id'], 'NL91ABNA0417164300', inv['name']))
            imp = conn.execute("INSERT INTO bank_imports(company_id,filename,format,sha256,lines,created_by,created_at,mode) VALUES(1,'f.xml','CAMT.053','x',2,1,'2026-01-05','review')").lastrowid
            for day, ref in (('2025-12-20', 'old'), ('2026-01-03', 'new')):
                conn.execute("INSERT INTO bank_lines(company_id,import_id,dedupe,booked_on,amount_cents,iban,name,description,bank_ref,status,reason,created_at) VALUES(1,?,?,?,?,?,?,?,?,'suggested','nothing is open','2026-01-05')",
                             (imp, ref, day, inv['total_cents'], 'NL91ABNA0417164300', inv['name'], 'huur', ref))
            conn.execute("INSERT INTO rent_baselines(company_id,property_id,last_period,last_paid_on,created_at) VALUES(1,5,'2025-12','2026-01-02','2026-01-05')")
        self.assertEqual(self.client.post('/api/invoices/release', json={'company_id': 1, 'period': '2026-01', 'quiet': True}).status_code, 200)
        lines = self.client.get('/api/bank/lines?company_id=1').json()
        self.assertEqual(lines['rematch_since'], '2026-01-03')   # the day after the newest workbook payment
        r = self.client.post('/api/bank/rematch', json={'company_id': 1, 'since': lines['rematch_since']}).json()
        self.assertEqual((r['checked'], r['to_approve']), (1, 1))   # the payment before the date is left alone
        self.assertEqual(self.client.post('/api/bank/rematch', json={'company_id': 1, 'since': 'x'}).status_code, 422)
        with mock.patch('app.co_tenants.notify_payment') as told:
            self.assertEqual(self.client.post('/api/bank/approve-all', json={'company_id': 1}).json()['approved'], 1)
            told.assert_not_called()
        with db.connect() as conn:
            self.assertEqual(conn.execute("SELECT status FROM bank_lines WHERE bank_ref='new'").fetchone()[0], 'booked')
            self.assertEqual(conn.execute("SELECT status FROM bank_lines WHERE bank_ref='old'").fetchone()[0], 'suggested')
            self.assertEqual(conn.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE invoice_id=?', (inv['id'],)).fetchone()[0], 0)


    def test_history_shows_missing_and_short_months(self):
        raw = workbook([('Spaarndammerstraat 52 B — Amsterdam  |  appartement', {(2026, 9): 500, (2026, 10): 1150, (2026, 11): 1150})])
        west = self.client.post('/api/rent-baseline/preview', data={'company_id': '1'}, files={'file': ('h.xlsx', raw, 'application/octet-stream')}).json()['items'][0]
        self.assertEqual(len(west['months']), 24)
        row = {k: west[k] for k in ('property_id', 'title', 'expected_cents', 'last_period', 'last_paid_on', 'last_paid_cents', 'months')}
        self.assertEqual(self.client.post('/api/rent-baseline', json={'company_id': 1, 'items': [{**row, 'months': [['2026-13', 1, 1, None]]}]}).status_code, 422)
        self.assertEqual(self.client.post('/api/rent-baseline', json={'company_id': 1, 'items': [row]}).json(), {'saved': 1})
        h = self.client.get('/api/rent-baseline/history?company_id=1&property_id=5').json()
        self.assertEqual(h['until'], '2026-11')   # December is after the workbook: not missing
        self.assertEqual(len(h['months']), 23)
        self.assertEqual((h['missing'], h['short']), (20, 1))
        self.assertEqual(h['owed_cents'], 23 * 115000 - 280000)
        self.assertEqual({m['period']: m['state'] for m in h['months']}['2026-09'], 'short')
        a = self.client.get('/api/rent-baseline/arrears?company_id=1').json()
        home = next(x for x in a['homes'] if x['property_id'] == 5)
        self.assertEqual((len(home['missing']), home['short'], home['owed_cents']), (20, ['2026-09'], h['owed_cents']))
        self.assertTrue(home['tenant'])
        self.assertEqual(self.client.post('/api/rent-baseline', json={'company_id': 1, 'items': [row]}).json(), {'saved': 1})   # again: replaced
        with db.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM rent_workbook_months WHERE property_id=5').fetchone()[0], 24)
            others = [r[0] for r in conn.execute('SELECT id FROM properties WHERE company_id=1 AND id<>5 ORDER BY id LIMIT 3')]
            for pid in others:   # three more homes paid November; one of them already paid December too
                conn.execute("INSERT INTO rent_workbook_months(company_id,property_id,period,due_cents,paid_cents) VALUES(1,?,'2026-11',1000,1000)", (pid,))
            conn.execute("INSERT INTO rent_workbook_months(company_id,property_id,period,due_cents,paid_cents) VALUES(1,?,'2026-12',1000,1000)", (others[-1],))
            conn.commit()
        # one home paying December early does not make December missing for the others
        self.assertEqual(self.client.get('/api/rent-baseline/history?company_id=1&property_id=5').json()['until'], '2026-11')

    def test_payment_of_the_workbook_rent_is_a_sure_match(self):
        from app.banking import match
        with db.transaction() as conn:
            issue_month(conn, 1, '2026-01', 1)
            conn.execute("UPDATE invoices SET released_at=COALESCE(released_at,'2026-01-01T00:00:00+00:00') WHERE period='2026-01'")
            conn.execute('DELETE FROM tenant_bank_accounts')
            inv = dict(conn.execute("SELECT i.*,c.tenant_id,c.property_id FROM invoices i JOIN contracts c ON c.id=i.contract_id WHERE i.period='2026-01' "
                                    "AND (SELECT COALESCE(SUM(amount_cents),0) FROM ledger l WHERE l.invoice_id=i.id)=i.total_cents ORDER BY i.id LIMIT 1").fetchone())
            conn.execute("INSERT INTO tenant_bank_accounts(company_id,tenant_id,iban,holder,source,created_at) VALUES(1,?,'NL91ABNA0417164300','x','staff','2026-01-01')", (inv['tenant_id'],))
            conn.execute("INSERT INTO rent_baselines(company_id,property_id,expected_cents,created_at) VALUES(1,?,?,'2026-01-01')", (inv['property_id'], inv['total_cents'] + 10000))
        with db.connect() as conn:
            line = {'booked_on': '2026-01-03', 'amount_cents': inv['total_cents'] + 10000, 'name': 'x', 'iban': 'NL91ABNA0417164300', 'description': ''}
            st, tid, alloc, why = match(conn, 1, line)
            self.assertEqual((st, tid, alloc[0][0]['id']), ('booked', inv['tenant_id'], inv['id']))
            self.assertIn('rent workbook', why)
            st, *_ = match(conn, 1, {**line, 'amount_cents': inv['total_cents'] + 5000})
            self.assertEqual(st, 'suggested')   # neither the invoice nor the workbook amount: still checked by hand
        a = self.client.get('/api/rent-baseline/arrears?company_id=1').json()
        self.assertTrue(any(x['property_id'] == inv['property_id'] and x['workbook_cents'] - x['contract_cents'] == 10000 for x in a['rent_differs']))


if __name__ == '__main__':
    unittest.main()
