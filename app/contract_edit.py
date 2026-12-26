"""Edit or delete a tenancy (contract) from a home's Contracts tab.

Edit: the end date, the agreed deposit and the monthly rent (basic rent and service charge). The signing and start
date and the rent history are locked in the database (they are the legal record of the tenancy), so a different rent is
saved as a new rent from a date, the way a rent increase is. Without a date the new rent applies from this month; a date
before the tenancy started means its start. Invoices from that date on that have no payment or credit booked yet get the
new amount (an invoice revision: the difference is booked, the old amounts are kept, a tenant who has it is told); an
invoice with a payment or credit on it keeps its amount, and the message after saving names it.
A new rent from the same date as an earlier one corrects that rent (the old amounts stay in the audit log).
A contract with a wrong start or signing date is deleted and recorded again (possible until something happened on it).

Delete: for a contract entered by mistake, before anything happened on it. A contract with invoices sent to the tenant,
payments, a deposit, repairs, inspections, messages or other history cannot be deleted; end it instead (End tenancy).
Draft invoices that were never sent go with it. Its documents stay with the home (no file is deleted)."""
import calendar
import json
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException

from .clock import local_today
from .db import audit, now, transaction
from .security import current_user, record

router = APIRouter()
EDIT = ('property', 'manager')   # and admin
DELETE = ('manager',)            # and admin


def _day(data, key, label, required=True):
    value = str(data.get(key) or '').strip()
    if not value:
        if required:
            raise HTTPException(422, f'Enter the {label}.')
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise HTTPException(422, f'Enter the {label} as a date.')


def _cents(data, key, label, allow_zero=True):
    raw = str(data.get(key) if data.get(key) is not None else '').strip().replace('€', '').replace(' ', '').replace(',', '.')
    try:
        value = Decimal(raw or '0')
    except InvalidOperation:
        raise HTTPException(422, f'Enter the {label} as an amount, for example 1150.00.')
    if not value.is_finite() or value < 0 or (value == 0 and not allow_zero) or value > 10_000_000:
        raise HTTPException(422, f'Enter a valid {label}.')
    return int((value * 100).to_integral_value())


def reprice(conn, user, contract, rent_from):
    """Invoices with days from rent_from on get the rent that now applies, while nothing is paid or credited on them.
    With a payment or credit already booked, a lower rent becomes a credit note for the difference (the payment stays, the
    invoice is then paid when the tenant paid the right rent); a higher rent leaves that invoice as it is.
    Returns (numbers updated, numbers kept)."""
    from .invoice_tools import edit_block, lines_of
    from .main import euros, insert, invoice_balance, period_rent
    from .portal_access import notify_tenant
    updated, kept = [], []
    for inv in conn.execute('SELECT * FROM invoices WHERE contract_id=? AND period>=? ORDER BY period,id', (contract['id'], rent_from[:7])).fetchall():
        snap = json.loads(inv['snapshot'] or '{}')
        y, m = int(inv['period'][:4]), int(inv['period'][5:7])
        try:
            start, end = date.fromisoformat(snap['from']), date.fromisoformat(snap['to'])
        except (KeyError, TypeError, ValueError):
            start, end = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
        if end.isoformat() < rent_from:
            continue
        basic, service, _ = period_rent(conn, contract['id'], start, end)
        reason = f'Rent changed from {rent_from}'
        if edit_block(conn, inv['id']):
            credited = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE invoice_id=? AND kind='credit_note'", (inv['id'],)).fetchone()[0]
            lower = inv['basic_cents'] + inv['service_cents'] + credited - basic - service   # after earlier credits: saving twice credits once
            if lower <= 0:
                if lower < 0:
                    kept.append(inv['number'])
                continue
            credit = insert(conn, 'credit_notes', {'company_id': inv['company_id'], 'invoice_id': inv['id'], 'amount_cents': lower, 'reason': reason, 'status': 'approved', 'created_by': user['id'],
                                                   'reviewed_by': user['id'], 'review_note': 'The rent of the contract was lowered', 'created_at': now(), 'reviewed_at': now()})
            insert(conn, 'ledger', {'company_id': inv['company_id'], 'contract_id': inv['contract_id'], 'invoice_id': inv['id'], 'kind': 'credit_note', 'amount_cents': -lower,
                                    'created_by': user['id'], 'created_at': now(), 'note': f'Credit note #{credit}: {reason}'})
            audit(conn, user['id'], inv['company_id'], 'credited_rent_change', 'credit_note', credit, {'invoice_id': inv['id'], 'number': inv['number'], 'amount_cents': lower, 'rent_from': rent_from})
            if inv['released_at'] and not inv['quiet']:
                notify_tenant(conn, inv['contract_id'], 'Invoice adjustment approved', f'Credit of {lower / 100:.2f} has been applied to invoice {inv["number"]}.', 'payments')
            if invoice_balance(conn, inv['id']) <= 0:   # nothing is due any more: the reminders stop now
                for case in conn.execute("SELECT id FROM arrears_cases WHERE invoice_id=? AND status IN ('open','paused')", (inv['id'],)).fetchall():
                    conn.execute("UPDATE arrears_cases SET status='resolved',paused_until=NULL,updated_at=? WHERE id=?", (now(), case['id']))
            updated.append(inv['number'])
            continue
        if (basic, service) == (inv['basic_cents'], inv['service_cents']):
            continue
        before = lines_of(inv, snap)
        total = basic + service + sum(int(i.get('amount_cents') or 0) for i in snap.get('extra_items') or [])
        snap.update({'basic_cents': basic, 'service_cents': service})
        conn.execute('UPDATE invoices SET basic_cents=?,service_cents=?,total_cents=?,snapshot=? WHERE id=?', (basic, service, total, json.dumps(snap), inv['id']))
        insert(conn, 'ledger', {'company_id': inv['company_id'], 'contract_id': inv['contract_id'], 'invoice_id': inv['id'], 'kind': 'adjustment', 'amount_cents': total - inv['total_cents'],
                                'created_by': user['id'], 'created_at': now(), 'note': f'Invoice {inv["number"]} revised: {reason}'[:300]})
        after = {**before, 'basic_cents': basic, 'service_cents': service, 'total_cents': total}
        revision = conn.execute('SELECT COALESCE(MAX(revision),0)+1 FROM invoice_revisions WHERE invoice_id=?', (inv['id'],)).fetchone()[0]
        insert(conn, 'invoice_revisions', {'company_id': inv['company_id'], 'invoice_id': inv['id'], 'revision': revision, 'before_json': json.dumps(before), 'after_json': json.dumps(after),
                                           'reason': reason, 'edited_by': user['id'], 'created_at': now()})
        audit(conn, user['id'], inv['company_id'], 'revised', 'invoice', inv['id'], {'revision': revision, 'changed_fields': [], 'total_before': inv['total_cents'], 'total_after': total, 'reason': reason})
        if inv['released_at'] and not inv['quiet']:
            notify_tenant(conn, inv['contract_id'], 'Your invoice was updated', f'Invoice {inv["number"]} now totals {euros(total)}, due {inv["due_date"]}. Reason: {reason}', 'payments')
        updated.append(inv['number'])
    return updated, kept


@router.post('/api/contracts/{contract_id}/edit')
def edit_contract(contract_id: int, data: dict, user=Depends(current_user)):
    with transaction() as conn:
        c = record(conn, 'contracts', contract_id, user, EDIT)
        end = _day(data, 'end_date', 'end date', required=False)
        deposit = _cents(data, 'deposit', 'deposit')
        basic = _cents(data, 'basic_rent', 'basic rent', allow_zero=False)
        service = _cents(data, 'service_charge', 'service charge')
        today = local_today().isoformat()
        status = c['status']
        drafts = []   # never-sent drafts with days after the new end date: removed (the last month is drafted again up to the end date)
        if end != c['end_date']:
            if end:
                if end < c['start_date']:
                    raise HTTPException(422, 'The end date must be on or after the start date.')
                clash = conn.execute("SELECT c.start_date,t.name FROM contracts c JOIN tenants t ON t.id=c.tenant_id WHERE c.property_id=? AND c.id<>? AND c.status<>'ended' "
                                     'AND c.start_date<=? AND (c.end_date IS NULL OR c.end_date>=?) ORDER BY c.start_date LIMIT 1',
                                     (c['property_id'], contract_id, end, c['start_date'])).fetchone()
                if clash:
                    raise HTTPException(409, f'The home is let to {clash["name"]} from {clash["start_date"]}. Choose an end date before that.')
                # the drafts made ahead (e.g. next month's) used to block this, so staff had to send and credit them first (boss, 23-12-2026)
                from .contract_end import after_end
                drafts = [i for i in after_end(conn, contract_id, end) if i['action'] == 'remove']
                gone = {i['id'] for i in drafts}   # only these are removed; any other invoice for a later month still stops it
                later = next((r for r in conn.execute("SELECT i.id,i.number,i.period,i.released_at FROM invoices i WHERE i.contract_id=? AND i.period>? AND i.total_cents+COALESCE((SELECT SUM(l.amount_cents) "
                                                      "FROM ledger l WHERE l.invoice_id=i.id AND l.kind='credit_note'),0)>0 ORDER BY i.period", (contract_id, end[:7])).fetchall() if r['id'] not in gone), None)
                if later:
                    raise HTTPException(409, f'Invoice {later["number"]} ({later["period"]}) is for a month after this end date' + (' and was already sent. Use End contract, which credits it for you (admin), or credit it first.' if later['released_at'] else
                                        ' and has extra lines. Check that draft first (Invoices), then change the end date.'))
                status = 'ended' if end <= today else 'notice given'
            else:
                status = 'active'   # the end date was removed: the tenancy runs on
        # with drafts to redo, the status follows after the last month is drafted again (an ended contract gets no new draft), as in End contract
        conn.execute('UPDATE contracts SET end_date=?,deposit_cents=?,status=? WHERE id=?', (end, deposit, 'notice given' if drafts else status, contract_id))
        if drafts:
            from .contract_end import clear_invoices
            from .main import issue_month
            again = clear_invoices(conn, user, c, end, drafts, 'end date changed')
            if again:
                issue_month(conn, c['company_id'], again, user['id'], only_contracts={contract_id}, draft=True)
            conn.execute('UPDATE contracts SET status=? WHERE id=?', (status, contract_id))
        settled = c['service_settled']
        if data.get('service_settled') is not None:   # service costs settled at the end of the year, or fixed in the rent (all-in)
            from .main import settled_flag
            settled = settled_flag(data)
            if settled != c['service_settled']:
                conn.execute('UPDATE contracts SET service_settled=? WHERE id=?', (settled, contract_id))
        pay_at_end = c['pay_at_end']
        if data.get('pay_at_end') is not None:   # when the rent is paid: in advance, or at the end of the month (the contract says)
            pay_at_end = 1 if str(data.get('pay_at_end')).lower() in ('1', 'true', 'end') else 0
            if pay_at_end != c['pay_at_end']:
                conn.execute('UPDATE contracts SET pay_at_end=? WHERE id=?', (pay_at_end, contract_id))
                import json
                for d in conn.execute('SELECT id,snapshot FROM invoices WHERE contract_id=? AND released_at IS NULL', (contract_id,)).fetchall():
                    snap = json.loads(d['snapshot'] or '{}')   # drafts not sent yet follow; sent invoices keep their due date
                    day = snap.get('to') if pay_at_end else snap.get('from')
                    if day:
                        conn.execute('UPDATE invoices SET due_date=? WHERE id=?', (day, d['id']))
        # the rent history cannot be rewritten: a different rent is a new rent from a date, like a rent increase
        versions = conn.execute('SELECT * FROM rent_versions WHERE contract_id=? ORDER BY effective_from', (contract_id,)).fetchall()
        past = [v for v in versions if v['effective_from'] <= today]
        current = past[-1] if past else (versions[0] if versions else None)
        rent_from, corrected = None, None
        if not current or (current['basic_cents'], current['service_cents']) != (basic, service):
            # no date given: from this month (the rent you change is the rent now)
            rent_from = _day(data, 'rent_from', 'date the new rent applies from', required=False) if current else c['start_date']
            rent_from = rent_from or today[:8] + '01'
            rent_from = max(rent_from, c['start_date'])   # a date before the tenancy started: from its start
            if c['end_date'] and rent_from > (end or c['end_date']):
                raise HTTPException(422, f'The new rent would start on {rent_from}, after the tenancy ends. Choose an earlier date.')
            same = next((v for v in versions if v['effective_from'] == rent_from), None)
            if same:   # a correction of the rent from that date: it replaces that rent (the old amounts stay in the audit log)
                corrected = {'basic_cents': same['basic_cents'], 'service_cents': same['service_cents']}
                conn.execute('INSERT INTO record_deletion VALUES(1)')
                try:
                    conn.execute('DELETE FROM rent_versions WHERE id=?', (same['id'],))
                finally:
                    conn.execute('DELETE FROM record_deletion')
            conn.execute('INSERT INTO rent_versions(company_id,contract_id,effective_from,basic_cents,service_cents,created_at,created_by) VALUES(?,?,?,?,?,?,?)',
                         (c['company_id'], contract_id, rent_from, basic, service, now(), user['id']))
        updated, kept = reprice(conn, user, c, rent_from) if rent_from else ([], [])
        audit(conn, user['id'], c['company_id'], 'edited', 'contract', contract_id,
              {'before': {'end_date': c['end_date'], 'deposit_cents': c['deposit_cents'], 'status': c['status'], 'pay_at_end': c['pay_at_end'], 'service_settled': c['service_settled'],
                          'basic_cents': current['basic_cents'] if current else None, 'service_cents': current['service_cents'] if current else None},
               'after': {'end_date': end, 'deposit_cents': deposit, 'status': status, 'pay_at_end': pay_at_end, 'service_settled': settled, 'basic_cents': basic, 'service_cents': service, 'rent_from': rent_from},
               **({'corrected_rent': corrected} if corrected else {}), **({'invoices_updated': updated} if updated else {}), **({'invoices_kept': kept} if kept else {})})
    return {'ok': True, 'rent_from': rent_from, 'corrected': bool(corrected), 'updated': updated, 'kept': kept}


# what makes a contract part of the records: it then has to be ended, not deleted
HISTORY = (
    ("SELECT 1 FROM invoices WHERE contract_id=? AND released_at IS NOT NULL", 'invoices sent to the tenant'),
    ("SELECT 1 FROM ledger WHERE contract_id=? AND kind NOT IN ('charge','invoice')", 'payments'),
    ('SELECT 1 FROM deposit_events WHERE contract_id=?', 'a deposit'),
    ('SELECT 1 FROM repairs WHERE contract_id=?', 'repair reports'),
    ('SELECT 1 FROM inspections WHERE contract_id=?', 'inspections'),
    ('SELECT 1 FROM portal_messages WHERE contract_id=?', 'messages with the tenant'),
    ('SELECT 1 FROM requests WHERE contract_id=?', 'tenant requests'),
    ('SELECT 1 FROM payment_plans WHERE contract_id=?', 'a payment plan'),
    ('SELECT 1 FROM arrears_cases WHERE contract_id=?', 'an arrears case'),
    ('SELECT 1 FROM published_statements WHERE contract_id=?', 'a service-charge statement'),
    ('SELECT 1 FROM utility_statements WHERE contract_id=?', 'a utility statement'),
    ('SELECT 1 FROM payment_notices WHERE contract_id=?', 'payment notices from the tenant'),
    ('SELECT 1 FROM contract_handovers WHERE contract_id=?', 'a handover'),
)


@router.post('/api/contracts/{contract_id}/delete')
def delete_contract(contract_id: int, user=Depends(current_user)):
    from .developer import delete_records, remove_files
    with transaction() as conn:
        c = record(conn, 'contracts', contract_id, user, DELETE)
        for sql, what in HISTORY:
            if conn.execute(sql, (contract_id,)).fetchone():
                raise HTTPException(409, f'This contract has {what} on record, so it cannot be deleted. End the tenancy instead.')
        # documents stay with the home; mails stay in the mailbox (delete_records keeps those); an offer that led to it stays too
        conn.execute('UPDATE documents SET property_id=COALESCE(property_id,?) WHERE contract_id=? OR id IN (SELECT document_id FROM shared_documents WHERE contract_id=?)',
                     (c['property_id'], contract_id, contract_id))
        conn.execute('UPDATE documents SET contract_id=NULL WHERE contract_id=?', (contract_id,))
        conn.execute('UPDATE lease_offers SET contract_id=NULL WHERE contract_id=?', (contract_id,))
        conn.execute('UPDATE property_cases SET contract_id=NULL WHERE contract_id=?', (contract_id,))
        removed, files = delete_records(conn, 'contracts', contract_id)
        tenant = conn.execute('SELECT name FROM tenants WHERE id=?', (c['tenant_id'],)).fetchone()
        audit(conn, user['id'], c['company_id'], 'deleted', 'contract', contract_id,
              {'property_id': c['property_id'], 'tenant': tenant['name'] if tenant else '', 'start_date': c['start_date'], 'removed': removed})
    remove_files(files)
    return {'deleted': True}
