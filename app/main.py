import calendar
import asyncio
import csv
import hashlib
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .clock import local_today, late_cutoff, GRACE_DAYS
from . import db, sla
from .cbs import CBSDataError, cpi_annual_rate
from .db import audit, connect, now, transaction
from .security import PORTALS, authorize, client_ip, current_user, session_cookie, expiry, linked, needs_rehash, password_hash, password_matches, record, token_hash, verify_password

ROOT = Path(__file__).resolve().parent.parent
from .config import load_local_env
load_local_env()
FINANCE = ('finance', 'manager')
OPERATIONS = ('property', 'manager')


@asynccontextmanager
async def lifespan(app):
    db.init_db()
    tasks = [asyncio.create_task(monthly_billing_scheduler()), asyncio.create_task(email_delivery_loop()), asyncio.create_task(bank_connection_loop()), asyncio.create_task(mailbox_loop())]
    app.state.billing_task = tasks[0]
    yield
    for t in tasks:
        t.cancel()
    for t in tasks:
        try:
            await t
        except asyncio.CancelledError:
            pass


# the interactive API pages (/docs, /redoc, /openapi.json) are off unless KREIN_API_DOCS=1 (handy while developing)
_docs = os.environ.get('KREIN_API_DOCS') == '1'
app = FastAPI(title='Krein property management', version='1.0.0', lifespan=lifespan,
              docs_url='/docs' if _docs else None, redoc_url='/redoc' if _docs else None, openapi_url='/openapi.json' if _docs else None)


class SelectiveGZip:
    """Compress the data and page responses (the big JSON screens shrink to about a tenth). PDFs, photos and files are left alone."""
    def __init__(self, inner):
        from starlette.middleware.gzip import GZipMiddleware
        self.inner = inner
        self.zipped = GZipMiddleware(inner, minimum_size=1024)

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        if scope['type'] == 'http' and not path.endswith(('/pdf', '/file', '/logo')):
            await self.zipped(scope, receive, send)
        else:
            await self.inner(scope, receive, send)


app.add_middleware(SelectiveGZip)


MAX_REPAIR_PHOTOS = 5


def video_limit():
    """The largest video a tenant may attach, in bytes: KREIN_MAX_VIDEO_MB, default 50 MB (at most 500)."""
    try:
        mb = float(os.environ.get('KREIN_MAX_VIDEO_MB', '50'))
    except ValueError:
        mb = 50
    return int(max(1, min(500, mb)) * 1024 * 1024)


class BodyLimit:
    """Refuse a request body above KREIN_MAX_BODY_MB (default 12 MB) before it is read, so nobody can fill the disk or memory
    with huge uploads (files themselves are limited to 10 MB further on; an office document to 25 MB, with a higher limit for its path)."""
    def __init__(self, inner):
        self.inner = inner
        try:
            self.limit = int(float(os.environ.get('KREIN_MAX_BODY_MB', '12')) * 1024 * 1024)
        except ValueError:
            self.limit = 12 * 1024 * 1024

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.inner(scope, receive, send)
        limit = self.limit
        path = scope.get('path', '')
        if path == '/api/tenant/repairs' or (path.startswith('/api/tenant/requests/') and path.endswith('/video')) or (path.startswith(('/api/repairs/', '/api/tenant/repairs/')) and path.endswith('/photos')):
            limit = video_limit() + (MAX_REPAIR_PHOTOS * MAX_FILE_MB + 2) * 1024 * 1024   # a tenant's video and up to MAX_REPAIR_PHOTOS photos
        elif path == '/api/documents' or (path.startswith('/api/properties/') and path.endswith('/documents')):
            limit = max(limit, (MAX_DOC_MB + 2) * 1024 * 1024)   # one office document of up to MAX_DOC_MB
        length = dict(scope.get('headers') or []).get(b'content-length')
        if length is not None and (not length.isdigit() or int(length) > limit):
            return await JSONResponse({'detail': 'This upload is too large.'}, status_code=413)(scope, receive, send)
        seen = 0

        async def limited():
            nonlocal seen
            message = await receive()
            if message['type'] == 'http.request':
                seen += len(message.get('body', b''))
                if seen > limit:
                    raise HTTPException(413, 'This upload is too large.')
            return message
        await self.inner(scope, limited, send)


app.add_middleware(BodyLimit)


@app.middleware('http')
async def security_headers(request, call_next):
    # Same-origin requests only, including public receipt uploads and login.
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        origin = request.headers.get('origin')
        expected = str(request.base_url).rstrip('/')
        if origin and origin != expected:
            return JSONResponse({'detail': 'Cross-origin writes are not allowed.'}, status_code=403)
    from .access import check_portal, request_path   # the Developer's access matrix (app/access.py)
    request_path.set(request.url.path)
    if request.url.path.startswith(('/api/tenant/', '/api/owner/', '/api/contractor/')):
        blocked = check_portal(request.url.path)
        if blocked:
            return JSONResponse({'detail': blocked}, status_code=403)
    from .tenant_host import guard   # the public tenant address (KREIN_TENANT_URL) reaches the tenant portal only
    response = guard(request) or await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'same-origin'   # never sent to other sites; the landlord address uses it to pick its own session for file downloads
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://service.pdok.nl; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    response.headers['Cache-Control'] = 'no-store'
    if os.environ.get('KREIN_SECURE_COOKIES') == '1':   # served over HTTPS: tell browsers to keep using it
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    if response.headers.get('content-type', '').startswith(('application/pdf', 'image/png', 'image/jpeg', 'image/webp', 'video/')):
        # only Krein's own pages may show a PDF or a receipt photo inside the portal viewer
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        response.headers['Content-Security-Policy'] = response.headers['Content-Security-Policy'].replace("frame-ancestors 'none'", "frame-ancestors 'self'")
    return response


@app.exception_handler(sqlite3.IntegrityError)
async def integrity_error(request, exc):
    return JSONResponse({'detail': 'This operation conflicts with an existing or protected record.'}, status_code=409)


def text_field(data, key, default=None, maximum=5000):
    value = data.get(key, default)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise HTTPException(422, f'{key.replace("_", " ").capitalize()} is required (maximum {maximum} characters).')
    return value.strip()


def integer(data, key, default=None):
    try:
        v = data.get(key, default)
        if isinstance(v, bool) or str(int(v)) != str(v):
            raise ValueError()
        return int(v)
    except (ValueError, TypeError):
        raise HTTPException(422, f'{key} must be a whole number.')


def money(data, key, allow_zero=False):
    try:
        value = Decimal(str(data.get(key, '')))
        if not value.is_finite() or value < 0 or (value == 0 and not allow_zero) or value > 10000000:
            raise ValueError()
        cents = value * 100
        if cents != cents.to_integral_value():
            raise ValueError()
        return int(cents)
    except (InvalidOperation, ValueError):
        raise HTTPException(422, f'{key} must be a valid euro amount with at most two decimal places.')


def date_field(data, key, default=None):
    try:
        raw = data.get(key, default)
        parsed = date.fromisoformat(raw)
        if parsed.isoformat() != raw:
            raise ValueError()
        return raw
    except (TypeError, ValueError):
        raise HTTPException(422, f'{key} must be a date in YYYY-MM-DD format.')


def choice(data, key, choices, default=None):
    value = data.get(key, default)
    if value not in choices:
        raise HTTPException(422, f'Invalid {key}.')
    return value


def insert(conn, table, values):
    columns = ','.join(values)
    cur = conn.execute(f'INSERT INTO {table} ({columns}) VALUES ({",".join("?" for _ in values)})', tuple(values.values()))
    return cur.lastrowid


def task(conn, company, contract, title, due, category, owner='Property team'):
    conn.execute('INSERT OR IGNORE INTO tasks(company_id,contract_id,title,due_date,owner,category,created_at) VALUES(?,?,?,?,?,?,?)', (company, contract, title, due, owner, category, now()))


def invoice_balance(conn, invoice_id):
    return conn.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE invoice_id=?', (invoice_id,)).fetchone()[0]


def rent_at(conn, contract_id, when):
    return conn.execute('SELECT * FROM rent_versions WHERE contract_id=? AND effective_from<=? ORDER BY effective_from DESC LIMIT 1', (contract_id, when)).fetchone()


def period_rent(conn, contract_id, start, end):
    """(basic, service, temporary rents used) in cents for the days start..end of one month: each day is 1/days-in-month of
    the rent that applies that day (a temporary rent, e.g. a Huurcommissie case, goes before the contract rent)."""
    from .rent_override import override_on, overrides_of
    days = calendar.monthrange(start.year, start.month)[1]
    versions = conn.execute('SELECT * FROM rent_versions WHERE contract_id=? ORDER BY effective_from', (contract_id,)).fetchall()
    temporary, used = overrides_of(conn, contract_id), set()
    basic = service = Decimal(0)
    for offset in range((end - start).days + 1):
        day = (start + timedelta(days=offset)).isoformat()
        r = None
        for v in versions:
            if v['effective_from'] <= day:
                r = v
        if not r:
            raise HTTPException(409, f'Contract #{contract_id} has no rent history covering {day}.')
        o = override_on(temporary, day)
        if o:
            r = o; used.add(o['reason'])
        basic += Decimal(r['basic_cents']) / days
        service += Decimal(r['service_cents']) / days
    return int(basic.quantize(Decimal('1'), rounding=ROUND_HALF_UP)), int(service.quantize(Decimal('1'), rounding=ROUND_HALF_UP)), used


def issue_month(conn, company_id, period, user_id, only_contracts=None, draft=False):
    """One invoice per tenancy for the month. draft=True (or the company's automatic sending switched off): drafts that
    staff check, edit and send; otherwise sent to the tenants at once."""
    try:
        first = date.fromisoformat(period + '-01')
        last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
    except (ValueError, TypeError):
        raise HTTPException(422, 'Period must be YYYY-MM.')
    review = draft or bool(conn.execute('SELECT review_invoices FROM companies WHERE id=?', (company_id,)).fetchone()[0])
    contracts = conn.execute('SELECT c.*,t.name tenant_name,t.email tenant_email,t.addr_street,t.addr_number,t.addr_addition,t.addr_postcode,t.addr_city,t.addr_country,p.address,p.name property_name,co.name company_name,co.address company_address,co.payment_instructions FROM contracts c JOIN tenants t ON t.id=c.tenant_id JOIN properties p ON p.id=c.property_id JOIN companies co ON co.id=c.company_id WHERE c.company_id=? AND c.status IN ("active","notice given") AND c.start_date<=? AND (c.end_date IS NULL OR c.end_date>=?)', (company_id, last.isoformat(), first.isoformat())).fetchall()
    count = 0
    for c in contracts:
        if only_contracts is not None and c['id'] not in only_contracts:
            continue
        if conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period=?', (c['id'], period)).fetchone():
            continue
        start = max(first, date.fromisoformat(c['start_date']))
        end = min(last, date.fromisoformat(c['end_date'])) if c['end_date'] else last
        b, s, used = period_rent(conn, c['id'], start, end)
        versions = conn.execute('SELECT * FROM rent_versions WHERE contract_id=? ORDER BY effective_from', (c['id'],)).fetchall()
        number = f'KPM-{company_id}-{period.replace("-", "")}-{c["id"]:04d}'
        snapshot = {k: c[k] for k in ('tenant_name', 'tenant_email', 'address', 'property_name', 'company_name', 'company_address', 'payment_instructions')}
        from .tenant_address import one_line as postal_line
        if postal_line(c):   # the tenant gets post elsewhere: the bill goes there, the rented home stays the invoice's subject
            snapshot.update({'object': ', '.join(x for x in (c['property_name'], c['address']) if x), 'address': postal_line(c), 'postal_address': True})
        snapshot.update({'from': start.isoformat(), 'to': end.isoformat(), 'basic_cents': b, 'service_cents': s})
        if used:
            snapshot['temporary_rent'] = ', '.join(sorted(used))
        from .utility_statements import apply_adjustments, service_breakdown
        parts = service_breakdown(conn, c['property_id'], s, versions[-1]['service_cents'] if versions else 0)
        if parts:
            snapshot['service_breakdown'] = parts
        extra, adjustment_ids, extra_sum = apply_adjustments(conn, c['id'], b + s)
        if extra:   # a year-end settlement: refund or extra payment as its own line
            snapshot['extra_items'] = extra
        due = (end if c['pay_at_end'] else start).isoformat()   # in advance by the start, or (contract says so) at the end of the month
        invoice_id = insert(conn, 'invoices', {'company_id': company_id, 'contract_id': c['id'], 'number': number, 'period': period, 'due_date': due, 'basic_cents': b, 'service_cents': s, 'total_cents': b+s+extra_sum, 'snapshot': json.dumps(snapshot), 'created_at': now()})
        insert(conn, 'ledger', {'company_id': company_id, 'contract_id': c['id'], 'invoice_id': invoice_id, 'kind': 'invoice', 'amount_cents': b+s+extra_sum, 'created_by': user_id, 'created_at': now(), 'note': number})
        for aid in adjustment_ids:
            conn.execute('UPDATE invoice_adjustments SET invoice_id=? WHERE id=?', (invoice_id, aid))
        audit(conn, user_id, company_id, 'issued', 'invoice', invoice_id, {'number': number, 'total_cents': b+s+extra_sum})
        if review:   # a draft: the landlord checks and edits it, then sends it to the tenant
            count += 1
            continue
        conn.execute('UPDATE invoices SET released_at=? WHERE id=?', (now(), invoice_id))
        from .email_delivery import queue_invoice
        queue_invoice(conn, {'id': invoice_id, 'company_id': company_id, 'contract_id': c['id']}, c['tenant_email'])
        from .portal_access import notify_staff, notify_tenant
        portal_ready = conn.execute('SELECT 1 FROM contract_people cp JOIN portal_accounts a ON a.tenant_id=cp.tenant_id AND a.company_id=cp.company_id WHERE cp.contract_id=? AND a.enabled=1', (c['id'],)).fetchone()
        if portal_ready:
            notify_tenant(conn, c['id'], 'Monthly rent bill ready', f'Invoice {number} for {period} is available. Amount: {euros(b+s)}. Due: {due}.', 'payments')
        else:
            notify_staff(conn, company_id, 'Rent bill issued; tenant portal not active', f'{c["tenant_name"]} has a new invoice ({number}) but no active tenant portal account to receive the alert.', 'tenants', contract_id=c['id'])
        count += 1
    if review and count:
        from .portal_access import notify_staff
        notify_staff(conn, company_id, 'Invoices ready for review', f'{count} draft invoice{"s" if count != 1 else ""} for {period}. Check them, edit if needed, then send them to the tenants.', 'invoices')
    return count


def purge_expired_sessions():
    with transaction() as conn:
        conn.execute('DELETE FROM sessions WHERE expires_at<=?', (now(),))
        conn.execute('DELETE FROM login_attempts WHERE blocked_until<?', (time.time(),))


def end_finished_contracts(today=None):
    """A tenancy whose end date has passed becomes 'ended' by itself (the unit then shows as free and the record is closed)."""
    today = (today or local_today()).isoformat()
    with transaction() as conn:
        rows = conn.execute("SELECT id,company_id FROM contracts WHERE status IN ('active','notice given') AND end_date IS NOT NULL AND end_date<?", (today,)).fetchall()
        for r in rows:
            conn.execute("UPDATE contracts SET status='ended' WHERE id=?", (r['id'],))
            audit(conn, None, r['company_id'], 'ended', 'contract', r['id'], {'automatic': True})
    return len(rows)


def scheduled_invoice_periods(today=None, run_day=None):
    """The months the scheduler bills now. The current month is always included: a tenancy that starts after the bill day,
    or a month missed while the server was down, is invoiced at the next run (issue_month never makes a second invoice)."""
    today = today or local_today()
    periods = [today.strftime('%Y-%m')]
    upcoming = scheduled_invoice_period(today, run_day)
    if upcoming and upcoming not in periods:
        periods.append(upcoming)
    return periods


def scheduled_invoice_period(today=None, run_day=None):
    today = today or local_today()
    from .schedule import default_bill_day
    run_day = max(1, min(28, int(run_day))) if run_day else default_bill_day()
    if today.day >= run_day:
        year, month = today.year, today.month + 1
        if month == 13:
            year, month = year + 1, 1
        return f'{year:04d}-{month:02d}'
    if today.day <= 3:
        return today.strftime('%Y-%m')
    return None


def run_scheduled_invoices(period, only_companies=None):
    first = date.fromisoformat(period + '-01')
    last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
    with connect() as conn:
        companies = [r['company_id'] for r in conn.execute('SELECT DISTINCT company_id FROM contracts WHERE start_date<=? AND (end_date IS NULL OR end_date>=?)', (last.isoformat(), first.isoformat()))]
    for company_id in companies:
        if only_companies is not None and company_id not in only_companies:
            continue
        try:
            with transaction() as conn:
                issue_month(conn, company_id, period, None)
        except Exception:
            logging.exception('Scheduled billing failed for company %s; other companies continue.', company_id)


def run_all_scheduled_invoices(today=None):
    """The scheduler's invoice step: every company on its own bill day (Invoices page > Automatic sending)."""
    from .schedule import bill_day
    with connect() as conn:
        days = {r[0]: bill_day(conn, r[0]) for r in conn.execute('SELECT id FROM companies')}
    for period in sorted({p for d in set(days.values()) for p in scheduled_invoice_periods(today, d)}):
        run_scheduled_invoices(period, {c for c, d in days.items() if period in scheduled_invoice_periods(today, d)})


def process_overdue_invoices(company_id=None):
    """Start and advance reminder tasks for unpaid invoices; legal steps remain staff controlled."""
    today=local_today()
    created=0
    with connect() as conn:
        companies=[company_id] if company_id else [r[0] for r in conn.execute('SELECT DISTINCT company_id FROM invoices WHERE due_date<?',(today.isoformat(),))]
    from .portal_access import notify_tenant
    from .email_delivery import queue_reminder
    for company in companies:
        with transaction() as conn:
            invoices=conn.execute('SELECT i.*,t.email tenant_email FROM invoices i JOIN contracts c ON c.id=i.contract_id JOIN tenants t ON t.id=c.tenant_id WHERE i.company_id=? AND i.due_date<? AND i.released_at IS NOT NULL',(company,today.isoformat())).fetchall()
            for inv in invoices:
                balance=invoice_balance(conn,inv['id'])
                case=conn.execute('SELECT * FROM arrears_cases WHERE invoice_id=?',(inv['id'],)).fetchone()
                if balance<=0:
                    if case and case['status'] in ('open','paused'):
                        conn.execute('UPDATE arrears_cases SET status="resolved",paused_until=NULL,updated_at=? WHERE id=?',(now(),case['id']))
                        insert(conn,'arrears_events',{'company_id':company,'case_id':case['id'],'step':'balance_cleared','occurred_on':today.isoformat(),'note':'Verified ledger balance is zero.','created_at':now()})
                    continue
                due=date.fromisoformat(inv['due_date'])
                age=(today-due).days
                if age<=GRACE_DAYS:   # a few days for the transfer to arrive before anything is sent
                    continue
                quiet=bool(inv['quiet']) if 'quiet' in inv.keys() else False   # released without telling the tenant: the office follows it, nothing goes to the tenant
                if not case:
                    case_id=insert(conn,'arrears_cases',{'company_id':company,'contract_id':inv['contract_id'],'invoice_id':inv['id'],'status':'open','created_at':now(),'updated_at':now()})
                    created+=1
                    active=conn.execute('SELECT 1 FROM portal_accounts a JOIN contract_people c ON c.tenant_id=a.tenant_id AND c.company_id=a.company_id WHERE c.contract_id=? AND a.enabled=1',(inv['contract_id'],)).fetchone()
                    if active and not quiet:
                        notify_tenant(conn,inv['contract_id'],'Rent payment reminder',f'Invoice {inv["number"]} still has an outstanding balance. Please pay using your agreed payment method, submit proof in Krein, or contact your property manager. Balance: {euros(balance)}.','payments')
                        insert(conn,'arrears_events',{'company_id':company,'case_id':case_id,'step':'friendly_reminder_sent','occurred_on':today.isoformat(),'note':'In-app reminder sent. External payment methods remain unchanged.','created_at':now()})
                    else:
                        task(conn,company,inv['contract_id'],f'Send friendly rent reminder for invoice {inv["number"]}',today.isoformat(),'Arrears','Finance team')
                    case=conn.execute('SELECT * FROM arrears_cases WHERE id=?',(case_id,)).fetchone()
                elif case['status']=='resolved':
                    conn.execute('UPDATE arrears_cases SET status="open",paused_until=NULL,updated_at=? WHERE id=?',(now(),case['id']))
                    insert(conn,'arrears_events',{'company_id':company,'case_id':case['id'],'step':'case_reopened','occurred_on':today.isoformat(),'note':'An unpaid balance returned after the case was resolved.','created_at':now()})
                    case=conn.execute('SELECT * FROM arrears_cases WHERE id=?',(case['id'],)).fetchone()
                if case['status']=='paused' and case['paused_until'] and case['paused_until']<=today.isoformat():
                    conn.execute('UPDATE arrears_cases SET status="open",paused_until=NULL,updated_at=? WHERE id=?',(now(),case['id']))
                    insert(conn,'arrears_events',{'company_id':company,'case_id':case['id'],'step':'follow_up_resumed','occurred_on':today.isoformat(),'note':'The 30-day support pause ended.','created_at':now()})
                elif case['status']=='paused':
                    continue
                if age < 8 and not quiet:
                    queue_reminder(conn, inv, 'overdue_friendly', inv['tenant_email'])
                if age >= 8 and not quiet:
                    queue_reminder(conn, inv, 'overdue_followup', inv['tenant_email'])
                task(conn,company,inv['contract_id'],f'Call tenant about overdue invoice {inv["number"]}',(due+timedelta(days=7)).isoformat(),'Arrears','Finance team')
                if age>=8 and not conn.execute('SELECT 1 FROM arrears_events WHERE case_id=? AND step="written_reminder_sent"',(case['id'],)).fetchone():
                    task(conn,company,inv['contract_id'],f'Send written arrears reminder for invoice {inv["number"]}',(due+timedelta(days=8)).isoformat(),'Arrears','Finance team')
                if age>=30 and not conn.execute('SELECT 1 FROM arrears_events WHERE case_id=? AND step="municipality_reported"',(case['id'],)).fetchone():
                    task(conn,company,inv['contract_id'],f'Check early-warning eligibility for invoice {inv["number"]}',(due+timedelta(days=30)).isoformat(),'Arrears','Property manager')
                if age>=90 and not conn.execute('SELECT 1 FROM arrears_events WHERE case_id=? AND step="court_review_decision"',(case['id'],)).fetchone():
                    task(conn,company,inv['contract_id'],f'Manager review: 90-day arrears for invoice {inv["number"]}',(due+timedelta(days=90)).isoformat(),'Arrears','Property manager')
                conn.execute('UPDATE arrears_cases SET updated_at=? WHERE id=?',(now(),case['id']))
    return created


async def monthly_billing_scheduler():
    while True:
        from .automation import run_all_companies
        from .website import purge_old_registrations
        from .agenda import send_deadline_reminders
        steps = [(end_finished_contracts, ()), (run_all_scheduled_invoices, ())] + [(process_overdue_invoices, ()), (run_all_companies, ()), (purge_expired_sessions, ()), (purge_old_registrations, ()), (send_deadline_reminders, ())]
        for step, args in steps:
            try:
                await asyncio.to_thread(step, *args)
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.exception('Scheduled step %s failed; remaining steps still run.', step.__name__)
        await asyncio.sleep(6 * 60 * 60)


async def email_delivery_loop():
    """Email goes out on its own short loop (every 2 minutes), so retries really happen after 5, 15, 60 and 180 minutes."""
    from .email_delivery import deliver_pending_emails
    while True:
        try:
            await asyncio.to_thread(deliver_pending_emails, 500)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception('Email delivery loop failed; it tries again in 2 minutes.')
        await asyncio.sleep(120)


async def bank_connection_loop():
    """The automatic bank connection (app/ponto.py) looks for new payments every KREIN_PONTO_SYNC_MINUTES; it does nothing until the keys are set."""
    from .ponto import settings, sync_all, sync_minutes
    await asyncio.sleep(90)   # let the server start first
    while True:
        try:
            if settings():
                await asyncio.to_thread(sync_all)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception('Bank connection loop failed; it tries again later.')
        await asyncio.sleep(sync_minutes() * 60)


async def mailbox_loop():
    """The company mailbox (app/mailbox.py) is read every KREIN_MAILBOX_MINUTES; it does nothing until KREIN_IMAP_HOST is set."""
    from .mailbox import check_all, minutes
    await asyncio.sleep(60)   # let the server start first
    while True:
        try:
            await asyncio.to_thread(check_all)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception('Mailbox loop failed; it tries again later.')
        await asyncio.sleep(minutes() * 60)


@app.get('/api/health')
def health():
    return {'status': 'ok', 'app': 'Krein', 'payment_mode': 'manual verification'}


@app.post('/api/login')
def login(data: dict, request: Request):
    email = text_field(data, 'email', maximum=254).lower()
    text_field(data, 'password', maximum=1024)
    password = data['password']   # as typed: a space can be part of a password
    ip = client_ip(request)
    attempt_key = hashlib.sha256((email + '|' + ip).encode()).hexdigest()
    ip_key = hashlib.sha256(('ip|' + ip).encode()).hexdigest()   # one address trying many accounts (password spraying)
    # the slow password check runs outside the write lock, so many people can sign in at the same moment
    with connect() as conn:
        attempt = conn.execute('SELECT * FROM login_attempts WHERE key=?', (attempt_key,)).fetchone()
        from_ip = conn.execute('SELECT * FROM login_attempts WHERE key=?', (ip_key,)).fetchone()
        user = conn.execute('SELECT * FROM users WHERE email=? AND active=1', (email,)).fetchone()
    from .ip_allowlist import check_sign_in   # allowed internet addresses: checked before the password is looked at
    with connect() as conn:
        check_sign_in(conn, request, request.headers.get('X-Krein-Portal', ''), user, email)
    now_ = time.time()
    if (attempt and attempt['attempts'] >= 8 and attempt['blocked_until'] > now_) or (from_ip and from_ip['attempts'] >= 30 and from_ip['blocked_until'] > now_):
        raise HTTPException(429, 'Too many attempts. Try again in 15 minutes.')
    valid = password_matches(password, user['password_hash']) if user else verify_password(password, 'pbkdf2:600000:' + 'a'*32 + ':' + '0'*64)
    rehashed = password_hash(password) if valid and needs_rehash(user['password_hash']) else None
    with transaction() as conn:
        attempt = conn.execute('SELECT * FROM login_attempts WHERE key=?', (attempt_key,)).fetchone()
        if not valid:
            for key in (attempt_key, ip_key):
                row = conn.execute('SELECT * FROM login_attempts WHERE key=?', (key,)).fetchone()
                attempts = row['attempts'] + 1 if row and row['blocked_until'] > time.time() else 1
                conn.execute('INSERT OR REPLACE INTO login_attempts VALUES(?,?,?)', (key, attempts, time.time()+900))
        else:
            conn.execute('DELETE FROM login_attempts WHERE key=?', (attempt_key,))
            if rehashed:
                conn.execute('UPDATE users SET password_hash=? WHERE id=?', (rehashed, user['id']))
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            conn.execute('INSERT INTO sessions(token_hash,user_id,expires_at,csrf,last_active) VALUES(?,?,?,?,?)', (token_hash(token), user['id'], expiry(), csrf, now()))
            audit(conn, user['id'], None, 'signed_in', 'user', user['id'], {})
    if not valid:
        raise HTTPException(401, 'Email or password is incorrect.')
    response = JSONResponse({'csrf': csrf, 'name': user['name']})
    portal = request.headers.get('X-Krein-Portal', '')
    # the developer has an own sign-in (/developer) and an own session; nobody else signs in there
    if (portal == 'developer') != bool(user['global_admin']) and portal in ('', 'developer'):
        with transaction() as conn:
            conn.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash(token),))
        raise HTTPException(403, 'This is a developer account: sign in at /developer.' if user['global_admin'] else 'This sign-in is for the developer only. Use the normal sign-in page.')
    # the tenant portal (linked from the public website) signs in tenants only: a staff or developer account is refused with
    # the same answer as a wrong password, so the public login reveals nothing about staff accounts
    if portal == 'tenant':
        with transaction() as conn:
            if not conn.execute('SELECT 1 FROM portal_accounts WHERE user_id=? AND enabled=1', (user['id'],)).fetchone():
                conn.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash(token),))
                raise HTTPException(401, 'Email or password is incorrect.')
    cookie = 'krein_' + request.headers.get('X-Krein-Portal', '') + '_session' if request.headers.get('X-Krein-Portal', '') in PORTALS else 'krein_session'
    response.set_cookie(cookie, token, httponly=True, samesite='strict', secure=os.environ.get('KREIN_SECURE_COOKIES') == '1', max_age=86400)
    return response


@app.get('/api/session/active')
def session_active(touch: int = 1, user=Depends(current_user)):
    """The page (static/idle.js) reports real activity: mouse, keys, touch. ?touch=0 only asks how long the session has left.
    A GET, so every portal can call it without its CSRF token; at worst another site could keep a session alive."""
    from .security import idle_left, idle_minutes
    last = user['last_active']
    if touch and (not last or idle_left(last) is None or idle_left(last) < idle_minutes() * 60 - 30):
        last = now()   # written at most every 30 seconds
        with transaction() as conn:
            conn.execute('UPDATE sessions SET last_active=? WHERE token_hash=?', (last, user['session_key']))
    left = idle_left(last)
    return {'idle_minutes': idle_minutes(), 'seconds_left': None if left is None else max(0, int(left))}


@app.post('/api/logout')
def logout(request: Request, user=Depends(current_user)):
    cookie = session_cookie(request)
    with transaction() as conn:
        conn.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash(request.cookies.get(cookie, '')),))
    response = JSONResponse({'ok': True})
    response.delete_cookie(cookie)
    return response


@app.get('/api/me')
def me(user=Depends(current_user)):
    with connect() as conn:
        companies = [dict(r) for r in conn.execute('SELECT c.*,m.role,(SELECT updated_at FROM company_logos l WHERE l.company_id=c.id) logo_version FROM companies c JOIN memberships m ON m.company_id=c.id WHERE m.user_id=? ORDER BY c.name', (user['id'],))]
        from .scope import landlord_scope
        companies = [c for c in companies if c['role'] != 'landlord' or landlord_scope(conn, user['id'], c['id']).properties]   # a landlord without a unit sees no company at all
        if user['global_admin']:
            mine = {c['id'] for c in companies}
            companies += [dict(r, role='admin', platform=True) for r in conn.execute('SELECT c.*,(SELECT updated_at FROM company_logos l WHERE l.company_id=c.id) logo_version FROM companies c ORDER BY c.name') if r['id'] not in mine]
            companies.sort(key=lambda c: c['name'])
        tenant_access = bool(conn.execute('SELECT 1 FROM portal_accounts WHERE user_id=? AND enabled=1', (user['id'],)).fetchone())
        contractor_access = bool(conn.execute('SELECT 1 FROM contractor_accounts WHERE user_id=? AND enabled=1', (user['id'],)).fetchone())
        owner_access = bool(conn.execute('SELECT 1 FROM owner_accounts WHERE user_id=? AND enabled=1', (user['id'],)).fetchone())
        from .access import off_map
        from .tenant_host import tenant_url   # the public tenant address, for links that go to tenants
        access_off = {} if user['global_admin'] else off_map(conn)   # what the Developer switched off per role (app/access.py)
    return {'id': user['id'], 'name': user['name'], 'email': user['email'], 'csrf': user['csrf'], 'global_admin': bool(user['global_admin']), 'developer': bool(user['global_admin']),
            'companies': companies, 'tenant_access': tenant_access, 'contractor_access': contractor_access, 'owner_access': owner_access, 'access_off': access_off, 'tenant_url': tenant_url()}


@app.get('/api/data')
def all_data(company_id: int, user=Depends(current_user)):
    with connect() as conn:
        role = authorize(conn, user, company_id, scoped=True)
        scope = getattr(conn, 'scope', None)
        landlord = role == 'landlord'
        if landlord:
            role = 'manager'   # built like a manager's view and then cut down to his own records (app/scope.py)
        result = {'role': role, 'today': local_today().isoformat(), 'late_from': late_cutoff()}
        operational = ['properties', 'tenants', 'contracts', 'repairs', 'tasks', 'communications', 'inspections']
        financial = ['rent_versions', 'deposit_events', 'cost_lines', 'settlements', 'rent_proposals', 'valuations', 'rules']
        if role == 'inspector':
            assigned = [r['property_id'] for r in conn.execute('SELECT property_id FROM inspector_assignments WHERE user_id=? AND company_id=?', (user['id'], company_id))]
            if not assigned:
                raise HTTPException(403, 'No properties have been assigned to your inspection account.')
            marks = ','.join('?' for _ in assigned)
            result['properties'] = [dict(r) for r in conn.execute(f'SELECT * FROM properties WHERE company_id=? AND id IN ({marks}) ORDER BY id DESC', (company_id, *assigned))]
            result['contracts'] = [dict(r) for r in conn.execute(f'SELECT * FROM contracts WHERE company_id=? AND property_id IN ({marks}) ORDER BY id DESC', (company_id, *assigned))]
            contract_ids = [r['id'] for r in result['contracts']]
            contract_marks = ','.join('?' for _ in contract_ids)
            tenant_ids = sorted({r['tenant_id'] for r in result['contracts']})
            result['tenants'] = [dict(r) for r in conn.execute(f'SELECT * FROM tenants WHERE company_id=? AND id IN ({",".join("?" for _ in tenant_ids) or "NULL"})', (company_id, *tenant_ids))]
            for table in ('repairs','inspections','tasks'):
                if contract_ids:
                    result[table] = [dict(r) for r in conn.execute(f'SELECT * FROM {table} WHERE company_id=? AND contract_id IN ({contract_marks}) ORDER BY id DESC', (company_id, *contract_ids))]
                else:
                    result[table] = []
            result['communications'] = []
            result['documents'] = [dict(r) for r in conn.execute(f'SELECT d.id,d.company_id,d.contract_id,d.property_id,d.case_id,d.folder_id,d.name,d.kind,d.mime,d.size,d.sha256,d.created_at,(SELECT COUNT(*) FROM shared_documents s WHERE s.document_id=d.id AND s.revoked=0) shared_count,(SELECT group_concat(s.contract_id) FROM shared_documents s WHERE s.document_id=d.id AND s.revoked=0) shared_contracts FROM documents d WHERE d.company_id=? AND d.contract_id IN ({contract_marks}) AND d.kind NOT IN ("payment proof","supplier invoice","deposit evidence","Inspection photo") ORDER BY d.id DESC', (company_id, *contract_ids))] if contract_ids else []
        from . import history
        since = history.cutoff()
        result['history_from'] = since
        for table in (operational if role != 'inspector' else []) + (financial if role in ('admin', 'manager', 'finance') else ['rent_versions', 'valuations'] if role == 'property' else []):
            if table in history.KEEP_OPEN:   # open items always, closed ones only within the history window
                result[table] = [dict(r) for r in conn.execute(f'SELECT * FROM {table} WHERE company_id=? AND {history.recent(table)} ORDER BY id DESC', (company_id, since))]
            else:
                result[table] = [dict(r) for r in conn.execute(f'SELECT * FROM {table} WHERE company_id=? ORDER BY id DESC', (company_id,))]
        if role != 'inspector':   # complexes and shared houses (app/buildings.py)
            result['buildings'] = [dict(r) for r in conn.execute('SELECT * FROM buildings WHERE company_id=? ORDER BY name', (company_id,))]
        if role in ('admin', 'manager', 'finance'):
            result['service_charge_groups'] = [dict(r) for r in conn.execute('''SELECT g.*, GROUP_CONCAT(p.id || ':' || p.name || ':' || printf('%.4f',u.share_percent), '|') AS units
                FROM service_charge_groups g JOIN service_charge_group_units u ON u.group_id=g.id JOIN properties p ON p.id=u.property_id
                WHERE g.company_id=? GROUP BY g.id ORDER BY g.id DESC''', (company_id,))]
        if role != 'inspector':   # the office's own document folders (app/doc_folders.py)
            result['document_folders'] = [dict(r) for r in conn.execute('SELECT id,property_id,name,created_at FROM document_folders WHERE company_id=? ORDER BY lower(name)', (company_id,))]
        if role != 'inspector':
            result['documents'] = [dict(r) for r in conn.execute('SELECT d.id,d.company_id,d.contract_id,d.property_id,d.building_id,d.case_id,d.folder_id,d.name,d.kind,d.mime,d.size,d.sha256,d.created_at,(SELECT COUNT(*) FROM shared_documents s WHERE s.document_id=d.id AND s.revoked=0) shared_count,(SELECT group_concat(s.contract_id) FROM shared_documents s WHERE s.document_id=d.id AND s.revoked=0) shared_contracts FROM documents d WHERE d.company_id=? AND (? IN ("admin","manager","finance") OR d.kind NOT IN ("payment proof","supplier invoice","deposit evidence")) AND d.kind<>"Inspection photo" AND ' + history.documents_filter() + ' ORDER BY d.id DESC', (company_id, role, since))]
        if role in ('admin','manager','finance'):
            result['arrears_cases']=[{**dict(r),'balance_cents':invoice_balance(conn,r['invoice_id'])} for r in conn.execute('SELECT a.*,i.number invoice_number,i.due_date,t.name tenant_name,p.name property_name FROM arrears_cases a JOIN invoices i ON i.id=a.invoice_id JOIN contracts c ON c.id=a.contract_id JOIN tenants t ON t.id=c.tenant_id JOIN properties p ON p.id=c.property_id WHERE a.company_id=? ORDER BY a.updated_at DESC',(company_id,))]
            result['arrears_events']=[dict(r) for r in conn.execute('SELECT e.*,u.name actor_name FROM arrears_events e LEFT JOIN users u ON u.id=e.created_by WHERE e.company_id=? ORDER BY e.id DESC',(company_id,))]
            from .email_delivery import pending_summary
            result['email_status']=pending_summary(conn,company_id)
            result['outbound_emails']=[dict(r) for r in conn.execute('SELECT id,invoice_id,kind,recipient,status,attempts,next_attempt_at,last_error,created_at,sent_at FROM outbound_email_jobs WHERE company_id=? ORDER BY id DESC LIMIT 200',(company_id,))]
        if role in ('admin', 'manager'):
            result['audit'] = [dict(r) for r in conn.execute('SELECT a.id,a.created_at,a.action,a.entity,a.entity_id,a.detail,a.hash,u.name user_name FROM audit a LEFT JOIN users u ON u.id=a.user_id WHERE a.company_id=? ORDER BY a.id DESC LIMIT 250', (company_id,))]
            result['staff'] = [dict(r) for r in conn.execute('SELECT u.id,u.name,u.email,m.role FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.company_id=?', (company_id,))]
        from .operations import staff_extras
        result.update(staff_extras(conn, user, company_id, role))
        if role != 'inspector':
            from .schedule import payment_schedule
            from .schedule import default_bill_day
            result['bill_day_default'] = default_bill_day()
            result['payment_schedules'] = [payment_schedule(conn, c) for c in result.get('contracts', []) if c['status'] in ('active', 'notice given')]
        if role in ('admin', 'manager', 'finance') and not landlord:   # manual payments (app/payment_history.py), for the tenants list
            result['payment_history'] = [dict(r) for r in conn.execute('SELECT id,tenant_id,period,due_cents,paid_cents,paid_on,method FROM payment_history WHERE company_id=?', (company_id,))]
        if role in ('admin', 'manager', 'finance'):
            from .paging import apply_window
            apply_window(conn, company_id, result, sorted(scope.contracts) if landlord else None)
        if landlord:
            from .scope import filter_payload
            result = filter_payload(conn, result, scope)
            result['role'] = 'landlord'
        if landlord or role == 'inspector':   # the internal note of a property is for the management team only
            for p in result.get('properties', []):
                for k in ('note', 'note_updated_at', 'note_updated_by'):
                    p.pop(k, None)
    from .portal_access import hide_id_papers
    if 'documents' in result:   # ID and income papers: admins and managers only (a landlord is built as a manager above)
        result['documents'] = hide_id_papers(result['documents'], 'landlord' if landlord else role)
    db.audit_view(user['id'], company_id, 'workspace', company_id, {'role': 'landlord' if landlord else role})
    return result


@app.post('/api/tenants/{tenant_id}/archive')
def archive_tenant(tenant_id: int, data: dict, user=Depends(current_user)):
    company_id = integer(data, 'company_id')
    with transaction() as conn:
        authorize(conn, user, company_id, OPERATIONS + ('landlord',))
        tenant = linked(conn, 'tenants', tenant_id, company_id)
        from .scope import require_own_tenant
        require_own_tenant(conn, tenant_id)
        today = local_today().isoformat()
        # a current OR future tenancy blocks removal (a future one would still be invoiced to a closed contact)
        if conn.execute("SELECT 1 FROM contracts c JOIN contract_people cp ON cp.contract_id=c.id WHERE c.company_id=? AND cp.tenant_id=? AND c.status IN ('active','notice given') AND (c.end_date IS NULL OR c.end_date>=?)", (company_id, tenant_id, today)).fetchone():
            raise HTTPException(409, 'This tenant has a current or upcoming tenancy. Record the tenancy end date before removing the contact.')
        owed = sum(invoice_balance(conn, r[0]) for r in conn.execute('SELECT i.id FROM invoices i JOIN contract_people c ON c.contract_id=i.contract_id WHERE c.tenant_id=? AND i.company_id=? AND i.released_at IS NOT NULL', (tenant_id, company_id)))
        if owed > 0:
            raise HTTPException(409, f'This tenant still owes {euros(owed)}. Settle or credit the open invoices before removing the contact.')
        if tenant['archived_at']:
            return {'archived': True}
        conn.execute('UPDATE tenants SET archived_at=? WHERE id=? AND company_id=?', (now(), tenant_id, company_id))
        conn.execute('UPDATE portal_accounts SET enabled=0 WHERE tenant_id=? AND company_id=?', (tenant_id, company_id))
        from .privacy import close_tenant_logins
        close_tenant_logins(conn, [r['user_id'] for r in conn.execute('SELECT user_id FROM portal_accounts WHERE tenant_id=? AND company_id=?', (tenant_id, company_id)).fetchall()])
        conn.execute("UPDATE account_invitations SET revoked=1,token=NULL WHERE kind='tenant' AND target_id=? AND company_id=? AND used_at IS NULL", (tenant_id, company_id))
        audit(conn, user['id'], company_id, 'archived', 'tenant', tenant_id, {'name': tenant['name']})
    return {'archived': True}


@app.post('/api/tenants/{tenant_id}/restore')
def restore_tenant(tenant_id: int, data: dict, user=Depends(current_user)):
    company_id = integer(data, 'company_id')
    with transaction() as conn:
        authorize(conn, user, company_id, OPERATIONS + ('landlord',))
        tenant = linked(conn, 'tenants', tenant_id, company_id)
        if not tenant['archived_at']:
            return {'archived': False}
        conn.execute('UPDATE tenants SET archived_at=NULL WHERE id=? AND company_id=?', (tenant_id, company_id))
        conn.execute('UPDATE portal_accounts SET enabled=1 WHERE tenant_id=? AND company_id=?', (tenant_id, company_id))
        audit(conn, user['id'], company_id, 'restored', 'tenant', tenant_id, {'name': tenant['name']})
    return {'archived': False}


@app.post('/api/companies')
def create_company(data: dict, user=Depends(current_user)):
    if not user['global_admin']:
        raise HTTPException(403, 'Only the system administrator can add companies.')
    with transaction() as conn:
        company_id = insert(conn, 'companies', {'name': text_field(data, 'name', maximum=120), 'kvk': str(data.get('kvk', ''))[:50], 'address': str(data.get('address', ''))[:500], 'payment_instructions': str(data.get('payment_instructions', ''))[:2000], 'created_at': now()})
        if data.get('add_me', True) is not False:
            conn.execute('INSERT INTO memberships VALUES(?,?,?)', (user['id'], company_id, 'admin'))
        audit(conn, user['id'], company_id, 'created', 'company', company_id, {'name': data['name']})
        result = {'id': company_id}
        admin_email = str(data.get('admin_email') or '').strip().lower()
        if admin_email:
            from .team import new_invite
            if '@' not in admin_email:
                raise HTTPException(422, 'Enter a valid email address for the first administrator.')
            result['invite'] = new_invite(conn, user, company_id, text_field(data, 'admin_name', maximum=120), admin_email, 'admin')
    return result


@app.post('/api/staff')
def create_staff(data: dict, user=Depends(current_user)):
    company_id = integer(data, 'company_id')
    with transaction() as conn:
        authorize(conn, user, company_id, ('admin',))
        email = text_field(data, 'email', maximum=254).lower()
        if '@' not in email:
            raise HTTPException(422, 'Enter a valid email address.')
        role = choice(data, 'role', ('admin', 'manager', 'finance', 'property', 'inspector'))
        if role == 'admin' and not user['global_admin']:
            raise HTTPException(403, 'Only the developer can create an administrator.')
        if conn.execute('SELECT id FROM users WHERE email=?', (email,)).fetchone():
            raise HTTPException(409, 'That account already exists. Company access must be assigned by a system administrator through the CLI.')
        password = text_field(data, 'password', maximum=128)
        if len(password) < 12:
            raise HTTPException(422, 'Use a password of at least 12 characters.')
        uid = insert(conn, 'users', {'name': text_field(data, 'name', maximum=120), 'email': email, 'password_hash': password_hash(password)})
        conn.execute('INSERT INTO memberships VALUES(?,?,?)', (uid, company_id, role))
        audit(conn, user['id'], company_id, 'created', 'staff', uid, {'email': email, 'role': role})
    return {'id': uid}


@app.post('/api/records/{kind}')
def create_record(kind: str, data: dict, user=Depends(current_user)):
    company_id = integer(data, 'company_id')
    with transaction() as conn:
        allowed_roles = ('inspector','property','finance','manager') if kind == 'inspections' else FINANCE if kind in ('cost_lines', 'rent_proposals', 'rules', 'valuations') else ('property', 'finance', 'manager') if kind in ('tasks', 'communications') else OPERATIONS
        if kind in ('tenants', 'contracts', 'repairs', 'tasks', 'communications', 'inspections'):   # a landlord does not add properties: his administrator assigns them to his portfolio
            allowed_roles = tuple(allowed_roles) + ('landlord',)
        role = authorize(conn, user, company_id, allowed_roles)
        scope = getattr(conn, 'scope', None) if role == 'landlord' else None
        values = {'company_id': company_id, 'created_at': now()}
        if kind == 'properties':
            values.update({k: text_field(data, k, maximum=200) for k in ('name', 'address', 'city')})
            values.update({'postcode': str(data.get('postcode', ''))[:20], 'kind': choice(data, 'kind', ('Apartment', 'House', 'Room', 'Parking', 'Storage'), 'Apartment'), 'energy_label': choice(data, 'energy_label', ('A++++','A+++','A++','A+','A','B','C','D','E','F','G','Unknown'), 'Unknown'), 'rooms': integer(data, 'rooms', 1), 'bag_id': str(data.get('bag_id', ''))[:40]})
            try:
                values['area'] = float(data.get('area', 0))
                if not 0 <= values['area'] <= 100000 or not 0 <= values['rooms'] <= 1000:
                    raise ValueError()
            except (ValueError, TypeError):
                raise HTTPException(422, 'Enter a valid area and room count.')
            if data.get('building_id') not in (None, '', 0, '0'):   # a new apartment or room in a complex or shared house (app/buildings.py)
                b = conn.execute('SELECT company_id FROM buildings WHERE id=?', (integer(data, 'building_id'),)).fetchone()
                if not b or b['company_id'] != company_id:
                    raise HTTPException(422, 'That complex or house belongs to another company.')
                values['building_id'] = integer(data, 'building_id')
        elif kind == 'tenants':
            values.update({'name': text_field(data, 'name', maximum=120), 'email': text_field(data, 'email', maximum=254), 'phone': str(data.get('phone', ''))[:50], 'language': choice(data, 'language', ('nl','en'), 'nl')})
            from .tenant_address import clean as postal_address
            values.update(postal_address(data))   # empty: post goes to the rented home
            if '@' not in values['email']:
                raise HTTPException(422, 'Enter a valid tenant email.')
            if scope is not None:   # a tenant a landlord adds is his own until a contract links the tenant to a property
                values['scope_owner_id'] = sorted(scope.owners)[0]
        elif kind == 'contracts':
            prop = linked(conn, 'properties', integer(data, 'property_id'), company_id)
            tenant = linked(conn, 'tenants', integer(data, 'tenant_id'), company_id)
            if tenant['archived_at']:
                raise HTTPException(409, 'This tenant was removed. Add the person again before making a contract.')
            from .tenant_address import check_contract_home
            check_contract_home(conn, tenant, prop, data)
            start, signed = date_field(data, 'start_date'), date_field(data, 'signed_on')
            end = date_field(data, 'end_date') if data.get('end_date') else None
            if signed > start:
                raise HTTPException(422, 'The signing date must be on or before the tenancy start date.')
            if end and end < start:
                raise HTTPException(422, 'End date must follow start date.')
            overlap = conn.execute('SELECT id FROM contracts WHERE property_id=? AND start_date<=? AND (end_date IS NULL OR end_date>=?)', (prop['id'], end or '9999-12-31', start)).fetchone()
            if overlap:
                raise HTTPException(409, 'This unit already has a contract during that period.')
            b, s = money(data, 'basic_rent'), money(data, 'service_charge', True)
            values.update({'property_id': prop['id'], 'tenant_id': tenant['id'], 'signed_on': signed, 'start_date': start, 'end_date': end, 'deposit_cents': money(data, 'deposit', True)})
            record_id = insert(conn, kind, values)
            insert(conn, 'rent_versions', {'company_id': company_id, 'contract_id': record_id, 'effective_from': start, 'basic_cents': b, 'service_cents': s, 'created_at': now(), 'created_by': user['id']})
            task(conn, company_id, record_id, 'Verify signed contract, WWS report and letting documents', start, 'Contract')
            task(conn, company_id, record_id, 'Complete move-in inspection', start, 'Inspection')
            audit(conn, user['id'], company_id, 'created', 'contracts', record_id, values)
            return {'id': record_id}
        elif kind == 'repairs':
            linked(conn, 'contracts', integer(data, 'contract_id'), company_id)
            reported = date_field(data, 'reported_on', local_today().isoformat())
            if reported > local_today().isoformat():
                raise HTTPException(422, 'A report cannot be dated in the future.')
            urgency_value = choice(data, 'urgency', ('Routine','Urgent','Emergency','Low'))
            stamped = sla.stamp(conn, company_id, urgency_value, reported)
            due = stamped['due_date']
            values.update({'contract_id': integer(data, 'contract_id'), 'title': text_field(data, 'title', maximum=180), 'category': choice(data, 'category', ('Plumbing','Heating','Electrical','Damp / mould','Appliance','General')), 'urgency': choice(data, 'urgency', ('Routine','Urgent','Emergency')), 'description': text_field(data, 'description'), 'reported_on': reported, 'written': 1 if data.get('written', True) else 0, 'due_date': due, 'response_due_at': stamped['response_due_at'], 'assigned_to': str(data.get('assigned_to',''))[:120]})
        elif kind == 'tasks':
            contract_id = integer(data, 'contract_id') if data.get('contract_id') else None
            if contract_id:
                linked(conn, 'contracts', contract_id, company_id)
            values.update({'contract_id': contract_id, 'title': text_field(data, 'title', maximum=200), 'due_date': date_field(data, 'due_date'), 'owner': text_field(data, 'owner', user['name'], 120), 'category': text_field(data, 'category', 'General', 80)})
        elif kind == 'communications':
            linked(conn, 'contracts', integer(data, 'contract_id'), company_id)
            values.update({'contract_id': integer(data, 'contract_id'), 'channel': choice(data, 'channel', ('Email','Phone','WhatsApp','Letter','Visit')), 'direction': choice(data, 'direction', ('Inbound','Outbound')), 'subject': text_field(data, 'subject', maximum=200), 'body': text_field(data, 'body'), 'status': choice(data, 'status', ('Recorded','Draft','Manually sent')), 'created_by': user['id']})
        elif kind == 'inspections':
            contract = linked(conn, 'contracts', integer(data, 'contract_id'), company_id)
            if role == 'inspector':
                from .security import authorize_property
                authorize_property(conn, user, company_id, contract['property_id'])
            doc_id = integer(data, 'document_id') if data.get('document_id') else None
            if doc_id:
                doc = linked(conn, 'documents', doc_id, company_id)
                # the report must be a file of this tenancy, or one the person uploaded themselves and did not link yet;
                # otherwise finalizing would share someone else's (or a company) document with this tenant
                if not (doc['contract_id'] == contract['id'] or (doc['contract_id'] is None and doc['created_by'] == user['id'])):
                    raise HTTPException(422, 'Attach a report of this tenancy, or one you uploaded yourself.')
                from .portal_access import PRIVATE_KINDS
                if doc['kind'].strip().casefold() in PRIVATE_KINDS:
                    raise HTTPException(422, 'This document category is private and cannot be an inspection report.')
            values.update({'contract_id': integer(data, 'contract_id'), 'kind': choice(data, 'kind', ('Move-in','Move-out','Periodic','Repair')), 'inspected_on': date_field(data, 'inspected_on'), 'findings': str(data.get('findings') or '').strip()[:5000], 'document_id': doc_id, 'created_by': user['id']})
        elif kind == 'valuations':
            linked(conn, 'properties', integer(data, 'property_id'), company_id)
            linked(conn, 'documents', integer(data, 'document_id'), company_id)
            try:
                points = float(data.get('points', 0))
                if not 0 < points <= 2000:
                    raise ValueError()
            except (TypeError, ValueError):
                raise HTTPException(422, 'Enter valid WWS points.')
            values.update({'property_id': integer(data, 'property_id'), 'points': points, 'max_rent_cents': money(data, 'max_rent'), 'reference_date': date_field(data, 'reference_date'), 'source': text_field(data, 'source'), 'document_id': integer(data, 'document_id'), 'created_by': user['id']})
        elif kind == 'cost_lines':
            raw_document_id = data.get('document_id')
            document_id = integer(data, 'document_id') if raw_document_id is not None and str(raw_document_id).strip() else None
            if document_id:
                linked(conn, 'documents', document_id, company_id)
            entry_method = choice(data, 'entry_method', ('invoice','manual'), 'manual')
            if entry_method == 'invoice' and not document_id:
                raise HTTPException(422, 'Attach the supplier invoice, or choose manual entry.')
            year = integer(data, 'year')
            if not 2000 <= year <= 2100:
                raise HTTPException(422, 'Year must be between 2000 and 2100.')
            group_id = integer(data, 'service_group_id') if data.get('service_group_id') else None
            if group_id:
                group = conn.execute('SELECT * FROM service_charge_groups WHERE id=? AND company_id=?', (group_id, company_id)).fetchone()
                if not group:
                    raise HTTPException(404, 'Building group not found.')
                members = conn.execute('SELECT property_id FROM service_charge_group_units WHERE group_id=? ORDER BY property_id', (group_id,)).fetchall()
                if not members:
                    raise HTTPException(422, 'Add units to this building group first.')
                property_id = members[0]['property_id']
                method = choice(data, 'allocation_method', ('equal','floor_area','fixed_percentage'))
                if conn.execute('SELECT id FROM settlements WHERE service_group_id=? AND year=?', (group_id, year)).fetchone():
                    raise HTTPException(409, 'A settlement already freezes this building group and year.')
            else:
                property_id = integer(data, 'property_id')
                linked(conn, 'properties', property_id, company_id)
                method = 'tenancy_days'
                if conn.execute('SELECT id FROM settlements WHERE property_id=? AND year=? AND service_group_id IS NULL', (property_id, year)).fetchone():
                    raise HTTPException(409, 'A settlement already freezes this property and year.')
            values.update({'property_id': property_id, 'service_group_id': group_id, 'allocation_method': method, 'year': year, 'category': text_field(data, 'category', maximum=120), 'supplier': text_field(data, 'supplier', maximum=120), 'amount_cents': money(data, 'amount'), 'document_id': document_id, 'entry_method':entry_method, 'created_by': user['id']})
        elif kind == 'rent_proposals':
            contract = linked(conn, 'contracts', integer(data, 'contract_id'), company_id)
            effective = date_field(data, 'effective_from')
            if effective <= local_today().isoformat() or (contract['end_date'] and effective > contract['end_date']):
                raise HTTPException(422, 'Choose a future date within the tenancy.')
            if conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period>=?', (contract['id'], effective[:7])).fetchone():
                raise HTTPException(409, 'Invoices already exist from this month on. To correct the rent, use Edit contract or rent on the contract.')
            values.update({'contract_id': contract['id'], 'effective_from': effective, 'basic_cents': money(data, 'basic_rent'), 'service_cents': money(data, 'service_charge', True), 'reason': text_field(data, 'reason'), 'source': text_field(data, 'source'), 'created_by': user['id']})
        elif kind == 'rules':
            values.update({'name': text_field(data, 'name', maximum=120), 'value': text_field(data, 'value', maximum=500), 'effective_from': date_field(data, 'effective_from'), 'source': text_field(data, 'source'), 'created_by': user['id']})
        else:
            raise HTTPException(404, 'Unknown record type.')
        record_id = insert(conn, kind, values)
        home = None
        if kind == 'tenants':   # the address is the rented home: link it, and add it to Properties when it is not there
            from .tenant_address import link_home
            home, made = link_home(conn, company_id, record_id, {**values, 'home_choice': data.get('home_choice')}, create=scope is None, allowed=None if scope is None else set(scope.properties))
            if made:
                audit(conn, user['id'], company_id, 'created', 'properties', home, {'from_tenant': record_id})
        if kind == 'tenants' and str(data.get('co_name') or '').strip():   # a partner / spouse who rents together with this tenant
            from .co_tenants import create_partner
            co_id = create_partner(conn, company_id, record_id, data, values)
            if home:
                conn.execute('UPDATE tenants SET home_property_id=? WHERE id=?', (home, co_id))
            audit(conn, user['id'], company_id, 'created', kind, co_id, {'co_of': record_id})
        if kind == 'repairs':
            task(conn, company_id, values['contract_id'], f'Review repair #{record_id}: {values["title"]}', (date.fromisoformat(reported)+timedelta(days=35)).isoformat() if values['written'] else reported, 'Repair', values['assigned_to'] or 'Property team')
            if values['urgency'] == 'Emergency':
                task(conn, company_id, values['contract_id'], f'Immediate response: repair #{record_id}', reported, 'Emergency', 'Property team')
        audit(conn, user['id'], company_id, 'created', kind, record_id, values)
        return {'id': record_id, **({'home_property_id': home} if kind == 'tenants' else {})}


PORTFOLIO_IMPORT_COLUMNS = ('property_name','address','city','postcode','kind','area','rooms','energy_label','bag_id','tenant_name','tenant_email','tenant_phone','tenant_language','postal_street','postal_number','postal_addition','postal_postcode','postal_city','postal_country','signed_on','start_date','end_date','basic_rent','service_charge','deposit')


async def _read_portfolio_import(file: UploadFile):
    raw = await file.read(5_000_001)
    if len(raw) > 5_000_000:
        raise HTTPException(413, 'Portfolio CSV files are limited to 5 MB.')
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        headers = {str(h or '').strip().lower() for h in (reader.fieldnames or [])}
        if not {'property_name','address','city'}.issubset(headers):
            raise ValueError('CSV must include property_name, address, and city columns. Download the template for all supported columns.')
        rows=[]
        for raw_row in reader:
            if raw_row.get(None):
                raise ValueError(f'CSV row {reader.line_num}: more values than the header. Check the commas and try again.')
            row={str(k).strip().lower():str(v or '').strip() for k,v in raw_row.items() if k is not None}
            if any(row.values()):
                rows.append(row)
        if not rows or len(rows) > 1000:
            raise ValueError('Include between 1 and 1,000 rows.')
        return rows
    except (UnicodeDecodeError, csv.Error, ValueError) as exc:
        raise HTTPException(422, str(exc))


def _apply_portfolio_import(conn, company_id, rows, user):
    authorize(conn, user, company_id, ('property','manager'))
    properties = {}
    tenants = {}
    counts = {'properties_created':0,'tenants_created':0,'contracts_created':0,'rows':len(rows)}
    for index, row in enumerate(rows, start=2):
        try:
            email=str(row.get('tenant_email','')).strip().lower()
            tenant_name=str(row.get('tenant_name','')).strip()
            name=str(row.get('property_name','')).strip()
            address=str(row.get('address','')).strip()
            city=str(row.get('city','')).strip()
            start_raw=str(row.get('start_date','')).strip()
            signed_raw=str(row.get('signed_on','')).strip()
            tenancy_values=any(str(row.get(k,'')).strip() for k in ('signed_on','start_date','end_date','basic_rent','service_charge','deposit'))
            if not name and not email:
                raise HTTPException(422,'Provide a property_name or tenant_email for each row.')
            prop=None
            if name:
                if not address or not city:
                    raise HTTPException(422,'address and city are required when property_name is provided.')
                pkey = name.casefold()
                prop = properties.get(pkey)
                if prop is None:
                    prop = conn.execute('SELECT * FROM properties WHERE company_id=? AND name=? COLLATE NOCASE',(company_id,name)).fetchone()
                    if prop:
                        if prop['address'].casefold()!=address.casefold() or prop['city'].casefold()!=city.casefold():
                            raise HTTPException(422, f'Property "{name}" already exists with a different address or city.')
                        prop = dict(prop)
                    else:
                        kind = choice({'kind':row.get('kind') or 'Apartment'},'kind',('Apartment','House','Room','Parking','Storage'))
                        try:
                            area=float(row.get('area') or 0); rooms=int(row.get('rooms') or 1)
                            if not 0<=area<=100000 or not 0<=rooms<=1000: raise ValueError()
                        except (ValueError,TypeError):
                            raise HTTPException(422,'area and rooms must be valid non-negative numbers.')
                        energy=choice({'energy_label':row.get('energy_label') or 'Unknown'},'energy_label',('Unknown','A++++','A+++','A++','A+','A','B','C','D','E','F','G'))
                        pid=insert(conn,'properties',{'company_id':company_id,'name':name,'address':address,'city':city,'postcode':str(row.get('postcode',''))[:20],'kind':kind,'rooms':rooms,'area':area,'energy_label':energy,'bag_id':str(row.get('bag_id',''))[:40],'created_at':now()})
                        prop=dict(conn.execute('SELECT * FROM properties WHERE id=?',(pid,)).fetchone())
                        counts['properties_created']+=1
                    properties[pkey]=prop
            if not email:
                if tenancy_values:
                    raise HTTPException(422,'tenant_email and tenant details are required for a tenancy row.')
                continue
            if '@' not in email or not tenant_name:
                raise HTTPException(422,'Provide a valid tenant_email and tenant_name.')
            tenant=tenants.get(email)
            if tenant is None:
                existing=conn.execute('SELECT * FROM tenants WHERE company_id=? AND email=? COLLATE NOCASE',(company_id,email)).fetchone()
                if existing:
                    if existing['name'].strip().casefold()!=tenant_name.casefold():
                        raise HTTPException(422,f'Tenant email {email} already exists with a different name.')
                    tenant=dict(existing)
                else:
                    language=choice({'tenant_language':row.get('tenant_language') or 'nl'},'tenant_language',('nl','en'))
                    from .tenant_address import clean as postal_address
                    try:
                        postal=postal_address(row,'postal_')
                    except HTTPException as err:
                        raise HTTPException(422,f'Postal address of {email}: {err.detail}')
                    tid=insert(conn,'tenants',{'company_id':company_id,'name':tenant_name,'email':email,'phone':str(row.get('tenant_phone',''))[:50],'language':language,'created_at':now(),**postal})
                    tenant=dict(conn.execute('SELECT * FROM tenants WHERE id=?',(tid,)).fetchone())
                    counts['tenants_created']+=1
                tenants[email]=tenant
            elif tenant['name'].strip().casefold()!=tenant_name.casefold():
                raise HTTPException(422,f'Tenant email {email} is used for two different names in this file.')

            if not start_raw:
                if tenancy_values:
                    raise HTTPException(422,'start_date is required when tenancy dates or rent are supplied.')
                continue
            if not prop:
                raise HTTPException(422,'property_name, address, and city are required for a contract row.')
            signed=date_field({'date':signed_raw},'date')
            start=date_field({'date':start_raw},'date')
            end=date_field({'date':row.get('end_date')},'date') if row.get('end_date') else None
            if signed>start: raise HTTPException(422,'signed_on must be on or before start_date.')
            if end and end<start: raise HTTPException(422,'end_date must be on or after start_date.')
            if conn.execute('SELECT id FROM contracts WHERE property_id=? AND start_date<=? AND (end_date IS NULL OR end_date>=?)',(prop['id'],end or '9999-12-31',start)).fetchone():
                raise HTTPException(409,'This property already has a contract during that period.')
            basic=money(row,'basic_rent')
            service=money({'service_charge':row.get('service_charge') or '0'},'service_charge',True)
            deposit=money({'deposit':row.get('deposit') or '0'},'deposit',True)
            cid=insert(conn,'contracts',{'company_id':company_id,'property_id':prop['id'],'tenant_id':tenant['id'],'signed_on':signed,'start_date':start,'end_date':end,'status':'active','deposit_cents':deposit,'created_at':now()})
            insert(conn,'rent_versions',{'company_id':company_id,'contract_id':cid,'effective_from':start,'basic_cents':basic,'service_cents':service,'created_at':now(),'created_by':user['id']})
            task(conn,company_id,cid,'Verify signed contract, WWS report and letting documents',start,'Contract')
            task(conn,company_id,cid,'Complete move-in inspection',start,'Inspection')
            counts['contracts_created']+=1
        except HTTPException as exc:
            raise HTTPException(exc.status_code,f'CSV row {index}: {exc.detail}')
    return counts


async def _portfolio_import(file, company_id, user, commit):
    rows=await _read_portfolio_import(file)
    conn=db.connect()
    try:
        conn.execute('BEGIN IMMEDIATE')
        counts=_apply_portfolio_import(conn,company_id,rows,user)
        if commit:
            audit(conn,user['id'],company_id,'portfolio_imported','portfolio',None,{k:v for k,v in counts.items() if k!='rows'})
            conn.commit()
        else:
            conn.rollback()
        return counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post('/api/portfolio/import/preview')
async def portfolio_import_preview(company_id:int=Form(...),file:UploadFile=File(...),user=Depends(current_user)):
    return await _portfolio_import(file,company_id,user,False)


@app.post('/api/portfolio/import')
async def portfolio_import(company_id:int=Form(...),file:UploadFile=File(...),user=Depends(current_user)):
    return await _portfolio_import(file,company_id,user,True)


@app.post('/api/service-charge-costs/import')
async def import_service_charge_costs(company_id: int = Form(...), file: UploadFile = File(...), user=Depends(current_user)):
    raw = await file.read(1_000_001)
    if len(raw) > 1_000_000:
        raise HTTPException(413, 'CSV imports are limited to 1 MB.')
    try:
        content = raw.decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(content))
        required = {'scope_type','scope_name','year','category','supplier','amount','allocation_method'}
        if not reader.fieldnames or not required.issubset({x.strip() for x in reader.fieldnames}):
            raise ValueError('CSV needs these columns: scope_type, scope_name, year, category, supplier, amount, allocation_method. document_name is optional.')
        rows = list(reader)
        if not rows or len(rows) > 500:
            raise ValueError('Include between 1 and 500 cost rows.')
    except (UnicodeDecodeError, csv.Error, ValueError) as exc:
        raise HTTPException(422, str(exc))
    created=[]
    with transaction() as conn:
        authorize(conn, user, company_id, FINANCE)
        for index, raw_row in enumerate(rows, start=2):
            row={str(k).strip():str(v or '').strip() for k,v in raw_row.items() if k is not None}
            kind=row.get('scope_type','').lower()
            name=row.get('scope_name','')
            if kind=='building':
                scope=conn.execute('SELECT * FROM service_charge_groups WHERE company_id=? AND name=? COLLATE NOCASE',(company_id,name)).fetchone()
                if not scope:
                    raise HTTPException(422,f'CSV row {index}: building group "{name}" was not found.')
                members=conn.execute('SELECT property_id FROM service_charge_group_units WHERE group_id=? ORDER BY property_id',(scope['id'],)).fetchall()
                if not members:
                    raise HTTPException(422,f'CSV row {index}: the building group has no units.')
                property_id=members[0]['property_id'];group_id=scope['id']
                try: method=choice(row,'allocation_method',('equal','floor_area','fixed_percentage'))
                except HTTPException: raise HTTPException(422,f'CSV row {index}: allocation_method must be equal, floor_area, or fixed_percentage for building costs.')
                frozen=conn.execute('SELECT 1 FROM settlements WHERE service_group_id=? AND year=?',(group_id,integer(row,'year'))).fetchone()
            elif kind=='unit':
                scope=conn.execute('SELECT * FROM properties WHERE company_id=? AND name=? COLLATE NOCASE',(company_id,name)).fetchone()
                if not scope:
                    raise HTTPException(422,f'CSV row {index}: unit "{name}" was not found.')
                property_id=scope['id'];group_id=None;method='tenancy_days'
                frozen=conn.execute('SELECT 1 FROM settlements WHERE property_id=? AND year=? AND service_group_id IS NULL',(property_id,integer(row,'year'))).fetchone()
            else:
                raise HTTPException(422,f'CSV row {index}: scope_type must be unit or building.')
            year=integer(row,'year')
            if not 2000<=year<=2100:
                raise HTTPException(422,f'CSV row {index}: year must be between 2000 and 2100.')
            if frozen:
                raise HTTPException(409,f'CSV row {index}: a settlement already freezes this scope and year.')
            doc_name=row.get('document_name','')
            doc=conn.execute('SELECT id FROM documents WHERE company_id=? AND name=? COLLATE NOCASE',(company_id,doc_name)).fetchone() if doc_name else None
            if doc_name and not doc:
                raise HTTPException(422,f'CSV row {index}: document "{doc_name}" was not found in Documents.')
            values={'company_id':company_id,'property_id':property_id,'service_group_id':group_id,'allocation_method':method,'entry_method':'import','year':year,'category':text_field(row,'category',maximum=120),'supplier':text_field(row,'supplier',maximum=120),'amount_cents':money(row,'amount'),'document_id':doc['id'] if doc else None,'created_by':user['id'],'created_at':now()}
            cost_id=insert(conn,'cost_lines',values);created.append(cost_id)
        audit(conn,user['id'],company_id,'imported','service_charge_costs',None,{'count':len(created),'file_name':(file.filename or '')[:160]})
    return {'imported':len(created),'ids':created}


@app.post('/api/invoices/run')
def invoice_run(data: dict, user=Depends(current_user)):
    company = integer(data, 'company_id')
    with transaction() as conn:
        authorize(conn, user, company, FINANCE + ('landlord',))
        scope = getattr(conn, 'scope', None)
        period = text_field(data, 'period', maximum=7)
        latest = local_today().replace(day=1)
        for _ in range(2):
            latest = (latest + timedelta(days=32)).replace(day=1)
        if period > latest.strftime('%Y-%m'):   # a typo such as 2036 would create invoices that can never be removed
            raise HTTPException(422, f'Invoices can be made up to {latest.strftime("%Y-%m")} (two months ahead). Check the month.')
        # pressed by hand: always drafts, to check and send (one tenancy when started from a tenant's file)
        only = scope.contracts if scope is not None else None
        if data.get('contract_id'):
            one = linked(conn, 'contracts', integer(data, 'contract_id'), company)['id']
            if only is not None and one not in only:
                raise HTTPException(404, 'Contract not found.')
            only = [one]
        count = issue_month(conn, company, period, user['id'], only, draft=True)
        why = None
        if not count:
            # say why nothing was created, so an empty run is not a mystery
            first = date.fromisoformat(period + '-01')
            last = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
            rows_ = [r for r in conn.execute('SELECT id,start_date,end_date,status FROM contracts WHERE company_id=?', (company,)).fetchall() if scope is None or r['id'] in scope.contracts]
            live = [r for r in rows_ if r['status'] in ('active', 'notice given')]
            covering = [r for r in live if r['start_date'] <= last.isoformat() and (not r['end_date'] or r['end_date'] >= first.isoformat())]
            done = [r for r in covering if conn.execute('SELECT 1 FROM invoices WHERE contract_id=? AND period=?', (r['id'], period)).fetchone()]
            later = [r for r in live if r['start_date'] > last.isoformat()]
            if not rows_:
                why = 'There are no tenancies yet.'
            elif done and len(done) == len(covering):
                why = 'Every tenancy active in this month already has its invoice.'
            elif later and not covering:
                why = f'No tenancy is active in {period}. The earliest one starts on {min(r["start_date"] for r in later)}. Pick a month on or after that date.'
            elif not covering:
                why = f'No tenancy is active in {period} (they have ended or have not been approved yet).'
    from .email_delivery import kick, pending_summary
    kick()   # the emails go out in the background; the button does not wait for the mail server
    with connect() as conn:
        delivery = pending_summary(conn, company)
    return {'created': count, 'email_delivery': delivery, 'why': why}


@app.post('/api/invoices/{invoice_id}/link')
def create_upload_link(invoice_id: int, user=Depends(current_user)):
    with transaction() as conn:
        inv = record(conn, 'invoices', invoice_id, user, FINANCE + ('landlord',))
        conn.execute('UPDATE upload_links SET revoked=1 WHERE invoice_id=?', (invoice_id,))
        token = secrets.token_urlsafe(32)
        conn.execute('INSERT INTO upload_links(invoice_id,token_hash,expires_at,created_by) VALUES(?,?,?,?)', (invoice_id, token_hash(token), expiry(30), user['id']))
        audit(conn, user['id'], inv['company_id'], 'link_created', 'invoice', invoice_id, {'expires_in_days': 30})
    return {'path': '/pay/' + token, 'expires_in_days': 30}


@app.post('/api/invoices/{invoice_id}/revoke-link')
def revoke_link(invoice_id: int, user=Depends(current_user)):
    with transaction() as conn:
        inv = record(conn, 'invoices', invoice_id, user, FINANCE + ('landlord',))
        conn.execute('UPDATE upload_links SET revoked=1 WHERE invoice_id=?', (invoice_id,))
        audit(conn, user['id'], inv['company_id'], 'link_revoked', 'invoice', invoice_id, {})
    return {'ok': True}


def public_invoice(conn, token):
    inv = conn.execute('SELECT i.* FROM upload_links l JOIN invoices i ON i.id=l.invoice_id WHERE l.token_hash=? AND l.revoked=0 AND l.expires_at>?', (token_hash(token), now())).fetchone()
    if not inv:
        raise HTTPException(404, 'This link has expired or was revoked. Contact your property manager for a new link.')
    return dict(inv)


@app.get('/api/public/{token}')
def public_details(token: str):
    with connect() as conn:
        inv = public_invoice(conn, token)
        snap = json.loads(inv['snapshot'])
        proofs = [dict(r) for r in conn.execute('SELECT amount_cents,paid_on,status,review_note,created_at FROM payment_proofs WHERE invoice_id=? ORDER BY id DESC', (inv['id'],))]
        return {'number': inv['number'], 'period': inv['period'], 'due_date': inv['due_date'], 'total_cents': inv['total_cents'], 'balance_cents': invoice_balance(conn, inv['id']), 'tenant_name': snap['tenant_name'], 'property': snap['address'], 'company': snap['company_name'], 'payment_instructions': snap['payment_instructions'], 'submissions': proofs}


MAX_FILE_MB = 10          # receipts, photos and the tenant's files
MAX_DOC_MB = 25           # documents the office uploads (scanned contracts can be large); stays under the host's 32 MB per request
MAX_PIXELS = 50_000_000   # a photo larger than 50 megapixels is refused (a 200 MP phone photo is very rare; a forged header is the usual cause)


def check_image(content, what='photo'):
    """Open the image header and refuse absurd sizes before anything decodes the pixels (protects PDFs and the server)."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(content)) as im:
            width, height = im.size
    except Image.DecompressionBombError:
        raise HTTPException(422, f'This {what} is too large in pixels. Use a normal phone photo or scan.')
    except Exception:
        raise HTTPException(422, f'This {what} could not be read. Take a new photo or save it as JPEG or PNG.')
    if width * height > MAX_PIXELS or width < 1 or height < 1:
        raise HTTPException(422, f'This {what} is too large in pixels ({width} x {height}). Use a normal phone photo or scan.')
    return width, height


async def read_upload(file, max_mb=MAX_FILE_MB):
    """A document or photo: PDF, JPEG, PNG or WebP, at most max_mb (10 MB, office documents 25 MB). The type is read from the file, not from its name."""
    content = await file.read(max_mb * 1024 * 1024 + 1)
    await file.close()
    if not content:
        raise HTTPException(422, 'The file is empty.')
    if len(content) > max_mb * 1024 * 1024:
        raise HTTPException(422, f'The file is larger than {max_mb} MB. Take a smaller photo or scan, or split the document.')
    if content.startswith(b'%PDF-'):
        mime, ext = 'application/pdf', '.pdf'
    elif content.startswith(b'\x89PNG\r\n\x1a\n'):
        mime, ext = 'image/png', '.png'
    elif content.startswith(b'\xff\xd8\xff'):
        mime, ext = 'image/jpeg', '.jpg'
    elif content[:4] == b'RIFF' and content[8:12] == b'WEBP':
        mime, ext = 'image/webp', '.webp'
    elif content[4:12] in (b'ftypheic', b'ftypheix', b'ftypmif1', b'ftyphevc'):
        raise HTTPException(422, 'This is an iPhone HEIC photo. Upload it from the phone itself (it is converted to JPEG automatically), or set the camera to "Most Compatible".')
    else:
        raise HTTPException(422, 'Only PDF, JPEG, PNG and WebP files are accepted.')
    if mime.startswith('image/'):
        check_image(content)
    filename = Path((file.filename or 'document').replace('\\', '/')).name[:180]
    return content, mime, ext, filename


async def read_video(file):
    """An MP4, MOV or WebM video up to KREIN_MAX_VIDEO_MB. The type is read from the file itself, not from its name."""
    limit = video_limit()
    content = await file.read(limit + 1)
    await file.close()
    if not content:
        raise HTTPException(422, 'The video is empty.')
    if len(content) > limit:
        raise HTTPException(422, f'The video is larger than {limit // (1024 * 1024)} MB. Record a shorter video or send it in parts.')
    if content[4:8] == b'ftyp':
        brand = content[8:12]
        mime, ext = ('video/quicktime', '.mov') if brand == b'qt  ' else ('video/mp4', '.mp4')
    elif content.startswith(b'\x1a\x45\xdf\xa3'):
        mime, ext = 'video/webm', '.webm'
    else:
        raise HTTPException(422, 'Upload the video as MP4, MOV or WebM (the usual format of a phone camera).')
    filename = Path((file.filename or 'video').replace('\\', '/')).name[:180]
    return content, mime, ext, filename


def save_document(conn, company, contract_id, user_id, kind, upload):
    content, mime, ext, filename = upload
    key = secrets.token_hex(24) + ext
    (db.DATA_DIR / 'uploads' / key).write_bytes(content)
    if hasattr(conn, 'pending_files'):
        conn.pending_files.append(db.DATA_DIR / 'uploads' / key)
    return insert(conn, 'documents', {'company_id': company, 'contract_id': contract_id, 'name': filename, 'kind': kind, 'mime': mime, 'size': len(content), 'sha256': hashlib.sha256(content).hexdigest(), 'file_key': key, 'created_by': user_id, 'created_at': now()})


@app.post('/api/documents')
async def upload_document(company_id: int = Form(...), kind: str = Form('General'), contract_id: str = Form(''), property_id: str = Form(''), folder_id: str = Form(''), file: UploadFile = File(...), user=Depends(current_user)):
    # Authorize before reading the attachment body into memory.
    with connect() as conn:
        role = authorize(conn, user, company_id, ('property', 'finance', 'manager', 'landlord'))
        from .portal_access import ID_ROLES, is_id_paper
        if is_id_paper(kind) and role not in ID_ROLES:
            raise HTTPException(403, 'ID and income papers are only for admins and managers.')
        cid = integer({'contract_id': contract_id}, 'contract_id') if contract_id else None
        if cid:
            contract = linked(conn, 'contracts', cid, company_id)
        pid = integer({'property_id': property_id}, 'property_id') if property_id else None
        if pid:
            linked(conn, 'properties', pid, company_id)
            if cid and contract['property_id'] != pid:
                raise HTTPException(422, 'This tenancy is not for the chosen home.')
    upload = await read_upload(file, MAX_DOC_MB)
    with transaction() as conn:
        doc_id = save_document(conn, company_id, cid, user['id'], kind[:80], upload)
        if pid:   # a document of the home itself: it stays with the home when tenants change
            conn.execute('UPDATE documents SET property_id=? WHERE id=?', (pid, doc_id))
        if folder_id:   # straight into one of the office's own folders
            from .doc_folders import put_in_folder
            put_in_folder(conn, company_id, folder_id, doc_id)
        audit(conn, user['id'], company_id, 'uploaded', 'document', doc_id, {'name': upload[3]})
    return {'id': doc_id}


@app.get('/api/documents/{document_id}/file')
def get_document(document_id: int, download: int = 0, user=Depends(current_user)):
    with connect() as conn:
        doc = record(conn, 'documents', document_id, user, ('inspector','property','finance','manager','landlord'))
        role = authorize(conn, user, doc['company_id'], ('inspector','property','finance','manager','landlord'))
        from .portal_access import ID_ROLES, is_id_paper
        if is_id_paper(doc) and role not in ID_ROLES:
            raise HTTPException(403, 'ID and income papers are only for admins and managers.')
        if role == 'property' and doc['kind'] in ('payment proof','supplier invoice','deposit evidence'):
            raise HTTPException(403, 'Financial document access is restricted.')
        if role == 'inspector' and doc['kind'] in ('payment proof','supplier invoice','deposit evidence','Contractor agreement'):
            raise HTTPException(403, 'This document is outside your inspection access.')
        if role == 'inspector' and doc['created_by'] != user['id'] and not conn.execute(
                'SELECT 1 FROM contracts c JOIN inspector_assignments a ON a.property_id=c.property_id AND a.company_id=c.company_id WHERE c.id=? AND a.user_id=?', (doc['contract_id'], user['id'])).fetchone():
            raise HTTPException(404, 'Record not found.')   # an inspector only opens files of the properties assigned to him
        if not doc['file_key']:
            raise HTTPException(404, 'This file was removed.')
    if download or not shown_photo(doc):   # the photos of a home and of a repair show as pictures every time the page opens
        with transaction() as conn:
            audit(conn, user['id'], doc['company_id'], 'downloaded' if download else 'viewed', 'document', document_id, {})
    return FileResponse(db.DATA_DIR / 'uploads' / doc['file_key'], media_type=doc['mime'], filename=doc['name'], content_disposition_type='attachment' if download else 'inline')


def shown_photo(doc):
    """A photo the screens show as a picture: viewing it is not written to the audit log each time (a download still is)."""
    return doc['kind'] == 'Home photo' or (doc['kind'] in ('Repair evidence', 'Repair completion') and str(doc['mime']).startswith('image/'))


async def read_photos(files):
    """Up to MAX_REPAIR_PHOTOS photos (JPEG, PNG or WebP) for a repair."""
    chosen = [f for f in (files or []) if f and f.filename]
    if not chosen:
        raise HTTPException(422, 'Choose at least one photo.')
    if len(chosen) > MAX_REPAIR_PHOTOS:
        raise HTTPException(422, f'Add at most {MAX_REPAIR_PHOTOS} photos at a time.')
    uploads = [await read_upload(f) for f in chosen]
    if any(not u[1].startswith('image/') for u in uploads):
        raise HTTPException(422, 'Only photos (JPEG, PNG or WebP) can be added here. Add a PDF as a note.')
    return uploads


DOCUMENT_LINKS = (('properties', 'energy_label_doc_id'), ('property_responsibilities', 'document_id'))
DOCUMENT_USED_IN = {'payment_proofs': 'a payment', 'deposit_events': 'a deposit', 'lease_offers': 'a signed contract', 'contract_signature_requests': 'a signed contract',
                    'cost_lines': 'a cost or invoice', 'property_costs': 'a cost or invoice', 'owner_expenses': 'a cost or invoice', 'inspections': 'an inspection', 'repairs': 'a repair',
                    'repair_updates': 'a repair', 'work_orders': 'a repair', 'maintenance_jobs': 'a repair', 'portal_messages': 'a message', 'utility_statements': 'a year-end settlement',
                    'published_statements': 'a year-end settlement', 'valuations': 'a valuation', 'contractors': 'a contractor agreement', 'contractor_offers': 'a contractor agreement',
                    'contractor_agreement_submissions': 'a contractor agreement', 'owner_documents': 'the documents shared with the owner', 'requests': 'a message'}


@app.delete('/api/documents/{document_id}')
def delete_document(document_id: int, user=Depends(current_user)):
    with transaction() as conn:
        doc = record(conn, 'documents', document_id, user, ('property', 'manager', 'landlord'))
        # Sharing is access metadata and is removed with the file. Evidence used by
        # financial, maintenance, inspection or compliance records stays immutable.
        references = []
        for table, column in db.tables_referencing(conn, 'documents'):
            if table in ('documents', 'shared_documents') or table in references or (table, column) in DOCUMENT_LINKS:
                continue
            if conn.execute(f'SELECT 1 FROM {table} WHERE {column}=? LIMIT 1', (document_id,)).fetchone():
                references.append(table)
        if references:
            where = next((DOCUMENT_USED_IN[t] for t in references if t in DOCUMENT_USED_IN), 'a saved record')
            raise HTTPException(409, f'This document cannot be removed: it is part of {where}. You can stop sharing it with the tenant.')
        # only a pointer to the file (the home's energy label certificate, the source of a responsibility): the record stays, without the file
        for table, column in DOCUMENT_LINKS:
            conn.execute(f'UPDATE {table} SET {column}=NULL WHERE {column}=?', (document_id,))
        conn.execute('DELETE FROM shared_documents WHERE document_id=?', (document_id,))
        conn.execute('DELETE FROM documents WHERE id=? AND company_id=?', (document_id, doc['company_id']))
        audit(conn, user['id'], doc['company_id'], 'deleted', 'document', document_id, {'name': doc['name'], 'sha256': doc['sha256']})
    (db.DATA_DIR / 'uploads' / doc['file_key']).unlink(missing_ok=True)
    return {'removed': True}


@app.post('/api/documents/{document_id}/share')
def share_document_with_tenant(document_id: int, data: dict, user=Depends(current_user)):
    with transaction() as conn:
        doc = record(conn, 'documents', document_id, user, ('property', 'manager', 'landlord'))
        if doc['kind'] in ('payment proof', 'supplier invoice', 'deposit evidence', 'Contractor agreement') or doc['kind'].strip().casefold() == 'tenant id & income':
            raise HTTPException(422, 'This document category cannot be shared with tenants.')
        contract_id = integer(data, 'contract_id')
        contract = linked(conn, 'contracts', contract_id, doc['company_id'])
        if doc['contract_id'] is not None and doc['contract_id'] != contract_id:
            raise HTTPException(422, 'This document is linked to a different tenancy.')
        from .portal_access import notify_tenant, share_document
        share_document(conn, doc['company_id'], contract_id, document_id, user['id'])
        notify_tenant(conn, contract_id, 'Document shared with you', f'{doc["name"]} is available in Documents.', 'documents')
        audit(conn, user['id'], doc['company_id'], 'shared', 'document', document_id, {'contract_id': contract_id})
    return {'shared': True}


@app.post('/api/documents/{document_id}/revoke-sharing')
def revoke_document_sharing(document_id: int, user=Depends(current_user)):
    with transaction() as conn:
        doc = record(conn, 'documents', document_id, user, ('property', 'manager', 'landlord'))
        links = conn.execute('SELECT contract_id FROM shared_documents WHERE document_id=? AND company_id=? AND revoked=0', (document_id, doc['company_id'])).fetchall()
        if not links:
            raise HTTPException(409, 'This document is not currently shared with a tenant.')
        conn.execute('UPDATE shared_documents SET revoked=1 WHERE document_id=? AND company_id=? AND revoked=0', (document_id, doc['company_id']))
        from .portal_access import notify_tenant
        for link in links:
            notify_tenant(conn, link['contract_id'], 'Document access updated', f'Tenant access to {doc["name"]} was removed.', 'documents')
        audit(conn, user['id'], doc['company_id'], 'sharing_revoked', 'document', document_id, {'contracts': [link['contract_id'] for link in links]})
    return {'revoked': len(links)}


def settled_flag(data):
    """Service costs settled at the end of the year (1: an advance, the default) or fixed in the rent (0: all-in, no settlement)."""
    return 0 if str(data.get('service_settled', '1')).strip().lower() in ('0', 'false', 'no', 'nee') else 1


@app.post('/api/contracts/manual')
def create_manually_signed_contract(data: dict, user=Depends(current_user)):
    """Record a tenancy after the parties have signed a PDF outside Krein."""
    company_id = integer(data, 'company_id')
    prop_id, tenant_id = integer(data, 'property_id'), integer(data, 'tenant_id')
    if data.get('confirm_signed') is not True:
        raise HTTPException(422, 'Confirm that both parties have signed the uploaded agreement.')
    signed_on, start = date_field(data, 'signed_on'), date_field(data, 'start_date')
    end = date_field(data, 'end_date') if data.get('end_date') else None
    if end and end < start:
        raise HTTPException(422, 'End date must be on or after the tenancy start date.')
    with transaction() as conn:
        authorize(conn, user, company_id, ('property', 'manager', 'landlord'))
        prop = linked(conn, 'properties', prop_id, company_id)
        tenant = linked(conn, 'tenants', tenant_id, company_id)
        doc = linked(conn, 'documents', integer(data, 'document_id'), company_id)
        if doc['kind'].casefold() != 'contract' or doc['mime'] != 'application/pdf':
            raise HTTPException(422, 'Upload the signed agreement as a Contract PDF first.')
        if doc['contract_id'] is not None:
            source = linked(conn, 'contracts', doc['contract_id'], company_id)
            if source['tenant_id'] != tenant_id:
                raise HTTPException(422, 'This signed PDF is linked to a different tenant.')
        overlapping = conn.execute('SELECT * FROM contracts WHERE property_id=? AND start_date<=? AND (end_date IS NULL OR end_date>=?)', (prop_id, end or '9999-12-31', start)).fetchone()
        if overlapping and overlapping['tenant_id'] == tenant_id and overlapping['status'] in ('active', 'notice given'):
            from .portal_access import notify_tenant, share_document
            share_document(conn, company_id, overlapping['id'], doc['id'], user['id'])
            notify_tenant(conn, overlapping['id'], 'Signed rental agreement available', 'Your signed rental agreement is available in Documents.', 'documents')
            audit(conn, user['id'], company_id, 'agreement_attached', 'contracts', overlapping['id'], {'document_id': doc['id'], 'signed_on': signed_on})
            return {'id': overlapping['id'], 'status': overlapping['status'], 'document_id': doc['id'], 'existing': True}
        if overlapping:
            raise HTTPException(409, 'This unit already has a tenancy during those dates.')
        from .tenant_address import check_contract_home
        check_contract_home(conn, tenant, prop, data)
        if signed_on > start:
            raise HTTPException(422, 'The signing date must be on or before the tenancy start date.')
        from .indexation import TYPES as CONTRACT_TYPES
        contract_id = insert(conn, 'contracts', {'company_id': company_id, 'property_id': prop_id, 'tenant_id': tenant_id, 'signed_on': signed_on, 'start_date': start, 'end_date': end, 'status': 'active', 'deposit_cents': money(data, 'deposit', True), 'created_at': now(), 'contract_type': data.get('contract_type') if data.get('contract_type') in CONTRACT_TYPES else '', 'service_settled': settled_flag(data)})
        insert(conn, 'rent_versions', {'company_id': company_id, 'contract_id': contract_id, 'effective_from': start, 'basic_cents': money(data, 'basic_rent'), 'service_cents': money(data, 'service_charge', True), 'created_at': now(), 'created_by': user['id']})
        from .portal_access import notify_tenant, share_document
        share_document(conn, company_id, contract_id, doc['id'], user['id'])
        task(conn, company_id, contract_id, 'Verify signed contract, WWS report and letting documents', start, 'Contract')
        task(conn, company_id, contract_id, 'Complete move-in inspection', start, 'Inspection')
        from .co_tenants import attach_co_tenants
        co = attach_co_tenants(conn, company_id, contract_id, data, tenant, user['id'])
        notify_tenant(conn, contract_id, 'Signed rental agreement available', 'Your signed rental agreement is available in Documents.', 'documents')
        audit(conn, user['id'], company_id, 'created', 'manually_signed_contract', contract_id, {'property_id': prop_id, 'tenant_id': tenant_id, 'document_id': doc['id'], 'signed_on': signed_on, 'co_tenants': co})
    return {'id': contract_id, 'status': 'active', 'document_id': doc['id']}


def submit_proof(conn, inv, data, upload, user_id):
    amount = money(data, 'amount')
    paid_on = date_field(data, 'paid_on')
    if paid_on > local_today().isoformat():
        raise HTTPException(422, 'Payment date cannot be in the future.')
    method = choice(data, 'method', ('Bank transfer', 'Mobile payment', 'Cash', 'Other'))
    reference = str(data.get('reference', '')).strip()[:150]
    balance = invoice_balance(conn, inv['id'])
    if amount > balance or balance <= 0:
        raise HTTPException(409, 'The submitted amount exceeds the outstanding balance. Contact finance about overpayments.')
    digest = hashlib.sha256(upload[0]).hexdigest()
    duplicate = conn.execute('SELECT p.id FROM payment_proofs p JOIN documents d ON d.id=p.document_id WHERE p.company_id=? AND p.status IN ("pending","approved") AND (d.sha256=? OR (?<>"" AND LOWER(p.reference)=LOWER(?)))', (inv['company_id'], digest, reference, reference)).fetchone()
    if duplicate:
        raise HTTPException(409, 'This receipt or transaction reference is already submitted. Contact finance if it covers several invoices.')
    pending = conn.execute('SELECT COUNT(*) FROM payment_proofs WHERE invoice_id=? AND status="pending"', (inv['id'],)).fetchone()[0]
    if pending >= 5:
        raise HTTPException(429, 'Please wait for finance to review your existing submissions.')
    doc_id = save_document(conn, inv['company_id'], inv['contract_id'], user_id, 'payment proof', upload)
    proof_id = insert(conn, 'payment_proofs', {'company_id': inv['company_id'], 'invoice_id': inv['id'], 'document_id': doc_id, 'amount_cents': amount, 'paid_on': paid_on, 'method': method, 'reference': reference, 'note': str(data.get('note', ''))[:2000], 'submitted_by': user_id, 'created_at': now()})
    audit(conn, user_id, inv['company_id'], 'submitted', 'payment_proof', proof_id, {'invoice_id': inv['id'], 'amount_cents': amount})
    return {'id': proof_id, 'status': 'pending'}


@app.post('/api/public/{token}/proof')
async def public_proof(token: str, amount: str = Form(...), paid_on: str = Form(...), method: str = Form(...), reference: str = Form(''), note: str = Form(''), file: UploadFile = File(...)):
    with connect() as conn:
        public_invoice(conn, token)
    upload = await read_upload(file)
    with transaction() as conn:
        inv = public_invoice(conn, token)
        return submit_proof(conn, inv, {'amount': amount, 'paid_on': paid_on, 'method': method, 'reference': reference, 'note': note}, upload, None)


@app.post('/api/invoices/{invoice_id}/proof')
async def staff_proof(invoice_id: int, amount: str = Form(...), paid_on: str = Form(...), method: str = Form(...), reference: str = Form(''), note: str = Form(''), file: UploadFile = File(...), user=Depends(current_user)):
    with connect() as conn:
        record(conn, 'invoices', invoice_id, user, FINANCE + ('landlord',))
    upload = await read_upload(file)
    with transaction() as conn:
        inv = record(conn, 'invoices', invoice_id, user, FINANCE + ('landlord',))
        return submit_proof(conn, inv, {'amount': amount, 'paid_on': paid_on, 'method': method, 'reference': reference, 'note': note}, upload, user['id'])


@app.post('/api/proofs/{proof_id}/review')
def review_proof(proof_id: int, data: dict, user=Depends(current_user)):
    decision = choice(data, 'decision', ('approved', 'rejected'))
    note = text_field(data, 'note', maximum=2000)
    with transaction() as conn:
        proof = record(conn, 'payment_proofs', proof_id, user, FINANCE + ('landlord',))
        if proof['status'] != 'pending':
            raise HTTPException(409, 'This submission has already been reviewed.')
        if proof['submitted_by'] == user['id']:
            raise HTTPException(403, 'A different staff member must review a staff-submitted payment.')
        if decision == 'approved':
            if data.get('receipt_confirmed') is not True:
                raise HTTPException(422, 'Confirm that the funds were actually received before approving.')
            inv = linked(conn, 'invoices', proof['invoice_id'], proof['company_id'])
            if proof['amount_cents'] > invoice_balance(conn, inv['id']):
                raise HTTPException(409, 'The balance has changed. This payment exceeds the remaining amount.')
            from .co_tenants import tenant_of_user
            insert(conn, 'ledger', {'company_id': proof['company_id'], 'contract_id': inv['contract_id'], 'invoice_id': inv['id'], 'proof_id': proof_id, 'kind': 'payment', 'amount_cents': -proof['amount_cents'], 'created_by': user['id'], 'created_at': now(), 'note': note,
                                    'payer_tenant_id': tenant_of_user(conn, proof['submitted_by'], inv['contract_id']) if proof['submitted_by'] else None})
        conn.execute('UPDATE payment_proofs SET status=?,reviewed_by=?,review_note=?,reviewed_at=? WHERE id=?', (decision, user['id'], note, now(), proof_id))
        audit(conn, user['id'], proof['company_id'], decision, 'payment_proof', proof_id, {'note': note, 'amount_cents': proof['amount_cents']})
        from .portal_access import notify_tenant
        contract_id = conn.execute('SELECT contract_id FROM invoices WHERE id=?', (proof['invoice_id'],)).fetchone()[0]
        if decision == 'approved':
            from .co_tenants import notify_payment, tenant_of_user
            notify_payment(conn, proof['invoice_id'], tenant_of_user(conn, proof['submitted_by'], contract_id) if proof['submitted_by'] else None, proof['amount_cents'], 'receipt checked' + (f': {note}' if note else ''))
        else:
            notify_tenant(conn, contract_id, 'Payment ' + decision, note, 'payments')
    return {'ok': True}


@app.post('/api/proofs/{proof_id}/reverse')
def reverse_payment(proof_id: int, data: dict, user=Depends(current_user)):
    note = text_field(data, 'note')
    with transaction() as conn:
        proof = record(conn, 'payment_proofs', proof_id, user, ('manager',))
        if proof['status'] != 'approved':
            raise HTTPException(409, 'Only an approved payment can be reversed.')
        posting = conn.execute('SELECT * FROM ledger WHERE proof_id=? AND kind="payment"', (proof_id,)).fetchone()
        insert(conn, 'ledger', {'company_id': proof['company_id'], 'contract_id': posting['contract_id'], 'invoice_id': posting['invoice_id'], 'kind': 'reversal', 'amount_cents': -posting['amount_cents'], 'reverses_id': posting['id'], 'created_by': user['id'], 'created_at': now(), 'note': note, 'payer_tenant_id': posting['payer_tenant_id']})
        conn.execute('UPDATE payment_proofs SET status="reversed" WHERE id=?', (proof_id,))
        audit(conn, user['id'], proof['company_id'], 'reversed', 'payment_proof', proof_id, {'note': note})
        from .portal_access import notify_tenant
        notify_tenant(conn, posting['contract_id'], 'Payment correction', note, 'payments')
    return {'ok': True}


@app.post('/api/tasks/{task_id}/status')
def task_status(task_id: int, data: dict, user=Depends(current_user)):
    status = choice(data, 'status', ('open', 'done'))
    with transaction() as conn:
        row = record(conn, 'tasks', task_id, user, ('property','finance','manager','landlord'))
        conn.execute('UPDATE tasks SET status=? WHERE id=?', (status, task_id))
        audit(conn, user['id'], row['company_id'], status, 'task', task_id, {})
    return {'ok': True}


@app.post('/api/repairs/{repair_id}/review')
def review_repair(repair_id: int, data: dict, user=Depends(current_user)):
    """A tenant's repair request: approve it (it becomes a repair, the deadlines start today) or decline it with a reason
    (the tenant sees the reason; the request is closed)."""
    decision = choice(data, 'decision', ('approve', 'decline'))
    note = str(data.get('note') or '').strip()[:2000]
    if decision == 'decline' and len(note) < 3:
        raise HTTPException(422, 'Tell the tenant why the request is declined.')
    with transaction() as conn:
        row = record(conn, 'repairs', repair_id, user, OPERATIONS + ('landlord',))
        if row['review'] != 'pending':
            raise HTTPException(409, 'This repair request has already been reviewed.')
        today = local_today().isoformat()
        from .portal_access import notify_tenant
        if decision == 'approve':
            urgency = choice(data, 'urgency', sla.PRIORITIES, row['urgency']) if data.get('urgency') else row['urgency']
            stamped = sla.stamp(conn, row['company_id'], urgency, today)
            conn.execute("UPDATE repairs SET status='received',review='approved',review_note=?,reviewed_by=?,reviewed_at=?,urgency=?,due_date=?,response_due_at=? WHERE id=?",
                         (note, user['id'], now(), urgency, stamped['due_date'], stamped['response_due_at'], repair_id))
            sla.mark_responded(conn, repair_id)
            task(conn, row['company_id'], row['contract_id'], f'Arrange approved repair #{repair_id}: {row["title"]}', today, 'Emergency' if urgency == 'Emergency' else 'Repair')
            task(conn, row['company_id'], row['contract_id'], f'Review day-35 repair #{repair_id}', (date.fromisoformat(row['reported_on']) + timedelta(days=35)).isoformat(), 'Repair')
            message = 'Repair request approved. We will arrange the repair.' + (' ' + note if note else '')
        else:
            conn.execute("UPDATE repairs SET status='closed',review='declined',review_note=?,reviewed_by=?,reviewed_at=?,completed_at=? WHERE id=?",
                         (note, user['id'], now(), now(), repair_id))
            sla.mark_responded(conn, repair_id)
            message = 'Repair request declined: ' + note
        conn.execute("UPDATE tasks SET status='done' WHERE contract_id=? AND status='open' AND title LIKE ?", (row['contract_id'], f'Approve or decline repair request #{repair_id}%'))
        insert(conn, 'repair_updates', {'company_id': row['company_id'], 'repair_id': repair_id, 'user_id': user['id'], 'message': message, 'tenant_visible': 1, 'created_at': now()})
        notify_tenant(conn, row['contract_id'], 'Repair request approved' if decision == 'approve' else 'Repair request declined', row['title'], 'repairs')
        audit(conn, user['id'], row['company_id'], 'approved' if decision == 'approve' else 'declined', 'repair', repair_id, {'note': note})
    return {'ok': True}


REPAIR_WORDS = {'waiting tenant': 'waiting for tenant', 'waiting contractor': 'waiting for contractor'}   # the stored status -> in a sentence


@app.post('/api/repairs/{repair_id}/status')
def repair_status(repair_id: int, data: dict, user=Depends(current_user)):
    status = choice(data, 'status', ('received','triaged','planned','in progress','waiting','waiting tenant','waiting contractor','done','closed','reopened'))
    question = text_field(data, 'tenant_message', maximum=2000) if status == 'waiting tenant' else ''   # what we need from the tenant: they read it in their portal
    with transaction() as conn:
        row = record(conn, 'repairs', repair_id, user, OPERATIONS + ('landlord',))
        if row['review'] == 'pending':
            raise HTTPException(409, 'Approve or decline this repair request first.')
        doc_id, note, extra, done_by, finished = None, None, [], '', None
        if status in ('done', 'closed'):
            doc_id = integer(data, 'document_id')
            linked(conn, 'documents', doc_id, row['company_id'])
            note = text_field(data, 'note')
            # the maintenance history: more photos of the finished work, who did it and the day it was finished
            extra = list(dict.fromkeys(int(x) for x in (data.get('extra_document_ids') or []) if str(x).isdigit() and int(x) != doc_id))
            if len(extra) > 9:
                raise HTTPException(422, 'Add at most 10 files of the finished work.')
            done_by = str(data.get('completed_by') or '').strip()[:120]
            finished = now()
            if data.get('finished_on'):
                day_done = date_field(data, 'finished_on')
                if day_done > local_today().isoformat():
                    raise HTTPException(422, 'The day the repair was finished cannot be in the future.')
                if day_done < str(row['reported_on'])[:10]:
                    raise HTTPException(422, 'The day the repair was finished cannot be before it was reported.')
                if day_done != local_today().isoformat():
                    finished = day_done + 'T12:00:00+00:00'
        conn.execute('UPDATE repairs SET status=?,completion_note=?,completion_document_id=?,completed_at=?,completed_by=? WHERE id=?', (status, note, doc_id, finished if doc_id else None, done_by, repair_id))
        appointment = None
        if 'appointment_at' in data:   # the repair board: the appointment made with the tenant or contractor (empty clears it)
            appointment = str(data.get('appointment_at') or '').strip()[:16]
            if appointment and not re.fullmatch(r'\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2})?', appointment):
                raise HTTPException(422, 'Give the appointment as a date, with a time if you know it.')
            appointment = appointment.replace(' ', 'T') or None
            conn.execute('UPDATE repairs SET appointment_at=? WHERE id=?', (appointment, repair_id))
        if 'assigned_to' in data:   # who goes there: a team member or a contractor, in plain words
            conn.execute('UPDATE repairs SET assigned_to=? WHERE id=?', (str(data.get('assigned_to') or '').strip()[:120], repair_id))
        if status != 'received':
            sla.mark_responded(conn, repair_id)
        audit(conn, user['id'], row['company_id'], 'status_changed', 'repair', repair_id, {'from': row['status'], 'to': status, 'note': note, **({'completed_by': done_by, 'completed_at': finished, 'files': 1 + len(extra)} if doc_id else {})})
        from .portal_access import notify_tenant, share_document
        insert(conn, 'repair_updates', {'company_id': row['company_id'], 'repair_id': repair_id, 'user_id': user['id'], 'message': 'Status: ' + REPAIR_WORDS.get(status, status) + ('. Appointment ' + appointment.replace('T', ' ') if appointment else '') + ('. ' + note if note else ''), 'document_id': doc_id, 'tenant_visible': 1, 'created_at': now()})
        if doc_id:
            document = linked(conn, 'documents', doc_id, row['company_id'])
            if document['contract_id'] and document['contract_id'] != row['contract_id']:
                raise HTTPException(422, 'Completion evidence belongs to another tenancy.')
            share_document(conn, row['company_id'], row['contract_id'], doc_id, user['id'])
        for extra_id in extra:   # the other photos or reports of the finished work: the tenant sees them on the repair too
            document = linked(conn, 'documents', extra_id, row['company_id'])
            if document['contract_id'] and document['contract_id'] != row['contract_id']:
                raise HTTPException(422, 'Completion evidence belongs to another tenancy.')
            share_document(conn, row['company_id'], row['contract_id'], extra_id, user['id'])
            insert(conn, 'repair_updates', {'company_id': row['company_id'], 'repair_id': repair_id, 'user_id': user['id'], 'message': 'Photo of the finished work', 'document_id': extra_id, 'tenant_visible': 1, 'created_at': now()})
        if question:
            insert(conn, 'repair_updates', {'company_id': row['company_id'], 'repair_id': repair_id, 'user_id': user['id'], 'message': question, 'tenant_visible': 1, 'created_at': now()})
        notify_tenant(conn, row['contract_id'], 'Repair status updated', row['title'] + ': ' + (question or REPAIR_WORDS.get(status, status)), 'repairs')
    return {'ok': True}


@app.post('/api/contracts/{contract_id}/end')
def end_contract(contract_id: int, data: dict, user=Depends(current_user)):
    end = date_field(data, 'end_date')
    reason = text_field(data, 'reason')
    with transaction() as conn:
        c = record(conn, 'contracts', contract_id, user, OPERATIONS + ('landlord',))
        if c['status'] == 'ended':
            raise HTTPException(409, 'This tenancy has already ended.')
        if end < c['start_date']:
            raise HTTPException(422, 'End date cannot precede the start date.')
        # the unit must be free from the day after the new end date: moving an end date over the next tenancy would bill the unit twice
        clash = conn.execute('SELECT c.start_date,t.name FROM contracts c JOIN tenants t ON t.id=c.tenant_id WHERE c.property_id=? AND c.id<>? AND c.status<>"ended" '
                             'AND c.start_date<=? AND (c.end_date IS NULL OR c.end_date>=?) ORDER BY c.start_date LIMIT 1', (c['property_id'], contract_id, end, c['start_date'])).fetchone()
        if clash:
            raise HTTPException(409, f'The unit is let to {clash["name"]} from {clash["start_date"]}. Choose an end date before that.')
        # invoices for days after the end date block it, unless those days were credited; an admin clears them here in one step
        from .contract_end import after_end, blockers, clear_invoices, paid_message
        items = after_end(conn, contract_id, end)
        blocked, again = blockers(items), None
        if blocked:
            first = blocked[0]
            if data.get('credit_invoices') is not True:
                raise HTTPException(409, f'Invoice {first["number"]} ({first["period"]}) covers days after this end date. Credit it first (Invoices > Manage > Credit note), or ask an admin to end the contract.')
            if authorize(conn, user, c['company_id'], OPERATIONS + ('landlord',)) != 'admin':
                raise HTTPException(403, 'Only an admin can credit these invoices while ending the contract.')
            if paid_message(items):
                raise HTTPException(409, paid_message(items))
            if data.get('credit_total') != sum(i['cents'] for i in items):
                raise HTTPException(409, 'The invoices changed in the meantime. Check the list again.')
        if items:
            again = clear_invoices(conn, user, c, end, items, reason)
        conn.execute('UPDATE contracts SET end_date=?,status=? WHERE id=?', (end, 'notice given', contract_id))
        if again:   # the draft of the last month, now only up to the end date
            issue_month(conn, c['company_id'], again, user['id'], only_contracts={contract_id}, draft=True)
        if end <= local_today().isoformat():
            conn.execute("UPDATE contracts SET status='ended' WHERE id=?", (contract_id,))
        task(conn, c['company_id'], contract_id, 'Complete move-out inspection', end, 'Inspection')
        task(conn, c['company_id'], contract_id, 'Review and return deposit', (date.fromisoformat(end)+timedelta(days=14)).isoformat(), 'Deposit', 'Finance team')
        task(conn, c['company_id'], contract_id, 'Prepare final annual service-charge statement', f'{int(end[:4])+1}-06-30', 'Service charges', 'Finance team')
        audit(conn, user['id'], c['company_id'], 'termination_recorded', 'contract', contract_id, {'end_date': end, 'reason': reason})
    return {'ok': True}


@app.post('/api/deposits')
def deposit_event(data: dict, user=Depends(current_user)):
    kind = choice(data, 'kind', ('received', 'deduction', 'refund'))
    amount = money(data, 'amount')
    reason = text_field(data, 'reason')
    with transaction() as conn:
        c = record(conn, 'contracts', integer(data, 'contract_id'), user, FINANCE + ('landlord',))
        doc_id = integer(data, 'document_id')
        linked(conn, 'documents', doc_id, c['company_id'])
        held = deposit_balance(conn, c['id'])
        if kind != 'received' and amount > held:
            raise HTTPException(409, 'The amount exceeds the deposit currently held.')
        if kind == 'received' and amount+held > c['deposit_cents']:
            raise HTTPException(409, 'The receipt exceeds the agreed deposit.')
        if kind == 'deduction':
            choice(data, 'deduction_type', ('Unpaid rent', 'Unpaid service charges', 'Tenant damage'))
            reason = data['deduction_type'] + ': ' + reason
        eid = insert(conn, 'deposit_events', {'company_id': c['company_id'], 'contract_id': c['id'], 'kind': kind, 'amount_cents': amount, 'status': 'approved' if kind == 'received' else 'pending', 'reason': reason, 'document_id': doc_id, 'created_by': user['id'], 'created_at': now()})
        if kind == 'deduction' and c['end_date']:
            due = (date.fromisoformat(c['end_date'])+timedelta(days=30)).isoformat()
            conn.execute('UPDATE tasks SET due_date=? WHERE contract_id=? AND category="Deposit" AND status="open"', (due, c['id']))
        audit(conn, user['id'], c['company_id'], 'recorded', 'deposit_event', eid, {'kind': kind, 'amount_cents': amount})
    return {'id': eid}


def deposit_balance(conn, contract_id):
    return conn.execute('SELECT COALESCE(SUM(CASE WHEN kind="received" THEN amount_cents ELSE -amount_cents END),0) FROM deposit_events WHERE contract_id=? AND status="approved"', (contract_id,)).fetchone()[0]


@app.post('/api/deposits/{event_id}/review')
def deposit_review(event_id: int, data: dict, user=Depends(current_user)):
    decision = choice(data, 'decision', ('approved','rejected'))
    note = text_field(data, 'note')
    with transaction() as conn:
        ev = record(conn, 'deposit_events', event_id, user, ('manager',))
        if ev['status'] != 'pending':
            raise HTTPException(409, 'This item has already been reviewed.')
        if ev['created_by'] == user['id']:
            raise HTTPException(403, 'A different person must approve a deposit deduction or refund.')
        if decision == 'approved' and ev['amount_cents'] > deposit_balance(conn, ev['contract_id']):
            raise HTTPException(409, 'Insufficient deposit balance.')
        if ev['kind'] == 'refund' and decision == 'approved' and data.get('receipt_confirmed') is not True:
            raise HTTPException(422, 'Confirm that the refund was paid externally.')
        if decision == 'approved' and ev['kind'] == 'deduction' and ev['reason'].startswith(('Unpaid rent', 'Unpaid service charges')):
            # the deposit pays the open rent: book it on the tenant's open invoices, oldest first, so reminders stop
            opens = [r for r in conn.execute('SELECT id,number FROM invoices WHERE contract_id=? AND released_at IS NOT NULL ORDER BY due_date,id', (ev['contract_id'],)).fetchall()
                     if invoice_balance(conn, r['id']) > 0]
            open_total = sum(invoice_balance(conn, r['id']) for r in opens)
            if ev['amount_cents'] > open_total:
                raise HTTPException(409, f'Only {euros(open_total)} rent is open for this tenancy. Lower the deduction to that amount (or record the rest as another kind of deduction).')
            left = ev['amount_cents']
            for r in opens:
                if left <= 0:
                    break
                part = min(left, invoice_balance(conn, r['id']))
                insert(conn, 'ledger', {'company_id': ev['company_id'], 'contract_id': ev['contract_id'], 'invoice_id': r['id'], 'kind': 'payment', 'amount_cents': -part,
                                        'created_by': user['id'], 'created_at': now(), 'note': f'Paid from the deposit (deposit deduction #{event_id})'})
                left -= part
            from .portal_access import notify_tenant
            notify_tenant(conn, ev['contract_id'], 'Deposit used for open rent', f'{euros(ev["amount_cents"])} of your deposit was used to pay open rent. {ev["reason"]}', 'payments')
        conn.execute('UPDATE deposit_events SET status=?,approved_by=? WHERE id=?', (decision, user['id'], event_id))
        audit(conn, user['id'], ev['company_id'], decision, 'deposit_event', event_id, {'note': note})
    return {'ok': True}


@app.post('/api/inspections/{inspection_id}/finalize')
def finalize_inspection(inspection_id: int, data: dict, user=Depends(current_user)):
    name = text_field(data, 'signature_name', maximum=200)
    with transaction() as conn:
        row = record(conn, 'inspections', inspection_id, user, ('inspector','property','finance','manager','landlord'))
        if row['status'] != 'draft':
            raise HTTPException(409, 'This inspection is already frozen.')
        if row.get('report'):   # the structured report: its PDF becomes the report document (app/inspection_report.py)
            from .inspection_report import finalize_report
            row['document_id'] = finalize_report(conn, row, user, {**data, 'signature_name': name})
        if not row['document_id']:
            raise HTTPException(422, 'Create an inspection with its signed report attached before finalizing.')
        conn.execute('UPDATE inspections SET status="final",signature_name=? WHERE id=?', (name, inspection_id))
        audit(conn, user['id'], row['company_id'], 'finalized', 'inspection', inspection_id, {'attested_by': name})
        from .portal_access import notify_tenant, share_document
        doc = linked(conn, 'documents', row['document_id'], row['company_id'])
        if doc['contract_id'] and doc['contract_id'] != row['contract_id']:
            raise HTTPException(422, 'The report belongs to another tenancy.')
        if doc['contract_id'] is None:   # the report becomes part of this tenancy's file
            conn.execute('UPDATE documents SET contract_id=? WHERE id=?', (row['contract_id'], doc['id']))
        share_document(conn, row['company_id'], row['contract_id'], row['document_id'], user['id'])
        notify_tenant(conn, row['contract_id'], 'Inspection report available', row['kind'] + ' inspection has been finalized.', 'documents')
    return {'ok': True}


@app.post('/api/rent-indexations/propose')
def propose_rent_indexation(data:dict,user=Depends(current_user)):
    company_id=integer(data,'company_id')
    contract_id=integer(data,'contract_id')
    effective=date_field(data,'effective_from')
    cpi=None
    if data.get('cpi_period'):
        with connect() as conn:
            authorize(conn,user,company_id,FINANCE)
        try:
            cpi=cpi_annual_rate(str(data['cpi_period']))
            percentage=Decimal(str(cpi['percentage']))
        except CBSDataError as exc:
            raise HTTPException(422,str(exc))
    else:
        try:
            percentage=Decimal(str(data.get('percentage','')))
        except (InvalidOperation,ValueError,TypeError):
            raise HTTPException(422,'Enter an indexation percentage between -50% and 100%.')
    if not percentage.is_finite() or percentage < -50 or percentage > 100:
        raise HTTPException(422,'Enter an indexation percentage between -50% and 100%.')
    with transaction() as conn:
        authorize(conn,user,company_id,FINANCE)
        contract=linked(conn,'contracts',contract_id,company_id)
        if effective<=local_today().isoformat() or (contract['end_date'] and effective>contract['end_date']):
            raise HTTPException(422,'Choose a future effective date within the tenancy.')
        current=conn.execute('SELECT * FROM rent_versions WHERE contract_id=? AND effective_from<=? ORDER BY effective_from DESC LIMIT 1',(contract_id,effective)).fetchone()
        if not current:
            raise HTTPException(409,'No rent version is in effect for this tenancy on the selected date.')
        if conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period>=?',(contract_id,effective[:7])).fetchone():
            raise HTTPException(409,'Invoices already exist from this month on. To correct the rent, use Edit contract or rent on the contract.')
        new_basic=int((Decimal(current['basic_cents'])*(Decimal(100)+percentage)/Decimal(100)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
        if new_basic<=0:
            raise HTTPException(422,'The calculated basic rent must remain above zero.')
        pct=f'{percentage.normalize():f}'
        note=text_field(data,'note',maximum=1000) if str(data.get('note','')).strip() else ''
        reason=f'Landlord-entered rent indexation: {pct}%'+(f' — {note}' if note else '')
        if cpi:
            reason=f'CBS CPI year-on-year for {cpi["period"]}: {pct}%'+(f' - {note}' if note else '')
            source=f'CBS StatLine table {cpi["table"]}; CPI all items index {cpi["index"]}; annual percentage change for {cpi["period"]}. Retrieved {local_today().isoformat()}. Contract formula and statutory limits require independent review. Source: {cpi["source_url"]}'
        else:
            source='Manually entered percentage; calculation is a proposal and has not been checked against statutory limits.'
        proposal_id=insert(conn,'rent_proposals',{'company_id':company_id,'contract_id':contract_id,'effective_from':effective,'basic_cents':new_basic,'service_cents':current['service_cents'],'reason':reason,'source':source,'created_by':user['id'],'created_at':now()})
        audit(conn,user['id'],company_id,'indexation_proposed','rent_proposal',proposal_id,{'contract_id':contract_id,'effective_from':effective,'percentage':pct,'old_basic_cents':current['basic_cents'],'new_basic_cents':new_basic,'cpi_period':cpi['period'] if cpi else None,'source':cpi['source_url'] if cpi else 'manual'})
    return {'id':proposal_id,'percentage':pct,'old_basic_cents':current['basic_cents'],'basic_cents':new_basic,'service_cents':current['service_cents'],'effective_from':effective,'status':'pending','cbs':cpi}


@app.get('/api/rent-indexations/cbs')
def lookup_cbs_cpi(company_id:int,period:str,user=Depends(current_user)):
    with connect() as conn:
        authorize(conn,user,company_id,FINANCE)
    try:
        return cpi_annual_rate(period)
    except CBSDataError as exc:
        raise HTTPException(422,str(exc))


@app.post('/api/rent-proposals/{proposal_id}/review')
def review_rent(proposal_id: int, data: dict, user=Depends(current_user)):
    decision = choice(data, 'decision', ('approved','rejected'))
    note = text_field(data, 'note')
    with transaction() as conn:
        p = record(conn, 'rent_proposals', proposal_id, user, ('manager',))
        role = authorize(conn, user, p['company_id'], ('manager',))
        if p['status'] != 'pending':
            raise HTTPException(409, 'This proposal has already been reviewed.')
        admin_self_review = p['created_by'] == user['id'] and role == 'admin'
        if p['created_by'] == user['id'] and not admin_self_review:
            raise HTTPException(403, 'A different person must approve a rent change.')
        if admin_self_review and decision == 'approved' and data.get('receipt_confirmed') is not True:
            raise HTTPException(422, 'An administrator approving their own proposal must attest that they checked the contract, legal limits and notice requirements.')
        if decision == 'approved':
            if data.get('receipt_confirmed') is not True:
                raise HTTPException(422, 'Confirm that the clause, legal limits, valuation and notice requirements were checked.')
            if p['effective_from'] <= local_today().isoformat():
                raise HTTPException(409, 'The proposed effective date has passed. Create a new proposal.')
            if conn.execute('SELECT id FROM invoices WHERE contract_id=? AND period>=?', (p['contract_id'], p['effective_from'][:7])).fetchone():
                raise HTTPException(409, 'Invoices already exist from this month on. To correct the rent, use Edit contract or rent on the contract.')
            insert(conn, 'rent_versions', {'company_id': p['company_id'], 'contract_id': p['contract_id'], 'effective_from': p['effective_from'], 'basic_cents': p['basic_cents'], 'service_cents': p['service_cents'], 'created_at': now(), 'created_by': user['id']})
        conn.execute('UPDATE rent_proposals SET status=?,approved_by=? WHERE id=?', (decision, user['id'], proposal_id))
        audit(conn, user['id'], p['company_id'], decision, 'rent_proposal', proposal_id, {'note': note, 'admin_self_review': admin_self_review})
    return {'ok': True}


@app.delete('/api/rent-proposals/{proposal_id}')
def remove_rejected_rent_proposal(proposal_id: int, user=Depends(current_user)):
    with transaction() as conn:
        proposal = record(conn, 'rent_proposals', proposal_id, user, ('manager','finance'))
        role = authorize(conn, user, proposal['company_id'], ('manager','finance'))
        if proposal['status'] != 'rejected':
            raise HTTPException(409, 'Only rejected rent proposals can be removed.')
        if role not in ('admin','manager') and proposal['created_by'] != user['id']:
            raise HTTPException(403, 'Only the proposal creator or a manager can remove this rejected proposal.')
        conn.execute('DELETE FROM rent_proposals WHERE id=?', (proposal_id,))
        audit(conn, user['id'], proposal['company_id'], 'removed', 'rent_proposal', proposal_id, {'previous_status':'rejected','reason':proposal['reason']})
    return {'ok':True}


@app.post('/api/service-charge-groups')
def create_service_charge_group(data: dict, user=Depends(current_user)):
    company_id = integer(data, 'company_id')
    name = text_field(data, 'name', maximum=120)
    raw_ids = data.get('property_ids')
    if not isinstance(raw_ids, list) or len(raw_ids) < 2:
        raise HTTPException(422, 'Select at least two units for a shared building group.')
    try:
        property_ids = list(dict.fromkeys(int(x) for x in raw_ids))
    except (ValueError, TypeError):
        raise HTTPException(422, 'Choose valid units.')
    if len(property_ids) < 2:
        raise HTTPException(422, 'Select at least two different units.')
    raw_shares = data.get('shares') or {}
    if not isinstance(raw_shares, dict):
        raise HTTPException(422, 'Agreed shares must be supplied as unit percentages.')
    with transaction() as conn:
        authorize(conn, user, company_id, FINANCE)
        marks = ','.join('?' for _ in property_ids)
        members = conn.execute(f'SELECT id FROM properties WHERE company_id=? AND id IN ({marks})', (company_id, *property_ids)).fetchall()
        if len(members) != len(property_ids):
            raise HTTPException(422, 'All selected units must belong to this portfolio.')
        gid = insert(conn, 'service_charge_groups', {'company_id': company_id, 'name': name, 'created_by': user['id'], 'created_at': now()})
        for pid in property_ids:
            try:
                share = float(raw_shares.get(str(pid), 0) or 0)
                if not 0 <= share <= 100:
                    raise ValueError()
            except (ValueError, TypeError):
                raise HTTPException(422, 'Each agreed share must be from 0 to 100%.')
            conn.execute('INSERT INTO service_charge_group_units(group_id,property_id,share_percent) VALUES(?,?,?)', (gid, pid, share))
        audit(conn, user['id'], company_id, 'created', 'service_charge_group', gid, {'name': name, 'property_ids': property_ids})
    return {'id': gid}


@app.post('/api/settlements')
def create_settlement(data: dict, user=Depends(current_user)):
    year = integer(data, 'year')
    if not 2000 <= year < local_today().year:
        raise HTTPException(422, 'Choose a completed calendar year.')
    with transaction() as conn:
        group_id = integer(data, 'service_group_id') if data.get('service_group_id') else None
        if group_id:
            group = conn.execute('SELECT * FROM service_charge_groups WHERE id=?', (group_id,)).fetchone()
            if not group:
                raise HTTPException(404, 'Building group not found.')
            authorize(conn, user, group['company_id'], FINANCE)
            prop = conn.execute('SELECT p.* FROM properties p JOIN service_charge_group_units u ON u.property_id=p.id WHERE u.group_id=? ORDER BY p.id LIMIT 1', (group_id,)).fetchone()
            members = conn.execute('SELECT p.*,u.share_percent FROM properties p JOIN service_charge_group_units u ON u.property_id=p.id WHERE u.group_id=? ORDER BY p.id', (group_id,)).fetchall()
            costs = [dict(r) for r in conn.execute('SELECT * FROM cost_lines WHERE service_group_id=? AND year=?', (group_id, year))]
            if conn.execute('SELECT id FROM settlements WHERE service_group_id=? AND year=?', (group_id, year)).fetchone():
                raise HTTPException(409, 'A settlement already exists for this building group and year.')
        else:
            prop = record(conn, 'properties', integer(data, 'property_id'), user, FINANCE)
            members = [prop]
            costs = [dict(r) for r in conn.execute('SELECT * FROM cost_lines WHERE property_id=? AND service_group_id IS NULL AND year=?', (prop['id'], year))]
            if conn.execute('SELECT id FROM settlements WHERE property_id=? AND year=? AND service_group_id IS NULL', (prop['id'], year)).fetchone():
                raise HTTPException(409, 'A settlement already exists for this property and year.')
        if not costs:
            raise HTTPException(422, 'Add invoice-backed costs for this property or building group and year first.')
        days_year = 366 if calendar.isleap(year) else 365
        property_ids = [m['id'] for m in members]
        marks = ','.join('?' for _ in property_ids)
        contracts = conn.execute(f'''SELECT c.*,t.name FROM contracts c JOIN tenants t ON t.id=c.tenant_id
            WHERE c.property_id IN ({marks}) AND c.start_date<=? AND (c.end_date IS NULL OR c.end_date>=?) ORDER BY c.id''', (*property_ids, f'{year}-12-31', f'{year}-01-01')).fetchall()
        fixed = [{'contract_id': c['id'], 'tenant': c['name']} for c in contracts if not c['service_settled']]
        contracts = [c for c in contracts if c['service_settled']]   # service costs fixed in the rent (all-in): no settlement, their share stays with the landlord
        days_by_contract = {}
        for c in contracts:
            start = max(date(year,1,1), date.fromisoformat(c['start_date']))
            end = min(date(year,12,31), date.fromisoformat(c['end_date'])) if c['end_date'] else date(year,12,31)
            days_by_contract[c['id']] = {'contract': c, 'days': (end-start).days+1}
        lines_by_id = {}
        for c in contracts:
            lines_by_id[c['id']] = {'contract_id':c['id'],'tenant':c['name'],'property_id':c['property_id'],'days':days_by_contract[c['id']]['days'],'allocated_cents':0,'advance_cents':0,'result_cents':0,'costs':[]}
        total = sum(c['amount_cents'] for c in costs)
        for cost in costs:
            scope_members = members if cost.get('service_group_id') else [m for m in members if m['id']==cost['property_id']]
            method = cost.get('allocation_method') or 'tenancy_days'
            if method == 'equal':
                weights = {m['id']: Decimal(1)/Decimal(len(scope_members)) for m in scope_members}
            elif method == 'floor_area':
                area_total = sum(Decimal(str(m['area'])) for m in scope_members)
                if area_total <= 0 or any(Decimal(str(m['area'])) <= 0 for m in scope_members):
                    raise HTTPException(422, 'Enter a positive floor area for every unit in the group before using floor-area allocation.')
                weights = {m['id']:Decimal(str(m['area']))/area_total for m in scope_members}
            elif method == 'fixed_percentage':
                percentages = {m['id']:Decimal(str(m['share_percent'])) for m in scope_members}
                if sum(percentages.values()) != Decimal(100) or any(v < 0 for v in percentages.values()):
                    raise HTTPException(422, 'Agreed unit percentages must add up to exactly 100% before drafting the settlement.')
                weights = {pid:share/Decimal(100) for pid,share in percentages.items()}
            else:
                weights = {m['id']:Decimal(1) for m in scope_members}
            for pid, weight in weights.items():
                unit_contracts = [v for v in days_by_contract.values() if v['contract']['property_id']==pid]
                for item in unit_contracts:
                    c = item['contract']; occupied = item['days']
                    share = int((Decimal(cost['amount_cents'])*weight*Decimal(occupied)/Decimal(days_year)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                    if c['id'] not in lines_by_id:
                        continue
                    detail={'cost_id':cost['id'],'category':cost['category'],'supplier':cost['supplier'],'amount_cents':cost['amount_cents'],'allocated_cents':share,'allocation_method':method,'unit_weight':float(weight),'occupied_days':occupied,'year_days':days_year}
                    lines_by_id[c['id']]['costs'].append(detail)
                    lines_by_id[c['id']]['allocated_cents']+=share
        lines = list(lines_by_id.values())
        for line in lines:
            c = next(x for x in contracts if x['id']==line['contract_id'])
            invoices = conn.execute('SELECT * FROM invoices WHERE contract_id=? AND period LIKE ?', (c['id'], f'{year}-%')).fetchall()
            # Only verified payments contribute to paid advances, proportionally across invoice components.
            advances = 0
            for inv in invoices:
                paid = -conn.execute('SELECT COALESCE(SUM(amount_cents),0) FROM ledger WHERE invoice_id=? AND kind IN ("payment","reversal")',(inv['id'],)).fetchone()[0]
                advances += int((Decimal(paid)*inv['service_cents']/inv['total_cents']).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            line['advance_cents']=advances
            line['result_cents']=line['allocated_cents']-advances
        if not lines:
            raise HTTPException(422, 'No tenancies with service costs to settle overlap this year (tenancies with fixed service costs are not settled).' if fixed else 'No tenancies overlap this year.')
        group_name = group['name'] if group_id else None
        method_names={'equal':'equally by unit','floor_area':'by floor area','fixed_percentage':'by agreed percentages','tenancy_days':'single-unit cost prorated by occupancy days'}
        method_summary=', '.join(f'{c["category"]}: {method_names.get(c.get("allocation_method"),"occupancy days")}' for c in costs)
        snapshot = {'property': group_name or prop['name'], 'service_group_id':group_id,'year': year, 'method': f'{method_summary}. Unit shares are prorated by occupancy days; vacancy share stays with the landlord. Paid advances allocated proportionally.', 'costs': costs, 'lines': lines, 'total_cents': total, 'landlord_share_cents': total-sum(x['allocated_cents'] for x in lines), 'fixed_service': fixed}
        sid = insert(conn, 'settlements', {'company_id': prop['company_id'], 'property_id': prop['id'], 'service_group_id':group_id, 'year': year, 'snapshot': json.dumps(snapshot), 'created_by': user['id'], 'created_at': now()})
        audit(conn, user['id'], prop['company_id'], 'drafted', 'settlement', sid, {'year': year,'service_group_id':group_id})
    return {'id': sid}


@app.post('/api/settlements/{settlement_id}/approve')
def approve_settlement(settlement_id: int, data: dict, user=Depends(current_user)):
    note = text_field(data, 'note')
    with transaction() as conn:
        s = record(conn, 'settlements', settlement_id, user, ('manager', 'admin'))
        if s['status'] != 'draft':
            raise HTTPException(409, 'The settlement has already been approved.')
        approver_role = authorize(conn, user, s['company_id'], ('manager', 'admin'))
        if s['created_by'] == user['id'] and approver_role != 'admin':
            raise HTTPException(403, 'A different person must approve this settlement.')
        if data.get('receipt_confirmed') is not True:
            raise HTTPException(422, 'Confirm the cost eligibility, allocation and advance payments have been independently verified.')
        conn.execute('UPDATE settlements SET status="approved",approved_by=? WHERE id=?', (user['id'], settlement_id))
        for line in json.loads(s['snapshot'])['lines']:
            insert(conn, 'ledger', {'company_id': s['company_id'], 'contract_id': line['contract_id'], 'kind': 'service_settlement', 'amount_cents': line['result_cents'], 'created_by': user['id'], 'created_at': now(), 'note': f'Settlement #{settlement_id}, {s["year"]}'})
            task(conn, s['company_id'], line['contract_id'], f'Deliver service-charge statement #{settlement_id} and settle balance', f'{s["year"]+1}-06-30', 'Service charges', 'Finance team')
        audit(conn, user['id'], s['company_id'], 'approved', 'settlement', settlement_id, {'note': note})
    return {'ok': True}


@app.post('/api/arrears/run')
def arrears_run(data: dict, user=Depends(current_user)):
    company = integer(data, 'company_id')
    with connect() as conn:
        authorize(conn, user, company, FINANCE)
    count=process_overdue_invoices(company)
    from .email_delivery import kick
    kick()
    with transaction() as conn:
        audit(conn, user['id'], company, 'arrears_processed', 'arrears', None, {'cases_created': count})
    return {'created': count}


@app.post('/api/email-reminders/{job_id}/retry')
def retry_email_reminder(job_id: int, user=Depends(current_user)):
    with transaction() as conn:
        job = record(conn, 'outbound_email_jobs', job_id, user, FINANCE + ('landlord',))
        company_id = job['company_id']
        authorize(conn, user, company_id, FINANCE)
        if job['status'] != 'failed':
            raise HTTPException(409, 'Only failed emails can be retried.')
        conn.execute('UPDATE outbound_email_jobs SET status="queued",attempts=0,next_attempt_at=?,last_error=NULL WHERE id=?', (now(), job_id))
        audit(conn, user['id'], company_id, 'retry_queued', 'invoice_email', job_id, {'invoice_id': job['invoice_id'], 'kind': job['kind']})
    from .email_delivery import kick
    kick()
    return {'ok': True, 'result': {'queued': 1}}


@app.post('/api/arrears/cases/{case_id}/step')
def arrears_case_step(case_id:int,data:dict,user=Depends(current_user)):
    step=choice(data,'step',('personal_contact_attempted','debt_help_info_given','written_reminder_sent','municipality_consent_offered','tenant_objected','municipality_reported','debt_help_accepted','fourteen_day_letter_sent','court_review_decision','bailiff_handover'))
    occurred_on=date_field(data,'occurred_on',local_today().isoformat())
    if occurred_on>local_today().isoformat():
        raise HTTPException(422,'An arrears step cannot be dated in the future.')
    note=str(data.get('note','')).strip()[:2000]
    received_on=None
    if step=='fourteen_day_letter_sent':
        received_on=date_field(data,'received_on')
        if received_on>local_today().isoformat() or data.get('legal_template_confirmed') is not True:
            raise HTTPException(422,'Confirm the legally reviewed letter was sent and enter its actual receipt date.')
        if received_on<occurred_on:
            raise HTTPException(422,'The tenant cannot have received the letter before it was sent.')
    if step=='municipality_reported' and (data.get('municipality_process_confirmed') is not True or data.get('municipality_consent_confirmed') is not True):
        raise HTTPException(422,'Confirm the municipality reporting arrangement and the tenant’s written permission before recording a referral.')
    with transaction() as conn:
        case=record(conn,'arrears_cases',case_id,user,FINANCE + ('landlord',))
        role=authorize(conn,user,case['company_id'],FINANCE)
        if step in ('court_review_decision','bailiff_handover') and role!='manager':
            raise HTTPException(403,'A manager must make this escalation decision.')
        if case['status'] in ('resolved','closed'):
            raise HTTPException(409,'This arrears case is no longer open.')
        age=(local_today()-date.fromisoformat(conn.execute('SELECT due_date FROM invoices WHERE id=?',(case['invoice_id'],)).fetchone()[0])).days
        have=lambda name: bool(conn.execute('SELECT 1 FROM arrears_events WHERE case_id=? AND step=?',(case_id,name)).fetchone())
        if step=='municipality_reported':
            required=('personal_contact_attempted','debt_help_info_given','written_reminder_sent','municipality_consent_offered')
            if age<30 or not all(have(x) for x in required) or have('tenant_objected'):
                raise HTTPException(422,'A municipality report needs at least 30 days overdue, personal contact, debt-help information, a written reminder and an offer to share details; the tenant must not have objected.')
            if have('municipality_reported'):
                raise HTTPException(409,'The municipality referral is already recorded.')
        if step=='municipality_consent_offered' and not (have('personal_contact_attempted') and have('debt_help_info_given') and have('written_reminder_sent')):
            raise HTTPException(422,'Record personal contact, debt-help information and the written reminder first.')
        if step=='written_reminder_sent' and not have('personal_contact_attempted'):
            raise HTTPException(422,'Record the personal contact attempt first.')
        if step=='fourteen_day_letter_sent' and not have('written_reminder_sent'):
            raise HTTPException(422,'Record the written reminder before the 14-day letter.')
        if step=='debt_help_accepted' and not have('debt_help_info_given'):
            raise HTTPException(422,'Record that debt-help information was provided first.')
        if step=='court_review_decision' and age<90:
            raise HTTPException(422,'Manager review is scheduled at about 90 days overdue.')
        if step in ('court_review_decision','bailiff_handover'):
            # Dutch rules: a court route only after the 14-day letter (veertiendagenbrief) and once its 14 days have passed,
            # and not while the tenant keeps to an agreed payment plan
            letter=conn.execute('SELECT MAX(received_on) FROM arrears_events WHERE case_id=? AND step="fourteen_day_letter_sent"',(case_id,)).fetchone()[0]
            if not letter:
                raise HTTPException(422,'Send the 14-day letter (veertiendagenbrief) first and record when the tenant received it.')
            if (date.fromisoformat(letter)+timedelta(days=14)).isoformat()>local_today().isoformat():
                raise HTTPException(422,f'The 14 days of the letter run until {(date.fromisoformat(letter)+timedelta(days=14)).isoformat()}. Escalation is possible after that date.')
            if conn.execute("SELECT 1 FROM payment_plans p WHERE p.contract_id=? AND p.status='approved' AND EXISTS(SELECT 1 FROM plan_instalments i WHERE i.plan_id=p.id AND i.status='open')",(case['contract_id'],)).fetchone():
                raise HTTPException(422,'An agreed payment plan is running for this tenancy. Escalation is paused while the tenant keeps to it.')
        if step=='bailiff_handover' and not have('court_review_decision'):
            raise HTTPException(422,'A manager must record the court-route decision before bailiff handover.')
        if step=='tenant_objected' and have('municipality_reported'):
            raise HTTPException(409,'The municipality referral has already been recorded; contact the municipality and data-protection lead.')
        event_id=insert(conn,'arrears_events',{'company_id':case['company_id'],'case_id':case_id,'step':step,'occurred_on':occurred_on,'received_on':received_on,'note':note,'created_by':user['id'],'created_at':now()})
        if step=='debt_help_accepted':
            until=(local_today()+timedelta(days=30)).isoformat()
            conn.execute('UPDATE arrears_cases SET status="paused",paused_until=?,updated_at=? WHERE id=?',(until,now(),case_id))
            task(conn,case['company_id'],case['contract_id'],f'Resume arrears follow-up for invoice {conn.execute("SELECT number FROM invoices WHERE id=?",(case["invoice_id"],)).fetchone()[0]}',until,'Arrears','Finance team')
        if step=='fourteen_day_letter_sent':
            deadline=(date.fromisoformat(received_on)+timedelta(days=14)).isoformat()
            task(conn,case['company_id'],case['contract_id'],f'Check 14-day letter deadline for invoice {conn.execute("SELECT number FROM invoices WHERE id=?",(case["invoice_id"],)).fetchone()[0]}',deadline,'Arrears','Finance team')
        conn.execute('UPDATE arrears_cases SET updated_at=? WHERE id=?',(now(),case_id))
        audit(conn,user['id'],case['company_id'],'recorded','arrears_step',event_id,{'case_id':case_id,'step':step,'note':note})
    return {'id':event_id,'step':step}


def pdf_response(title, lines, filename, company=None):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape
    from . import brand
    stream = io.BytesIO()
    document = SimpleDocTemplate(stream, title=title, pagesize=A4, rightMargin=20*mm, leftMargin=20*mm, topMargin=22*mm, bottomMargin=19*mm)
    styles = getSampleStyleSheet()
    ink=colors.HexColor('#19372d');green=colors.HexColor('#176b55');muted=colors.HexColor('#687b74');line_color=colors.HexColor('#dfe9e3');pale=colors.HexColor('#f1f6f3')
    styles.add(ParagraphStyle(name='ReportTitle',parent=styles['Title'],fontName='Helvetica-Bold',fontSize=20,leading=25,textColor=ink,alignment=TA_CENTER,spaceAfter=0))
    styles.add(ParagraphStyle(name='ReportMeta',parent=styles['Normal'],fontSize=9,leading=14,textColor=muted))
    styles.add(ParagraphStyle(name='ReportSection',parent=styles['Heading2'],fontName='Helvetica-Bold',fontSize=11,leading=15,textColor=green,spaceBefore=10,spaceAfter=5))
    styles.add(ParagraphStyle(name='ReportBody',parent=styles['BodyText'],fontSize=9,leading=14,textColor=ink,spaceAfter=3))
    styles.add(ParagraphStyle(name='ReportCallout',parent=styles['BodyText'],fontSize=9,leading=14,textColor=ink,backColor=pale,borderColor=line_color,borderWidth=.6,borderPadding=8,spaceBefore=5,spaceAfter=8))
    story=[Table([[Paragraph(f'<b>{escape(brand.short().upper())}</b><br/><font size="7">{escape(brand.tagline().upper())}</font>',styles['ReportMeta']),Paragraph('WORKSPACE RECORD',styles['ReportMeta'])]],colWidths=[85*mm,85*mm],style=TableStyle([('TEXTCOLOR',(0,0),(0,0),green),('ALIGN',(1,0),(1,0),'RIGHT'),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)])),Spacer(1,12),Paragraph(escape(title),styles['ReportTitle']),Spacer(1,7),HRFlowable(width='100%',thickness=1,color=line_color),Spacer(1,12)]
    section_names={'contract history','ledger','communication timeline','document index (source attachments remain in the document vault)','actual allocated costs:','your allocated cost calculation:','review summary','allocation details'}
    for index,value in enumerate(lines):
        text=str(value).strip()
        if not text:
            story.append(Spacer(1,5));continue
        if text.lower() in section_names:
            story.append(Paragraph(escape(text.rstrip(':')),styles['ReportSection']))
        elif index==0 or (index==1 and (' | ' in text or len(text)<90)):
            story.append(Paragraph(escape(text),styles['ReportMeta']));story.append(Spacer(1,4))
        elif text.lower().startswith(('internal review report','review statement and contact','the allocation basis')):
            story.append(Paragraph(escape(text),styles['ReportCallout']))
        elif ':' in text and len(text.split(':',1)[0])<52:
            label,content=text.split(':',1)
            row=Table([[Paragraph(f'<b>{escape(label.strip())}</b>',styles['ReportBody']),Paragraph(escape(content.strip()).replace('\n','<br/>'),styles['ReportBody'])]],colWidths=[48*mm,122*mm],style=TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LINEBELOW',(0,0),(-1,-1),.35,line_color),('LEFTPADDING',(0,0),(-1,-1),5),('RIGHTPADDING',(0,0),(-1,-1),5),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
            story.append(row)
        else:
            story.append(Paragraph(escape(text).replace('\n','<br/>'),styles['ReportBody']))
    def page_chrome(canvas,doc):
        width,height=A4;canvas.saveState();canvas.setFillColor(green);canvas.rect(0,height-5*mm,width,5*mm,stroke=0,fill=1);canvas.setStrokeColor(line_color);canvas.line(20*mm,14*mm,width-20*mm,14*mm);canvas.setFont('Helvetica',8);canvas.setFillColor(muted);canvas.drawString(20*mm,8*mm,str(company or 'Krein').upper()[:50]);canvas.drawRightString(width-20*mm,8*mm,f'Page {doc.page}');canvas.restoreState()
    document.build(story,onFirstPage=page_chrome,onLaterPages=page_chrome)
    return Response(stream.getvalue(), media_type='application/pdf', headers={'Content-Disposition': f'attachment; filename="{filename}"'})


def euros(cents):
    return f'EUR {cents / 100:,.2f}'


@app.get('/api/invoices/{invoice_id}/pdf')
def invoice_pdf(invoice_id: int, download: int = 0, user=Depends(current_user)):
    with transaction() as conn:
        inv = record(conn, 'invoices', invoice_id, user, FINANCE + ('landlord',))
        snap = json.loads(inv['snapshot'])
        audit(conn, user['id'], inv['company_id'], 'downloaded', 'invoice', invoice_id, {})
    return Response(invoice_pdf_bytes(inv, snap), media_type='application/pdf', headers={'Content-Disposition': f'{"attachment" if download else "inline"}; filename="{inv["number"]}.pdf"'})


def invoice_pdf_bytes(inv, snap):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape
    from . import brand

    stream=io.BytesIO()
    document=SimpleDocTemplate(stream,pagesize=A4,rightMargin=20*mm,leftMargin=20*mm,topMargin=19*mm,bottomMargin=18*mm,title=f'Rent invoice {inv["number"]}',author=brand.full())
    ink=colors.HexColor('#173b32');green=colors.HexColor('#176b55');muted=colors.HexColor('#687b74');line=colors.HexColor('#dce7e1');pale=colors.HexColor('#f1f6f3')
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle(name='Brand',parent=styles['Normal'],fontName='Helvetica-Bold',fontSize=18,leading=22,textColor=green))
    styles.add(ParagraphStyle(name='SmallMuted',parent=styles['Normal'],fontSize=9,leading=14,textColor=muted))
    styles.add(ParagraphStyle(name='SectionLabel',parent=styles['Normal'],fontName='Helvetica-Bold',fontSize=8,leading=12,textColor=muted,spaceAfter=4))
    styles.add(ParagraphStyle(name='InvoiceTitle',parent=styles['Title'],fontName='Helvetica-Bold',fontSize=21,leading=26,textColor=ink,alignment=TA_RIGHT,spaceAfter=0))
    styles.add(ParagraphStyle(name='Info',parent=styles['Normal'],fontSize=10,leading=15,textColor=ink))
    styles.add(ParagraphStyle(name='TotalLabel',parent=styles['Normal'],fontName='Helvetica-Bold',fontSize=11,textColor=colors.white))
    styles.add(ParagraphStyle(name='TotalAmount',parent=styles['Normal'],fontName='Helvetica-Bold',fontSize=16,textColor=colors.white,alignment=TA_RIGHT))
    esc=lambda value:escape(str(value or '')).replace('\n','<br/>')
    para=lambda value,style='Info':Paragraph(esc(value),styles[style])
    rich=lambda value,style='Info':Paragraph(value,styles[style])
    from .brand import BRAND,on_behalf
    brand_cell=[para(BRAND,'Brand'),para(on_behalf(snap.get('company_name','')),'SmallMuted')]
    try:
        from .brand import logo_bytes
        logo=logo_bytes(inv['company_id'])
        if logo:
            from reportlab.lib.utils import ImageReader
            from reportlab.platypus import Image
            iw,ih=ImageReader(io.BytesIO(logo)).getSize()
            scale=min(54*mm/iw,20*mm/ih)
            brand_cell=[Image(io.BytesIO(logo),width=iw*scale,height=ih*scale,hAlign='LEFT'),Spacer(1,4),para(on_behalf(snap.get('company_name','')),'SmallMuted')]
    except Exception:
        pass  # a broken logo must never stop an invoice from being produced
    story=[Table([[brand_cell,rich('RENT INVOICE<br/><font size="9" color="#687b74">HUURFACTUUR</font>','InvoiceTitle')]],colWidths=[88*mm,82*mm],style=TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('ALIGN',(1,0),(1,0),'RIGHT'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0),('BOTTOMPADDING',(0,0),(-1,-1),7)])),para(snap.get('company_address',''),'SmallMuted'),Spacer(1,11),HRFlowable(width='100%',thickness=1,color=line),Spacer(1,14)]
    obj=snap.get('object') or ', '.join(x for x in (snap.get('property_name'),snap.get('address')) if x)
    details=f'<b>Invoice number</b>  {esc(inv["number"])}<br/><b>Invoice date</b>  {esc(snap.get("invoice_date") or str(inv["created_at"])[:10])}<br/><b>Due date</b>  {esc(inv["due_date"])}<br/><b>Billing period</b>  {esc(snap.get("from", ""))} – {esc(snap.get("to", ""))}'
    if obj: details+=f'<br/><b>Property</b>  {esc(obj)}'
    if snap.get('reference'): details+=f'<br/><b>Reference</b>  {esc(snap["reference"])}'
    invoice_info=Table([[para('BILL TO','SectionLabel'),para('INVOICE DETAILS','SectionLabel')],[rich(f'<b>{esc(snap.get("tenant_name", ""))}</b><br/>{esc(snap.get("address", ""))}'),rich(details)]],colWidths=[85*mm,85*mm],style=TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('BACKGROUND',(0,0),(-1,0),pale),('BOX',(0,0),(-1,-1),.6,line),('INNERGRID',(0,0),(-1,-1),.4,line),('LEFTPADDING',(0,0),(-1,-1),10),('RIGHTPADDING',(0,0),(-1,-1),10),('TOPPADDING',(0,0),(-1,-1),9),('BOTTOMPADDING',(0,0),(-1,-1),9)]))
    story += [invoice_info,Spacer(1,22),para('CHARGES','SectionLabel')]
    currency=lambda cents:f'€ {cents/100:,.2f}'
    items=[[para('DESCRIPTION','SectionLabel'),para('AMOUNT','SectionLabel')],[para(snap.get('basic_label') or 'Basic rent'),para(currency(inv['basic_cents']))],[para(snap.get('service_label') or 'Service charge advance'),para(currency(inv['service_cents']))]]+[[para('    of which '+{'gas':'gas','electricity':'electricity','water':'water','other':'other service costs'}.get(x['kind'],x['kind'])+' (advance)','SmallMuted'),para(currency(x['amount_cents']),'SmallMuted')] for x in (snap.get('service_breakdown') or []) if snap.get('service_cents',inv['service_cents'])==inv['service_cents']]+[[para(x.get('description','')),para(currency(x.get('amount_cents',0)))] for x in snap.get('extra_items',[])]
    item_table=Table(items,colWidths=[130*mm,40*mm],style=TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('ALIGN',(1,0),(1,-1),'RIGHT'),('BACKGROUND',(0,0),(-1,0),pale),('LINEBELOW',(0,0),(-1,0),.7,line),('LINEBELOW',(0,1),(-1,-2),.4,line),('LEFTPADDING',(0,0),(-1,-1),10),('RIGHTPADDING',(0,0),(-1,-1),10),('TOPPADDING',(0,0),(-1,-1),10),('BOTTOMPADDING',(0,0),(-1,-1),10)]))
    story += [item_table,Spacer(1,12),Table([[para('TOTAL DUE','TotalLabel'),para(currency(inv['total_cents']),'TotalAmount')]],colWidths=[110*mm,60*mm],style=TableStyle([('BACKGROUND',(0,0),(-1,-1),green),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),12),('RIGHTPADDING',(0,0),(-1,-1),12),('TOPPADDING',(0,0),(-1,-1),12),('BOTTOMPADDING',(0,0),(-1,-1),12)])),Spacer(1,19)]+([para('NOTE','SectionLabel'),para(snap['note']),Spacer(1,12)] if snap.get('note') else [])+[para('HOW TO PAY','SectionLabel'),para(snap.get('payment_instructions') or 'Please contact your property manager for payment instructions.'),Spacer(1,8),rich(f'Put invoice number <b>{esc(inv["number"])}</b> in the description of your bank transfer (omschrijving), so your payment is recognised automatically. You may also upload your receipt in the tenant portal.','SmallMuted')]
    def page_chrome(canvas,doc):
        canvas.saveState();width,height=A4
        canvas.setFillColor(green);canvas.rect(0,height-5*mm,width,5*mm,stroke=0,fill=1)
        canvas.setStrokeColor(line);canvas.line(20*mm,13*mm,width-20*mm,13*mm)
        canvas.setFont('Helvetica',8);canvas.setFillColor(muted);canvas.drawString(20*mm,8*mm,str(snap.get('company_name') or 'Krein').upper()[:50]);canvas.drawRightString(width-20*mm,8*mm,f'{inv["number"]}  ·  Page {doc.page}')
        canvas.restoreState()
    document.build(story,onFirstPage=page_chrome,onLaterPages=page_chrome)
    return stream.getvalue()


def service_charge_statement_pdf_bytes(company_name, tenant_name, address, year, occupied_days, year_days, allocations, cost_total, advances, balance, filename='', **details):
    from .statement_pdf import statement_pdf_bytes
    return statement_pdf_bytes(company_name, tenant_name, address, year, occupied_days, year_days, allocations, cost_total, advances, balance, **details)


@app.get('/api/settlements/{settlement_id}/pdf')
def settlement_pdf(settlement_id: int, user=Depends(current_user)):
    with transaction() as conn:
        s = record(conn, 'settlements', settlement_id, user, FINANCE)
        company_name = conn.execute('SELECT name FROM companies WHERE id=?', (s['company_id'],)).fetchone()[0]
        snapshot = json.loads(s['snapshot'])
        audit(conn, user['id'], s['company_id'], 'downloaded', 'settlement', settlement_id, {})
    lines = [f'{snapshot["property"]} | {s["year"]} | {s["status"].upper()}', snapshot['method']]
    lines += [f'{c["category"]} - {c["supplier"]}: {euros(c["amount_cents"])} (document #{c["document_id"]})' for c in snapshot['costs']]
    for tenant_line in snapshot['lines']:
        for allocation in tenant_line.get('costs', []):
            basis = f'{allocation["unit_weight"]*100:.2f}% unit share x {allocation["occupied_days"]}/{allocation["year_days"]} occupancy days'
            lines.append(f'Calculation for {tenant_line["tenant"]} / contract #{tenant_line["contract_id"]}: cost #{allocation["cost_id"]} {basis} = {euros(allocation["allocated_cents"])}')
    lines += [f'{l["tenant"]}: {l["days"]} days; cost {euros(l["allocated_cents"])}; verified advances {euros(l["advance_cents"])}; balance {euros(l["result_cents"])}' for l in snapshot['lines']]
    lines += [f'Landlord share: {euros(snapshot["landlord_share_cents"])}', 'Internal review report. Create tenant-specific statements before external distribution.']
    return pdf_response('Service-charge settlement review', lines, f'settlement-{settlement_id}.pdf', company_name)


@app.get('/api/contracts/{contract_id}/bundle')
def contract_bundle(contract_id: int, user=Depends(current_user)):
    with transaction() as conn:
        c = record(conn, 'contracts', contract_id, user, ('manager', 'landlord'))
        company_name = conn.execute('SELECT name FROM companies WHERE id=?', (c['company_id'],)).fetchone()[0]
        tenant = linked(conn, 'tenants', c['tenant_id'], c['company_id'])
        prop = linked(conn, 'properties', c['property_id'], c['company_id'])
        lines = [f'Tenant: {tenant["name"]}', f'Property: {prop["address"]}', f'Signed: {c["signed_on"]} | Start: {c["start_date"]} | End: {c["end_date"] or "Open"}', 'Contract history']
        for r in conn.execute('SELECT * FROM rent_versions WHERE contract_id=? ORDER BY effective_from', (contract_id,)):
            lines.append(f'{r["effective_from"]}: rent {euros(r["basic_cents"])} + advance {euros(r["service_cents"])}')
        lines.append('Ledger')
        for r in conn.execute('SELECT * FROM ledger WHERE contract_id=? ORDER BY id', (contract_id,)):
            lines.append(f'{r["created_at"]} | {r["kind"]} | {euros(r["amount_cents"])} | {r["note"]}')
        lines.append('Communication timeline')
        for r in conn.execute('SELECT * FROM communications WHERE contract_id=? ORDER BY created_at', (contract_id,)):
            lines.append(f'{r["created_at"]} | {r["channel"]} | {r["status"]} | {r["subject"]}\n{r["body"]}')
        lines.append('Document index (source attachments remain in the document vault)')
        for r in conn.execute('SELECT * FROM documents WHERE contract_id=? ORDER BY id', (contract_id,)):
            lines.append(f'#{r["id"]}: {r["name"]} | SHA-256 {r["sha256"]}')
        audit(conn, user['id'], c['company_id'], 'bundle_exported', 'contract', contract_id, {})
    return pdf_response('Tenancy record summary', lines, f'tenancy-{contract_id}.pdf', company_name)


@app.get('/api/export')
def export_csv(company_id: int, user=Depends(current_user)):
    with transaction() as conn:
        authorize(conn, user, company_id, FINANCE)
        rows = conn.execute('SELECT l.id,l.created_at,l.contract_id,l.invoice_id,l.kind,l.amount_cents,l.reverses_id,l.note FROM ledger l WHERE company_id=? ORDER BY l.id', (company_id,)).fetchall()
        audit(conn, user['id'], company_id, 'exported', 'ledger', None, {'rows': len(rows)})
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['ID','Recorded at','Contract','Invoice','Type','Amount (cents)','Reverses entry','Note'])
    for row in rows:
        writer.writerow([("'" + value if isinstance(value, str) and value.startswith(('=','+','-','@')) else value) for value in row])
    return Response(out.getvalue(), media_type='text/csv', headers={'Content-Disposition':'attachment; filename="krein-ledger.csv"'})


@app.get('/api/audit/verify')
def verify_audit(user=Depends(current_user)):
    if not user['global_admin']:
        raise HTTPException(403, 'System administrator access required.')
    previous, count = '0'*64, 0
    with connect() as conn:
        for row in conn.execute('SELECT * FROM audit ORDER BY id'):
            expected = hashlib.sha256((previous+row['payload']).encode()).hexdigest()
            if row['previous_hash'] != previous or row['hash'] != expected:
                return {'valid': False, 'failed_at': row['id']}
            previous, count = row['hash'], count+1
    return {'valid': True, 'entries': count, 'anchor': previous, 'external_anchor': False}


from .inbox import router as inbox_router
from .assistant import router as assistant_router
from .lease_offers import router as lease_router
from .invoice_tools import router as invoice_tools_router
from .late_reminders import router as late_reminders_router
from .contract_ai import router as contract_ai_router
from .team import router as team_router
from .paging import router as paging_router
from .owners import router as owners_router
from .owner_docs import router as owner_docs_router
from .automation import router as automation_router
from .templates_docs import router as templates_router
from .sla import router as sla_router
from .portals import router as portal_router
from .operations import router as operations_router
from .finance_ops import router as finance_ops_router
from .privacy import router as privacy_router
app.include_router(privacy_router)
from .banking import router as banking_router
app.include_router(banking_router)
from .tenant_file import router as tenant_file_router
app.include_router(tenant_file_router)
from .tenant_address import router as tenant_address_router
app.include_router(tenant_address_router)
from .nav_counts import router as nav_counts_router
app.include_router(nav_counts_router)
from .doc_folders import router as doc_folders_router
app.include_router(doc_folders_router)
from .appointments import router as appointments_router
app.include_router(appointments_router)
from .rent_override import router as rent_override_router
app.include_router(rent_override_router)
from .calendar_ai import router as calendar_ai_router
app.include_router(calendar_ai_router)
from .password_reset import router as password_reset_router
app.include_router(password_reset_router)
from .contractor_agreements import router as contractor_agreements_router
from .co_tenants import router as co_tenants_router
from .ponto import router as ponto_router
app.include_router(ponto_router)
from .access import router as access_router
app.include_router(access_router)
from .developer import router as developer_router
app.include_router(developer_router)
app.include_router(co_tenants_router)
from .inspection_report import router as inspection_report_router
app.include_router(inspection_report_router)
app.include_router(contractor_agreements_router)
app.include_router(portal_router)
app.include_router(sla_router)
app.include_router(owners_router)
app.include_router(inbox_router)
app.include_router(assistant_router)
app.include_router(lease_router)
app.include_router(invoice_tools_router)
app.include_router(late_reminders_router)
app.include_router(contract_ai_router)
app.include_router(team_router)
app.include_router(paging_router)
app.include_router(owner_docs_router)
app.include_router(automation_router)
app.include_router(templates_router)
from .website import router as website_router
app.include_router(website_router)
app.include_router(operations_router)
from .maintenance import router as maintenance_router
app.include_router(maintenance_router)
from .indexation import router as indexation_router
app.include_router(indexation_router)
from .rent_baseline import router as rent_baseline_router
app.include_router(rent_baseline_router)
from .opening_arrears import router as opening_arrears_router
app.include_router(opening_arrears_router)
from .contract_edit import router as contract_edit_router
app.include_router(contract_edit_router)
app.include_router(finance_ops_router)
from .payment_history import router as payment_history_router
app.include_router(payment_history_router)
from .property_file import router as property_file_router
app.include_router(property_file_router)
from .utility_statements import router as utility_statements_router
app.include_router(utility_statements_router)
from .ip_allowlist import router as ip_allowlist_router
app.include_router(ip_allowlist_router)
from .repair_help import router as repair_help_router
app.include_router(repair_help_router)
from .team_tasks import router as team_tasks_router
app.include_router(team_tasks_router)
from .vve import router as vve_router
app.include_router(vve_router)
from .work_ai import router as work_ai_router
app.include_router(work_ai_router)
from .agenda import router as agenda_router
app.include_router(agenda_router)
from .company_move import router as company_move_router
app.include_router(company_move_router)
from .buildings import router as buildings_router
app.include_router(buildings_router)
from .completeness import router as completeness_router
app.include_router(completeness_router)
from .responsibilities import router as responsibilities_router
app.include_router(responsibilities_router)
from .keys import router as keys_router
app.include_router(keys_router)
from .geo import router as geo_router
app.include_router(geo_router)

import mimetypes
mimetypes.add_type('application/manifest+json', '.webmanifest')
@app.get('/static/manifest.webmanifest', include_in_schema=False)
def web_manifest():
    """The installable-app description, in the software's current name."""
    from . import brand
    manifest = json.loads((ROOT / 'static' / 'manifest.webmanifest').read_text(encoding='utf-8'))
    manifest['name'], manifest['short_name'] = brand.full(), brand.short()
    return Response(json.dumps(manifest), media_type='application/manifest+json', headers={'Cache-Control': 'no-cache'})


app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')


@app.get('/sw.js', include_in_schema=False)
def service_worker():
    return FileResponse(ROOT / 'static' / 'sw.js', media_type='text/javascript', headers={'Service-Worker-Allowed': '/'})


@app.get('/welcome', include_in_schema=False)
def landing():
    return FileResponse(ROOT / 'static' / 'landing.html')


@app.get('/')
@app.get('/pay/{token}')
@app.get('/activate/{token}')
@app.get('/join/{token}')
@app.get('/reset/{token}')
@app.get('/tenant')
@app.get('/owner')
@app.get('/developer')
@app.get('/landlord')
@app.get('/contractor')
def index(request: Request, token: str = ''):
    return FileResponse(ROOT / 'static' / 'index.html')
from .mailbox import router as mailbox_router
from .contract_end import router as contract_end_router
app.include_router(contract_end_router)
from .manual_paid import router as manual_paid_router
app.include_router(manual_paid_router)
app.include_router(mailbox_router)
