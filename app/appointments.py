"""The team's own appointments in the calendar, added by hand: a title, a day with a start and end time (or the whole day),
optionally the home it is about, the person who goes (each person has a colour in the calendar), a location and notes.
They show on the Calendar page and in the Google/Outlook link (app/agenda.py), next to the repair visits, contractor
work and inspections. No reminders are sent for them: the calendar is the team's own planning."""
import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from .db import audit, now, transaction
from .security import authorize, current_user, linked, record

router = APIRouter()
STAFF = ('property', 'finance', 'manager')   # admins too (authorize lets them in)
PEOPLE = ('admin', 'manager', 'property', 'finance')
TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')


def people(conn, company_id):
    """The team members an appointment can be for, by name."""
    marks = ','.join('?' for _ in PEOPLE)
    return [dict(r) for r in conn.execute(f'''SELECT u.id,u.name FROM memberships m JOIN users u ON u.id=m.user_id
                                              WHERE m.company_id=? AND m.role IN ({marks}) ORDER BY lower(u.name)''', (company_id, *PEOPLE))]


def _whole(v, what):
    try:
        if isinstance(v, bool) or str(int(v)) != str(v).strip():
            raise ValueError()
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(422, f'{what} must be a whole number.')


def _values(conn, company_id, data):
    title = ' '.join(str(data.get('title') or '').split())
    if not title or len(title) > 120:
        raise HTTPException(422, 'Give the appointment a title (at most 120 characters).')
    try:
        day = date.fromisoformat(str(data.get('date') or '')).isoformat()
    except ValueError:
        raise HTTPException(422, 'Choose the day of the appointment.')
    all_day = data.get('all_day') in (True, 1, '1', 'true', 'on')
    start = end = ''
    if not all_day:
        start, end = str(data.get('start') or '').strip(), str(data.get('end') or '').strip()
        if not TIME.match(start):
            raise HTTPException(422, 'Give a start time like 10:00, or tick All day.')
        if end and not TIME.match(end):
            raise HTTPException(422, 'Give the end time like 11:00.')
        if end and end <= start:
            raise HTTPException(422, 'The end time must be after the start time.')
    pid = data.get('property_id')
    pid = linked(conn, 'properties', _whole(pid, 'property_id'), company_id)['id'] if pid not in (None, '', 0, '0') else None
    owner = data.get('owner_id')
    owner = _whole(owner, 'owner_id') if owner not in (None, '', 0, '0') else None
    if owner and owner not in {p['id'] for p in people(conn, company_id)}:
        raise HTTPException(422, 'That person is not on this team.')
    location = ' '.join(str(data.get('location') or '').split())[:200]
    notes = str(data.get('notes') or '').strip()[:2000]
    return {'title': title, 'starts_at': f'{day}T{start}' if start else day, 'ends_at': end or None, 'property_id': pid,
            'owner_id': owner, 'location': location, 'notes': notes}


@router.post('/api/appointments')
def create_appointment(data: dict, user=Depends(current_user)):
    company_id = _whole(data.get('company_id'), 'company_id')
    with transaction() as conn:
        authorize(conn, user, company_id, STAFF)
        v = _values(conn, company_id, data)
        from .main import insert
        aid = insert(conn, 'appointments', {'company_id': company_id, **v, 'created_by': user['id'], 'created_at': now()})
        audit(conn, user['id'], company_id, 'created', 'appointment', aid, {'title': v['title'], 'starts_at': v['starts_at']})
    return {'id': aid}


def _own(conn, appointment_id, user):
    return dict(record(conn, 'appointments', appointment_id, user, STAFF))


@router.post('/api/appointments/{appointment_id}')
def update_appointment(appointment_id: int, data: dict, user=Depends(current_user)):
    with transaction() as conn:
        row = _own(conn, appointment_id, user)
        v = _values(conn, row['company_id'], data)
        conn.execute('UPDATE appointments SET title=?,starts_at=?,ends_at=?,property_id=?,owner_id=?,location=?,notes=?,updated_at=? WHERE id=?',
                     (v['title'], v['starts_at'], v['ends_at'], v['property_id'], v['owner_id'], v['location'], v['notes'], now(), appointment_id))
        audit(conn, user['id'], row['company_id'], 'updated', 'appointment', appointment_id, {'title': v['title'], 'starts_at': v['starts_at']})
    return {'ok': True}


@router.delete('/api/appointments/{appointment_id}')
def delete_appointment(appointment_id: int, user=Depends(current_user)):
    with transaction() as conn:
        row = _own(conn, appointment_id, user)
        conn.execute('DELETE FROM appointments WHERE id=?', (appointment_id,))
        audit(conn, user['id'], row['company_id'], 'deleted', 'appointment', appointment_id, {'title': row['title'], 'starts_at': row['starts_at']})
    return {'ok': True}
