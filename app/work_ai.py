"""Ask the AI on Maintenance & tasks (the repair board and Team tasks): type a repair or a task in one sentence
("leaking tap in the kitchen at Edisonstraat 108, urgent", "call the painter before Friday, Daan") or ask about the work
("which repairs are open at Edisonstraat?", "what does Daan still have to do?").

The AI decides from the sentence whether it is a repair (something broken or wrong in a home) or a team task (a job for
the team), and only fills in a draft: the person checks it in the normal New repair request or New task window and saves
it there. Nothing is saved here.

What goes to the AI: today's date, the team's names, the homes' names, and the open repairs (title, home, step, urgency)
and open team tasks (title, person, day, home). No tenant names, rents, descriptions, notes or contact details.
It uses the same AI connection and daily limit as the Calendar AI (app/calendar_ai.py), but a stronger model (MODEL below,
Gemini 3.8 Flash through OpenRouter); when that does not answer, the portal's usual model."""
import json
import os
import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException

from .calendar_ai import _mask, _whole, configured
from .clock import local_today
from .db import connect
from .security import authorize, current_user

router = APIRouter()
MODEL = 'google/gemini-3.8-flash'   # stronger than the portal's default AI model; KREIN_WORK_AI_MODEL (Cloud Run) overrides it
STAFF = ('admin', 'manager', 'property', 'finance')
CATEGORIES = ('Plumbing', 'Heating', 'Electrical', 'Damp / mould', 'Appliance', 'General')
URGENCIES = ('Routine', 'Urgent', 'Emergency', 'Low')
OPEN_REPAIRS = ('requested', 'received', 'triaged', 'reopened', 'planned', 'in progress', 'waiting', 'waiting tenant', 'waiting contractor')
TASK_STEPS = {'todo': 'to do', 'doing': 'in progress', 'waiting': 'waiting'}

PROMPT = """You help a Dutch property management team with their repairs and their own small tasks. Today is {today}.
The coming days, to look up a weekday (use these dates, do not count yourself): {days}
Answer in {lang}. Reply with JSON only, no other text:
{{"reply": "a short, friendly answer (max 3 sentences)",
 "repair": null or {{"title": "short description of the problem", "property_id": id of the home or null,
   "category": one of {categories}, "urgency": one of {urgencies}, "description": "the details they gave", "assigned_to": "contractor or person when named, else empty"}},
 "task": null or {{"title": "short description of the job", "note": "extra details, else empty", "assignee_id": id of the team member or null,
   "due_date": "YYYY-MM-DD" or "", "property_id": id of the home or null}}}}
Rules:
- A repair is something broken, leaking, mouldy or not working in a home. A task is a job for the team itself (call someone,
  order keys, send papers, check something). Fill at most one of "repair" and "task"; both are null when they only ask a question.
  Then "reply" answers it from the lists below. Never invent repairs or tasks.
- Urgency: Emergency only for danger (gas smell, fire, flooding, no heating in frost); Urgent for things that cannot wait a few days;
  else Routine. Category "General" when nothing else fits. Gas smell, boiler, radiators and hot water are "Heating"; taps, leaks,
  drains and toilets are "Plumbing"; sockets, fuses and lights are "Electrical".
- Turn words like "tomorrow", "Friday" or "next week" into a date with the list of coming days above. "Before Friday", "by Friday",
  "voor vrijdag" or "uiterlijk vrijdag" all mean the due date is that Friday itself. No day given: "due_date" is "".
- "me" or "I" means {me_name} (id {me_id}). Pick the team member and the home only from the lists below, by their id. If a name or address
  fits more than one, leave it null and ask which one in "reply". A repair needs a home: if none is given, ask for it in "reply" and still fill the repair.
- "reply" for a draft says in one sentence what you filled in, so they can check it before saving. Do not put a date in that
  sentence: the draft shows it.

Team: {team}
Homes (id: name): {homes}
Open repairs: {repairs}
Open team tasks: {tasks}"""


WEEKDAYS = {'maandag': 0, 'monday': 0, 'dinsdag': 1, 'tuesday': 1, 'woensdag': 2, 'wednesday': 2, 'donderdag': 3, 'thursday': 3,
            'vrijdag': 4, 'friday': 4, 'zaterdag': 5, 'saturday': 5, 'zondag': 6, 'sunday': 6}
ME = re.compile(r"\b(ik doe het|doe ik|voor mij|ik pak het|pak ik|i'?ll do it|i will do it|for me|assign(?:ed)? to me)\b|,\s*(ik|me|mij)\s*[.!]?\s*$", re.I)


def weekday_date(message, today):
    """The day meant by one weekday in the message ("voor vrijdag", "by Friday", "next week Thursday"), or None.
    The AI is not reliable with weekdays, so the server works this out itself."""
    found = {WEEKDAYS[w] for w in re.findall(r'\b(' + '|'.join(WEEKDAYS) + r')\b', message.lower())}
    if len(found) != 1:
        return None
    wd = found.pop()
    if re.search(r'\b(volgende week|next week)\b', message, re.I):
        return (today + timedelta(days=7 - today.weekday() + wd)).isoformat()
    return next((today + timedelta(days=n)).isoformat() for n in range(1, 8) if (today + timedelta(days=n)).weekday() == wd)


def _text(v, n):
    return ' '.join(str(v or '').split())[:n]


def repair_draft(raw, homes):
    """Only a sensible repair is passed on: a title, a known category and urgency, a home from the list."""
    if not isinstance(raw, dict) or not _text(raw.get('title'), 180):
        return None
    home = _whole(raw.get('property_id'))
    return {'title': _text(raw.get('title'), 180), 'property_id': home if home in homes else None,
            'category': raw.get('category') if raw.get('category') in CATEGORIES else 'General',
            'urgency': raw.get('urgency') if raw.get('urgency') in URGENCIES else 'Routine',
            'description': str(raw.get('description') or '').strip()[:2000], 'assigned_to': _text(raw.get('assigned_to'), 120)}


def task_draft(raw, people, homes):
    """Only a sensible task is passed on: a title, a team member and home from the lists, a real day."""
    if not isinstance(raw, dict) or not _text(raw.get('title'), 160):
        return None
    who, home = _whole(raw.get('assignee_id')), _whole(raw.get('property_id'))
    try:
        due = date.fromisoformat(str(raw.get('due_date') or '').strip()).isoformat()
    except ValueError:
        due = ''
    return {'title': _text(raw.get('title'), 160), 'note': str(raw.get('note') or '').strip()[:2000],
            'assignee_id': who if who in {p['id'] for p in people} else None, 'due_date': due,
            'property_id': home if home in homes else None}


@router.post('/api/work/ai')
def ask(data: dict, user=Depends(current_user)):
    from .appointments import people as team_of
    from .assistant import within_daily_limit
    from .calendar_ai import _complete
    from .repair_help import emergency
    try:
        company_id = int(data.get('company_id'))
    except (TypeError, ValueError):
        raise HTTPException(422, 'company_id must be a whole number.')
    message = _text(data.get('message'), 600)
    if not message:
        raise HTTPException(422, 'Type a repair, a task or a question.')
    history = [{'role': 'user' if h.get('role') == 'user' else 'assistant', 'text': _mask(str(h.get('text') or ''))[:800]}
               for h in (data.get('history') or [])[-6:] if isinstance(h, dict)]
    lang = 'Dutch' if data.get('lang') == 'nl' else 'English'
    with connect() as conn:
        authorize(conn, user, company_id, STAFF)
        if not configured():
            raise HTTPException(503, 'The AI is not set up for this workspace.')
        people = team_of(conn, company_id)
        homes = {r['id']: r['name'] for r in conn.execute('SELECT id,name FROM properties WHERE company_id=? ORDER BY name', (company_id,))}
        marks = ','.join('?' * len(OPEN_REPAIRS))
        repairs = conn.execute(f'''SELECT r.title,r.status,r.urgency,r.reported_on,p.name home FROM repairs r JOIN contracts c ON c.id=r.contract_id
                                   JOIN properties p ON p.id=c.property_id WHERE r.company_id=? AND r.status IN ({marks}) ORDER BY r.id DESC LIMIT 120''',
                               (company_id, *OPEN_REPAIRS)).fetchall()
        tasks = conn.execute('''SELECT k.title,k.status,k.due_date,u.name who,p.name home FROM team_tasks k LEFT JOIN users u ON u.id=k.assignee_id
                                LEFT JOIN properties p ON p.id=k.property_id WHERE k.company_id=? AND k.status<>'done' ORDER BY k.id DESC LIMIT 120''',
                             (company_id,)).fetchall()
    today = local_today()
    days = ', '.join(f"{(today + timedelta(days=n)).strftime('%A')} {(today + timedelta(days=n)).isoformat()}" for n in range(1, 22))
    me = next((p for p in people if p['id'] == user['id']), None)
    system = PROMPT.format(
        today=f"{today.isoformat()} ({today.strftime('%A')})", days=days, lang=lang, categories=', '.join(CATEGORIES), urgencies=', '.join(URGENCIES),
        me_name=me['name'] if me else 'nobody on the team', me_id=me['id'] if me else 'null',
        team=', '.join(f"{p['id']}: {p['name']}" for p in people) or 'none',
        homes='; '.join(f'{i}: {n}' for i, n in homes.items()) or 'none',
        repairs=_mask('; '.join(f"{r['title']} at {r['home']} ({r['status']}, {r['urgency']}, reported {str(r['reported_on'] or '')[:10]})" for r in repairs) or 'none'),
        tasks=_mask('; '.join(f"{t['title']} ({TASK_STEPS.get(t['status'], t['status'])}{', ' + t['who'] if t['who'] else ', nobody yet'}"
                              f"{', by ' + t['due_date'] if t['due_date'] else ''}{', at ' + t['home'] if t['home'] else ''})" for t in tasks) or 'none'))
    if not within_daily_limit():
        raise HTTPException(429, 'The AI has reached its limit for today. Try again tomorrow.')
    model = os.environ.get('KREIN_WORK_AI_MODEL', MODEL).strip() or MODEL
    reply = _complete(system, history, _mask(message), model=model, max_tokens=1500)
    if not reply and os.environ.get('OPENROUTER_API_KEY', '').strip():   # that model did not answer: the portal's usual one
        reply, model = _complete(system, history, _mask(message)), 'usual'
    elif not os.environ.get('OPENROUTER_API_KEY', '').strip():
        model = "gemini"
    if not reply:
        raise HTTPException(502, 'The AI did not answer. Try again in a moment.')
    found = re.search(r'\{.*\}', reply, re.S)
    try:
        parsed = json.loads(found.group(0)) if found else {}
    except ValueError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    repair = repair_draft(parsed.get('repair'), homes)
    task = None if repair else task_draft(parsed.get('task'), people, homes)
    if repair and emergency(message):   # gas, carbon monoxide or fire: always an emergency, whatever the AI said
        repair['urgency'] = 'Emergency'
        if re.search(r'\bgas', message, re.I):
            repair['category'] = 'Heating'
    if task:
        day = weekday_date(message, today)
        if day and (not task['due_date'] or date.fromisoformat(task['due_date']).weekday() != date.fromisoformat(day).weekday()):
            task['due_date'] = day
            parsed['reply'] = 'Here is the task. Check it below and save it.'   # the AI's sentence may name its wrong day
        if not task['assignee_id'] and me and ME.search(message):
            task['assignee_id'] = me['id']
    if repair:
        repair['property_name'] = homes.get(repair['property_id'], '')
    if task:
        task['property_name'] = homes.get(task['property_id'], '')
        task['assignee_name'] = next((p['name'] for p in people if p['id'] == task['assignee_id']), '')
    text = _text(parsed.get('reply'), 800) or (reply[:800] if not found else '')
    return {'reply': text or ('Here is the draft. Check it and save it.' if repair or task else 'Sorry, I could not work that out. Try saying it another way.'),
            'repair': repair, 'task': task, 'model': model}
