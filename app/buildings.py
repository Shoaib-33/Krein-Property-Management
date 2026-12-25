"""Complexes and shared houses: one building with several homes in it.

A complex (for example an apartment building) holds apartments, each with its own address. A shared house (kamerverhuur)
holds rooms (K1, K2, ...) at one address. Every home in it stays a home of its own: its own tenant, contract, rent, invoices
and documents. The building only groups them, so the homes list and the building page show them together.

properties.building_id links a home to its building; empty means a home on its own. Deleting a building keeps its homes.

Documents of the building itself (insurance, deed of division, permits, the house rules...) have documents.building_id. The
building page lists them together with the papers filed on its homes and the papers of its VvE; the papers of a tenancy
(contracts, ID copies, payments) stay on the home and the tenant. Deleting a building keeps its documents, as documents of
the company.
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from .db import audit, connect, now, transaction
from .security import authorize, current_user, record

router = APIRouter()
EDIT = ('property', 'manager')   # and admin
KINDS = ('Complex', 'Shared house')


def insert(conn, table, values):
    return conn.execute(f'INSERT INTO {table} ({",".join(values)}) VALUES ({",".join("?" for _ in values)})', tuple(values.values())).lastrowid


def _values(data):
    def text(key, maximum, required=False):
        value = ' '.join(str(data.get(key) or '').split())[:maximum]
        if required and not value:
            raise HTTPException(422, 'Fill in the name of the complex or house.')
        return value
    kind = data.get('kind') if data.get('kind') in KINDS else 'Complex'
    return {'name': text('name', 200, True), 'kind': kind, 'address': text('address', 200), 'postcode': text('postcode', 20), 'city': text('city', 120),
            'note': str(data.get('note') or '').strip()[:2000]}


def _ids(data):
    raw = data.get('property_ids') or []
    if not isinstance(raw, list):
        raw = [raw]
    try:
        return sorted({int(x) for x in raw if str(x).strip()})
    except (TypeError, ValueError):
        raise HTTPException(422, 'Choose the homes again.')


def _link(conn, company_id, building_id, property_ids):
    """Put these homes in the building; each must belong to the same company."""
    for pid in property_ids:
        home = conn.execute('SELECT id,company_id FROM properties WHERE id=?', (pid,)).fetchone()
        if not home or home['company_id'] != company_id:
            raise HTTPException(422, 'A home you chose belongs to another company.')
        conn.execute('UPDATE properties SET building_id=? WHERE id=?', (building_id, pid))


@router.post('/api/buildings')
def create_building(data: dict, user=Depends(current_user)):
    try:
        company_id = int(data.get('company_id'))
    except (TypeError, ValueError):
        raise HTTPException(422, 'Choose the company.')
    values = _values(data)
    ids = _ids(data)
    with transaction() as conn:
        authorize(conn, user, company_id, EDIT)
        bid = insert(conn, 'buildings', {'company_id': company_id, **values, 'created_at': now()})
        _link(conn, company_id, bid, ids)
        audit(conn, user['id'], company_id, 'created', 'building', bid, {**values, 'homes': ids})
    return {'id': bid}


@router.post('/api/buildings/{building_id}')
def edit_building(building_id: int, data: dict, user=Depends(current_user)):
    values = _values(data)
    with transaction() as conn:
        b = record(conn, 'buildings', building_id, user, EDIT)
        conn.execute(f'UPDATE buildings SET {",".join(k + "=?" for k in values)} WHERE id=?', (*values.values(), building_id))
        audit(conn, user['id'], b['company_id'], 'updated', 'building', building_id, {'old': {k: b[k] for k in values}, 'new': values})
    return {'ok': True}


@router.post('/api/buildings/{building_id}/homes')
def add_homes(building_id: int, data: dict, user=Depends(current_user)):
    ids = _ids(data)
    if not ids:
        raise HTTPException(422, 'Choose at least one home.')
    with transaction() as conn:
        b = record(conn, 'buildings', building_id, user, EDIT)
        _link(conn, b['company_id'], building_id, ids)
        audit(conn, user['id'], b['company_id'], 'homes_added', 'building', building_id, {'homes': ids})
    return {'ok': True}


@router.post('/api/buildings/{building_id}/delete')
def delete_building(building_id: int, user=Depends(current_user)):
    """The building goes; its homes stay, as homes on their own."""
    with transaction() as conn:
        b = record(conn, 'buildings', building_id, user, EDIT)
        conn.execute('UPDATE properties SET building_id=NULL WHERE building_id=?', (building_id,))
        conn.execute('UPDATE vves SET building_id=NULL WHERE building_id=?', (building_id,))   # the VvE stays, without its building
        conn.execute('UPDATE documents SET building_id=NULL WHERE building_id=?', (building_id,))   # its documents stay, as documents of the company
        conn.execute('DELETE FROM buildings WHERE id=?', (building_id,))
        audit(conn, user['id'], b['company_id'], 'deleted', 'building', building_id, {'name': b['name']})
    return {'ok': True}


@router.post('/api/properties/{property_id}/building')
def set_building(property_id: int, data: dict, user=Depends(current_user)):
    """Put one home in a complex or shared house, or take it out (building_id empty)."""
    raw = data.get('building_id')
    with transaction() as conn:
        home = record(conn, 'properties', property_id, user, EDIT)
        target = None
        if raw not in (None, '', 0, '0'):
            try:
                target = int(raw)
            except (TypeError, ValueError):
                raise HTTPException(422, 'Choose the complex or house.')
            b = conn.execute('SELECT company_id FROM buildings WHERE id=?', (target,)).fetchone()
            if not b or b['company_id'] != home['company_id']:
                raise HTTPException(422, 'That complex or house belongs to another company.')
        conn.execute('UPDATE properties SET building_id=? WHERE id=?', (target, property_id))
        audit(conn, user['id'], home['company_id'], 'building_changed', 'property', property_id, {'old': home.get('building_id'), 'new': target})
    return {'ok': True}


VIEW = ('property', 'finance', 'manager')   # and admin
MONEY = ('payment proof', 'supplier invoice', 'deposit evidence')


@router.get('/api/buildings/{building_id}/documents')
def building_documents(building_id: int, user=Depends(current_user)):
    """The important papers of a complex or house: filed on the building itself, on one of its homes, or on its VvE.
    Not the papers of a tenancy, and never ID or income papers."""
    from .property_file import DOC_KINDS, NOT_PHOTO
    with connect() as conn:
        b = record(conn, 'buildings', building_id, user, VIEW)
        role = authorize(conn, user, b['company_id'], VIEW)
        money = '' if role in ('admin', 'manager', 'finance') else f"AND d.kind NOT IN ({','.join(repr(k) for k in MONEY)}) "
        docs = [dict(r) for r in conn.execute(f'''SELECT d.id,d.name,d.kind,d.mime,d.size,d.building_id,d.property_id,d.vve_id,d.created_at,u.name added_by
                FROM documents d LEFT JOIN users u ON u.id=d.created_by
                WHERE d.company_id=? AND d.file_key<>'' AND {NOT_PHOTO} AND lower(d.kind)<>'tenant id & income' AND d.kind<>'Inspection photo' {money}
                AND (d.building_id=? OR (d.contract_id IS NULL AND d.property_id IN (SELECT id FROM properties WHERE building_id=?))
                     OR d.vve_id IN (SELECT id FROM vves WHERE building_id=?))
                ORDER BY d.created_at DESC, d.id DESC LIMIT 500''', (b['company_id'], building_id, building_id, building_id))]
    kinds = [k for k in DOC_KINDS if k != 'Tenant ID & income' and (k not in MONEY or role in ('admin', 'manager'))]
    return {'documents': docs, 'doc_kinds': kinds}


@router.post('/api/buildings/{building_id}/documents')
async def upload_building_document(building_id: int, kind: str = Form('General'), file: UploadFile = File(...), user=Depends(current_user)):
    """A document of the complex or house itself; it stays with the building whatever happens to its homes."""
    from .main import MAX_DOC_MB, read_upload, save_document
    from .portal_access import is_id_paper
    from .property_file import DOC_KINDS
    with connect() as conn:
        b = record(conn, 'buildings', building_id, user, EDIT)
    if is_id_paper(kind):
        raise HTTPException(422, 'ID and income papers belong to the tenant. Upload them on the room or apartment.')
    upload = await read_upload(file, MAX_DOC_MB)
    with transaction() as conn:
        role = authorize(conn, user, b['company_id'], EDIT)
        if kind in MONEY and role not in ('admin', 'manager'):
            raise HTTPException(403, 'Only the finance team and managers file invoices.')
        doc_id = save_document(conn, b['company_id'], None, user['id'], kind if kind in DOC_KINDS else 'General', upload)
        conn.execute('UPDATE documents SET building_id=? WHERE id=?', (building_id, doc_id))
        audit(conn, user['id'], b['company_id'], 'uploaded', 'document', doc_id, {'name': upload[3], 'building_id': building_id})
    return {'id': doc_id}
