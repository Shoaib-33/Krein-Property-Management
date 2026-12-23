"""Invoices that run past the agreed end date of a contract. Ending a contract needs them out of the way:
- a draft that was never sent is removed (the last month is made again for the days that are left);
- a sent, unpaid invoice gets a credit note for the days after the end date only: rent from before that date stays due;
- a whole month after the end date that is (partly) paid stops it: that payment has to be sorted out first;
- days of the last month that were already paid become a task, to settle with the deposit.
An admin does this in one step while recording the end date (the pop-up shows the list first). For everyone else the
normal rule stays: a credit note is proposed by one person and approved by another."""
import calendar
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException

from .db import audit, connect, now
from .security import authorize, current_user, record

router = APIRouter()
ROLES = ('property', 'manager', 'landlord')


def _days(inv, snap, end):
    """(days the invoice covers, days of those after the end date)"""
    try:
        first, last = date.fromisoformat(snap['from']), date.fromisoformat(snap['to'])
        if last < first:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        y, m = int(inv['period'][:4]), int(inv['period'][5:7])
        first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    total = (last - first).days + 1
    return total, min(total, max(0, (last - end).days))


def after_end(conn, contract_id, end):
    """What has to happen to each invoice with days after the end date. action: 'remove' (draft), 'credit', 'paid' (stops it)
    or 'settle' (only already paid days of the last month). cents: what is credited or removed; over_cents: paid too much."""
    end, out = date.fromisoformat(end), []
    for r in conn.execute('SELECT * FROM invoices WHERE contract_id=? ORDER BY period,id', (contract_id,)).fetchall():
        inv, snap = dict(r), json.loads(r['snapshot'])
        total, after = _days(inv, snap, end)
        if not after:
            continue
        booked = {x['kind']: int(x['cents'] or 0) for x in conn.execute('SELECT kind,SUM(amount_cents) cents FROM ledger WHERE invoice_id=? GROUP BY kind', (inv['id'],)).fetchall()}
        rent = inv['basic_cents'] + inv['service_cents']
        need = int((Decimal(rent) * after / total).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) + booked.get('credit_note', 0)
        if need <= 0:
            continue
        item = {'id': inv['id'], 'number': inv['number'], 'period': inv['period'], 'draft': not inv['released_at'], 'whole': after == total, 'over_cents': 0}
        if item['draft'] and not snap.get('extra_items') and set(booked) <= {'invoice'}:
            out.append({**item, 'action': 'remove', 'cents': need})
            continue
        balance = max(0, sum(booked.values()))
        cents = min(need, balance)
        waiting = conn.execute("SELECT 1 FROM payment_proofs WHERE invoice_id=? AND status='pending'", (inv['id'],)).fetchone()
        paid = booked.get('payment', 0) + booked.get('reversal', 0) < 0   # less open than the rent can also be a discount or refund line
        if (item['whole'] and paid and cents < need) or (waiting and cents):
            out.append({**item, 'action': 'paid', 'cents': 0})
        elif cents or paid:
            out.append({**item, 'action': 'credit' if cents else 'settle', 'cents': cents, 'over_cents': need - cents if paid else 0})
    return out


def blockers(items):
    """What needs an admin: credits and paid months. Never-sent drafts are simply removed, by anyone who may end the contract."""
    return [i for i in items if i['action'] not in ('settle', 'remove')]


def paid_message(items):
    paid = next((i for i in items if i['action'] == 'paid'), None)
    return paid and f'Invoice {paid["number"]} ({paid["period"]}) is after this end date, but a payment was received for it. Reverse or check that payment first, then record the end date.'


def clear_invoices(conn, user, contract, end, items, reason):
    """Remove the drafts and credit the rest. Returns the month to bill again, or None."""
    from .developer import delete_records
    from .main import euros, insert, invoice_balance, task
    from .portal_access import notify_tenant
    again = None
    note = f'Contract ended on {end}: {reason}'[:300]
    for i in items:
        if i['action'] == 'remove':
            delete_records(conn, 'invoices', i['id'])
            audit(conn, user['id'], contract['company_id'], 'draft_removed', 'invoice', i['id'], {'number': i['number'], 'end_date': end, 'amount_cents': i['cents']})
            if not i['whole']:
                again = i['period']
            continue
        if i['over_cents']:
            task(conn, contract['company_id'], contract['id'], f'Settle {euros(i["over_cents"])} rent paid for days after the end date (invoice {i["number"]})', end, 'Deposit', 'Finance team')
        if i['action'] != 'credit':
            continue
        credit = insert(conn, 'credit_notes', {'company_id': contract['company_id'], 'invoice_id': i['id'], 'amount_cents': i['cents'], 'reason': note, 'status': 'approved', 'created_by': user['id'],
                                               'reviewed_by': user['id'], 'review_note': 'Credited by an admin while ending the contract', 'created_at': now(), 'reviewed_at': now()})
        insert(conn, 'ledger', {'company_id': contract['company_id'], 'contract_id': contract['id'], 'invoice_id': i['id'], 'kind': 'credit_note', 'amount_cents': -i['cents'],
                                'created_by': user['id'], 'created_at': now(), 'note': f'Credit note #{credit}: {note}'})
        audit(conn, user['id'], contract['company_id'], 'credited_at_contract_end', 'credit_note', credit, {'invoice_id': i['id'], 'number': i['number'], 'amount_cents': i['cents'], 'end_date': end})
        quiet = conn.execute('SELECT quiet FROM invoices WHERE id=?', (i['id'],)).fetchone()[0]
        if not i['draft'] and not quiet:
            notify_tenant(conn, contract['id'], 'Invoice adjustment approved', f'Credit of {i["cents"] / 100:.2f} has been applied to invoice {i["number"]}.', 'payments')
        if invoice_balance(conn, i['id']) <= 0:   # nothing is due any more: the reminders stop now, not at the next nightly run
            for case in conn.execute("SELECT id FROM arrears_cases WHERE invoice_id=? AND status IN ('open','paused')", (i['id'],)).fetchall():
                conn.execute("UPDATE arrears_cases SET status='resolved',paused_until=NULL,updated_at=? WHERE id=?", (now(), case['id']))
                insert(conn, 'arrears_events', {'company_id': contract['company_id'], 'case_id': case['id'], 'step': 'balance_cleared', 'occurred_on': now()[:10], 'note': 'Credited: the contract ended before this period.', 'created_at': now()})
            conn.execute("UPDATE tasks SET status='done' WHERE contract_id=? AND status='open' AND category='Arrears' AND title LIKE ?", (contract['id'], f'%{i["number"]}%'))
    return again


@router.get('/api/contracts/{contract_id}/end-check')
def end_check(contract_id: int, end_date: str, user=Depends(current_user)):
    """For the pop-up: the invoices that run past this end date, and whether this person may clear them in one step."""
    try:
        end = date.fromisoformat(end_date).isoformat()
    except ValueError:
        raise HTTPException(422, 'Choose the end date.')
    with connect() as conn:
        c = record(conn, 'contracts', contract_id, user, ROLES)
        role = authorize(conn, user, c['company_id'], ROLES)
        items = after_end(conn, contract_id, end)
    return {'items': items, 'can_credit': role == 'admin', 'stop': paid_message(items), 'total_cents': sum(i['cents'] for i in items)}
