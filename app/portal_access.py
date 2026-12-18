from fastapi import HTTPException

from .db import now


def tenant_contract(conn, user, contract_id):
    row = conn.execute('SELECT c.* FROM contracts c JOIN contract_people cp ON cp.contract_id=c.id JOIN portal_accounts a ON a.tenant_id=cp.tenant_id AND a.company_id=c.company_id WHERE c.id=? AND a.user_id=? AND a.enabled=1', (contract_id, user['id'])).fetchone()
    if not row:
        raise HTTPException(404, 'Tenancy not found.')
    return dict(row)


def tenant_record(conn, user, table, record_id):
    row = conn.execute(f'SELECT * FROM {table} WHERE id=?', (record_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Record not found.')
    tenant_contract(conn, user, row['contract_id'])
    return dict(row)


def contractor_job(conn, user, job_id):
    row = conn.execute('SELECT w.* FROM work_orders w JOIN contractor_accounts a ON a.contractor_id=w.contractor_id AND a.company_id=w.company_id WHERE w.id=? AND a.user_id=? AND a.enabled=1', (job_id, user['id'])).fetchone()
    if not row:
        raise HTTPException(404, 'Assigned job not found.')
    return dict(row)


def notify(conn, company_id, user_ids, title, body, target):
    stamp = now()
    for uid in set(user_ids):
        conn.execute('INSERT INTO notifications(company_id,user_id,title,body,target,created_at) VALUES(?,?,?,?,?,?)', (company_id, uid, title, body, target, stamp))
    from .tenant_email import queue   # a short email for tenants about a contract, a reply, a repair or a new document
    queue(conn, list(user_ids), title, stamp)


def notify_tenant(conn, contract_id, title, body, target='home'):
    c = conn.execute('SELECT * FROM contracts WHERE id=?', (contract_id,)).fetchone()
    ids = [r[0] for r in conn.execute('SELECT a.user_id FROM contract_people cp JOIN portal_accounts a ON a.tenant_id=cp.tenant_id AND a.company_id=cp.company_id AND a.enabled=1 WHERE cp.contract_id=?', (contract_id,))]   # main tenant and co-tenants
    notify(conn, c['company_id'], ids, title, body, target)


def landlords_for(conn, company_id, contract_id=None, property_id=None):
    """The landlord logins (owners with management access) whose portfolio holds this tenancy's or this unit's property."""
    if contract_id is not None:
        row = conn.execute('SELECT property_id FROM contracts WHERE id=? AND company_id=?', (contract_id, company_id)).fetchone()
        property_id = row[0] if row else None
    if property_id is None:
        return []
    return [r[0] for r in conn.execute(
        'SELECT a.user_id FROM properties p JOIN portfolios f ON f.id=p.portfolio_id AND f.archived_at IS NULL JOIN owner_accounts a ON a.owner_id=f.owner_id AND a.company_id=p.company_id AND a.enabled=1 '
        'JOIN memberships m ON m.user_id=a.user_id AND m.company_id=p.company_id AND m.role="landlord" WHERE p.id=? AND p.company_id=?', (property_id, company_id))]


def notify_staff(conn, company_id, title, body, target, contract_id=None, property_id=None):
    """Alert the company's staff, and the landlord of the unit when the alert is about one tenancy or unit."""
    ids = [r[0] for r in conn.execute('SELECT m.user_id FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.company_id=? AND u.active=1 AND m.role IN ("admin","manager","property","finance")', (company_id,))]
    notify(conn, company_id, ids + landlords_for(conn, company_id, contract_id, property_id), title, body, target)


PRIVATE_KINDS = ('payment proof', 'supplier invoice', 'deposit evidence', 'contractor agreement', 'tenant id & income')

# ID copies, passports, payslips and employer statements of a tenant or guarantor: only admins and managers open or see
# them; never shared with tenants or owners (it is in PRIVATE_KINDS), never in another role's lists
ID_KIND = 'Tenant ID & income'
ID_ROLES = ('admin', 'manager')


def is_id_paper(doc):
    """doc: a document row or dict, or the kind itself."""
    kind = doc if isinstance(doc, str) else doc['kind']
    return str(kind or '').strip().casefold() == ID_KIND.casefold()


def hide_id_papers(docs, role):
    """The documents a role may see in a list: ID and income papers only for admins and managers."""
    return docs if role in ID_ROLES else [d for d in docs if not is_id_paper(d)]


def share_document(conn, company_id, contract_id, document_id, user_id):
    doc = conn.execute('SELECT kind FROM documents WHERE id=? AND company_id=?', (document_id, company_id)).fetchone()
    if not doc:
        raise HTTPException(404, 'Document not found.')
    if doc['kind'].strip().casefold() in PRIVATE_KINDS:
        raise HTTPException(422, 'This document category is private and cannot be shared with tenants. Attach a different document.')
    conn.execute('INSERT INTO shared_documents(company_id,contract_id,document_id,shared_by,shared_at) VALUES(?,?,?,?,?) ON CONFLICT(document_id,contract_id) DO UPDATE SET revoked=0,shared_by=excluded.shared_by,shared_at=excluded.shared_at', (company_id,contract_id,document_id,user_id,now()))
