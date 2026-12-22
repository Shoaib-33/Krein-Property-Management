'use strict';
/* The repair board (Maintenance, its first page, full screen): the tenant repair requests in the five steps the office uses:
   New, In progress, Waiting for tenant, Waiting for contractor, Finished. A card moves by dragging it to another column,
   with its "next step" button, or with the step list in the repair window. Waiting for tenant asks what we need from the
   tenant (they get that message; their answer moves the card back to In progress); Waiting for contractor asks who, and the
   appointment when there is one; Finished asks for the report and a photo of the finished work. Each repair keeps its internal notes and files; finished repairs stay in the home's
   Maintenance history (Maintenance tab). */
(() => {
  if (typeof repairsPage !== 'function') return;
  const OPEN_STATES = ['requested', 'received', 'triaged', 'reopened'];
  const COLS = [
    ['new', 'New', 'New requests, not planned yet', OPEN_STATES],
    ['work', 'In progress', 'We are working on it', ['in progress', 'waiting']],
    ['tenant', 'Waiting for tenant', 'We need something from the tenant', ['waiting tenant']],
    ['contractor', 'Waiting for contractor', 'Appointment planned, or waiting for one', ['planned', 'waiting contractor']],
    ['done', 'Finished', 'Finished in the last 30 days', ['done', 'closed']],
  ];
  const colOf = r => (COLS.find(c => c[3].includes(r.status)) || [null])[0];
  const canMove = () => ['admin', 'manager', 'property', 'landlord'].includes(company().role);
  const day = v => v ? dateLabel(String(v).slice(0, 10)) : '';
  const when = v => v ? day(v) + (String(v).length > 10 ? ' ' + String(v).slice(11, 16) : '') : '';
  const addDays = (d, n) => { const x = new Date(d + 'T12:00:00'); x.setDate(x.getDate() + n); return x.toLocaleDateString('en-CA'); };
  const todayS = () => state.data.today || today();
  const liveJob = r => rows('work_orders').filter(w => w.repair_id === r.id && !['completed', 'closed', 'cancelled', 'declined'].includes(w.status)).sort((a, b) => b.id - a.id)[0];
  const who = r => { const w = liveJob(r); return w ? (byId('contractors', w.contractor_id) || {}).name || '' : r.assigned_to || ''; };
  const visit = r => r.appointment_at || (liveJob(r) || {}).scheduled_for || '';
  const updates = r => rows('repair_updates').filter(u => u.repair_id === r.id);
  const fileIds = r => [...new Set([...updates(r).filter(u => u.document_id).map(u => u.document_id), ...(r.completion_document_id ? [r.completion_document_id] : [])])];
  const notes = r => updates(r).filter(u => !u.tenant_visible);   // the internal notes: only the team sees them
  const homeName = r => (propertyFor(r.contract_id) || {}).name || '';
  const NEXT = {new: ['work', 'Start'], work: ['done', 'Mark done'], tenant: ['work', 'Continue'], contractor: ['done', 'Mark done']};

  const T = s => (window.kreinT ? window.kreinT(s) : s);
  const PRIO = r => r.urgency === 'Emergency' ? ['Emergency', 'red', 'high'] : r.urgency === 'Urgent' ? ['High priority', 'red', 'high'] : ['Normal priority', 'amber', 'normal'];
  const COL_IC = {new: 'file', work: 'wrench', tenant: 'users', contractor: 'clock', done: 'check'};
  const address = r => { const p = propertyFor(r.contract_id) || {}; return [p.address || p.name, p.city].filter(Boolean).join(', '); };
  const dueOf = r => String(visit(r) || r.due_date || '').slice(0, 10);

  function card(r, col) {
    const asked = r.status === 'requested';
    const late = !['done', 'closed'].includes(r.status) && !asked && r.due_date && r.due_date < todayS();
    const nNotes = notes(r).length, nFiles = fileIds(r).length;
    const person = who(r), appt = visit(r), pr = PRIO(r);
    const next = NEXT[col];
    const meta = [
      nNotes ? `<span class="rb-meta">${icon('message')}Internal notes: ${nNotes}</span>` : '',
      nFiles ? `<span class="rb-meta">${icon('file')}Files: ${nFiles}</span>` : '',
    ].join('');
    const date = col === 'done' ? (r.completed_at || r.reported_on) : appt || r.due_date || r.reported_on;
    const dateTxt = col === 'done' ? 'Finished on' : appt ? 'Appointment' : r.due_date ? 'Resolve by' : 'Reported';
    const pill = col === 'done' ? `<span class="rb-prio p-green"><span aria-hidden="true">✓</span><span>${e('Finished')}</span></span>`
      : `<span class="rb-prio p-${pr[1]}"><span aria-hidden="true">${pr[2] === 'high' ? '⚠' : '△'}</span><span>${e(pr[0])}</span></span>`;
    const foot = asked
      ? `<div class="repair-card-footer"><span class="badge amber">Waiting for your approval</span><span>${actionBtn('Decline', 'repair-decline', r.id)}${actionBtn('Approve', 'repair-approve', r.id, 'primary')}</span></div>`
      : `<div class="rb-foot"><span class="rb-person">${person ? `<span class="hl-ini">${e(initials(person))}</span><span>${e(person)}</span>` : `<span class="muted">${e('Nobody assigned')}</span>`}</span>
        <span class="rb-btns">${next && canMove() ? `<button type="button" class="button small" data-rb-move="${next[0]}" data-id="${r.id}">${e(next[1])}</button>` : ''}<button type="button" class="hl-more" data-action="repair-detail" data-id="${r.id}" aria-label="${e(T('Open') + ' ' + r.title)}" title="${e('Open')}">${icon('more')}</button></span></div>`;
    return `<article class="repair-card rb-card${late ? ' rb-late' : ''}" data-rb-card="${r.id}" ${!asked && canMove() ? 'draggable="true"' : ''}>
      <p class="rb-home">${icon('home')}<span>${e(address(r))}</span></p>
      <h3>${e(r.title)}</h3>
      <div class="rb-pills">${pill}<span class="rb-cat">${e(r.category)}</span>${r.status === 'reopened' ? badge('reopened', 'amber') : ''}</div>
      <p class="rb-date${late ? ' late-text' : ''}">${icon('calendar')}<span><span>${e(dateTxt)}</span> <span translate="no">${e(col === 'done' ? day(date) : when(date))}</span></span></p>
      ${meta ? `<div class="rb-metas">${meta}</div>` : ''}${foot}</article>`;
  }

  repairsPage = () => {
    const since = addDays(todayS(), -30), week = addDays(todayS(), 7), month = addDays(todayS(), 31);
    const all = rows('repairs').filter(r => r.review !== 'declined' && !['cancelled', 'declined'].includes(r.status));
    const open = all.filter(r => colOf(r) && colOf(r) !== 'done');
    const f = state.rbf || (state.rbf = {prio: '', status: '', cat: '', who: '', due: ''});
    const pass = r => (!f.prio || PRIO(r)[2] === f.prio || (f.prio === 'emergency' && r.urgency === 'Emergency'))
      && (!f.status || colOf(r) === f.status) && (!f.cat || r.category === f.cat) && (!f.who || who(r) === f.who)
      && (!f.due || (colOf(r) !== 'done' && (f.due === 'late' ? r.due_date && r.due_date < todayS() : f.due === 'week' ? dueOf(r) && dueOf(r) <= week : f.due === 'month' ? dueOf(r) && dueOf(r) <= month : !dueOf(r))));
    const doneOld = all.filter(r => colOf(r) === 'done' && String(r.completed_at || r.reported_on || '').slice(0, 10) < since).length;
    const order = (a, b) => (b.status === 'requested') - (a.status === 'requested') || String(visit(a) || a.due_date || '').localeCompare(String(visit(b) || b.due_date || ''));
    const shown = [];
    const cols = COLS.filter(([k]) => !f.status || f.status === k).map(([k, title, sub]) => {
      let list = all.filter(r => colOf(r) === k && pass(r));
      if (k === 'done') list = list.filter(r => String(r.completed_at || r.reported_on || '').slice(0, 10) >= since).sort((a, b) => String(b.completed_at || '').localeCompare(String(a.completed_at || '')));
      else list = list.sort(order);   // requests to approve first, then the earliest appointment or deadline
      shown.push(...list);
      const asked = k === 'new' ? list.filter(r => r.status === 'requested').length : 0;
      return `<section class="board-column rb-col" data-rb-col="${k}"><header class="rb-head"><span class="rb-ic c-${k}">${icon(COL_IC[k])}</span><h3>${e(title)}</h3><span class="tl-n" translate="no">${list.length}</span></header><p class="rb-sub">${e(sub)}</p>${asked ? `<p class="rb-sub"><strong>To approve: ${asked}</strong></p>` : ''}
        ${list.map(r => card(r, k)).join('') || '<p class="subtitle rb-empty">Nothing here.</p>'}
        ${k === 'done' && doneOld ? `<p class="rb-sub">Older finished repairs (${doneOld}) are in the Maintenance history of each home (Maintenance tab).</p>` : ''}</section>`;
    }).join('');
    window.kreinRbShown = shown;
    // the figures
    const cases = window.kreinHomes && kreinHomes.openCases ? kreinHomes.openCases() : [];
    const tribunal = cases.filter(k => /huurcommissie/i.test(k.kind || '')).length;
    const insp = rows('inspections').filter(i => i.status === 'draft').length;
    const KT = window.kreinTrend;
    const trend = test => { if (!KT) return ''; const n = d => rows('repairs').filter(r => KT.openOn(r, d) && test(r, d)).length; return KT.chip(n(KT.todayS()), n(KT.ago()), {better: 'down'}); };
    const fig = (attr, title, n, ic, tone, on, chip = '') => `<button type="button" class="kcard ${tone}${on ? ' on' : ''}" ${attr}><span class="kcard-icon">${icon(ic)}</span><span class="kcard-body"><span class="kcard-title">${e(title)}</span><span class="kcard-value"><span translate="no">${n}</span>${chip}</span></span></button>`;
    const figs = `<div class="kcards rb-figs">${fig('data-rbf-set=""', 'Open repairs', open.length, 'wrench', 'k-green', !f.prio && !f.due && !f.status && !f.cat && !f.who, trend(() => true))}
      ${fig('data-rbf-set="prio:high"', 'High priority', open.filter(r => PRIO(r)[2] === 'high').length, 'shield', 'k-red', f.prio === 'high', trend(r => PRIO(r)[2] === 'high'))}
      ${fig('data-rbf-set="due:week"', 'Due this week', open.filter(r => dueOf(r) && dueOf(r) <= week).length, 'calendar', 'k-amber', f.due === 'week', trend((r, d) => dueOf(r) && dueOf(r) <= KT.addDays(d, 7)))}
      ${fig('data-page-go="open-work"', 'Rent tribunal', tribunal, 'chart', 'k-violet', false, KT ? KT.none() : '')}
      ${fig('data-page-go="inspections"', 'Inspections', insp, 'search', 'k-blue', false, KT ? KT.none() : '')}</div>`;
    const sel = (k, label, first, opts) => `<label class="hl-filter"><span>${e(label)}</span><select data-rbf="${k}" aria-label="${e(label)}"><option value="">${e(first)}</option>${opts.map(([v, t]) => `<option value="${e(v)}" ${f[k] === v ? 'selected' : ''}>${e(t)}</option>`).join('')}</select></label>`;
    const cats = [...new Set(all.map(r => r.category).filter(Boolean))].sort();
    const people = [...new Set(all.map(who).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    const any = f.prio || f.status || f.cat || f.who || f.due;
    const bar = `<div class="hl-filters hl-bar rb-bar">${sel('prio', 'Priority', 'All priorities', [['emergency', 'Emergency'], ['high', 'High priority'], ['normal', 'Normal priority']])}
      ${sel('status', 'Status', 'All statuses', COLS.map(c => [c[0], c[1]]))}${sel('cat', 'Category', 'All categories', cats.map(c => [c, c]))}
      ${sel('who', 'Employee', 'All employees', people.map(p => [p, p]))}${sel('due', 'Deadline', 'All deadlines', [['late', 'Past the deadline'], ['week', 'Within 7 days'], ['month', 'Within a month'], ['none', 'No deadline']])}
      <button type="button" class="hl-reset" data-rbf-clear ${any ? '' : 'disabled'}><span aria-hidden="true">↺</span><span>Reset</span></button></div>`;
    const exp = `<button type="button" class="button" data-rb-export>${icon('down')}<span>Export report</span></button>`;
    return heading('Maintenance & tasks', 'Manage all repairs, inspections and service requests in one place. Follow the status, priority and deadline of each one.', exp + button('New repair request', 'form', 'data-kind="repairs"', 'primary'), company().name || 'MAINTENANCE')
      + figs + bar + `<div class="rb"><div class="status-board">${cols}</div></div>`;
  };
  document.addEventListener('change', ev => { const k = ev.target.dataset?.rbf; if (k) { (state.rbf || (state.rbf = {}))[k] = ev.target.value; render(); } });
  document.addEventListener('click', ev => {
    const t = ev.target;
    if (t.closest('[data-rbf-clear]')) { state.rbf = {prio: '', status: '', cat: '', who: '', due: ''}; render(); return; }
    const s = t.closest('[data-rbf-set]');
    if (s) { const [k, v] = s.dataset.rbfSet.split(':'); state.rbf = {prio: '', status: '', cat: '', who: '', due: ''}; if (k) state.rbf[k] = v; render(); return; }
    const g = t.closest('[data-page-go]');
    if (g) { state.page = g.dataset.pageGo; render(); scrollTo(0, 0); return; }
    if (t.closest('[data-rb-export]')) exportBoard();
  });
  function exportBoard() {
    const cell = v => '"' + String(v ?? '').replace(/\s+/g, ' ').trim().replace(/"/g, '""').replace(/^([=+\-@])/, "'$1") + '"';
    const lines = [['Home', 'Repair', 'Category', 'Priority', 'Step', 'Employee', 'Reported', 'Resolve by', 'Appointment', 'Finished on'].map(h => cell(T(h))).join(',')];
    for (const r of window.kreinRbShown || []) {
      const col = COLS.find(c => c[0] === colOf(r));
      lines.push([address(r), r.title, T(r.category), T(PRIO(r)[0]), col ? T(col[1]) : r.status, who(r), String(r.reported_on || '').slice(0, 10), r.due_date || '', String(visit(r) || '').replace('T', ' '), String(r.completed_at || '').slice(0, 10)].map(cell).join(','));
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\ufeff' + lines.join('\r\n')], {type: 'text/csv'}));
    a.download = 'krein-maintenance.csv'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast(T(`Exported ${lines.length - 1} repairs.`));
  }

  // the board uses the whole screen, like a Salesforce kanban (boss, 14-12)
  const baseShell = render;
  render = (...a) => { const r = baseShell(...a); document.getElementById('main')?.classList.toggle('rb-page', state.page === 'repairs'); return r; };

  // ---- moving a card ----
  async function setStatus(id, body, msg) {
    await api(`/api/repairs/${id}/status`, {method: 'POST', body});
    await refresh(); toast(msg);
  }
  function move(id, to) {
    const r = byId('repairs', id); if (!r || r.status === 'requested') return;
    const from = colOf(r); if (from === to) return;
    if (to === 'done') return showRepairStatus(id, 'done');
    if (to === 'work') return setStatus(id, {status: 'in progress'}, 'Moved to In progress.').catch(err => toast(err.message));
    if (to === 'new') return setStatus(id, {status: from === 'done' ? 'reopened' : 'received'}, from === 'done' ? 'Reopened: the repair is back under New.' : 'Moved back to New.').catch(err => toast(err.message));
    if (to === 'tenant') {
      formModal('Waiting for tenant', [['tenant_message', 'What do you need from the tenant?', 'textarea', {wide: true, hint: 'The tenant gets this message. Their answer moves the repair back to In progress.'}]],
        data => api(`/api/repairs/${id}/status`, {method: 'POST', body: {status: 'waiting tenant', tenant_message: data.tenant_message}}),
        {intro: `<strong>${e(r.title)}</strong><br>${e(homeName(r))}`, submit: 'Send and move', success: 'Moved to Waiting for tenant.'});
    }
    if (to === 'contractor') {
      const a = String(visit(r) || '');
      formModal('Waiting for contractor', [
        ['date', 'Date of the appointment (optional)', 'date', {value: a.slice(0, 10), required: false}],
        ['time', 'Time (optional)', 'time', {value: a.slice(11, 16), required: false}],
        ['assigned_to', 'Who goes there (team member or contractor)', 'text', {value: who(r), wide: true, hint: 'To send the job to a contractor in Pandt, open the repair and use Assign contractor.'}],
        ['note', 'Internal note (optional)', 'textarea', {wide: true, required: false, hint: 'Only your team sees this note.'}],
      ], async data => {
        await api(`/api/repairs/${id}/status`, {method: 'POST', body: {status: data.date ? 'planned' : 'waiting contractor', appointment_at: data.date ? data.date + (data.time ? 'T' + data.time : '') : '', assigned_to: data.assigned_to || ''}});
        if (String(data.note || '').trim()) await api(`/api/repairs/${id}/update`, {method: 'POST', body: {message: data.note, tenant_visible: false}});
      }, {intro: `<strong>${e(r.title)}</strong><br>${e(homeName(r))}. <span>An appointment shows on the card and in the calendar.</span>`, submit: 'Save', success: 'Moved to Waiting for contractor.'});
    }
  }

  window.kreinRepairBoard = {COLS, colOf, move};   // the ticket's status list uses the same five steps (inbox.js)

  document.addEventListener('click', ev => {
    const b = ev.target.closest('[data-rb-move]');
    if (b) { ev.preventDefault(); move(Number(b.dataset.id), b.dataset.rbMove); return; }
    const ph = ev.target.closest('[data-rb-photos]');
    if (ph) { ev.preventDefault(); photoForm(Number(ph.dataset.rbPhotos)); return; }
    const n = ev.target.closest('[data-rb-note]');
    if (n) { ev.preventDefault(); noteForm(Number(n.dataset.rbNote)); }
  });
  document.addEventListener('change', ev => {
    const s = ev.target.closest('[data-rb-step]');   // the step list in the repair window (also for a phone, where dragging does not work)
    if (s) { if (['new', 'work'].includes(s.value)) closeModal(); move(Number(s.dataset.rbStep), s.value); }
  });
  let dragged = null;
  document.addEventListener('dragstart', ev => {
    const c = ev.target.closest && ev.target.closest('[data-rb-card][draggable="true"]');
    if (!c) return;
    dragged = Number(c.dataset.rbCard); c.classList.add('rb-dragging');
    ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', String(dragged));
  });
  document.addEventListener('dragend', () => { dragged = null; document.querySelectorAll('.rb-dragging,.rb-over').forEach(x => x.classList.remove('rb-dragging', 'rb-over')); });
  document.addEventListener('dragover', ev => {
    const col = dragged != null && ev.target.closest && ev.target.closest('[data-rb-col]');
    if (!col) return;
    ev.preventDefault();
    document.querySelectorAll('.rb-over').forEach(x => x !== col && x.classList.remove('rb-over'));
    col.classList.add('rb-over');
  });
  document.addEventListener('drop', ev => {
    const col = dragged != null && ev.target.closest && ev.target.closest('[data-rb-col]');
    if (!col) return;
    ev.preventDefault();
    const id = dragged; dragged = null;
    col.classList.remove('rb-over');
    move(id, col.dataset.rbCol);
  });

  // ---- the repair window: appointment, files and an internal note ----
  function noteForm(id) {
    const r = byId('repairs', id); if (!r) return;
    formModal('Internal note', [
      ['message', 'Note', 'textarea', {wide: true, hint: 'For example who came by, what was done, what was agreed.'}],
      ['evidence', 'File (optional): photo, invoice or report, max 10 MB', 'file', {wide: true, required: false}],
    ], async (data, fd) => {
      const doc = await repairEvidence(id, data, fd, 'Repair evidence');
      return api(`/api/repairs/${id}/update`, {method: 'POST', body: {message: data.message, tenant_visible: false, document_id: doc}});
    }, {intro: `<strong>${e(r.title)}</strong> · only your team sees this note. To inform the tenant, use Add progress note.`, submit: 'Save note', success: 'Note saved.'});
  }
  // photos of the damage, several at once; the tenant gets one message when they may see them
  function photoForm(id) {
    const r = byId('repairs', id); if (!r) return;
    formModal('Add photos', [
      ['photos', 'Photos (up to 5, max 10 MB each)', 'file', {wide: true, multiple: true, accept: 'image/jpeg,image/png,image/webp'}],
      ['tenant_visible', 'The tenant may see these photos', 'checkbox', {value: true, required: false}],
    ], async (data, fd) => {
      const files = fd.getAll('photos').filter(f => f && f.size);
      if (!files.length) throw new Error('Choose at least one photo.');
      if (files.length > 5) throw new Error('Choose at most 5 photos.');
      const up = new FormData(); files.forEach(f => up.append('photos', f)); up.append('tenant_visible', data.tenant_visible ? '1' : '');
      await api(`/api/repairs/${id}/photos`, {method: 'POST', body: up});
    }, {intro: `<strong>${e(r.title)}</strong><br>${e(homeName(r))}`, submit: 'Add photos', success: 'Photos added.'});
  }
  const baseShow = showRepair;
  showRepair = id => {
    baseShow(id);
    const r = byId('repairs', id), body = document.querySelector('#modal .modal-body'), foot = body && body.querySelector('.modal-footer');
    if (!r || !body || !foot) return;
    const docs = fileIds(r).map(d => byId('documents', d)).filter(Boolean);
    const pics = docs.filter(d => /^image\//.test(d.mime || '')), other = docs.filter(d => !pics.includes(d));
    const col = COLS.find(c => c[0] === colOf(r));
    const facts = `<div class="rb-facts"><p><strong>Step:</strong> ${canMove() && col && r.status !== 'requested' ? `<select data-rb-step="${id}" aria-label="Step">${COLS.map(c => `<option value="${c[0]}"${c === col ? ' selected' : ''}>${e(c[1])}</option>`).join('')}</select>` : `<span>${e(col ? col[1] : r.status)}</span>`}</p>${visit(r) ? `<p><strong>Appointment:</strong> <span>${e(when(visit(r)))}</span></p>` : ''}${who(r) ? `<p><strong>Who:</strong> <span>${e(who(r))}</span></p>` : ''}
      ${other.length ? `<p><strong>Files:</strong> ${other.map(d => `<a href="/api/documents/${d.id}/file" target="_blank" rel="noopener">${e(d.name)}</a>`).join(' · ')}</p>` : ''}
      ${r.completion_note ? `<p><strong>What was done:</strong> ${e(r.completion_note)}</p>` : ''}
      ${['done', 'closed'].includes(r.status) && r.completed_at ? `<p><strong>Finished on:</strong> <span>${e(day(r.completed_at))}</span></p>` : ''}
      ${['done', 'closed'].includes(r.status) && r.completed_by ? `<p><strong>Who did the work:</strong> <span>${e(r.completed_by)}</span></p>` : ''}</div>`;
    foot.insertAdjacentHTML('beforebegin', facts);
    if (pics.length) body.querySelector('.modal-note')?.insertAdjacentHTML('afterend', `<div class="rb-photos">${pics.map(d => `<a href="/api/documents/${d.id}/file" target="_blank" rel="noopener" title="${e(d.name)}"><img src="/api/documents/${d.id}/file" alt="${e(kreinT('Photo'))}" loading="lazy"></a>`).join('')}</div>`);
    if (foot.parentElement.querySelector('[data-rb-step]')) foot.querySelector('[data-action="repair-status"]')?.remove();   // the step list does this
    if (canMove()) foot.insertAdjacentHTML('afterbegin', `<button type="button" class="button small" data-rb-photos="${id}">Add photos</button>`);
    if (r.status !== 'requested' && canMove()) foot.insertAdjacentHTML('afterbegin', `<button type="button" class="button small" data-rb-note="${id}">Internal note</button>`);
  };
})();
