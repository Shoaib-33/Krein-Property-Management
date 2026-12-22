"""VvE's (Verenigingen van Eigenaars, owners' associations) of the buildings the company manages homes in.

A VvE has a name, the building it belongs to (a complex from app/buildings.py, or just an address), who manages it (our
company or an outside manager), the monthly contribution, the date of the next meeting and a note. Its documents (minutes,
the long-term maintenance plan MJOP, the budget, other VvE papers) are ordinary documents with documents.vve_id set; VvE
papers filed on a home of its building count for the VvE too.

The Owners & VvE page (static/owners.js) lists them, with the latest minutes, MJOP and budget of the company.
Removing a VvE keeps it in the records (archived_at) with its documents.
"""
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from .db import audit, connect, now, transaction
from .security import authorize, current_user, record

router = APIRouter()
VIEW = ('admin', 'manager', 'property', 'finance')
EDIT = ('admin', 'manager', 'property')
DOC_KINDS = ('VvE minutes', 'MJOP', 'VvE budget', 'VvE')   # minutes (notulen), maintenance plan, budget (begroting), other


def _values(conn, company_id, data):
    def text(key, maximum):
        return ' '.join(str(data.get(key) or '').split())[:maximum]
    name = text('name', 200)
    if not name:
        raise HTTPException(422, 'Fill in the name of the VvE.')
    building_id = data.get('building_id')
    if building_id in (None, '', 0, '0'):
        building_id = None
    else:
        try:
            building_id = int(building_id)
        except (TypeError, ValueError):
            raise HTTPException(422, 'Choose the building again.')
        b = conn.execute('SELECT company_id FROM buildings WHERE id=?', (building_id,)).fetchone()
        if not b or b['company_id'] != company_id:
            raise HTTPException(422, 'That building belongs to another company.')
    raw = str(data.get('contribution') or '').strip().replace('€', '').replace(' ', '')
    if ',' in raw:   # Dutch notation: 1.234,56
        raw = raw.replace('.', '').replace(',', '.')
    try:
        cents = round(float(raw) * 100) if raw else None
    except ValueError:
        raise HTTPException(422, 'Enter the monthly contribution as an amount, for example 312,50.')
    if cents is not None and not 0 <= cents <= 100_000_000:
        raise HTTPException(422, 'Enter the monthly contribution as an amount, for example 312,50.')
    meeting = str(data.get('meeting_date') or '').strip()
    if meeting:
        try:
            date.fromisoformat(meeting)
        except ValueError:
            raise HTTPException(422, 'Enter the meeting date again.')
    return {'name': name, 'building_id': building_id, 'address': text('address', 200), 'city': text('city', 120),
            'manager': text('manager', 200), 'manager_contact': text('manager_contact', 200), 'contribution_cents': cents,
            'meeting_date': meeting or None, 'note': str(data.get('note') or '').strip()[:2000]}


def _docs_where(v):
    """The documents of a VvE: filed on the VvE itself, or VvE papers filed on a home of its building."""
    if not v['building_id']:
        return 'company_id=? AND vve_id=?', (v['company_id'], v['id'])
    marks = ','.join('?' for _ in DOC_KINDS)
    return (f'company_id=? AND (vve_id=? OR (kind IN ({marks}) AND property_id IN (SELECT id FROM properties WHERE building_id=?)))',
            (v['company_id'], v['id'], *DOC_KINDS, v['building_id']))


@router.get('/api/vves')
def list_vves(company_id: int, user=Depends(current_user)):
    with connect() as conn:
        authorize(conn, user, company_id, VIEW)
        vves = [dict(r) for r in conn.execute('SELECT v.*, b.name building_name, b.address building_address, b.city building_city FROM vves v '
                                              'LEFT JOIN buildings b ON b.id=v.building_id WHERE v.company_id=? ORDER BY v.archived_at IS NOT NULL, lower(v.name)', (company_id,))]
        marks = ','.join('?' for _ in DOC_KINDS)
        for v in vves:
            v['homes'] = conn.execute('SELECT COUNT(*) FROM properties WHERE building_id=?', (v['building_id'],)).fetchone()[0] if v['building_id'] else 0
            sql, args = _docs_where(v)
            v['documents'] = conn.execute(f'SELECT COUNT(*) FROM documents WHERE {sql}', args).fetchone()[0]
        latest = {}
        for kind in ('VvE minutes', 'MJOP', 'VvE budget'):
            r = conn.execute('SELECT d.id,d.name,d.created_at,v.name vve_name FROM documents d LEFT JOIN vves v ON v.id=d.vve_id '
                             'WHERE d.company_id=? AND d.kind=? ORDER BY d.created_at DESC, d.id DESC LIMIT 1', (company_id, kind)).fetchone()
            latest[kind] = dict(r) if r else None
        total = conn.execute(f'SELECT COUNT(*) FROM documents WHERE company_id=? AND kind IN ({marks})', (company_id, *DOC_KINDS)).fetchone()[0]
    return {'vves': vves, 'latest': latest, 'documents': total}


@router.post('/api/vves')
def create_vve(data: dict, user=Depends(current_user)):
    try:
        company_id = int(data.get('company_id'))
    except (TypeError, ValueError):
        raise HTTPException(422, 'Choose the company.')
    with transaction() as conn:
        authorize(conn, user, company_id, EDIT)
        values = _values(conn, company_id, data)
        cols = {'company_id': company_id, **values, 'created_by': user['id'], 'created_at': now()}
        vid = conn.execute(f'INSERT INTO vves ({",".join(cols)}) VALUES ({",".join("?" for _ in cols)})', tuple(cols.values())).lastrowid
        audit(conn, user['id'], company_id, 'created', 'vve', vid, values)
    return {'id': vid}


@router.post('/api/vves/{vve_id}')
def edit_vve(vve_id: int, data: dict, user=Depends(current_user)):
    with transaction() as conn:
        v = record(conn, 'vves', vve_id, user, EDIT)
        values = _values(conn, v['company_id'], data)
        conn.execute(f'UPDATE vves SET {",".join(k + "=?" for k in values)} WHERE id=?', (*values.values(), vve_id))
        audit(conn, user['id'], v['company_id'], 'updated', 'vve', vve_id, {'old': {k: v[k] for k in values}, 'new': values})
    return {'ok': True}


@router.post('/api/vves/{vve_id}/remove')
def remove_vve(vve_id: int, data: dict | None = None, user=Depends(current_user)):
    restore = bool((data or {}).get('restore'))
    with transaction() as conn:
        v = record(conn, 'vves', vve_id, user, EDIT)
        conn.execute('UPDATE vves SET archived_at=? WHERE id=?', (None if restore else now(), vve_id))
        audit(conn, user['id'], v['company_id'], 'restored' if restore else 'removed', 'vve', vve_id, {'name': v['name']})
    return {'ok': True}


@router.post('/api/vves/{vve_id}/documents')
async def upload_vve_document(vve_id: int, kind: str = Form('VvE'), file: UploadFile = File(...), user=Depends(current_user)):
    from .main import MAX_DOC_MB, read_upload, save_document
    with connect() as conn:
        v = record(conn, 'vves', vve_id, user, EDIT)
    upload = await read_upload(file, MAX_DOC_MB)
    with transaction() as conn:
        authorize(conn, user, v['company_id'], EDIT)
        doc_id = save_document(conn, v['company_id'], None, user['id'], kind if kind in DOC_KINDS else 'VvE', upload)
        conn.execute('UPDATE documents SET vve_id=? WHERE id=?', (vve_id, doc_id))
        audit(conn, user['id'], v['company_id'], 'uploaded', 'document', doc_id, {'name': upload[3], 'vve_id': vve_id})
    return {'id': doc_id}


@router.get('/api/vves/{vve_id}/documents')
def vve_documents(vve_id: int, user=Depends(current_user)):
    with connect() as conn:
        v = record(conn, 'vves', vve_id, user, VIEW)
        sql, args = _docs_where(v)
        return [dict(r) for r in conn.execute(f'SELECT id,name,kind,created_at,property_id FROM documents WHERE {sql} ORDER BY created_at DESC, id DESC', args)]
