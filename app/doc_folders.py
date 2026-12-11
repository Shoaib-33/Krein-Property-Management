"""Document folders: the office makes its own folders with a name or subject (for example "Water damage Bethelstraat")
and puts files in them, so the papers of one subject stay together. A folder is for the whole company or for one home;
a home's folder only takes that home's files. Deleting a folder never deletes a file: its files go back to the list.
static/doc_folders.js draws the folders on the Documents page and on a home's Documents tab."""
from fastapi import APIRouter, Depends, HTTPException

from .db import audit, now, transaction
from .security import authorize, current_user, linked, record

router = APIRouter()
STAFF = ('property', 'finance', 'manager')   # admins too (authorize lets them in); not landlords, tenants or inspectors


def _name(data):
    name = ' '.join(str(data.get('name') or '').split())
    if not name or len(name) > 80:
        raise HTTPException(422, 'Give the folder a name (at most 80 characters).')
    return name


def _whole(v, what):
    try:
        if isinstance(v, bool) or str(int(v)) != str(v):
            raise ValueError()
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(422, f'{what} must be a whole number.')


def home_of(conn, doc):
    """The home a document belongs to: its own home, or the home of its tenancy."""
    if doc.get('property_id'):
        return doc['property_id']
    if doc.get('contract_id'):
        row = conn.execute('SELECT property_id FROM contracts WHERE id=?', (doc['contract_id'],)).fetchone()
        return row[0] if row else None
    return None


def check_fits(conn, folder, doc):
    """A home's folder only takes that home's files."""
    if folder['property_id'] and home_of(conn, doc) != folder['property_id']:
        raise HTTPException(422, f"{doc['name']} is not a file of this home, so it cannot go in this home's folder.")


def put_in_folder(conn, company_id, folder_id, doc_id):
    """An upload straight into a folder (inside the caller's transaction)."""
    folder = linked(conn, 'document_folders', _whole(folder_id, 'folder_id'), company_id)
    doc = dict(conn.execute('SELECT * FROM documents WHERE id=?', (doc_id,)).fetchone())
    check_fits(conn, folder, doc)
    conn.execute('UPDATE documents SET folder_id=? WHERE id=?', (folder['id'], doc_id))


@router.post('/api/document-folders')
def create_folder(data: dict, user=Depends(current_user)):
    company_id = _whole(data.get('company_id'), 'company_id')
    name = _name(data)
    with transaction() as conn:
        authorize(conn, user, company_id, STAFF)
        pid = data.get('property_id')
        pid = _whole(pid, 'property_id') if pid not in (None, '') else None
        if pid:
            linked(conn, 'properties', pid, company_id)
        if conn.execute('SELECT 1 FROM document_folders WHERE company_id=? AND COALESCE(property_id,0)=? AND lower(name)=lower(?)', (company_id, pid or 0, name)).fetchone():
            raise HTTPException(409, 'There is already a folder with this name here.')
        from .main import insert
        fid = insert(conn, 'document_folders', {'company_id': company_id, 'property_id': pid, 'name': name, 'created_by': user['id'], 'created_at': now()})
        audit(conn, user['id'], company_id, 'created', 'document_folder', fid, {'name': name, 'property_id': pid})
    return {'id': fid}


@router.post('/api/document-folders/{folder_id}')
def rename_folder(folder_id: int, data: dict, user=Depends(current_user)):
    name = _name(data)
    with transaction() as conn:
        f = record(conn, 'document_folders', folder_id, user, STAFF)
        if conn.execute('SELECT 1 FROM document_folders WHERE company_id=? AND COALESCE(property_id,0)=? AND lower(name)=lower(?) AND id<>?',
                        (f['company_id'], f['property_id'] or 0, name, folder_id)).fetchone():
            raise HTTPException(409, 'There is already a folder with this name here.')
        conn.execute('UPDATE document_folders SET name=? WHERE id=?', (name, folder_id))
        audit(conn, user['id'], f['company_id'], 'renamed', 'document_folder', folder_id, {'from': f['name'], 'to': name})
    return {'ok': True}


@router.delete('/api/document-folders/{folder_id}')
def delete_folder(folder_id: int, user=Depends(current_user)):
    with transaction() as conn:
        f = record(conn, 'document_folders', folder_id, user, STAFF)
        n = conn.execute('UPDATE documents SET folder_id=NULL WHERE folder_id=?', (folder_id,)).rowcount
        conn.execute('DELETE FROM document_folders WHERE id=?', (folder_id,))
        audit(conn, user['id'], f['company_id'], 'deleted', 'document_folder', folder_id, {'name': f['name'], 'files_back_to_list': n})
    return {'ok': True, 'files': n}


@router.post('/api/documents/move-to-folder')
def move_documents(data: dict, user=Depends(current_user)):
    """Put files in a folder (folder_id), or take them out of their folder (folder_id empty)."""
    company_id = _whole(data.get('company_id'), 'company_id')
    ids = data.get('document_ids')
    if not isinstance(ids, list) or not ids or len(ids) > 500:
        raise HTTPException(422, 'Choose the files to move.')
    ids = [_whole(i, 'document_ids') for i in ids]
    with transaction() as conn:
        authorize(conn, user, company_id, STAFF)
        fid = data.get('folder_id')
        folder = linked(conn, 'document_folders', _whole(fid, 'folder_id'), company_id) if fid not in (None, '') else None
        for i in ids:
            doc = linked(conn, 'documents', i, company_id)
            if folder:
                check_fits(conn, folder, doc)
            conn.execute('UPDATE documents SET folder_id=? WHERE id=?', (folder['id'] if folder else None, i))
        audit(conn, user['id'], company_id, 'moved', 'document_folder', folder['id'] if folder else None, {'documents': ids})
    return {'ok': True, 'moved': len(ids)}
