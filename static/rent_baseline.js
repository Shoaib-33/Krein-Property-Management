'use strict';
/* Finance > Bank statements: the starting point of the rent administration, from the landlord's rent workbook.
   Upload the .xlsx; Krein matches every block to a home and shows the rent it expects and the last month paid. Staff
   check the homes it was not sure about and save. Nothing is sent to tenants. Server: app/rent_baseline.py. */
(() => {
  if (typeof renderPage !== 'function') return;
  const ROLES = ['admin', 'manager', 'finance'];
  const ui = {saved: null, company: null, preview: null, only: 'all'};
  const eur = c => c == null ? '—' : money(c);
  const MONTH = p => p ? new Intl.DateTimeFormat('en-GB', {month: 'short', year: 'numeric'}).format(new Date(+p.slice(0, 4), +p.slice(5, 7) - 1, 15)) : '—';
  const place = t => String(t || '').split('|')[0].replace(/\s+/g, ' ').trim();
  const euro = c => c == null ? '' : (c / 100).toFixed(2);
  const cents = v => { const x = String(v || '').trim().replace(',', '.'); return x === '' || isNaN(+x) ? null : Math.round(+x * 100); };

  async function loadSaved() {
    ui.company = state.company;
    try { ui.saved = (await api(`/api/rent-baseline?company_id=${state.company}`)).items; } catch (err) { ui.saved = []; }
    if (state.page === 'bank') render();
  }

  // ---------- not paid: the rent of a month past the grace days without (enough) payment ----------
  const np = {data: null, company: null, period: '', busy: false, page: {}};
  const NP_PAGE = 10;
  async function loadNotPaid() {
    np.company = state.company; np.busy = true;
    try { np.data = await api(`/api/bank/not-paid?company_id=${state.company}${np.period ? '&period=' + np.period : ''}`); } catch (err) { np.data = {error: err.message}; }
    np.busy = false;
    if (state.page === 'bank') render();
  }
  function notPaidHtml() {
    if (np.company !== state.company) { np.data = null; if (!np.busy) setTimeout(loadNotPaid); return ''; }
    const d = np.data;
    if (!d) return '';
    if (d.error) return '';
    const n = d.unpaid.length + d.partly.length;
    const line = (x, open) => [`<button type="button" class="pg-link" data-action="property-detail" data-id="${x.property_id}">${e(x.property_name)}</button><small>${e(x.tenant_name)}</small>`,
      `${e(x.number)}<small>${e(dateLabel(x.due_date))}</small>`, money(x.total_cents), `<strong class="${open > 0 ? 'late-text' : ''}">${money(Math.abs(open))}</strong>`];
    const body = (list, label, key) => {
      if (!list.length) return '';
      const pages = Math.ceil(list.length / NP_PAGE), at = Math.min(np.page[key] || 1, pages);
      const shown = list.slice((at - 1) * NP_PAGE, at * NP_PAGE);
      const go = (pg, txt, cls = '') => `<button type="button" class="np-pg ${cls}" data-np-page="${key}:${pg}" ${pg < 1 || pg > pages ? 'disabled' : ''}>${txt}</button>`;
      const nums = Array.from({length: pages}, (_, i) => i + 1).filter(i => pages <= 7 || i === 1 || i === pages || Math.abs(i - at) <= 1);
      const pager = pages > 1 ? `<div class="np-pager"><span class="muted">${e(`Rows ${(at - 1) * NP_PAGE + 1}–${(at - 1) * NP_PAGE + shown.length} of ${list.length}`)}</span><span class="np-pgs">${go(at - 1, '‹')}`
        + nums.map((i, k) => (k && i - nums[k - 1] > 1 ? '<span class="np-gap">…</span>' : '') + go(i, i, i === at ? 'on' : '')).join('') + `${go(at + 1, '›')}</span></div>` : '';
      return `<h3 class="np-h">${e(label)} <span>${list.length}</span></h3><div class="np-scroll">`
        + table(['Home', 'Invoice', 'Rent', label === 'Paid too much' ? 'Too much' : 'Open'], shown.map(x => line(x, x.balance_cents))) + `</div>${pager}`;
    };
    return `<section class="panel np-panel"><div class="panel-header"><div><h2>Not paid yet</h2>
      <p>${e(`Rent past the grace days without (enough) payment, after the bank statements you imported. ${n} home(s) to follow up.`)}</p></div>
      <label class="pg-f">Month <input type="month" data-np-period value="${e(d.period)}"></label></div>
      ${d.invoices ? '' : `<div class="panel-body"><p class="muted">${e('No invoices sent for this month yet.')}</p></div>`}
      ${body(d.unpaid, 'Nothing paid', 'unpaid')}${body(d.partly, 'Partly paid', 'partly')}${body(d.too_much, 'Paid too much', 'too_much')}
      ${d.invoices && !n && !d.too_much.length ? `<div class="panel-body"><p class="muted">${e('Everything of this month is paid, or still within the grace days.')}</p></div>` : ''}</section>`;
  }
  document.addEventListener('change', ev => {
    const s = ev.target.closest && ev.target.closest('[data-np-period]');
    if (s) { np.period = s.value; np.page = {}; loadNotPaid(); }
  });
  document.addEventListener('click', ev => {
    const b = ev.target.closest && ev.target.closest('[data-np-page]');
    if (!b || b.disabled) return;
    const [key, pg] = b.dataset.npPage.split(':');
    np.page[key] = +pg;
    const top = b.closest('.np-panel')?.getBoundingClientRect().top;
    render();
    if (top < 0) document.querySelector('.np-panel')?.scrollIntoView({block: 'start'});
  });

  function panelHtml() {
    if (ui.company !== state.company || ui.saved == null) { if (ui.company !== state.company) { ui.saved = null; setTimeout(loadSaved); } return ''; }
    const n = ui.saved.length;
    return `<section class="panel rb-panel"><div class="panel-header"><div><h2>Starting point from the rent workbook</h2>
      <p>Upload the rent workbook (.xlsx). Per home Krein keeps the rent expected and the last month paid; bank statements carry on from there. Nothing is sent to tenants.</p></div>
      ${n ? `<div class="actions"><button type="button" class="button small primary" data-rb="arrears">${e('Missing and short months')}</button><button type="button" class="button small" data-rb="list">${e(`${n} homes have a starting point`)}</button></div>` : ''}</div>
      <form id="rb-upload" class="panel-body bank-upload"><input type="file" name="file" accept=".xlsx" required aria-label="Rent workbook">
        <button type="submit" class="button primary">Read workbook</button><p class="form-error" role="alert"></p></form></section>`;
  }

  // the wide dialog is only for these two lists
  document.addEventListener('close', ev => { if (ev.target.id === 'modal') ev.target.classList.remove('rb-wide'); }, true);

  // after a bank import or a booking the lists show the new state
  if (typeof refresh === 'function') { const baseRefresh = refresh; refresh = async (...a) => { np.company = null; return baseRefresh(...a); }; }

  const base = renderPage;
  renderPage = () => {
    const html = base();
    if (state.page !== 'bank' || !state.company || !ROLES.includes(company().role)) return html;
    // daily work first (import, check the payments), then who has not paid, then the files; the one-time workbook last
    const end = html.lastIndexOf('</div>');
    const files = html.indexOf('<section class="panel"><div class="panel-header"><div><h2>Imported files');
    const at = files < 0 ? end : files;
    return html.slice(0, at) + notPaidHtml() + html.slice(at, end) + panelHtml() + html.slice(end);
  };

  // ---------- the preview ----------
  function rowHtml(it, homes) {
    const byIdH = new Map(homes.map(h => [h.id, h.name]));
    const opts = it.options.filter(id => byIdH.has(id));
    const sel = id => (it.property_id === id ? ' selected' : '');
    const choose = `<select data-rb-home="${it.n}" aria-label="Home"><option value="">— Not in Pandt: skip —</option>
      ${opts.length ? `<optgroup label="Best matches">${opts.map(id => `<option value="${id}"${sel(id)}>${e(byIdH.get(id))}</option>`).join('')}</optgroup>` : ''}
      <optgroup label="All homes">${homes.filter(h => !opts.includes(h.id)).map(h => `<option value="${h.id}"${sel(h.id)}>${e(h.name)}</option>`).join('')}</optgroup></select>`;
    const differs = it.expected_cents != null && it.contract_rent_cents != null && it.expected_cents !== it.contract_rent_cents;
    const state_ = !it.property_id ? ['Not found', 'gray'] : it.sure ? ['Matched', 'green'] : ['Check', 'amber'];
    return `<tr data-rb-row="${it.n}" class="${!it.property_id ? 'rb-off' : ''}">
      <td><input type="checkbox" data-rb-on="${it.n}" ${it.property_id ? 'checked' : ''} aria-label="Save this row"></td>
      <td><strong>${e(place(it.title))}</strong><small>${badge(state_[0], state_[1])}${it.tenant ? ' ' + e(it.tenant) : ''}</small></td>
      <td>${choose}</td>
      <td><input type="number" step="0.01" min="0" class="rb-in rb-amt" data-rb-f="${it.n}" data-k="expected" value="${euro(it.expected_cents)}" aria-label="Rent expected (€)">
        ${it.contract_rent_cents != null ? `<small class="${differs ? 'late-text' : ''}">${differs ? 'Contract: ' : 'Contract '}${eur(it.contract_rent_cents)}</small>` : ''}</td>
      <td class="rb-paid"><input type="month" class="rb-in" data-rb-f="${it.n}" data-k="last_period" value="${e(it.last_period || '')}" aria-label="Last month paid">
        <input type="date" class="rb-in" data-rb-f="${it.n}" data-k="last_paid_on" value="${e(it.last_paid_on || '')}" aria-label="Payment date">
        <input type="number" step="0.01" min="0" class="rb-in rb-amt" data-rb-f="${it.n}" data-k="paid" value="${euro(it.last_paid_cents)}" aria-label="Amount paid (€)"></td>
      <td><input type="text" class="rb-in rb-iban" data-rb-f="${it.n}" data-k="iban" value="${e(it.iban || '')}" placeholder="NL.. .... .... .." autocomplete="off" spellcheck="false" aria-label="Tenant's IBAN"></td></tr>`;
  }

  function showPreview() {
    const r = ui.preview, items = r.items;
    const sure = items.filter(i => i.sure).length, check = items.filter(i => i.property_id && !i.sure).length, none = items.filter(i => !i.property_id).length;
    const shown = items.filter(i => ui.only === 'all' || (ui.only === 'check' ? !i.sure : i.sure));
    modal('Starting point from the rent workbook', `<div class="rb-preview">
      <p class="modal-note"><span>${e(`${items.length} homes in the workbook: ${sure} matched, ${check} to check, ${none} not found in Pandt.`)}</span> <span>${e('Check the homes marked Check, pick a home for the ones not found (or leave them skipped), correct an amount or date where needed, and enter the IBAN the tenant pays from: payments from that account are then recognised. Nothing is sent to tenants.')}</span></p>
      <div class="filters rb-filter">${[['all', 'All'], ['check', 'To check'], ['sure', 'Matched']].map(([k, l]) => `<button type="button" class="filter-button ${ui.only === k ? 'active' : ''}" data-rb-only="${k}">${e(l)}</button>`).join('')}</div>
      <div class="rb-table table-wrap"><table><thead><tr>${['', 'In the workbook', 'Home in Pandt', 'Rent', 'Last paid (month · date · amount)', 'Tenant\'s IBAN'].map(h => `<th>${e(h)}</th>`).join('')}</tr></thead>
        <tbody>${shown.map(i => rowHtml(i, r.homes)).join('') || '<tr><td colspan="6" class="muted">Nothing here.</td></tr>'}</tbody></table></div>
      ${r.not_in_workbook.length ? `<details class="rb-missing"><summary>${e(`${r.not_in_workbook.length} homes in Pandt are not in the workbook`)}</summary><p>${r.not_in_workbook.map(h => e(h.name)).join(' · ')}</p></details>` : ''}
      <p class="form-error" role="alert"></p>
      <div class="actions"><button type="button" class="button" data-action="close-modal">Cancel</button><button type="button" class="button primary" data-rb="save">Save starting point</button></div></div>`);
    document.getElementById('modal').classList.add('rb-wide');
  }

  document.addEventListener('submit', async ev => {
    if (ev.target.id !== 'rb-upload') return;
    ev.preventDefault();
    const f = ev.target, b = f.querySelector('button[type="submit"]'), err = f.querySelector('.form-error');
    const fd = new FormData();
    fd.append('company_id', state.company);
    fd.append('file', f.elements.file.files[0]);
    b.disabled = true; err.textContent = '';
    try { ui.preview = await api('/api/rent-baseline/preview', {method: 'POST', body: fd}); ui.only = 'all'; showPreview(); }
    catch (e2) { err.textContent = e2.message; }
    b.disabled = false;
  });

  document.addEventListener('input', ev => {
    const f = ev.target.closest && ev.target.closest('[data-rb-f]');
    if (!f || !ui.preview) return;
    const it = ui.preview.items.find(i => i.n === Number(f.dataset.rbF)), k = f.dataset.k;
    if (k === 'expected') it.expected_cents = cents(f.value);
    else if (k === 'paid') it.last_paid_cents = cents(f.value);
    else it[k] = f.value.trim();
  });
  document.addEventListener('change', ev => {
    const s = ev.target.closest && ev.target.closest('[data-rb-home]');
    if (s && ui.preview) {
      const it = ui.preview.items.find(i => i.n === Number(s.dataset.rbHome));
      it.property_id = s.value ? Number(s.value) : null; it.sure = false; it.picked = true;
      const box = document.querySelector(`[data-rb-on="${it.n}"]`); if (box) box.checked = !!it.property_id;
      s.closest('tr').classList.toggle('rb-off', !it.property_id);
      return;
    }
    const c = ev.target.closest && ev.target.closest('[data-rb-on]');
    if (c && ui.preview) { const it = ui.preview.items.find(i => i.n === Number(c.dataset.rbOn)); it.off = !c.checked; c.closest('tr').classList.toggle('rb-off', !c.checked); }
  });

  document.addEventListener('click', async ev => {
    const only = ev.target.closest && ev.target.closest('[data-rb-only]');
    if (only && ui.preview) { ui.only = only.dataset.rbOnly; showPreview(); return; }
    const el = ev.target.closest && ev.target.closest('[data-rb]');
    if (!el) return;
    ev.preventDefault();
    if (el.dataset.rb === 'list') {
      modal('Starting point per home', `<p class="modal-note">${e('The rent expected and the last month paid, from the rent workbook.')}</p><div class="rb-table">${table(['Home', 'Rent', 'Last paid'],
        ui.saved.map(x => [`<strong>${e(x.property_name)}</strong>`, eur(x.expected_cents), x.last_period ? `${e(MONTH(x.last_period))}<small>${e(dateLabel(x.last_paid_on) || '')} · ${eur(x.last_paid_cents)}</small>` : '<span class="muted">No payments</span>']))}</div>`);
      document.getElementById('modal').classList.add('rb-wide');
      return;
    }
    if (el.dataset.rb === 'arrears') { el.disabled = true; try { await showArrears(); } finally { el.disabled = false; } return; }
    if (el.dataset.rb === 'save' && ui.preview) {
      const chosen = ui.preview.items.filter(i => i.property_id && !i.off);
      const err = document.querySelector('.rb-preview .form-error');
      const twice = chosen.map(i => i.property_id).filter((id, k, a) => a.indexOf(id) !== k);
      if (twice.length) { const h = ui.preview.homes.find(x => x.id === twice[0]); err.textContent = `${h ? h.name : 'A home'} is chosen for two rows. Untick one of them.`; return; }
      if (!chosen.length) { err.textContent = 'Choose at least one home.'; return; }
      el.disabled = true;
      try {
        const r = await api('/api/rent-baseline', {method: 'POST', body: {company_id: state.company, items: chosen.map(i => ({property_id: i.property_id, title: i.title,
          expected_cents: i.expected_cents, last_period: i.last_period, last_paid_on: i.last_paid_on, last_paid_cents: i.last_paid_cents, iban: i.iban || '', months: i.months || []}))}});
        closeModal(); ui.preview = null; toast(`Starting point saved for ${r.saved} homes.`); await loadSaved();
      } catch (e2) { err.textContent = e2.message; el.disabled = false; }
    }
  });

  // ---------- the history from the workbook: missing and short months ----------
  const STATE = {paid: ['Paid', 'green'], missing: ['Missing', 'red'], short: ['Too little', 'amber'], more: ['Paid more', 'blue'], extra: ['Paid, no rent due', 'blue'], none: ['—', 'gray']};
  const months = list => list.map(MONTH).join(', ');
  const homeLink = (id, name) => `<button type="button" class="pg-link" data-action="property-detail" data-id="${id}">${e(name)}</button>`;

  async function showArrears() {
    const d = await api(`/api/rent-baseline/arrears?company_id=${state.company}`);
    const rows = d.homes.map(h => [homeLink(h.property_id, h.property_name) + `<small>${e(h.tenant || '')}</small>`,
      h.missing.length ? `<strong class="late-text">${h.missing.length}</strong><small class="rh-months">${e(months(h.missing))}</small>` : '0',
      h.short.length ? `<strong>${h.short.length}</strong><small class="rh-months">${e(months(h.short))}</small>` : '0',
      `<strong class="${h.owed_cents > 0 ? 'late-text' : ''}">${eur(h.owed_cents)}</strong>`]);
    const differ = d.rent_differs.map(x => [homeLink(x.property_id, x.property_name) + `<small>${e(x.tenant || '')}</small>`, eur(x.workbook_cents), eur(x.contract_cents), `<strong>${eur(x.workbook_cents - x.contract_cents)}</strong>`]);
    modal('Missing and short months', `<p class="modal-note">${e(`From the rent workbook, up to ${d.until ? MONTH(d.until) : '—'}. Still owed is all rent due minus all paid, so a month paid late counts as paid. Nothing is sent to tenants.`)}</p>
      <div class="rh-sum"><span><strong>${d.homes.length}</strong> ${e('homes')}</span><span><strong class="late-text">${eur(d.owed_cents)}</strong> ${e('still owed')}</span></div>
      <div class="rb-table np-scroll">${table(['Home', 'Months missing', 'Months too little', 'Still owed'], rows, 'No missing or short months in the rent workbook.')}</div>
      ${differ.length ? `<h3 class="np-h">${e('The rent in the Excel is not the same as in the contract')} <span>${differ.length}</span></h3><p class="modal-note">${e('For these homes the Excel and the contract in Pandt have a different rent. The invoice uses the contract rent, so please check which amount is right. If the Excel is right, change the contract: Edit, then New rent from. Until then, a payment of the Excel amount is still linked to the invoice.')}</p>
      <div class="rb-table">${table(['Home', 'Rent in Excel', 'Rent in contract', 'Difference'], differ)}</div>` : ''}`);
    document.getElementById('modal').classList.add('rb-wide');
  }

  // on the Finance tab of a home (static/property_file.js)
  const hist = {id: null, data: null, busy: false, only: false};
  async function loadHistory(id) {
    hist.id = id; hist.busy = true; hist.data = null;
    try { hist.data = await api(`/api/rent-baseline/history?company_id=${state.company}&property_id=${id}`); } catch (err) { hist.data = {error: err.message}; }
    hist.busy = false;
    if (state.page === 'properties' && state.propertyView === id) render();
  }
  window.kreinRentHistory = {
    panel(id) {
      if (!ROLES.includes(company().role)) return '';
      if (hist.id !== id) { if (!hist.busy) setTimeout(() => loadHistory(id)); return ''; }
      const d = hist.data;
      if (!d || d.error || !d.months.length) return '';
      const list = hist.only ? d.months.filter(m => m.state === 'missing' || m.state === 'short') : d.months;
      const rows = list.map(m => [`<strong>${e(MONTH(m.period))}</strong>`, eur(m.due_cents), `${eur(m.paid_cents)}${m.paid_on ? `<small>${e(dateLabel(m.paid_on))}</small>` : ''}`,
        m.due_cents != null && m.paid_cents !== m.due_cents ? `<strong class="${m.paid_cents < m.due_cents ? 'late-text' : ''}">${eur(m.paid_cents - m.due_cents)}</strong>` : '—', badge(...STATE[m.state])]);
      return panel('Rent history from the rent workbook', `Month by month up to ${MONTH(d.until)}: rent due and paid. A payment made late shows as missing in its month and as more in the month it came.`,
        `<div class="panel-body rh-sum"><span><strong class="${d.missing ? 'late-text' : ''}">${d.missing}</strong> ${e('months missing')}</span><span><strong>${d.short}</strong> ${e('months too little')}</span>
          <span><strong class="${d.owed_cents > 0 ? 'late-text' : ''}">${eur(d.owed_cents)}</strong> ${e(d.owed_cents >= 0 ? 'still owed' : 'paid more in total')}</span>
          <label class="rh-only"><input type="checkbox" data-rh-only ${hist.only ? 'checked' : ''}> ${e('Only missing and too little')}</label></div>
         <div class="np-scroll">${table(['Month', 'Rent due', 'Paid', 'Difference', ''], rows, 'No missing or short months.')}</div>`);
    }
  };
  document.addEventListener('change', ev => {
    const c = ev.target.closest && ev.target.closest('[data-rh-only]');
    if (c) { hist.only = c.checked; render(); }
  });
  if (typeof refresh === 'function') { const r0 = refresh; refresh = async (...a) => { hist.id = null; return r0(...a); }; }
})();
