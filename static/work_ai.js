'use strict';
/* Ask the AI on Maintenance & tasks (the repair board and Team tasks). Type a repair or a task in one sentence, or ask about
   the open work. The AI decides whether it is a repair or a team task and fills in a draft; "Check and save" opens the normal
   New repair request or New task window with it, and nothing is saved until the person saves it there. The box is a panel on
   the right that stays open while moving between the two boards. Server: app/work_ai.py. */
(() => {
  if (typeof renderPage !== 'function') return;
  const PAGES = ['repairs', 'taskboard'];
  const STAFF = ['admin', 'manager', 'property', 'finance'];
  const ai = {open: false, chat: [], busy: false, text: '', company: null};
  const nl = () => (window.kreinLang || document.documentElement.lang) === 'nl';
  const show = () => PAGES.includes(state.page) && !!state.company && STAFF.includes(company().role);
  const URG = {Routine: 'Normal', Urgent: 'Urgent', Emergency: 'Emergency', Low: 'Low'};

  // the button next to the page's own buttons
  const baseRender = renderPage;
  renderPage = () => {
    const html = baseRender();
    if (!show() || typeof html !== 'string') return html;
    return html.replace('<div class="actions">', `<div class="actions"><button type="button" class="button" data-wai="open">${icon('message')}Ask the AI</button>`);
  };
  const baseShell = render;
  render = (...a) => { const r = baseShell(...a); draw(); return r; };

  function card(m, i) {
    const r = m.repair, t = m.task;
    if (r) return `<div class="cal-ai-card wai-card${m.saved ? ' is-saved' : ''}"><small class="muted">Repair</small><strong>${e(r.title)}</strong>
      <span>${icon('home')} ${r.property_name ? e(r.property_name) : '<em>Choose the home</em>'}</span>
      <span>${icon('wrench')} <span>${e(r.category)}</span> · <span>${e(URG[r.urgency] || r.urgency)}</span></span>
      ${r.assigned_to ? `<span>${icon('users')} ${e(r.assigned_to)}</span>` : ''}
      <div class="actions">${m.saved ? '<span class="badge green">Saved</span>' : `<button type="button" class="button small primary" data-wai="use" data-i="${i}">Check and save</button>`}</div></div>`;
    if (t) return `<div class="cal-ai-card wai-card${m.saved ? ' is-saved' : ''}"><small class="muted">Team task</small><strong>${e(t.title)}</strong>
      ${t.assignee_name ? `<span>${icon('users')} ${e(t.assignee_name)}</span>` : ''}
      ${t.due_date ? `<span>${icon('calendar')} <span translate="no">${e(dateLabel(t.due_date))}</span></span>` : ''}
      ${t.property_name ? `<span>${icon('home')} ${e(t.property_name)}</span>` : ''}
      <div class="actions">${m.saved ? '<span class="badge green">Saved</span>' : `<button type="button" class="button small primary" data-wai="use" data-i="${i}">Check and save</button>`}</div></div>`;
    return '';
  }

  function draw() {
    let box = document.getElementById('wai');
    if (!ai.open || !show()) { if (box) box.remove(); document.body.classList.remove('wai-on'); return; }
    if (ai.company !== state.company) { ai.chat = []; ai.company = state.company; }
    const keep = box && box.querySelector('#wai-input') === document.activeElement;
    if (!box) { box = document.createElement('aside'); box.id = 'wai'; box.className = 'panel cal-ai wai'; box.setAttribute('aria-label', 'Ask the AI'); document.body.appendChild(box); }
    document.body.classList.add('wai-on');
    const intro = `<div class="cal-ai-intro"><p>Type a repair or a task in one sentence, or ask about the open work. The AI fills it in; you check it and save.</p>
      <div class="cal-ai-tries">${['Leaking tap in the kitchen at a home, urgent', 'Call the painter before Friday, me', 'Which repairs are urgent?', 'What does everyone still have to do?']
        .map(t => `<button type="button" class="cal-chip" data-wai-try="${e(t)}">${e(t)}</button>`).join('')}</div></div>`;
    const msgs = ai.chat.map((m, i) => `<div class="cal-ai-msg ${m.role}"><p>${e(m.text)}</p>${card(m, i)}</div>`).join('');
    box.innerHTML = `<div class="cal-ai-head"><strong>${icon('message')} Ask the AI</strong><button type="button" class="icon-button" data-wai="close" aria-label="Close">${icon('close')}</button></div>
      <div class="cal-ai-log" id="wai-log">${ai.chat.length ? msgs : intro}${ai.busy ? '<div class="cal-ai-msg assistant"><p class="muted">Thinking…</p></div>' : ''}</div>
      <form class="cal-ai-form" id="wai-form"><textarea id="wai-input" rows="2" maxlength="600" placeholder="${e(window.kreinT ? kreinT('For example: no hot water at Edisonstraat 108') : 'For example: no hot water at Edisonstraat 108')}">${e(ai.text)}</textarea>
      <button type="submit" class="button primary" ${ai.busy ? 'disabled' : ''}>Send</button></form>
      <small class="muted cal-ai-note">The AI suggests; nothing is saved until you save it. It sees the team, the homes and the open repairs and tasks, no tenant details.</small>`;
    const log = box.querySelector('#wai-log'); log.scrollTop = log.scrollHeight;
    if (keep) box.querySelector('#wai-input').focus();
  }

  async function send(text) {
    text = String(text || '').trim();
    if (!text || ai.busy) return;
    const history = ai.chat.map(m => ({role: m.role, text: m.text}));
    ai.chat.push({role: 'user', text}); ai.text = ''; ai.busy = true; draw();
    try {
      const r = await api('/api/work/ai', {method: 'POST', body: {company_id: state.company, message: text, history, lang: nl() ? 'nl' : 'en'}});
      ai.chat.push({role: 'assistant', text: r.reply, repair: r.repair, task: r.task});
    } catch (err) { ai.chat.push({role: 'assistant', text: err.message}); }
    ai.busy = false; draw();
    setTimeout(() => document.getElementById('wai-input')?.focus(), 30);
  }

  // when the window closes after a successful save its Save button stays disabled (formModal); Cancel or an error leave it enabled
  function watchSave(m) {
    const dlg = document.getElementById('modal'), form = document.getElementById('record-form');
    if (!dlg || !form) return;
    dlg.addEventListener('close', () => { if (form.querySelector('button[type="submit"]')?.disabled) { m.saved = true; draw(); } }, {once: true});
  }

  function useRepair(m) {
    const r = m.repair;
    openRecordForm('repairs');
    const form = document.getElementById('record-form');
    if (!form) return;
    const home = r.property_id ? homeOptions().find(([cid]) => (propertyFor(cid) || {}).id === r.property_id) : null;
    const set = (name, v) => { const el = form.elements[name]; if (el && v != null && v !== '') { el.value = v; el.dispatchEvent(new Event('change', {bubbles: true})); } };
    set('contract_id', home ? home[0] : '');
    set('title', r.title); set('category', r.category); set('urgency', r.urgency); set('assigned_to', r.assigned_to); set('description', r.description);
    const note = r.property_id && !home ? 'This home has no current tenancy, so choose the home yourself.' : 'Filled in by the AI. Check it and press Save repair.';
    form.insertAdjacentHTML('afterbegin', `<div class="modal-note"><p class="muted">${e(note)}</p></div>`);
    watchSave(m);
  }

  async function useTask(m) {
    if (!window.kreinTeamBoard) return;
    await window.kreinTeamBoard.fromDraft(m.task);
    watchSave(m);
  }

  document.addEventListener('click', ev => {
    const tr = ev.target.closest('[data-wai-try]');
    if (tr) { ev.preventDefault(); ai.text = tr.dataset.waiTry; draw(); const i = document.getElementById('wai-input'); if (i) { i.focus(); i.select(); } return; }
    const b = ev.target.closest('[data-wai]');
    if (!b) return;
    ev.preventDefault();
    const act = b.dataset.wai;
    if (act === 'open') { ai.open = !ai.open; draw(); if (ai.open) setTimeout(() => document.getElementById('wai-input')?.focus(), 30); }
    else if (act === 'close') { ai.open = false; draw(); }
    else if (act === 'use') { const m = ai.chat[Number(b.dataset.i)]; if (m && m.repair) useRepair(m); else if (m && m.task) useTask(m); }
  });
  document.addEventListener('submit', ev => { if (ev.target.id !== 'wai-form') return; ev.preventDefault(); send(document.getElementById('wai-input').value); });
  document.addEventListener('input', ev => { if (ev.target.id === 'wai-input') ai.text = ev.target.value; });
  document.addEventListener('keydown', ev => { if (ev.target.id === 'wai-input' && ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); send(ev.target.value); } });
})();
