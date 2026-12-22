'use strict';
/* Calendar: every deadline and appointment of the company in one place, each linked to its home or case (case
   deadlines, rent due dates, repair deadlines, contractor appointments, planned maintenance, inspections, contract ends,
   rent indexation, tasks, energy labels). A month grid, a week with the hours of the day, or a list; the colours filter by kind.
   "Connect Google or Outlook" makes a private subscription link; reminders come 7, 3 and 1 days before.
   Server: app/agenda.py. Plugs into app.js without editing it. */
(() => {
  if (typeof navGroups === 'undefined' || typeof renderPage !== 'function') return;
  const STAFF = ['admin', 'manager', 'property', 'finance'];
  const ws = navGroups.find(g => g[0] === 'WORKSPACE');
  if (ws && !ws[1].some(n => n[0] === 'calendar')) ws[1].splice(1, 0, ['calendar', 'Calendar', 'calendar']);
  const baseAllowed = allowedPage;
  allowedPage = page => page === 'calendar' ? !!state.company && STAFF.includes(company().role) : baseAllowed(page);

  const TYPES = {
    case: ['Case deadline', 'case'], appointment: ['Appointment', 'appt'], inspection: ['Inspection', 'appt'], repair: ['Repair deadline', 'repair'],
    maintenance: ['Planned maintenance', 'maint'], invoice: ['Rent due', 'money'], contract: ['Contract ends', 'contract'], contract_notice: ['Contract ends in 3 months', 'contract'],
    indexation_letter: ['Rent increase letter', 'index'], indexation: ['Rent increase starts', 'index'], task: ['Task', 'task'], energy_label: ['Energy label expires', 'label'],
  };
  const GROUPS = [['case', 'Cases'], ['appt', 'Appointments'], ['repair', 'Repairs'], ['maint', 'Maintenance'], ['money', 'Rent due'],
    ['contract', 'Contracts'], ['index', 'Rent increases'], ['task', 'Tasks'], ['label', 'Energy labels']];
  const pad = n => String(n).padStart(2, '0');
  const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const at = s => new Date(s + 'T12:00:00');
  const addDays = (s, n) => { const d = at(s); d.setDate(d.getDate() + n); return iso(d); };
  const todayS = () => state.data.today || today();
  const nl = () => (window.kreinLang || document.documentElement.lang) === 'nl';
  const locale = () => nl() ? 'nl-NL' : 'en-GB';
  const monday = s => addDays(s, -((at(s).getDay() + 6) % 7));
  const ui = {month: todayS().slice(0, 7), week: monday(todayS()), view: innerWidth < 760 ? 'list' : 'month', off: new Set(), day: null, d: null, key: '', loading: false, error: '', feedPath: ''};
  try { const saved = JSON.parse(localStorage.getItem('krein_cal') || '{}'); if (saved.view) ui.view = saved.view; (saved.off || []).forEach(x => ui.off.add(x)); } catch { /* storage unavailable */ }
  const remember = () => { try { localStorage.setItem('krein_cal', JSON.stringify({view: ui.view, off: [...ui.off]})); } catch { /* storage unavailable */ } };

  function range() {
    const first = ui.month + '-01', d = at(first), back = (d.getDay() + 6) % 7;   // the grid starts on the Monday
    const start = addDays(first, -back);
    return {first, start, end: addDays(start, 41)};
  }
  async function load(force = false) {
    if (!state.company) return;
    const r = range(), key = `${state.company}|${r.start}|${r.end}`;
    if (ui.loading || (!force && key === ui.key && ui.d)) return;
    ui.loading = true; ui.key = key;
    try { ui.d = await api(`/api/calendar?company_id=${state.company}&start=${r.start}&end=${r.end}`); ui.error = ''; }
    catch (err) { ui.error = err.message; }
    ui.loading = false;
    if (state.page === 'calendar') render();
  }

  // the team's own appointments (app/appointments.py): one colour per person
  const people = () => (ui.d && ui.d.people) || [];
  const colourOf = id => { const i = people().findIndex(p => p.id === id); return i < 0 ? '' : ` who-${i % 8}`; };   // the colours are in polish.css
  // an appointment for nobody in particular is in the "General" calendar (boss, 23-12-2026: Ralph, Johnny and General)
  const tint = x => !x.own ? '' : x.owner_id ? colourOf(x.owner_id) : ' who-g';
  const whoKey = x => 'who:' + (x.owner_id || 'g');   // person filter: hidden people are kept in ui.off like the kinds
  const span = x => x.time ? e(x.time) + (x.end_time ? '–' + e(x.end_time) : '') : '';
  const group = x => (TYPES[x.type] || ['', 'task'])[1];
  const label = x => (TYPES[x.type] || [x.type])[0];
  const shown = () => (ui.d ? ui.d.events : []).filter(x => !ui.off.has(group(x)) && !(x.own && ui.off.has(whoKey(x))));
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);   // "maandag 16 november" starts with a capital, the month stays small
  const dayName = (s, long = true) => cap(new Intl.DateTimeFormat(locale(), long ? {weekday: 'long', day: 'numeric', month: 'long'} : {weekday: 'short'}).format(at(s)));
  const monthName = m => cap(new Intl.DateTimeFormat(locale(), {month: 'long', year: 'numeric'}).format(at(m + '-01')));

  function item(x, i) {
    const state_ = x.done ? `<span class="badge green">Done</span>` : x.late ? `<span class="badge red">Overdue</span>` : '';
    const prio = x.type === 'case' && window.kreinCases ? window.kreinCases.priority(x.priority) : '';
    return `<button type="button" class="cal-item g-${group(x)}${tint(x)}${x.done ? ' is-done' : ''}${x.late ? ' is-late' : ''}" data-cal-ev="${i}">
      <span class="cal-dot"></span><span class="cal-item-time">${span(x)}</span>
      <span class="cal-item-main"><span class="cal-item-kind"><span>${e(x.own ? 'Own appointment' : label(x))}</span>${x.kind ? `<span> · </span><span>${e(x.kind)}</span>` : ''}</span><strong>${e(x.title)}</strong>
        ${x.place ? `<small>${icon('home')} ${e(x.place)}</small>` : ''}${x.note && x.note !== x.place ? `<small>${e(x.note)}</small>` : ''}${x.assignee_name ? `<small>${icon('users')} ${e(x.assignee_name)}</small>` : ''}</span>
      <span class="cal-item-tags">${prio}${state_}</span><span class="chev">${icon('arrow')}</span></button>`;
  }

  function monthView(list) {
    const r = range(), by = {};
    list.forEach((x, i) => (by[x.date] ||= []).push([x, i]));
    const t = todayS();
    const heads = [0, 1, 2, 3, 4, 5, 6].map(n => `<div class="cal-dow">${e(dayName(addDays(r.start, n), false))}</div>`).join('');
    const cells = [...Array(42).keys()].map(n => {
      const d = addDays(r.start, n), evs = by[d] || [], other = d.slice(0, 7) !== ui.month;
      const pills = evs.slice(0, 3).map(([x, i]) => `<button type="button" class="cal-pill g-${group(x)}${tint(x)}${x.done ? ' is-done' : ''}${x.late ? ' is-late' : ''}" data-cal-ev="${i}" title="${e(label(x) + ': ' + x.title + (x.place ? ' – ' + x.place : ''))}">${x.time ? `<b>${e(x.time)}</b> ` : ''}${e(x.title)}</button>`).join('');
      const more = evs.length > 3 ? `<button type="button" class="cal-more" data-cal-day="${d}">+${evs.length - 3} more</button>` : '';
      return `<div class="cal-cell${other ? ' is-other' : ''}${d === t ? ' is-today' : ''}${d === ui.day ? ' is-picked' : ''}" data-cal-day="${d}">
        <span class="cal-num">${Number(d.slice(8))}</span>${pills}${more}</div>`;
    }).join('');
    const pick = ui.day && by[ui.day] ? by[ui.day] : null;
    const addHere = ui.day ? `<div class="actions"><button type="button" class="button small primary" data-cal="add" data-day="${ui.day}">${icon('plus')}Add appointment on this day</button></div>` : '';
    const dayList = ui.day ? panel(dayName(ui.day), pick ? `${pick.length} ${pick.length === 1 ? 'item' : 'items'}` : 'Nothing on this day.',
      (pick ? `<div class="cal-list">${pick.map(([x, i]) => item(x, i)).join('')}</div>` : '') + addHere) : '';
    return `<div class="cal-grid" role="grid">${heads}${cells}</div>${dayList}`;
  }

  // the week: the hours of the day down the side, each appointment at its time; things without a time in a row on top.
  // A click on an empty hour adds an appointment then.
  const HOUR = 48;   // pixels per hour
  const mins = t => { const [h, m] = String(t).split(':').map(Number); return h * 60 + (m || 0); };
  function weekView(list) {
    const days = [0, 1, 2, 3, 4, 5, 6].map(n => addDays(ui.week, n)), t = todayS();
    const idx = list.map((x, i) => [x, i]).filter(([x]) => days.includes(x.date));
    const timed = idx.filter(([x]) => x.time), allDay = idx.filter(([x]) => !x.time);
    let from = 7, to = 20;   // hours shown: 07:00 to 20:00, wider when something is earlier or later
    timed.forEach(([x]) => { from = Math.min(from, Math.floor(mins(x.time) / 60)); to = Math.max(to, Math.ceil((x.end_time ? mins(x.end_time) : mins(x.time) + 60) / 60)); });
    to = Math.min(24, Math.max(to, from + 1));
    const hours = [...Array(to - from).keys()].map(n => from + n);
    const head = `<div class="cw-corner"></div>${days.map(d => `<div class="cw-day-head${d === t ? ' is-today' : ''}"><span>${e(dayName(d, false))}</span><strong>${Number(d.slice(8))}</strong></div>`).join('')}`;
    const top = `<div class="cw-allday-label">All day</div>${days.map(d => `<div class="cw-allday${d === t ? ' is-today' : ''}">${allDay.filter(([x]) => x.date === d).map(([x, i]) =>
      `<button type="button" class="cal-pill g-${group(x)}${tint(x)}${x.done ? ' is-done' : ''}${x.late ? ' is-late' : ''}" data-cal-ev="${i}" title="${e(label(x) + ': ' + x.title + (x.place ? ' – ' + x.place : ''))}">${e(x.title)}</button>`).join('')}</div>`).join('')}`;
    const cols = days.map(d => {
      // appointments at the same time sit next to each other
      const mine = timed.filter(([x]) => x.date === d).map(([x, i]) => ({x, i, s: mins(x.time), e: Math.max(mins(x.time) + 30, x.end_time ? mins(x.end_time) : mins(x.time) + 60)})).sort((a, b) => a.s - b.s || b.e - a.e);
      const lanes = [];
      mine.forEach(m => { let k = lanes.findIndex(end => end <= m.s); if (k < 0) { k = lanes.length; lanes.push(0); } lanes[k] = m.e; m.lane = k; });
      mine.forEach(m => { m.n = Math.max(...mine.filter(o => o.s < m.e && o.e > m.s).map(o => o.lane)) + 1; });
      const slots = hours.map(h => `<button type="button" class="cw-slot" data-cal-slot="${d}T${pad(h)}:00" aria-label="${e(dayName(d))} ${pad(h)}:00"></button>`).join('');
      const evs = mine.map(m => `<button type="button" class="cw-ev g-${group(m.x)}${tint(m.x)}${m.x.done ? ' is-done' : ''}${m.x.late ? ' is-late' : ''}" data-cal-ev="${m.i}"
        data-cw="${(m.s - from * 60) / 60 * HOUR}|${Math.max(20, (m.e - m.s) / 60 * HOUR - 2)}|${m.lane / Math.max(m.n, m.lane + 1) * 100}|${100 / Math.max(m.n, m.lane + 1)}"
        title="${e(label(m.x) + ': ' + m.x.title + (m.x.place ? ' – ' + m.x.place : ''))}"><b>${span(m.x)}</b><span>${e(m.x.title)}</span>${m.x.place ? `<small>${e(m.x.place)}</small>` : ''}</button>`).join('');
      const now = d === t ? (() => { const n = new Date(), v = n.getHours() * 60 + n.getMinutes(); return v >= from * 60 && v <= to * 60 ? `<span class="cw-now" data-cw="${(v - from * 60) / 60 * HOUR}"></span>` : ''; })() : '';
      return `<div class="cw-col${d === t ? ' is-today' : ''}" data-cw-h="${hours.length * HOUR}">${slots}${evs}${now}</div>`;
    }).join('');
    const gutter = `<div class="cw-hours">${hours.map(h => `<span>${pad(h)}:00</span>`).join('')}</div>`;
    return `<div class="cal-week"><div class="cw-head">${head}</div><div class="cw-head cw-top">${top}</div><div class="cw-body">${gutter}${cols}</div></div>`;
  }

  function listView(list) {
    const days = {};
    list.filter(x => x.date.slice(0, 7) === ui.month).forEach(x => (days[x.date] ||= []).push(x));
    const keys = Object.keys(days).sort();
    if (!keys.length) return empty('Nothing in this month', 'Your appointments show here. Use Add appointment to plan one.');
    const idx = new Map(list.map((x, i) => [x, i]));
    return keys.map(d => `<section class="cal-day${d === todayS() ? ' is-today' : ''}"><h3>${e(dayName(d))}${d === todayS() ? ` <span class="badge blue">Today</span>` : ''}</h3>
      <div class="cal-list">${days[d].map(x => item(x, idx.get(x))).join('')}</div></section>`).join('');
  }

  function page() {
    const H = heading('Calendar', 'Your own appointments: repair visits, contractor work and inspections. Deadlines and reminders are on the dashboard and under Tasks.',
      `<button type="button" class="button" data-cal="feed">${icon('calendar')}Connect Google or Outlook</button>${ui.d && ui.d.ai ? `<button type="button" class="button" data-cal="ai">${icon('message')}Ask the AI</button>` : ''}<button type="button" class="button primary" data-cal="add">${icon('plus')}Add appointment</button>`, 'CALENDAR');
    if (!ui.d && !ui.error) { setTimeout(load); return H + empty('Loading…', ''); }
    if (ui.error) return H + empty('Could not load the calendar', ui.error);
    const list = shown(), all = ui.d.events;
    const late = all.filter(x => x.late && x.date.slice(0, 7) <= ui.month).length;
    const wk = ui.view === 'week', end = addDays(ui.week, 6);
    const weekTitle = () => { const f = o => new Intl.DateTimeFormat(locale(), o).format(at(ui.week)), g = o => new Intl.DateTimeFormat(locale(), o).format(at(end));
      return ui.week.slice(0, 7) === end.slice(0, 7) ? `${Number(ui.week.slice(8))} – ${g({day: 'numeric', month: 'long', year: 'numeric'})}` : `${f({day: 'numeric', month: 'short'})} – ${g({day: 'numeric', month: 'short', year: 'numeric'})}`; };
    const isNow = wk ? ui.week === monday(todayS()) : ui.month === todayS().slice(0, 7);
    const viewBtn = (v, name) => `<button type="button" class="${ui.view === v ? 'active' : ''}" data-cal-view="${v}" aria-pressed="${ui.view === v}">${name}</button>`;
    const bar = `<div class="cal-bar"><div class="cal-nav"><button type="button" class="icon-button" data-cal="prev" aria-label="${wk ? 'Previous week' : 'Previous month'}">&lsaquo;</button>
        <h2 translate="no">${e(wk ? weekTitle() : monthName(ui.month))}</h2><button type="button" class="icon-button" data-cal="next" aria-label="${wk ? 'Next week' : 'Next month'}">&rsaquo;</button>
        <button type="button" class="button small" data-cal="today" ${isNow ? 'disabled' : ''}>Today</button></div>
      <div class="cal-views" role="group" aria-label="View">${viewBtn('month', 'Month')}${viewBtn('week', 'Week')}${viewBtn('list', 'List')}</div></div>`;
    const counts = {};
    all.forEach(x => { counts[group(x)] = (counts[group(x)] || 0) + 1; });
    const chips = `<div class="cal-filters" role="group" aria-label="Show">${GROUPS.filter(([g]) => counts[g]).map(([g, name]) => `<button type="button" class="cal-chip g-${g}${ui.off.has(g) ? ' is-off' : ''}" data-cal-type="${g}" aria-pressed="${!ui.off.has(g)}"><span class="cal-dot"></span>${e(name)} <span class="count">${counts[g]}</span></button>`).join('')}
      ${late ? `<span class="cal-late">${icon('clock')} ${late} past ${late === 1 ? 'its date' : 'their date'}</span>` : ''}</div>`;
    // one chip per calendar: every team member and General; a click hides or shows that person's appointments
    const own = all.filter(x => x.own), per = {};
    own.forEach(x => { per[whoKey(x)] = (per[whoKey(x)] || 0) + 1; });
    const cals = [...people().map(p => ['who:' + p.id, p.name, colourOf(p.id).trim()]), ['who:g', 'General', 'who-g']];
    const legend = own.length || people().length > 1 ? `<div class="cal-people" role="group" aria-label="Calendars">${cals.map(([k, name, cls]) => `<button type="button" class="cal-chip ${cls}${ui.off.has(k) ? ' is-off' : ''}" data-cal-type="${k}" aria-pressed="${!ui.off.has(k)}"><span class="cal-dot"></span><span${k === 'who:g' ? '' : ' translate="no"'}>${e(name)}</span> <span class="count">${per[k] || 0}</span></button>`).join('')}</div>` : '';
    const cal = `<section class="panel cal-panel">${bar}${chips}${legend}${ui.view === 'month' ? monthView(list) : wk ? weekView(list) : listView(list)}</section>`;
    if (ai.open && ui.d.ai) { setTimeout(aiAfterRender); return H + `<div class="cal-with-ai">${cal}${aiPanel()}</div>`; }
    return H + cal;
  }

  function appointmentForm(edit, day, preset, slot) {   // slot: {start, end} from a click on an hour in the week
    const x = edit || preset || null;   // preset: a draft from the AI, saved as a new appointment
    const homes = rows('properties').map(p => [p.id, p.name]).sort((a, b) => String(a[1]).localeCompare(String(b[1]), 'nl', {numeric: true}));
    const who = [['', 'General (nobody in particular)'], ...people().map(p => [p.id, p.name])];
    const mine = people().some(p => p.id === state.me.id) ? state.me.id : '';
    const fields = [['title', 'Title', 'text', {wide: true, value: x ? x.title : '', placeholder: 'For example: viewing with a new tenant'}],
      ['date', 'Day', 'date', {value: x ? x.date : day || todayS()}],
      selectField('owner_id', 'Who goes', who, {value: x ? x.owner_id || '' : mine, required: false}),
      ['start', 'From', 'time', {value: x ? x.time || '' : slot ? slot.start : '09:00', required: false}],
      ['end', 'Until', 'time', {value: x ? x.end_time || '' : slot ? slot.end : '10:00', required: false}],
      ['all_day', 'All day', 'checkbox', {value: x ? !x.time : false, required: false}],
      selectField('property_id', 'Home', homes, {value: x ? x.property_id || '' : '', optional: true, required: false, wide: true}),
      ['location', 'Location', 'text', {wide: true, required: false, value: x ? x.location || '' : '', placeholder: 'Only when it is not at the home, for example the office'}],
      ['notes', 'Notes', 'textarea', {wide: true, required: false, value: x ? x.notes || '' : ''}]];
    const onSaved = preset && preset.onSaved;
    formModal(edit ? 'Appointment' : 'Add appointment', fields, async data => {
      const body = {...data, company_id: state.company};
      if (edit) await api(`/api/appointments/${edit.appointment_id}`, {method: 'POST', body});
      else await api('/api/appointments', {method: 'POST', body});
      ui.month = data.date.slice(0, 7); ui.week = monday(data.date); ui.day = data.date; if (onSaved) onSaved();
    }, {submit: edit ? 'Save changes' : 'Add appointment', success: edit ? 'Appointment saved.' : 'Appointment added.'});
    const form = document.getElementById('record-form');
    const times = () => { const off = form.all_day.checked; form.start.disabled = off; form.end.disabled = off; };
    form.all_day.addEventListener('change', times); times();
    if (edit) form.querySelector('.modal-footer').insertAdjacentHTML('afterbegin', `<button type="button" class="button danger cal-delete" data-cal="delete" data-id="${edit.appointment_id}">Delete appointment</button>`);
  }

  // ---- Ask the AI (app/calendar_ai.py): plan an appointment in a sentence, or ask about the calendar ----
  const ai = {open: false, chat: [], busy: false, text: ''};
  const asDraft = a => ({title: a.title, date: a.date, time: a.all_day ? '' : a.start, end_time: a.end || '', owner_id: a.owner_id, property_id: a.property_id, location: a.location || ''});
  function aiCard(a, i) {
    const when = `${dayName(a.date)}${a.all_day ? ' · ' + 'all day' : ' · ' + a.start + (a.end ? '–' + a.end : '')}`;
    return `<div class="cal-ai-card${a.saved ? ' is-saved' : ''}"><strong>${e(a.title)}</strong><span>${icon('calendar')} ${e(when)}</span>
      ${a.property_name || a.location ? `<span>${icon('home')} ${e(a.property_name || a.location)}</span>` : ''}${a.owner_name ? `<span>${icon('users')} ${e(a.owner_name)}</span>` : ''}
      <div class="actions">${a.saved ? `<span class="badge green">Added to the calendar</span>` : `<button type="button" class="button small primary" data-cal="ai-add" data-i="${i}">${icon('plus')}Add</button><button type="button" class="button small" data-cal="ai-edit" data-i="${i}">Change</button>`}</div></div>`;
  }
  function aiPanel() {
    const intro = `<div class="cal-ai-intro"><p>Plan an appointment in one sentence, or ask what is planned.</p>
      <div class="cal-ai-tries">${['What is on today?', 'What is planned this week?', 'Tomorrow 10:00 viewing at a home, with me']
        .map(t => `<button type="button" class="cal-chip" data-cal-try="${e(t)}">${e(t)}</button>`).join('')}</div></div>`;
    const msgs = ai.chat.map((m, i) => `<div class="cal-ai-msg ${m.role}"><p>${e(m.text)}</p>${m.appt ? aiCard(m.appt, i) : ''}</div>`).join('');
    return `<aside class="panel cal-ai" aria-label="Ask the AI"><div class="cal-ai-head"><strong>${icon('message')} Ask the AI</strong><button type="button" class="icon-button" data-cal="ai-close" aria-label="Close">${icon('close')}</button></div>
      <div class="cal-ai-log" id="cal-ai-log">${ai.chat.length ? msgs : intro}${ai.busy ? '<div class="cal-ai-msg assistant"><p class="muted">Thinking…</p></div>' : ''}</div>
      <form class="cal-ai-form" id="cal-ai-form"><textarea id="cal-ai-input" rows="2" maxlength="600" placeholder="${e(window.kreinT ? kreinT('For example: Tuesday 10:00 viewing at Edisonstraat 108 with Daan') : 'For example: Tuesday 10:00 viewing at Edisonstraat 108 with Daan')}">${e(ai.text)}</textarea>
      <button type="submit" class="button primary" ${ai.busy ? 'disabled' : ''}>Send</button></form><small class="muted cal-ai-note">The AI suggests; nothing is saved until you press Add. It sees the team, the homes and the appointments, no tenant details.</small></aside>`;
  }
  async function aiSend(text) {
    text = String(text || '').trim();
    if (!text || ai.busy) return;
    const history = ai.chat.map(m => ({role: m.role, text: m.text}));
    ai.chat.push({role: 'user', text}); ai.text = ''; ai.busy = true; render();
    try {
      const r = await api('/api/calendar/ai', {method: 'POST', body: {company_id: state.company, message: text, history, lang: nl() ? 'nl' : 'en'}});
      ai.chat.push({role: 'assistant', text: r.reply, appt: r.appointment});
      if (r.appointment) { ui.month = r.appointment.date.slice(0, 7); ui.day = r.appointment.date; load(true); }
    } catch (err) { ai.chat.push({role: 'assistant', text: err.message}); }
    ai.busy = false; render();
  }
  function aiAfterRender() {
    const log = document.getElementById('cal-ai-log'); if (log) log.scrollTop = log.scrollHeight;
  }

  function openItem(x) {
    if (!x) return;
    if (x.own) { appointmentForm(x); return; }
    if (x.property_id && typeof showProperty === 'function') {
      showProperty(x.property_id);
      if (x.type === 'case') { let n = 0; const t = setInterval(() => { const el = document.getElementById('pf-cases'); if (el || ++n > 20) { clearInterval(t); el && el.scrollIntoView({behavior: 'smooth', block: 'start'}); } }, 150); }
      return;
    }
    const pageId = x.page || (x.type === 'task' ? 'tasks' : null);
    if (pageId && allowedPage(pageId)) { state.page = pageId; state.filter = 'All'; render(); scrollTo(0, 0); }
  }

  function feedDialog() {
    const has = ui.d && ui.d.feed, url = ui.feedPath ? location.origin + ui.feedPath : '';
    const steps = (nl() ? `<ol class="cal-steps" translate="no"><li><strong>Google Agenda</strong> (op een computer): Andere agenda's <b>+</b> &gt; Via URL &gt; plak de link &gt; Agenda toevoegen.</li>
      <li><strong>Outlook</strong>: Agenda toevoegen &gt; Abonneren vanaf internet &gt; plak de link &gt; Importeren.</li></ol>`
      : `<ol class="cal-steps"><li><strong>Google Calendar</strong> (on a computer): Other calendars <b>+</b> &gt; From URL &gt; paste the link &gt; Add calendar.</li>
      <li><strong>Outlook</strong>: Add calendar &gt; Subscribe from web &gt; paste the link &gt; Import.</li></ol>`) + `
      <p class="muted">Google and Outlook check the link a few times a day, so a change can take some hours to show. The calendar shows the address of the home, never the tenant's name.</p>`;
    const link = url ? `<label class="cal-link"><span>Your private link</span><input type="text" readonly value="${e(url)}" data-cal-url></label>
        <div class="actions"><button type="button" class="button primary" data-cal="copy">Copy link</button></div>
        <p class="notice warning">${icon('lock')}<span>Anyone with this link can see the dates. Do not share it. It stops working when you leave the team or make a new link.</span></p>${steps}`
      : has ? `<p>You already have a link. It is shown only once, when it is made. To add the calendar again, make a new link: the old one then stops working.</p>
        <div class="actions"><button type="button" class="button primary" data-cal="feed-new">Make a new link</button><button type="button" class="button" data-cal="feed-stop">Stop my link</button></div>`
      : `<p>Show your appointments in your own Google Calendar or Outlook. The software makes a private link that you add there once; it stays up to date by itself.</p>
        <div class="actions"><button type="button" class="button primary" data-cal="feed-new">Make my private link</button></div>`;
    const mail = `<label class="cal-mail"><input type="checkbox" data-cal-mail ${ui.d && ui.d.email_reminders ? 'checked' : ''}> <span><strong>Email me reminders</strong><small>7, 3 and 1 days before a deadline or appointment. You always get a notice in the software (the bell).</small></span></label>`;
    modal('Connect Google or Outlook', `<div class="cal-feed">${link}<hr>${mail}</div>`);
  }

  const baseRender = renderPage;
  renderPage = () => state.page === 'calendar' ? page() : baseRender();
  function placeWeek() {
    document.querySelectorAll('.cw-col[data-cw-h]').forEach(c => { c.style.height = c.dataset.cwH + 'px'; });
    document.querySelectorAll('.cw-hours span').forEach(s => { s.style.height = HOUR + 'px'; });
    document.querySelectorAll('.cal-week [data-cw]').forEach(el => {
      const [top, h, left, w] = el.dataset.cw.split('|').map(Number);
      el.style.top = top + 'px';
      if (h != null && !Number.isNaN(h)) { el.style.height = h + 'px'; el.style.left = `calc(${left}% + 2px)`; el.style.width = `calc(${w}% - 4px)`; }
    });
  }
  const baseDraw = render;
  render = (...a) => { const r = baseDraw(...a); if (state.page === 'calendar') placeWeek(); return r; };
  const baseRefresh = refresh;
  refresh = async (...a) => { const r = await baseRefresh(...a); if (state.page === 'calendar') load(true); else ui.d = null; return r; };

  document.addEventListener('click', async ev => {
    const evBtn = ev.target.closest('[data-cal-ev]');
    if (evBtn && ui.d) { ev.preventDefault(); openItem(shown()[Number(evBtn.dataset.calEv)]); return; }
    const dayEl = ev.target.closest('[data-cal-day]');
    if (dayEl && state.page === 'calendar') { ui.day = ui.day === dayEl.dataset.calDay && !ev.target.closest('.cal-more') ? null : dayEl.dataset.calDay; render(); return; }
    const slot = ev.target.closest('[data-cal-slot]');
    if (slot && ui.d) { ev.preventDefault(); const [d, h] = slot.dataset.calSlot.split('T'); appointmentForm(null, d, null, {start: h, end: pad(Math.min(23, Number(h.slice(0, 2)) + 1)) + ':00'}); return; }
    const v = ev.target.closest('[data-cal-view]');
    if (v) {
      ui.view = v.dataset.calView; remember();
      // the week shown is the chosen day's, else today's when it is in this month, else the month's first week; and back
      if (ui.view === 'week') ui.week = monday(ui.day && ui.day.slice(0, 7) === ui.month ? ui.day : todayS().slice(0, 7) === ui.month ? todayS() : ui.month + '-01');
      render(); return;
    }
    const t = ev.target.closest('[data-cal-type]');
    if (t) { const g = t.dataset.calType; ui.off.has(g) ? ui.off.delete(g) : ui.off.add(g); remember(); render(); return; }
    const b = ev.target.closest('[data-cal]');
    if (!b) return;
    const act = b.dataset.cal;
    const move = n => {
      if (ui.view === 'week') {   // a week; its data comes with the month of its Monday (that month's grid holds the whole week)
        ui.week = addDays(ui.week, 7 * n); const m = ui.week.slice(0, 7);
        if (m !== ui.month) { ui.month = m; ui.d = null; load(); }
        ui.day = null; render(); return;
      }
      const d = at(ui.month + '-01'); d.setMonth(d.getMonth() + n); ui.month = iso(d).slice(0, 7); ui.day = null; ui.d = null; render(); load();
    };
    if (act === 'prev') move(-1);
    else if (act === 'next') move(1);
    else if (act === 'today') { ui.month = todayS().slice(0, 7); ui.week = monday(todayS()); ui.day = todayS(); ui.d = null; render(); load(); }
    else if (act === 'feed') feedDialog();
    else if (act === 'ai') { ai.open = !ai.open; render(); if (ai.open) setTimeout(() => document.getElementById('cal-ai-input')?.focus(), 50); }
    else if (act === 'ai-close') { ai.open = false; render(); }
    else if (act === 'ai-add' || act === 'ai-edit') {
      const m = ai.chat[Number(b.dataset.i)], a = m && m.appt; if (!a || a.saved) return;
      if (act === 'ai-edit') { appointmentForm(null, a.date, {...asDraft(a), onSaved: () => { a.saved = true; }}); return; }
      try {
        await api('/api/appointments', {method: 'POST', body: {company_id: state.company, title: a.title, date: a.date, start: a.start, end: a.end, all_day: a.all_day, owner_id: a.owner_id || '', property_id: a.property_id || '', location: a.location || '', notes: ''}});
        a.saved = true; ui.month = a.date.slice(0, 7); ui.day = a.date; toast('Appointment added.'); load(true);
      } catch (err) { toast(err.message); }
    }
    else if (act === 'add') appointmentForm(null, b.dataset.day || (ui.day && ui.day.slice(0, 7) === ui.month ? ui.day : ''));
    else if (act === 'delete') {
      if (!confirm('Delete this appointment?')) return;
      try { await api(`/api/appointments/${b.dataset.id}`, {method: 'DELETE'}); closeModal(); toast('Appointment deleted.'); load(true); }
      catch (err) { toast(err.message); }
    }
    else if (act === 'feed-new') {
      try { ui.feedPath = (await api('/api/calendar/feed', {method: 'POST', body: {company_id: state.company}})).path; if (ui.d) ui.d.feed = true; feedDialog(); }
      catch (err) { toast(err.message); }
    } else if (act === 'feed-stop') {
      if (!confirm('Stop your calendar link? Google or Outlook will no longer show the dates.')) return;
      try { await api(`/api/calendar/feed?company_id=${state.company}`, {method: 'DELETE'}); ui.feedPath = ''; if (ui.d) ui.d.feed = false; closeModal(); toast('Your calendar link no longer works.'); }
      catch (err) { toast(err.message); }
    } else if (act === 'copy') {
      const input = document.querySelector('[data-cal-url]');
      try { await navigator.clipboard.writeText(input.value); toast('Link copied.'); } catch { input.select(); document.execCommand('copy'); toast('Link copied.'); }
    }
  });
  document.addEventListener('click', ev => { const t = ev.target.closest('[data-cal-try]'); if (t) { ev.preventDefault(); aiSend(t.dataset.calTry); } });
  document.addEventListener('submit', ev => { if (ev.target.id !== 'cal-ai-form') return; ev.preventDefault(); aiSend(document.getElementById('cal-ai-input').value); });
  document.addEventListener('input', ev => { if (ev.target.id === 'cal-ai-input') ai.text = ev.target.value; });
  document.addEventListener('keydown', ev => { if (ev.target.id === 'cal-ai-input' && ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); aiSend(ev.target.value); } });
  document.addEventListener('change', async ev => {
    if (!ev.target.matches('[data-cal-mail]')) return;
    const on = ev.target.checked;
    try { await api('/api/calendar/email-reminders', {method: 'POST', body: {company_id: state.company, on}}); if (ui.d) ui.d.email_reminders = on; toast(on ? 'You will get reminder emails.' : 'No more reminder emails.'); }
    catch (err) { ev.target.checked = !on; toast(err.message); }
  });
  window.kreinCalendar = {open: openItem, TYPES};
})();
