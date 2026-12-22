"""Ask the AI on the Calendar page: plan an appointment in a sentence ("Tuesday 10:00 at Edisonstraat 108 with Daan,
viewing") or ask about the calendar ("what is on today?", "when is Daan free on Thursday?").

The AI only reads and suggests: a new appointment comes back as a draft that the person checks and saves with the
normal Add appointment (app/appointments.py). Nothing is saved here.

What goes to the AI: today's date, the team's names, the homes' names and the appointments of the coming weeks (title,
time, home, who). No tenant names, rents, notes or contact details. It uses the same AI connection and daily limit as
the Help assistant (OpenRouter, else Gemini)."""
import json
import logging
import os
import re
import urllib.error
import urllib.request
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException

from .clock import local_today
from .db import connect
from .security import authorize, current_user

router = APIRouter()
log = logging.getLogger('krein.calendar_ai')
STAFF = ('admin', 'manager', 'property', 'finance')
TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
MASK = [(re.compile(r'[\w.+-]+@[\w-]+(\.[\w-]+)+'), '[email]'), (re.compile(r'\b[A-Z]{2}\d{2}\s?(?:[A-Z0-9]{4}\s?){2,7}[A-Z0-9]{1,4}\b', re.I), '[iban]'),
        (re.compile(r'(?:\+31|0031|\b06)[\d\s-]{8,}\d'), '[phone]')]

PROMPT = """You help a Dutch property management team with their calendar. Today is {today}. Times are Dutch time.
The coming days, to look up a weekday (use these dates, do not count yourself): {days}
Answer in {lang}. Reply with JSON only, no other text:
{{"reply": "a short, friendly answer (max 3 sentences)",
 "appointment": null or {{"title": "short title", "date": "YYYY-MM-DD", "start": "HH:MM" or "", "end": "HH:MM" or "", "all_day": true/false,
   "owner_id": id of the team member who goes or null, "property_id": id of the home or null, "location": "place when it is not a home, else empty"}}}}
Rules:
- Only fill "appointment" when the person asks to plan, add or move an appointment. Otherwise it is null and "reply" answers the question
  from the appointments below. Never invent appointments.
- Turn words like "tomorrow", "Tuesday" or "next week Thursday" into a date with the list of coming days above. "Thursday" (or
  "donderdag") is the first Thursday in that list after today; "next week Thursday" is the Thursday of the following week.
- No end time given: end one hour after the start. No time at all: ask for it in "reply" and give no appointment, unless they say all day.
- Pick the team member and the home only from the lists below, by their id. If a name or address fits more than one, give no
  appointment and ask which one in "reply". If the home is not in the list, leave property_id null and put the address in location.
- "reply" for a planned appointment says in one sentence what you filled in, so they can check it before saving.

Team: {team}
Homes (id: name): {homes}
Appointments from {start} to {end}: {appointments}"""


def _complete(system, history, message, model=None, max_tokens=700):
    """The AI's raw answer, or None when no AI is set up or it did not answer. OpenRouter first, then Gemini.
    model: an OpenRouter model for this one call (the AI on Maintenance & tasks uses a stronger one, app/work_ai.py)."""
    from .assistant import API, DEFAULT_MODEL, OPENROUTER_API, OPENROUTER_DEFAULT_MODEL
    turns = [{'role': 'user' if h['role'] == 'user' else 'assistant', 'content': h['text']} for h in history] + [{'role': 'user', 'content': message}]
    key = os.environ.get('OPENROUTER_API_KEY', '').strip()
    if key:
        model = model or os.environ.get('KREIN_OPENROUTER_MODEL', OPENROUTER_DEFAULT_MODEL).strip() or OPENROUTER_DEFAULT_MODEL
        body = json.dumps({'model': model, 'messages': [{'role': 'system', 'content': system}] + turns, 'temperature': 0.1, 'max_tokens': max_tokens,
                           'reasoning': {'effort': 'low', 'exclude': True}, 'provider': {'data_collection': 'deny'}}).encode()
        req = urllib.request.Request(OPENROUTER_API, data=body, method='POST', headers={
            'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key, 'User-Agent': 'krein-calendar/1.0', 'X-Title': 'Krein Calendar'})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = (json.load(resp)['choices'][0]['message']['content'] or '').strip()
            if text:
                return text
        except urllib.error.HTTPError as err:
            log.warning('Calendar AI (OpenRouter) failed: HTTP %s', err.code)
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as err:
            log.warning('Calendar AI (OpenRouter) failed: %s', type(err).__name__)
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if key:
        model = os.environ.get('KREIN_GEMINI_MODEL', DEFAULT_MODEL).strip() or DEFAULT_MODEL
        contents = [{'role': 'user' if t['role'] == 'user' else 'model', 'parts': [{'text': t['content']}]} for t in turns]
        body = json.dumps({'systemInstruction': {'parts': [{'text': system}]}, 'contents': contents,
                           'generationConfig': {'temperature': 0.1, 'maxOutputTokens': 700, 'responseMimeType': 'application/json'}}).encode()
        req = urllib.request.Request(API.format(model=model), data=body, method='POST', headers={'Content-Type': 'application/json', 'x-goog-api-key': key})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                parts = json.load(resp)['candidates'][0]['content']['parts']
            return ''.join(p.get('text', '') for p in parts).strip() or None
        except urllib.error.HTTPError as err:
            log.warning('Calendar AI (Gemini) failed: HTTP %s', err.code)
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as err:
            log.warning('Calendar AI (Gemini) failed: %s', type(err).__name__)
    return None


def configured():
    return bool(os.environ.get('OPENROUTER_API_KEY', '').strip() or os.environ.get('GEMINI_API_KEY', '').strip())


def _mask(text):
    for pattern, mask in MASK:
        text = pattern.sub(mask, text)
    return text


def _whole(v):
    try:
        if v is None or isinstance(v, bool) or v == '':
            return None
        return int(v) if str(int(v)) == str(v).strip() else None
    except (TypeError, ValueError):
        return None


def draft(raw, people, homes):
    """Only a sensible appointment from the AI is passed on: a real day, real times, a team member and home from the lists."""
    if not isinstance(raw, dict):
        return None
    title = ' '.join(str(raw.get('title') or '').split())[:120]
    try:
        day = date.fromisoformat(str(raw.get('date') or '')).isoformat()
    except ValueError:
        return None
    all_day = raw.get('all_day') is True
    start, end = str(raw.get('start') or '').strip(), str(raw.get('end') or '').strip()
    if not all_day and not TIME.match(start):
        return None
    if all_day:
        start = end = ''
    elif not TIME.match(end) or end <= start:
        end = ''
    owner = _whole(raw.get('owner_id'))
    home = _whole(raw.get('property_id'))
    return {'title': title or 'Appointment', 'date': day, 'start': start, 'end': end, 'all_day': all_day,
            'owner_id': owner if owner in {p['id'] for p in people} else None,
            'property_id': home if home in {h['id'] for h in homes} else None,
            'location': ' '.join(str(raw.get('location') or '').split())[:200]}


@router.post('/api/calendar/ai')
def ask(data: dict, user=Depends(current_user)):
    from .agenda import APPOINTMENTS, events
    from .appointments import people as team_of
    from .assistant import within_daily_limit
    try:
        company_id = int(data.get('company_id'))
    except (TypeError, ValueError):
        raise HTTPException(422, 'company_id must be a whole number.')
    message = ' '.join(str(data.get('message') or '').split())[:600]
    if not message:
        raise HTTPException(422, 'Type a question or an appointment.')
    history = [{'role': 'user' if h.get('role') == 'user' else 'assistant', 'text': _mask(str(h.get('text') or ''))[:800]}
               for h in (data.get('history') or [])[-6:] if isinstance(h, dict)]
    lang = 'Dutch' if data.get('lang') == 'nl' else 'English'
    with connect() as conn:
        role = authorize(conn, user, company_id, STAFF)
        if not configured():
            raise HTTPException(503, 'The AI is not set up for this workspace.')
        today = local_today()
        start, end = today - timedelta(days=7), today + timedelta(days=60)
        people = team_of(conn, company_id)
        homes = [dict(r) for r in conn.execute('SELECT id,name FROM properties WHERE company_id=? ORDER BY name', (company_id,))]
        items = [x for x in events(conn, company_id, start, end, role) if x['type'] in APPOINTMENTS and not x['done']]
    plan = '; '.join(f"{x['date']} {x['time'] or 'all day'}{'-' + x['end_time'] if x.get('end_time') else ''} {x['title']}"
                     f"{' at ' + x['place'] if x['place'] else ''}{' (' + x['assignee_name'] + ')' if x.get('assignee_name') else ''}" for x in items[:150]) or 'none'
    days = ', '.join(f"{(today + timedelta(days=n)).strftime('%A')} {(today + timedelta(days=n)).isoformat()}" for n in range(1, 22))
    system = PROMPT.format(today=f"{today.isoformat()} ({today.strftime('%A')})", days=days, lang=lang, start=start.isoformat(), end=end.isoformat(),
                           team=', '.join(f"{p['id']}: {p['name']}" for p in people) or 'none',
                           homes='; '.join(f"{h['id']}: {h['name']}" for h in homes) or 'none', appointments=_mask(plan))
    if not within_daily_limit():
        raise HTTPException(429, 'The AI has reached its limit for today. Try again tomorrow.')
    reply = _complete(system, history, _mask(message))
    if not reply:
        raise HTTPException(502, 'The AI did not answer. Try again in a moment.')
    found = re.search(r'\{.*\}', reply, re.S)
    try:
        parsed = json.loads(found.group(0)) if found else {}
    except ValueError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    text = ' '.join(str(parsed.get('reply') or '').split())[:800] or (reply[:800] if not found else '')
    appointment = draft(parsed.get('appointment'), people, homes)
    if appointment:
        appointment['owner_name'] = next((p['name'] for p in people if p['id'] == appointment['owner_id']), '')
        appointment['property_name'] = next((h['name'] for h in homes if h['id'] == appointment['property_id']), '')
    return {'reply': text or ('Here is the appointment. Check it and press Add.' if appointment else 'Sorry, I could not work that out. Try saying it another way.'),
            'appointment': appointment}
