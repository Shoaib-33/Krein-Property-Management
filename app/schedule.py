"""Payment dates per tenancy: the payment that is due now and the next scheduled payment.

due   = the oldest invoice with an open balance (what the tenant has to pay, and by when).
next  = the next month whose invoice is not sent yet: its draft invoice, or (no invoice yet) the date and amount it will be billed for.
"""
import calendar
import os
from datetime import date, timedelta
from .clock import local_today, late_cutoff, GRACE_DAYS


def month_start(base, offset):
    index = base.year * 12 + base.month - 1 + offset
    return date(index // 12, index % 12 + 1, 1)


def period_amount(conn, contract, first, last):
    """Rent plus service advance for the days of the month the tenancy covers (the same proration as the invoice run)."""
    start = max(first, date.fromisoformat(contract['start_date']))
    end = min(last, date.fromisoformat(contract['end_date'])) if contract['end_date'] else last
    if end < start:
        return None
    versions = conn.execute('SELECT effective_from,basic_cents,service_cents FROM rent_versions WHERE contract_id=? ORDER BY effective_from', (contract['id'],)).fetchall()
    from .rent_override import override_on, overrides_of
    temporary = overrides_of(conn, contract['id'])
    total = 0.0
    for offset in range((end - start).days + 1):
        day = (start + timedelta(days=offset)).isoformat()
        current = None
        for v in versions:
            if v['effective_from'] <= day:
                current = v
        if not current:
            return None
        current = override_on(temporary, day) or current
        total += (current['basic_cents'] + current['service_cents']) / last.day
    return int(round(total))


def default_bill_day():
    try:
        return max(1, min(28, int(os.environ.get('KREIN_RENT_BILL_DAY', '15'))))
    except ValueError:
        return 15


def bill_day(conn, company_id):
    """The day of the month the next month's invoices are made: the company's own choice (Invoices page), else the
    server setting, else the 15th. Always 1-28, so it exists in every month."""
    row = conn.execute('SELECT bill_day FROM companies WHERE id=?', (company_id,)).fetchone()
    day = row[0] if row else None
    return max(1, min(28, int(day))) if day else default_bill_day()


def pays_at_end(conn, contract):
    """True when the contract says the rent is paid at the end of the month, for that month (contracts.pay_at_end, V80)."""
    if 'pay_at_end' in contract.keys():
        return bool(contract['pay_at_end'])
    row = conn.execute('SELECT pay_at_end FROM contracts WHERE id=?', (contract['id'],)).fetchone()
    return bool(row and row[0])


def payment_schedule(conn, contract, today=None, staff=True):
    """staff=False (the tenant's own portal): a draft invoice is not shown as such; the date and the agreed rent are."""
    today = today or local_today()
    out = {'contract_id': contract['id'], 'due': None, 'next': None}
    due = None
    open_count = open_total = 0
    for inv in conn.execute('SELECT i.id,i.number,i.period,i.due_date,(SELECT COALESCE(SUM(l.amount_cents),0) FROM ledger l WHERE l.invoice_id=i.id) balance '
                            'FROM invoices i WHERE i.contract_id=? AND i.released_at IS NOT NULL ORDER BY i.due_date, i.id', (contract['id'],)):
        if inv['balance'] > 0:
            open_count += 1
            open_total += inv['balance']
            if due is None:
                due = inv
    if due:
        days = (date.fromisoformat(due['due_date']) - today).days
        out['due'] = {'invoice_id': due['id'], 'number': due['number'], 'period': due['period'], 'date': due['due_date'], 'amount_cents': due['balance'], 'days': days,
                      'overdue': days < -GRACE_DAYS, 'open_count': open_count, 'open_total_cents': open_total}
    if contract['status'] in ('active', 'notice given'):
        at_end = pays_at_end(conn, contract)
        for k in range(0, 14):
            first = month_start(today, k)
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            if contract['end_date'] and contract['end_date'] < first.isoformat():
                break
            if contract['start_date'] > last.isoformat():
                continue
            period = first.isoformat()[:7]
            made = conn.execute('SELECT due_date,total_cents,released_at FROM invoices WHERE contract_id=? AND period=? ORDER BY id DESC', (contract['id'], period)).fetchall()
            if made:
                draft = made[0]
                if any(i['released_at'] for i in made) or draft['total_cents'] <= 0 or draft['due_date'] < today.isoformat():
                    continue   # already sent (then it is in "due" until it is paid), or nothing to pay
                # made but not sent yet: this is still the next payment
                out['next'] = {'period': period, 'date': draft['due_date'], 'amount_cents': draft['total_cents'] if staff else period_amount(conn, contract, first, last) or draft['total_cents'],
                               'days': (date.fromisoformat(draft['due_date']) - today).days, 'issue_on': None}
                if staff:
                    out['next']['draft'] = True
                break
            pay_on = max(first, date.fromisoformat(contract['start_date']))
            if at_end:   # paid at the end of the month, for that month
                pay_on = min(last, date.fromisoformat(contract['end_date'])) if contract['end_date'] else last
            if pay_on < today:
                continue
            amount = period_amount(conn, contract, first, last)
            if amount:
                run_day = bill_day(conn, contract['company_id'])
                before = month_start(first, -1)
                issue_on = date(before.year, before.month, run_day)   # the automatic invoice run for this month
                out['next'] = {'period': period, 'date': pay_on.isoformat(), 'amount_cents': amount, 'days': (pay_on - today).days,
                               'issue_on': issue_on.isoformat() if issue_on > today else None}
                break
    return out
