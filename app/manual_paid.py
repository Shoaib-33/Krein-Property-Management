"""Mark an invoice as paid: an admin who saw the money records the payment in one step, without a receipt file.

The payment is a normal ledger entry with the day and the way it was paid (ledger.paid_on, ledger.method), so the balance,
the home page, the arrears and the owner statement all follow. When the bank statement with the same payment arrives later,
the line is linked to this entry (app/banking.py) instead of booked again. Taking it back adds a reversal."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException

from .clock import local_today
from .db import audit, now, transaction
from .security import current_user, record

router = APIRouter()
ADMIN = ('admin',)   # everyone else records a payment with a receipt, and a second person checks it
METHODS = ('Bank transfer', 'Mobile payment', 'Cash', 'Other')
NEAR_DAYS = 7
# entries made here that can still turn up on a bank statement (cash never does), not taken back and not linked yet
LOOSE = ("l.kind='payment' AND l.method IS NOT NULL AND l.method<>'Cash' AND NOT EXISTS (SELECT 1 FROM bank_bookings k WHERE k.ledger_id=l.id) "
         "AND NOT EXISTS (SELECT 1 FROM ledger r WHERE r.reverses_id=l.id)")


def same_payment(conn, company_id, line, contract_ids=None, invoice_id=None, any_day=False):
    """The payment marked by hand that this bank line is, as a match() allocation, or None. The amount must be the same and the
    day must fit: within a week of the day that was filled in, or on the account before it was marked,
    around the day that month's rent was due (not so late that it is the next month's rent)."""
    if contract_ids is not None and not contract_ids:
        return None
    where, args = '', [company_id, -line['amount_cents']]
    if contract_ids is not None:
        where += f' AND l.contract_id IN ({",".join(str(int(c)) for c in contract_ids)})'
    if invoice_id is not None:
        where += ' AND l.invoice_id=?'
        args.append(invoice_id)
    booked = date.fromisoformat(line['booked_on'])
    hits = []
    for r in conn.execute(f'''SELECT l.id ledger_id,l.paid_on,l.created_at,i.id,i.number,i.due_date,i.contract_id,c.tenant_id
            FROM ledger l JOIN invoices i ON i.id=l.invoice_id JOIN contracts c ON c.id=i.contract_id
            WHERE l.company_id=? AND l.amount_cents=? AND {LOOSE}{where} ORDER BY l.id''', args).fetchall():
        r = dict(r)
        away = abs((booked - date.fromisoformat(r['paid_on'])).days)
        due = date.fromisoformat(r['due_date'])
        before = due - timedelta(days=10) <= booked <= min(date.fromisoformat(r['created_at'][:10]), due + timedelta(days=14))
        if any_day or away <= NEAR_DAYS or before:
            hits.append((away, r['ledger_id'], r))
    return min(hits, key=lambda h: h[:2])[2] if hits else None


def in_doubt(line, known, opens):
    """True when the line can just as well be the rent of a month that is still open: that invoice is for the same amount and
    was due closer to the day the money came in. Then a person chooses."""
    away = lambda due: abs((date.fromisoformat(line['booked_on']) - date.fromisoformat(due)).days)
    return any(o['balance_cents'] == line['amount_cents'] and away(o['due_date']) <= away(known['due_date']) for o in opens)


@router.post('/api/invoices/{invoice_id}/paid')
def mark_paid(invoice_id: int, data: dict, user=Depends(current_user)):
    from .main import choice, date_field, insert, invoice_balance, money
    amount = money(data, 'amount')
    paid_on = date_field(data, 'paid_on')
    method = choice(data, 'method', METHODS)
    note = str(data.get('note') or '').strip()[:300]
    if paid_on > local_today().isoformat():
        raise HTTPException(422, 'Payment date cannot be in the future.')
    if amount <= 0:
        raise HTTPException(422, 'Fill in the amount that was paid.')
    if data.get('receipt_confirmed') is not True:
        raise HTTPException(422, 'Confirm that the money was received.')
    with transaction() as conn:
        inv = record(conn, 'invoices', invoice_id, user, ADMIN)
        if not inv['released_at']:
            raise HTTPException(409, 'This invoice is still a draft. Send it to the tenant first.')
        balance = invoice_balance(conn, invoice_id)
        if balance <= 0:
            raise HTTPException(409, 'This invoice is already paid.')
        if amount > balance:
            raise HTTPException(409, 'The amount is more than what is still open on this invoice.')
        if conn.execute("SELECT 1 FROM payment_proofs WHERE invoice_id=? AND status='pending'", (invoice_id,)).fetchone():
            raise HTTPException(409, 'A receipt for this invoice is waiting. Check that receipt under Payments, so the payment is not counted twice.')
        if conn.execute("SELECT 1 FROM bank_lines WHERE company_id=? AND invoice_id=? AND status='suggested' AND amount_cents=?", (inv['company_id'], invoice_id, amount)).fetchone():
            raise HTTPException(409, 'This payment is already on the bank statement and waits for approval. Approve it under Bank, so it is not counted twice.')
        entry = insert(conn, 'ledger', {'company_id': inv['company_id'], 'contract_id': inv['contract_id'], 'invoice_id': invoice_id, 'kind': 'payment', 'amount_cents': -amount,
                                        'created_by': user['id'], 'created_at': now(), 'paid_on': paid_on, 'method': method, 'note': f'Marked as paid: {method} {paid_on}' + (f'. {note}' if note else '')})
        if amount == balance:
            conn.execute("UPDATE payment_notices SET status='confirmed',confirmed_at=? WHERE invoice_id=? AND status='waiting'", (now(), invoice_id))
        audit(conn, user['id'], inv['company_id'], 'marked_paid', 'invoice', invoice_id, {'ledger_id': entry, 'amount_cents': amount, 'paid_on': paid_on, 'method': method, 'note': note})
        if not inv['quiet']:
            from .co_tenants import notify_payment
            notify_payment(conn, invoice_id, None, amount, 'received by the office')
    return {'id': entry, 'open_cents': balance - amount}


@router.post('/api/payments/{entry_id}/undo')
def take_back(entry_id: int, data: dict, user=Depends(current_user)):
    from .main import insert
    note = str(data.get('note') or '').strip()[:300]
    if not note:
        raise HTTPException(422, 'Say why the payment is taken back.')
    with transaction() as conn:
        entry = record(conn, 'ledger', entry_id, user, ADMIN)
        if entry['kind'] != 'payment' or not entry['method']:
            raise HTTPException(409, 'Only a payment that was marked by hand can be taken back here.')
        if conn.execute('SELECT 1 FROM ledger WHERE reverses_id=?', (entry_id,)).fetchone():
            raise HTTPException(409, 'This payment was already taken back.')
        if conn.execute('SELECT 1 FROM bank_bookings WHERE ledger_id=?', (entry_id,)).fetchone():
            raise HTTPException(409, 'The bank statement confirms this payment. Undo the booking under Bank first.')
        insert(conn, 'ledger', {'company_id': entry['company_id'], 'contract_id': entry['contract_id'], 'invoice_id': entry['invoice_id'], 'kind': 'reversal', 'amount_cents': -entry['amount_cents'],
                                'payer_tenant_id': entry['payer_tenant_id'], 'reverses_id': entry_id, 'created_by': user['id'], 'created_at': now(), 'note': 'Payment taken back: ' + note})
        conn.execute("UPDATE payment_notices SET status='waiting',confirmed_at=NULL WHERE invoice_id=? AND status='confirmed' AND bank_line_id IS NULL", (entry['invoice_id'],))
        audit(conn, user['id'], entry['company_id'], 'payment_taken_back', 'invoice', entry['invoice_id'], {'ledger_id': entry_id, 'note': note})
        if not conn.execute('SELECT quiet FROM invoices WHERE id=?', (entry['invoice_id'],)).fetchone()[0]:
            from .portal_access import notify_tenant
            notify_tenant(conn, entry['contract_id'], 'Payment correction', note, 'payments')
    return {'ok': True}
