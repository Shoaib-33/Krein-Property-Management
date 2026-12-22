'use strict';
/* Maintenance & tasks > Team tasks: a second board next to the repair board, for the team's own small jobs ("order new keys",
   "call the VvE", "send the meter readings"). Four columns: To do, In progress, Waiting, Done. A card moves by dragging it,
   with its button, or with the column list in the task window (also on a phone). A task can be typed straight into the
   To do column; the window adds a note, a person, a home and a day. Done tasks stay 30 days. Server: app/team_tasks.py. */
(() => {
  if (typeof navGroups === 'undefined' || typeof renderPage !== 'function') return;
  const STAFF = ['admin', 'manager', 'property', 'finance'];
  const ops = navGroups.find(g => g[0] === 'OPERATIONS');
  if (ops && !ops[1].some(n => n[0] === 'taskboard')) ops[1].splice(ops[1].findIndex(n => n[0] === 'repairs') + 1, 0, ['taskboard', 'Team tasks', 'calendar']);
  const baseAllowed = allowedPage;
  allowedPage = page => page === 'taskboard' ? !!state.company && STAFF.includes(company().role) : baseAllowed(page);   // its own switch in the access matrix (static/access.js)

  const COLS = [['todo', 'To do', 'Not started yet'], ['doing', 'In progress', 'Someone is on it'], ['waiting', 'Waiting', 'Waiting for someone else'], ['done', 'Done', 'Done in the last 30 days']];
  const NEXT = {todo: ['doing', 'Start'], doing: ['done', 'Done'], waiting: ['doing', 'Continue']};
  const tb = {d: null, company: null, loading: false, error: '', who: ''};
  const todayS = () => state.data.today || today();
  const day = v => v ? dateLabel(String(v).slice(0, 10)) : '';
  const initials = n => String(n || '').split(/\s+/).filter(Boolean).map(w => w[0]).slice(0, 2).join('').toUpperCase();

  async function load(force = false) {
    if (!state.company || tb.loading || (!force && tb.d && tb.company === state.company)) return;
    tb.loading = true;
    try { tb.d = await api(`/api/team-tasks?company_id=${state.company}`); tb.company = state.company; tb.error = ''; }
    catch (err) { tb.error = err.message; }
    tb.loading = false;
    if (state.page === 'taskboard') render();
  }

  function card(t) {
    const late = t.status !== 'done' && t.due_date && t.due_date < todayS(), next = NEXT[t.status];
    const meta = [
      t.property_name ? `<span class="rb-meta">${icon('home')}${e(t.property_name)}</span>` : '',
      t.due_date && t.status !== 'done' ? `<span class="rb-meta${late ? ' late-text' : ''}">${icon('calendar')}${e(day(t.due_date))}</span>` : '',
      t.note ? `<span class="rb-meta">${icon('message')}Note</span>` : '',
    ].join('');
    return `<article class="repair-card rb-card tb-card${late ? ' rb-late' : ''}" data-tb-card="${t.id}" draggable="true">
      <h3>${e(t.title)}</h3>${meta ? `<div class="rb-metas">${meta}</div>` : ''}
      <div class="repair-card-footer"><small>${t.assignee_name ? `<span class="tb-who" title="${e(t.assignee_name)}">${e(initials(t.assignee_name))}</span><span>${e(t.assignee_name.split(' ')[0])}</span>` : '<span class="muted">Nobody yet</span>'}${t.status === 'done' && t.done_at ? ` · <span>${e(day(t.done_at))}</span>` : ''}</small>
        <span><button type="button" class="button small" data-tb-open="${t.id}">Open</button>${next ? `<button type="button" class="button small primary" data-tb-move="${next[0]}" data-id="${t.id}">${e(next[1])} ${icon('arrow')}</button>` : ''}</span></div></article>`;
  }

  function page() {
    const H = heading('Team tasks', 'The team’s own small jobs, from To do to Done. Drag a card to another column, or use its button. Repairs have their own board.',
      `<button type="button" class="button primary" data-tb="new">${icon('plus')}New task</button>`, 'MAINTENANCE');
    if (tb.company !== state.company) { tb.d = null; }
    if (!tb.d && !tb.error) { setTimeout(load); return H + empty('Loading…', ''); }
    if (tb.error && !tb.d) return H + empty('Could not load the tasks', tb.error);
    const people = tb.d.people || [];
    const mine = t => !tb.who || (tb.who === 'none' ? !t.assignee_id : t.assignee_id === Number(tb.who));
    const list = tb.d.tasks.filter(mine);
    const order = (a, b) => String(a.due_date || '9999').localeCompare(String(b.due_date || '9999')) || a.id - b.id;
    const show = `<label class="tb-show">Show <select data-tb-who aria-label="Show the tasks of">
        <option value="">Everyone</option>${people.map(p => `<option value="${p.id}"${String(p.id) === tb.who ? ' selected' : ''}>${e(p.id === state.me.id ? p.name + ' (me)' : p.name)}</option>`).join('')}<option value="none"${tb.who === 'none' ? ' selected' : ''}>Nobody yet</option></select></label>`;
    const cols = COLS.map(([k, title, sub]) => {
      let items = list.filter(t => t.status === k);
      items = k === 'done' ? items.sort((a, b) => String(b.done_at || '').localeCompare(String(a.done_at || ''))) : items.sort(order);
      const quick = k === 'todo' ? `<form class="tb-quick" data-tb-quick><input type="text" maxlength="160" placeholder="Type a task and press Enter" aria-label="New task"><button type="submit" class="button small" aria-label="Add">${icon('plus')}</button></form>` : '';
      return `<section class="board-column rb-col" data-tb-col="${k}"><h3>${e(title)}<span class="muted">${items.length}</span></h3><p class="rb-sub">${e(sub)}</p>${quick}
        ${items.map(card).join('') || '<p class="subtitle rb-empty">Nothing here.</p>'}
        ${k === 'done' && tb.d.older_done ? `<p class="rb-sub">Older done tasks: ${tb.d.older_done}</p>` : ''}</section>`;
    }).join('');
    return H + `<div class="tb-bar">${show}</div><div class="rb tb"><div class="status-board">${cols}</div></div>`;
  }

  function form(t, status, draft) {   // draft: a new task filled in by the AI (static/work_ai.js)
    const people = (tb.d && tb.d.people) || [];
    const v = t || draft;
    const homes = rows('properties').map(p => [p.id, p.name]).sort((a, b) => String(a[1]).localeCompare(String(b[1]), 'nl', {numeric: true}));
    const me = people.some(p => p.id === state.me.id) ? state.me.id : '';
    const fields = [['title', 'What needs doing', 'text', {wide: true, value: v ? v.title : '', placeholder: 'For example: order a new key for the front door'}],
      ['note', 'Note', 'textarea', {wide: true, required: false, value: v ? v.note || '' : ''}],
      selectField('assignee_id', 'Who does it', [['', 'Nobody yet'], ...people.map(p => [p.id, p.name])], {value: t ? t.assignee_id || '' : draft ? draft.assignee_id || '' : me, required: false}),
      ['due_date', 'Done by (optional)', 'date', {value: v ? v.due_date || '' : '', required: false}],
      selectField('property_id', 'Home (optional)', homes, {value: v ? v.property_id || '' : '', optional: true, required: false, wide: true}),
      selectField('status', 'Column', COLS.map(c => [c[0], c[1]]), {value: t ? t.status : status || 'todo'})];
    formModal(t ? 'Task' : 'New task', fields, async data => {
      if (t) await api(`/api/team-tasks/${t.id}`, {method: 'POST', body: data});
      else await api('/api/team-tasks', {method: 'POST', body: {...data, company_id: state.company}});
      await load(true);
    }, {submit: t ? 'Save' : 'Add task', success: t ? 'Task saved.' : 'Task added.',
      intro: draft ? '<p class="muted">Filled in by the AI. Check it and press Add task.</p>' : t ? `<p class="muted">Added by ${e(t.created_by_name || '—')} on ${e(day(t.created_at))}.</p>` : ''});
    if (t) document.querySelector('#record-form .modal-footer')?.insertAdjacentHTML('afterbegin', `<button type="button" class="button danger cal-delete" data-tb="delete" data-id="${t.id}">Delete task</button>`);
  }

  // the AI on this page and the repair board fills in a new task; the team list is loaded first when this board is not open
  window.kreinTeamBoard = {async fromDraft(draft) { if (!tb.d || tb.company !== state.company) { tb.loading = false; await load(true); } form(null, 'todo', draft); }};

  async function move(id, status) {
    const t = tb.d && tb.d.tasks.find(x => x.id === id);
    if (!t || t.status === status) return;
    const was = t.status; t.status = status; if (status === 'done') t.done_at = new Date().toISOString(); render();   // at once on screen
    try { await api(`/api/team-tasks/${id}`, {method: 'POST', body: {status}}); load(true); }
    catch (err) { t.status = was; render(); toast(err.message); }
  }

  const baseRender = renderPage;
  renderPage = () => state.page === 'taskboard' ? page() : baseRender();
  const baseShell = render;
  render = (...a) => { const r = baseShell(...a); document.getElementById('main')?.classList.toggle('rb-page', state.page === 'repairs' || state.page === 'taskboard'); return r; };
  const baseRefresh = refresh;
  refresh = async (...a) => { const r = await baseRefresh(...a); if (state.page === 'taskboard') load(true); else tb.d = null; return r; };

  document.addEventListener('click', async ev => {
    const open = ev.target.closest('[data-tb-open]');
    if (open) { ev.preventDefault(); form(tb.d.tasks.find(x => x.id === Number(open.dataset.tbOpen))); return; }
    const mv = ev.target.closest('[data-tb-move]');
    if (mv) { ev.preventDefault(); move(Number(mv.dataset.id), mv.dataset.tbMove); return; }
    const b = ev.target.closest('[data-tb]');
    if (!b) return;
    if (b.dataset.tb === 'new') form(null);
    else if (b.dataset.tb === 'delete') {
      if (!confirm('Delete this task?')) return;
      try { await api(`/api/team-tasks/${b.dataset.id}`, {method: 'DELETE'}); closeModal(); toast('Task deleted.'); load(true); }
      catch (err) { toast(err.message); }
    }
  });
  document.addEventListener('change', ev => { if (ev.target.matches('[data-tb-who]')) { tb.who = ev.target.value; render(); } });
  // type a task straight into To do: it goes to the person shown, else to me
  document.addEventListener('submit', async ev => {
    const f = ev.target.closest && ev.target.closest('[data-tb-quick]');
    if (!f) return;
    ev.preventDefault();
    const input = f.querySelector('input'), title = input.value.trim();
    if (!title) return;
    input.disabled = true;
    const who = tb.who && tb.who !== 'none' ? tb.who : (tb.d.people || []).some(p => p.id === state.me.id) ? state.me.id : '';
    try { await api('/api/team-tasks', {method: 'POST', body: {company_id: state.company, title, assignee_id: tb.who === 'none' ? '' : who, status: 'todo'}}); await load(true);
      setTimeout(() => document.querySelector('[data-tb-quick] input')?.focus(), 30); }
    catch (err) { toast(err.message); input.disabled = false; }
  });

  // drag a card to another column
  let dragged = null;
  document.addEventListener('dragstart', ev => {
    const c = ev.target.closest && ev.target.closest('[data-tb-card]');
    if (!c) return;
    dragged = Number(c.dataset.tbCard); c.classList.add('rb-dragging');
    ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', String(dragged));
  });
  document.addEventListener('dragend', () => { if (dragged == null) return; dragged = null; document.querySelectorAll('.rb-dragging,.rb-over').forEach(x => x.classList.remove('rb-dragging', 'rb-over')); });
  document.addEventListener('dragover', ev => {
    const col = dragged != null && ev.target.closest && ev.target.closest('[data-tb-col]');
    if (!col) return;
    ev.preventDefault(); ev.dataTransfer.dropEffect = 'move';
    document.querySelectorAll('[data-tb-col].rb-over').forEach(x => x !== col && x.classList.remove('rb-over'));
    col.classList.add('rb-over');
  });
  document.addEventListener('drop', ev => {
    const col = dragged != null && ev.target.closest && ev.target.closest('[data-tb-col]');
    if (!col) return;
    ev.preventDefault();
    const id = dragged; dragged = null;
    col.classList.remove('rb-over');
    move(id, col.dataset.tbCol);
  });
})();
