"""The team's own small tasks (Maintenance & tasks > Team tasks): a second board next to the repair board, for internal jobs
like "order new keys", "call the VvE" or "send the meter readings". Each task has a title, optionally a note, a person, a home and
a day it should be done by, and sits in one of four columns: To do, In progress, Waiting, Done. A card moves by dragging it or
with its button. Done tasks stay on the board for 30 days. These are separate from the automatic tasks and deadlines of the
software (Tasks & compliance), which stay as they are."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException

from .appointments import people
from .clock import local_today
from .db import audit, now, transaction
from .security import authorize, current_user, linked, record

router = APIRouter()
STAFF = ('property', 'finance', 'manager')   # admins too (authorize lets them in)
STATUSES = ('todo', 'doing', 'waiting', 'done')


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _whole(v, what):
    try:
        if isinstance(v, bool) or str(int(v)) != str(v).strip():
            raise ValueError()
        return int(v)
    except (TypeError, ValueError):
        raise HTTPException(422, f'{what} must be a whole number.')


def _values(conn, company_id, data, old=None):
    """The fields that were sent; for a change, the others keep their value."""
    v = {}
    if old is None or 'title' in data:
        title = ' '.join(str(data.get('title') or '').split())
        if not title or len(title) > 160:
            raise HTTPException(422, 'Give the task a title (at most 160 characters).')
        v['title'] = title
    if old is None or 'note' in data:
        v['note'] = str(data.get('note') or '').strip()[:2000]
    if old is None or 'assignee_id' in data:
        who = data.get('assignee_id')
        who = _whole(who, 'assignee_id') if who not in (None, '', 0, '0') else None
        if who and who not in {p['id'] for p in people(conn, company_id)}:
            raise HTTPException(422, 'That person is not on this team.')
        v['assignee_id'] = who
    if old is None or 'property_id' in data:
        pid = data.get('property_id')
        v['property_id'] = linked(conn, 'properties', _whole(pid, 'property_id'), company_id)['id'] if pid not in (None, '', 0, '0') else None
    if old is None or 'due_date' in data:
        due = str(data.get('due_date') or '').strip()
        try:
            v['due_date'] = date.fromisoformat(due).isoformat() if due else None
        except ValueError:
            raise HTTPException(422, 'Enter the day as a date.')
    if old is None or 'status' in data:
        status = str(data.get('status') or 'todo')
        if status not in STATUSES:
            raise HTTPException(422, 'Choose To do, In progress, Waiting or Done.')
        v['status'] = status
        if old is None or status != old['status']:
            v['done_at'] = now() if status == 'done' else None
    return v


@router.get('/api/team-tasks')
def list_tasks(company_id: int, user=Depends(current_user)):
    since = (local_today() - timedelta(days=30)).isoformat()
    with transaction() as conn:
        authorize(conn, user, company_id, STAFF)
        tasks = rows(conn, '''SELECT k.*,u.name assignee_name,p.name property_name,c.name created_by_name FROM team_tasks k
                              LEFT JOIN users u ON u.id=k.assignee_id LEFT JOIN properties p ON p.id=k.property_id LEFT JOIN users c ON c.id=k.created_by
                              WHERE k.company_id=? AND (k.status<>'done' OR k.done_at>=?) ORDER BY k.id''', (company_id, since))
        older = conn.execute("SELECT COUNT(*) FROM team_tasks WHERE company_id=? AND status='done' AND done_at<?", (company_id, since)).fetchone()[0]
        team = people(conn, company_id)
    return {'tasks': tasks, 'people': team, 'older_done': older}


@router.post('/api/team-tasks')
def create_task(data: dict, user=Depends(current_user)):
    company_id = _whole(data.get('company_id'), 'company_id')
    with transaction() as conn:
        authorize(conn, user, company_id, STAFF)
        v = _values(conn, company_id, data)
        from .main import insert
        tid = insert(conn, 'team_tasks', {'company_id': company_id, **v, 'created_by': user['id'], 'created_at': now(), 'updated_at': now()})
        audit(conn, user['id'], company_id, 'created', 'team_task', tid, {'title': v['title'], 'status': v['status']})
    return {'id': tid}


@router.post('/api/team-tasks/{task_id}')
def change_task(task_id: int, data: dict, user=Depends(current_user)):
    """Edit a task or move it to another column (send only the fields that change)."""
    with transaction() as conn:
        old = record(conn, 'team_tasks', task_id, user, STAFF)
        v = _values(conn, old['company_id'], data, old)
        if v:
            conn.execute(f"UPDATE team_tasks SET {','.join(k + '=?' for k in v)},updated_at=? WHERE id=?", (*v.values(), now(), task_id))
            audit(conn, user['id'], old['company_id'], 'moved' if set(v) <= {'status', 'done_at'} else 'edited', 'team_task', task_id,
                  {k: [old.get(k), v[k]] for k in v if k != 'done_at' and old.get(k) != v[k]})
    return {'ok': True}


@router.delete('/api/team-tasks/{task_id}')
def delete_task(task_id: int, user=Depends(current_user)):
    with transaction() as conn:
        old = record(conn, 'team_tasks', task_id, user, STAFF)
        conn.execute('DELETE FROM team_tasks WHERE id=?', (task_id,))
        audit(conn, user['id'], old['company_id'], 'deleted', 'team_task', task_id, {'title': old['title'], 'status': old['status']})
    return {'ok': True}
