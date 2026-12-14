"""A temporary rent for a home: for a while the tenant may pay another amount than the contract says, for example during
or after a case at the Huurcommissie. The office sets it on the home's page (Rent and indexation): from which day, until
which day (or "until we stop it"), the basic rent and service charges, and why.

The monthly invoices made for those days use this amount instead of the contract rent (app/main.py issue_month), so the
payment matches and the tenant is not shown as paying too little. When the period ends, the contract rent applies again
by itself. The contract's own rent history (rent_versions) is never changed. Invoices that were already made keep their
amount: change the draft, or make a credit note."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from .db import audit, now, transaction
from .security import current_user, record

router = APIRouter()
ROLES = ('manager', 'finance')   # and admin
REASONS = ('Huurcommissie case', 'Agreement with the tenant', 'Other')


def overrides_of(conn, contract_id):
    return [dict(r) for r in conn.execute('SELECT * FROM rent_overrides WHERE contract_id=? ORDER BY starts_on', (contract_id,))]


def override_on(overrides, day):
    """The temporary rent that applies on a day (YYYY-MM-DD), or None."""
    return next((o for o in overrides if o['starts_on'] <= day and (not o['ends_on'] or o['ends_on'] >= day)), None)


def _day(data, key, required=True):
    v = str(data.get(key) or '').strip()
    if not v and not required:
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise HTTPException(422, 'Choose the first day of the temporary rent.' if key == 'starts_on' else 'Choose a valid last day, or leave it empty.')


def _overlaps(conn, contract_id, start, end, skip=None):
    for o in overrides_of(conn, contract_id):
        if o['id'] == skip:
            continue
        if (not o['ends_on'] or o['ends_on'] >= start) and (not end or o['starts_on'] <= end):
            return o
    return None


@router.post('/api/contracts/{contract_id}/rent-overrides')
def create_override(contract_id: int, data: dict, user=Depends(current_user)):
    from .main import insert, money
    with transaction() as conn:
        c = record(conn, 'contracts', contract_id, user, ROLES)
        start, end = _day(data, 'starts_on'), _day(data, 'ends_on', required=False)
        if end and end < start:
            raise HTTPException(422, 'The last day must be on or after the first day.')
        if start < c['start_date'] or (c['end_date'] and start > c['end_date']):
            raise HTTPException(422, 'The temporary rent must start while the contract runs.')
        reason = str(data.get('reason') or '').strip()
        if reason not in REASONS:
            raise HTTPException(422, 'Choose why the rent is different.')
        basic, service = money(data, 'basic_rent', allow_zero=True), money(data, 'service_charge', allow_zero=True)
        if basic + service == 0:
            raise HTTPException(422, 'Enter the amount the tenant pays for now.')
        clash = _overlaps(conn, contract_id, start, end)
        if clash:
            raise HTTPException(409, f"There is already a temporary rent from {clash['starts_on']}{' until ' + clash['ends_on'] if clash['ends_on'] else ''}. Stop that one first.")
        note = str(data.get('note') or '').strip()[:1000]
        oid = insert(conn, 'rent_overrides', {'company_id': c['company_id'], 'contract_id': contract_id, 'starts_on': start, 'ends_on': end,
                                              'basic_cents': basic, 'service_cents': service, 'reason': reason, 'note': note,
                                              'created_by': user['id'], 'created_at': now()})
        audit(conn, user['id'], c['company_id'], 'created', 'rent_override', oid,
              {'contract_id': contract_id, 'starts_on': start, 'ends_on': end, 'basic_cents': basic, 'service_cents': service, 'reason': reason})
    return {'id': oid}


@router.post('/api/rent-overrides/{override_id}/stop')
def stop_override(override_id: int, data: dict, user=Depends(current_user)):
    """End it on a day (the contract rent applies again from the next day). A day before it starts removes it."""
    with transaction() as conn:
        o = record(conn, 'rent_overrides', override_id, user, ROLES)
        end = _day(data, 'ends_on')
        if o['ends_on'] and end > o['ends_on']:
            raise HTTPException(422, f"It already ends on {o['ends_on']}.")
        if end < o['starts_on']:
            conn.execute('DELETE FROM rent_overrides WHERE id=?', (override_id,))
            audit(conn, user['id'], o['company_id'], 'deleted', 'rent_override', override_id, {'contract_id': o['contract_id'], 'starts_on': o['starts_on']})
            return {'removed': True}
        conn.execute('UPDATE rent_overrides SET ends_on=?,updated_at=? WHERE id=?', (end, now(), override_id))
        audit(conn, user['id'], o['company_id'], 'updated', 'rent_override', override_id, {'contract_id': o['contract_id'], 'ends_on': end})
    return {'removed': False, 'ends_on': end}
