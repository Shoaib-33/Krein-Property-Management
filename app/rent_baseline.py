"""The starting point of the rent administration, from the landlord's rent workbook (one block per home, 2022 to now).

Per home Krein keeps only the baseline: the rent the workbook expects, and the last month that was paid (the month, the
payment date and the amount). Nothing is sent to tenants and no invoice or ledger entry is made: bank statements carry
on from there (app/banking.py), matched to the invoices from the next month.

The workbook: one block of rows per home. Row 0 is the title ("Street 12 · K1 · City | type · year · m2"), row 1 the
years (2022, 2023 …), row 2 the column heads, then per month a month row plus a few extra rows for extra payments. Each
year has four columns side by side: month, rent due, payment date, amount paid.

Upload: POST /api/rent-baseline/preview reads the file and matches every block to a home (address, number and unit);
nothing is saved. POST /api/rent-baseline saves the rows staff confirmed, one per home (a second import replaces it)."""
import difflib
import io
import re
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from .banking import add_bank_account, normalize_iban, valid_iban
from .db import audit, connect, now, transaction
from .security import authorize, current_user

router = APIRouter()
ROLES = ('manager', 'finance')   # and admin
MONTHS = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober', 'november', 'december']
MAX_BYTES = 15 * 1024 * 1024


# ---------- reading the workbook ----------

def _rows(raw):
    try:
        import openpyxl
    except ImportError:   # pragma: no cover - the server installs it (requirements.txt)
        raise HTTPException(503, 'Reading Excel files is not available on this server.')
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    except Exception:
        raise HTTPException(422, 'This is not an Excel workbook (.xlsx) Krein can read.')
    try:
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    finally:
        wb.close()


def _year_columns(row):
    """The column of each year in the row under the title: {column: 2022, …}."""
    out = {}
    for c, v in enumerate(row):
        try:
            y = int(str(v).strip()) if v is not None else 0
        except ValueError:
            continue
        if 2000 <= y <= 2100:
            out[c] = y
    return out


def _cents(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return int(round(v * 100))
    text = str(v).strip().replace('€', '').replace(' ', '')
    if not re.fullmatch(r'-?\d{1,3}(\.\d{3})*(,\d{1,2})?|-?\d+([.,]\d{1,2})?', text):
        return None
    if ',' in text:
        text = text.replace('.', '').replace(',', '.')
    return int(round(float(text) * 100))


def _day(v):
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    m = re.fullmatch(r'\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\s*', str(v or ''))
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return None
    return None


def blocks(rows):
    """Every home block: (title, {(year, month): {'due': cents, 'paid': cents, 'paid_on': day}})."""
    starts = []
    for i in range(len(rows) - 1):
        title = next((v for v in rows[i] if isinstance(v, str) and v.strip()), None)
        if title and len(_year_columns(rows[i + 1])) >= 2:
            starts.append((i, title.strip()))
    out = []
    for n, (s, title) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(rows)
        years = _year_columns(rows[s + 1])
        months = {}
        current = {}
        for i in range(s + 3, end):
            r = list(rows[i]) + [None] * 8
            for c, year in years.items():
                label = r[c]
                low = label.strip().lower() if isinstance(label, str) else ''
                if low in MONTHS:
                    current[c] = MONTHS.index(low) + 1
                elif low in ('totaal', 'verschil', 'total'):
                    current[c] = None
                    continue
                m = current.get(c)
                if not m:
                    continue
                cell = months.setdefault((year, m), {'due': None, 'paid': 0, 'paid_on': None})
                due, paid, on = _cents(r[c + 1]), _cents(r[c + 3]), _day(r[c + 2])
                if due and cell['due'] is None:
                    cell['due'] = due
                if paid and paid > 0:
                    cell['paid'] += paid
                    if on and (cell['paid_on'] is None or on > cell['paid_on']):
                        cell['paid_on'] = on
        out.append((title, months))
    return out


def summary(months):
    """The baseline of one home: the rent expected (the latest month with a rent) and the last month paid."""
    dues = sorted((k for k, v in months.items() if v['due']), reverse=True)
    paid = sorted((k for k, v in months.items() if v['paid'] > 0), reverse=True)
    out = {'expected_cents': months[dues[0]]['due'] if dues else None, 'last_period': None, 'last_paid_on': None, 'last_paid_cents': None,
           'months_paid': len(paid)}
    if paid:
        y, m = paid[0]
        out.update(last_period=f'{y}-{m:02d}', last_paid_on=months[paid[0]]['paid_on'], last_paid_cents=months[paid[0]]['paid'])
    return out


def month_rows(months):
    """The months of one block for the history, oldest first: [period, due, paid, paid_on]; months with neither left out."""
    return [[f'{y}-{m:02d}', v['due'], v['paid'], v['paid_on']] for (y, m), v in sorted(months.items()) if v['due'] or v['paid']]


def clean_months(rows):
    """The months sent back with a save, checked: [(period, due, paid, paid_on)]."""
    if not isinstance(rows, list) or len(rows) > 600:
        raise HTTPException(422, 'The months of a home are not valid.')
    out = {}
    for r in rows:
        try:
            period, due, paid, on = str(r[0]), r[1], r[2], r[3]
            due = None if due in (None, '') else int(due)
            paid = int(paid or 0)
            if on:
                on = date.fromisoformat(str(on)[:10]).isoformat()
        except (TypeError, ValueError, IndexError, KeyError):
            raise HTTPException(422, 'The months of a home are not valid.')
        if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', period) or any(v is not None and not -100_000_000 <= v <= 100_000_000 for v in (due, paid)):
            raise HTTPException(422, 'The months of a home are not valid.')
        out[period] = (period, due, paid, on or None)
    return list(out.values())


# ---------- matching a block to a home ----------

def address_key(text):
    """('burghardtvandenberghstraat', '57', ('k1',)) from 'Burghardt van den Berghstraat 57-K1, Nijmegen'."""
    text = str(text or '').replace('–', '-').replace('·', '|')
    first = re.split(r'[|,]', text)[0]
    m = re.match(r'\s*(.*?[A-Za-zÀ-ÿ.\'])\s*(\d+)(.*)$', first)
    if not m:
        return None
    street = re.sub(r'[^a-z]', '', m.group(1).lower())
    units = tuple(re.findall(r'[a-z]+\d*|\d+', m.group(3).lower()))
    return street, m.group(2), units


def title_key(title):
    """The address of a workbook title: 'Street 304 A — K1 — City | type …' -> ('street', '304', ('a', 'k1'))."""
    head = str(title).split('|')[0]
    parts = [p.strip() for p in re.split(r'\s[—–·]\s', head) if p.strip()]   # 'Street 12 — K1 — City'
    key = address_key(parts[0]) if parts else None
    if not key:
        return None
    street, number, units = key
    for p in parts[1:-1] if len(parts) > 2 else []:   # the middle parts are the room or unit; the last one is the place
        if re.fullmatch(r'[A-Za-z]{0,3}\s?\d{0,3}', p) and p:
            units += tuple(re.findall(r'[a-z]+\d*|\d+', p.lower()))
    return street, number, units


def _unit_score(a, b):
    """How well two unit lists agree: 1 the same, 0.9 the same rooms and letters that start alike (B01 / B), 0 otherwise."""
    if a == b:
        return 1.0
    rooms = lambda u: {t for t in u if re.fullmatch(r'k\d+', t)}
    rest = lambda u: [t for t in u if not re.fullmatch(r'k\d+', t)]
    if rooms(a) != rooms(b):
        return 0.0
    ra, rb = rest(a), rest(b)
    if len(ra) != len(rb):
        return 0.0
    for x, y in zip(sorted(ra), sorted(rb)):
        if not (x.startswith(y) or y.startswith(x) or x.lstrip('0') == y.lstrip('0')):
            return 0.0
    return 0.9


def candidates(key, homes):
    """The homes this address can be, best first: [(score, property_id)]."""
    if not key:
        return []
    street, number, units = key
    out = []
    for h in homes:
        k = h['key']
        if not k or k[1] != number:
            continue
        s = difflib.SequenceMatcher(None, street, k[0]).ratio()
        if s < 0.8:
            continue
        u = _unit_score(units, k[2])
        out.append((round(s * 0.5 + u * 0.5, 3) if u else round(s * 0.3, 3), h['id']))
    return sorted(out, reverse=True)


def homes_of(conn, company_id):
    out = []
    for r in conn.execute('SELECT id,name,address,city FROM properties WHERE company_id=? ORDER BY name', (company_id,)):
        key = address_key(r['address']) or address_key(r['name'])
        out.append({'id': r['id'], 'name': r['name'], 'key': key})
    return out


def contract_rent(conn, property_id):
    """The running contract of a home and its rent now (basic + service)."""
    c = conn.execute("SELECT c.id,c.tenant_id,t.name tenant FROM contracts c JOIN tenants t ON t.id=c.tenant_id WHERE c.property_id=? AND c.status IN ('active','notice given') ORDER BY c.start_date DESC LIMIT 1",
                     (property_id,)).fetchone()
    if not c:
        return None, None, None
    v = conn.execute('SELECT basic_cents+service_cents FROM rent_versions WHERE contract_id=? AND effective_from<=? ORDER BY effective_from DESC LIMIT 1',
                     (c['id'], date.today().isoformat())).fetchone() \
        or conn.execute('SELECT basic_cents+service_cents FROM rent_versions WHERE contract_id=? ORDER BY effective_from LIMIT 1', (c['id'],)).fetchone()
    from .rent_override import override_on, overrides_of
    o = override_on(overrides_of(conn, c['id']), date.today().isoformat())   # a temporary rent counts as the rent for now
    if o:
        return c['id'], c['tenant'], o['basic_cents'] + o['service_cents']
    return c['id'], c['tenant'], (v[0] if v else None)


# ---------- endpoints ----------

@router.post('/api/rent-baseline/preview')
async def preview(company_id: int = Form(...), file: UploadFile = File(...), user=Depends(current_user)):
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, 'The workbook is larger than 15 MB.')
    rows = _rows(raw)
    with connect() as conn:
        authorize(conn, user, company_id, ROLES)
        homes = homes_of(conn, company_id)
        saved = {r['property_id']: dict(r) for r in conn.execute('SELECT * FROM rent_baselines WHERE company_id=?', (company_id,))}
        out, taken = [], {}
        for n, (title, months) in enumerate(blocks(rows)):
            key = title_key(title)
            if not key:
                continue   # a heading block, not a home
            found = candidates(key, homes)
            auto = found[0][1] if found and found[0][0] >= 0.95 and (len(found) == 1 or found[1][0] < found[0][0]) else None
            item = {'n': n, 'title': title[:200], **summary(months), 'property_id': auto, 'sure': bool(auto), 'months': month_rows(months),
                    'options': [pid for _, pid in found[:5]]}
            if auto:
                taken.setdefault(auto, []).append(n)
            out.append(item)
        for pid, ns in taken.items():   # two blocks on one home: neither is certain
            if len(ns) > 1:
                for item in out:
                    if item['n'] in ns:
                        item['sure'] = False
        for item in out:
            if item['property_id']:
                cid, tenant, rent = contract_rent(conn, item['property_id'])
                known = saved.get(item['property_id']) or {}
                if not known.get('iban') and cid:   # the bank account already known for this tenant
                    row = conn.execute('SELECT a.iban FROM tenant_bank_accounts a JOIN contracts c ON c.tenant_id=a.tenant_id WHERE c.id=? ORDER BY a.id LIMIT 1', (cid,)).fetchone()
                    known = {**known, 'iban': row[0] if row else None}
                item.update(contract_id=cid, tenant=tenant, contract_rent_cents=rent, saved=bool(saved.get(item['property_id'])), iban=known.get('iban') or '')
    matched = {i['property_id'] for i in out if i['property_id']}
    return {'items': out, 'homes': [{'id': h['id'], 'name': h['name']} for h in homes],
            'not_in_workbook': [{'id': h['id'], 'name': h['name']} for h in homes if h['id'] not in matched],
            'saved': len(saved)}


@router.post('/api/rent-baseline')
def save(data: dict, user=Depends(current_user)):
    company_id = int(data.get('company_id') or 0)
    items = data.get('items') or []
    if not isinstance(items, list) or not items or len(items) > 2000:
        raise HTTPException(422, 'Choose the homes to save.')
    with transaction() as conn:
        authorize(conn, user, company_id, ROLES)
        own = {r[0] for r in conn.execute('SELECT id FROM properties WHERE company_id=?', (company_id,))}
        seen, done = set(), 0
        for it in items:
            try:
                pid = int(it.get('property_id'))
            except (TypeError, ValueError):
                raise HTTPException(422, 'Every row needs a home.')
            if pid not in own:
                raise HTTPException(404, 'Home not found.')
            if pid in seen:
                raise HTTPException(422, 'A home was chosen twice. Each workbook block belongs to one home.')
            seen.add(pid)
            period = str(it.get('last_period') or '')[:7] or None
            if period and not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', period):
                raise HTTPException(422, 'A month is not valid.')
            on = str(it.get('last_paid_on') or '')[:10] or None
            if on:
                try:
                    date.fromisoformat(on)
                except ValueError:
                    raise HTTPException(422, 'A payment date is not valid.')
            num = lambda k: (int(it[k]) if it.get(k) not in (None, '') else None)
            try:
                expected, paid = num('expected_cents'), num('last_paid_cents')
            except (TypeError, ValueError):
                raise HTTPException(422, 'An amount is not valid.')
            for v in (expected, paid):
                if v is not None and not 0 <= v <= 100_000_000:
                    raise HTTPException(422, 'An amount is not valid.')
            cid, _, _ = contract_rent(conn, pid)
            iban = normalize_iban(it.get('iban'))
            if iban and not valid_iban(iban):
                name = conn.execute('SELECT name FROM properties WHERE id=?', (pid,)).fetchone()[0]
                raise HTTPException(422, f'The IBAN for {name} is not valid. Check it, or leave it empty.')
            if iban and cid:   # the bank matching recognises this tenant's payments from now on
                tenant = conn.execute('SELECT c.tenant_id,t.name FROM contracts c JOIN tenants t ON t.id=c.tenant_id WHERE c.id=?', (cid,)).fetchone()
                add_bank_account(conn, company_id, tenant[0], iban, tenant[1], 'staff', user['id'])
            row = {'company_id': company_id, 'property_id': pid, 'contract_id': cid, 'source_title': str(it.get('title') or '')[:200],
                   'expected_cents': expected, 'iban': iban or None, 'last_period': period, 'last_paid_on': on, 'last_paid_cents': paid,
                   'created_by': user['id'], 'created_at': now()}
            if 'months' in it:   # the history of the home: replaced as a whole by a new import
                months = clean_months(it.get('months'))
                conn.execute('DELETE FROM rent_workbook_months WHERE company_id=? AND property_id=?', (company_id, pid))
                for period, due, paid, on in months:
                    conn.execute('INSERT INTO rent_workbook_months(company_id,property_id,period,due_cents,paid_cents,paid_on) VALUES(?,?,?,?,?,?)', (company_id, pid, period, due, paid, on))
            conn.execute('DELETE FROM rent_baselines WHERE company_id=? AND property_id=?', (company_id, pid))
            conn.execute(f'INSERT INTO rent_baselines({",".join(row)}) VALUES({",".join("?" for _ in row)})', tuple(row.values()))
            done += 1
        audit(conn, user['id'], company_id, 'imported', 'rent_baseline', None, {'homes': done})
    return {'saved': done}


@router.get('/api/rent-baseline')
def list_baselines(company_id: int, user=Depends(current_user)):
    with connect() as conn:
        authorize(conn, user, company_id, ROLES)
        rows = [dict(r) for r in conn.execute('SELECT b.*,p.name property_name FROM rent_baselines b JOIN properties p ON p.id=b.property_id WHERE b.company_id=? ORDER BY p.name', (company_id,))]
    return {'items': rows}


# ---------- the history: missing and short months, from the workbook ----------
def cutoff(conn, company_id):
    """The last month the workbook covers: the newest month in which at least half as many homes paid as in the busiest month.
    A few tenants paying next month early do not make that month count as missing for everyone else. Later months are not counted."""
    rows = conn.execute('SELECT period,COUNT(DISTINCT property_id) FROM rent_workbook_months WHERE company_id=? AND paid_cents>0 GROUP BY period',
                        (company_id,)).fetchall()
    if not rows:
        return None
    most = max(r[1] for r in rows)
    return max(r[0] for r in rows if r[1] * 2 >= most)


def month_state(due, paid):
    if not due:
        return 'extra' if paid else 'none'
    return 'missing' if paid <= 0 else 'short' if paid < due else 'more' if paid > due else 'paid'


@router.get('/api/rent-baseline/history')
def history(company_id: int, property_id: int, user=Depends(current_user)):
    """One home, month by month: rent due, paid, and what was missing or short (up to the last month of the workbook)."""
    with connect() as conn:
        authorize(conn, user, company_id, ROLES)
        last = cutoff(conn, company_id)
        rows = [dict(r) for r in conn.execute('SELECT period,due_cents,paid_cents,paid_on FROM rent_workbook_months WHERE company_id=? AND property_id=? AND period<=? ORDER BY period DESC',
                                              (company_id, property_id, last or '0000'))]
    for r in rows:
        r['state'] = month_state(r['due_cents'], r['paid_cents'])
    due = sum(r['due_cents'] or 0 for r in rows)
    paid = sum(r['paid_cents'] for r in rows)
    return {'months': rows, 'until': last, 'due_cents': due, 'paid_cents': paid, 'owed_cents': due - paid,
            'missing': sum(1 for r in rows if r['state'] == 'missing'), 'short': sum(1 for r in rows if r['state'] == 'short')}


@router.get('/api/rent-baseline/arrears')
def arrears(company_id: int, user=Depends(current_user)):
    """All homes from the workbook with missing or short months or money still owed, most owed first; and the homes whose
    workbook rent is not the rent in the running contract."""
    with connect() as conn:
        authorize(conn, user, company_id, ROLES)
        last = cutoff(conn, company_id)
        homes = {}
        for r in conn.execute('SELECT m.property_id,p.name,m.period,m.due_cents,m.paid_cents FROM rent_workbook_months m JOIN properties p ON p.id=m.property_id WHERE m.company_id=? AND m.period<=?',
                              (company_id, last or '0000')):
            h = homes.setdefault(r['property_id'], {'property_id': r['property_id'], 'property_name': r['name'], 'due_cents': 0, 'paid_cents': 0, 'missing': [], 'short': []})
            h['due_cents'] += r['due_cents'] or 0
            h['paid_cents'] += r['paid_cents']
            state = month_state(r['due_cents'], r['paid_cents'])
            if state in ('missing', 'short'):
                h[state].append(r['period'])
        out = []
        for h in homes.values():
            h['owed_cents'] = h['due_cents'] - h['paid_cents']
            if h['missing'] or h['short'] or h['owed_cents'] > 0:
                _, tenant, _ = contract_rent(conn, h['property_id'])
                h.update(tenant=tenant, missing=sorted(h['missing']), short=sorted(h['short']))
                out.append(h)
        out.sort(key=lambda h: (-h['owed_cents'], h['property_name']))
        differ = []
        for b in conn.execute('SELECT b.property_id,p.name,b.expected_cents FROM rent_baselines b JOIN properties p ON p.id=b.property_id WHERE b.company_id=? AND b.expected_cents IS NOT NULL ORDER BY p.name', (company_id,)):
            cid, tenant, rent = contract_rent(conn, b['property_id'])
            if rent is not None and rent != b['expected_cents']:
                differ.append({'property_id': b['property_id'], 'property_name': b['name'], 'tenant': tenant, 'contract_id': cid, 'workbook_cents': b['expected_cents'], 'contract_cents': rent})
    return {'until': last, 'homes': out, 'owed_cents': sum(max(0, h['owed_cents']) for h in out), 'rent_differs': differ}

