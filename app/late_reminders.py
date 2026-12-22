"""Send a payment reminder to every tenant who is late, in one go (boss, 23-12-2026: "Reminder on all the tenants who are late").

POST /api/finance/remind-late  {company_id, send: false}  -> preview: who gets an email and who is left out, and why
POST /api/finance/remind-late  {company_id, send: true}   -> queue the reminders and return the same overview

Late: a sent invoice with money still open whose due date is past the grace days (partly paid included).
Left out, with the reason shown to the user:
- no valid email address on the contract;
- sent without telling the tenant ("quiet" release, e.g. old months put in for the bank matching);
- the arrears case is paused (a support pause agreed with the tenant);
- a bank payment or a payment proof is waiting to be confirmed (the tenant probably paid already);
- a reminder for this invoice was sent or is waiting to be sent in the last REMIND_GAP_DAYS days (no double emails).

The reminder is the existing email (friendly, or the second reminder from 8 days late), one per late invoice. An invoice
that was already reminded is queued again, like "email the invoice again" does; nothing new in the database."""
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException

from .clock import local_today, late_cutoff
from .db import audit, now, transaction
from .main import FINANCE, invoice_balance
from .security import authorize, current_user

router = APIRouter()
REMIND_GAP_DAYS = 3
REASONS = {
    'no_email': 'No email address',
    'quiet': 'Sent without telling the tenant',
    'paused': 'Follow-up paused',
    'payment_waiting': 'Payment found, to confirm',
    'recent': 'Reminded in the last 3 days',
}


def _late(conn, company_id, today):
    """Every late invoice of the company with the reason it is left out ('' = gets a reminder)."""
    from .email_delivery import co_recipients, valid_recipient
    since = (datetime.now(timezone.utc) - timedelta(days=REMIND_GAP_DAYS)).isoformat()
    rows = conn.execute(
        'SELECT i.*,t.email tenant_email,t.name tenant_name,p.name property_name,p.address property_address '
        'FROM invoices i JOIN contracts c ON c.id=i.contract_id JOIN tenants t ON t.id=c.tenant_id '
        'LEFT JOIN properties p ON p.id=c.property_id '
        'WHERE i.company_id=? AND i.released_at IS NOT NULL AND i.due_date<? ORDER BY i.due_date,i.id',
        (company_id, late_cutoff())).fetchall()
    out = []
    for inv in rows:
        balance = invoice_balance(conn, inv['id'])
        if balance <= 0:
            continue
        age = (today - date.fromisoformat(inv['due_date'])).days
        kind = 'overdue_followup' if age >= 8 else 'overdue_friendly'
        reason = ''
        if inv['quiet']:
            reason = 'quiet'
        elif conn.execute("SELECT 1 FROM arrears_cases WHERE invoice_id=? AND status='paused'", (inv['id'],)).fetchone():
            reason = 'paused'
        elif conn.execute("SELECT 1 FROM bank_lines WHERE invoice_id=? AND status='suggested' LIMIT 1", (inv['id'],)).fetchone() \
                or conn.execute("SELECT 1 FROM payment_proofs WHERE invoice_id=? AND status='pending' LIMIT 1", (inv['id'],)).fetchone():
            reason = 'payment_waiting'
        elif not valid_recipient(inv['tenant_email'] or '') and not co_recipients(conn, inv['contract_id'], inv['tenant_email']):
            reason = 'no_email'
        elif conn.execute("SELECT 1 FROM outbound_email_jobs WHERE invoice_id=? AND kind IN ('overdue_friendly','overdue_followup') "
                          "AND (status IN ('queued','sending') OR (status='sent' AND sent_at>=?)) LIMIT 1", (inv['id'], since)).fetchone():
            reason = 'recent'
        out.append({'invoice': dict(inv), 'balance_cents': balance, 'days_late': age, 'kind': kind, 'reason': reason})
    return out


def _queue_again(conn, inv, kind):
    """Queue the reminder for every person on the contract; a reminder sent before is queued again."""
    from .email_delivery import _queue
    conn.execute("UPDATE outbound_email_jobs SET status='queued',attempts=0,next_attempt_at=?,last_error=NULL,sent_at=NULL "
                 "WHERE invoice_id=? AND kind=? AND status NOT IN ('queued','sending')", (now(), inv['id'], kind))
    _queue(conn, inv, kind, inv['tenant_email'] or '')


@router.post('/api/finance/remind-late')
def remind_late(data: dict, user=Depends(current_user)):
    company_id = int((data or {}).get('company_id') or 0)
    send = bool((data or {}).get('send'))
    from .email_delivery import kick, smtp_settings
    today = local_today()
    with transaction() as conn:
        authorize(conn, user, company_id, FINANCE)
        email_ready = bool(smtp_settings('invoice'))
        if send and not email_ready:
            raise HTTPException(409, 'Email is not set up on this server, so no reminders can be sent.')
        late = _late(conn, company_id, today)
        ready = [x for x in late if not x['reason']]
        if send:
            from .portal_access import notify_tenant
            told = set()
            for x in ready:
                inv = x['invoice']
                _queue_again(conn, inv, x['kind'])
                if inv['contract_id'] not in told:   # one alert in the tenant portal per tenancy
                    told.add(inv['contract_id'])
                    notify_tenant(conn, inv['contract_id'], 'Rent payment reminder',
                                  f'Invoice {inv["number"]} still shows an open amount. Please pay, or send your proof of payment in Krein.', 'payments')
            audit(conn, user['id'], company_id, 'late_reminders_sent', 'company', company_id,
                  {'invoices': len(ready), 'tenancies': len({x['invoice']['contract_id'] for x in ready})})
    if send:
        kick()
    skipped = {}
    for x in late:
        if x['reason']:
            skipped[x['reason']] = skipped.get(x['reason'], 0) + 1
    return {
        'email_ready': email_ready, 'sent': send,
        'reminders': len(ready), 'tenancies': len({x['invoice']['contract_id'] for x in ready}),
        'open_cents': sum(x['balance_cents'] for x in ready),
        'skipped': [{'reason': k, 'label': REASONS[k], 'count': v} for k, v in skipped.items()],
        'rows': [{'invoice_id': x['invoice']['id'], 'number': x['invoice']['number'], 'tenant': x['invoice']['tenant_name'],
                  'home': x['invoice']['property_address'] or x['invoice']['property_name'], 'balance_cents': x['balance_cents'],
                  'days_late': x['days_late'], 'reason': x['reason'], 'reason_label': REASONS.get(x['reason'], '')} for x in late],
    }
