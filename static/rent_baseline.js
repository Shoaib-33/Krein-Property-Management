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

  async function loadSaved() {
    ui.company = state.company;
    try { ui.saved = (await api(`/api/rent-baseline?company_id=${state.company}`)).items; } catch (err) { ui.saved = []; }
    if (state.page === 'bank') render();
  }

  function panelHtml() {
    if (ui.company !== state.company || ui.saved == null) { if (ui.company !== state.company) { ui.saved = null; setTimeout(loadSaved); } return ''; }
    const n = ui.saved.length;
    return `<section class="panel rb-panel"><div class="panel-header"><div><h2>Starting point from the rent workbook</h2>
      <p>Upload the rent workbook (.xlsx). Per home Krein keeps the rent expected and the last month paid; bank statements carry on from there. Nothing is sent to tenants.</p></div>
      ${n ? `<button type="button" class="button small" data-rb="list">${e(`${n} homes have a starting point`)}</button>` : ''}</div>
      <form id="rb-upload" class="panel-body bank-upload"><input type="file" name="file" accept=".xlsx" required aria-label="Rent workbook">
        <button type="submit" class="button primary">Read workbook</button><p class="form-error" role="alert"></p></form></section>`;
  }

  // the wide dialog is only for these two lists
  document.addEventListener('close', ev => { if (ev.target.id === 'modal') ev.target.classList.remove('rb-wide'); }, true);

  const base = renderPage;
  renderPage = () => {
    const html = base();
    if (state.page !== 'bank' || !state.company || !ROLES.includes(company().role)) return html;
    const at = html.indexOf('<section class="panel"><div class="panel-header"><div><h2>Import a bank statement');
    const p = panelHtml();
    return at < 0 ? html + p : html.slice(0, at) + p + html.slice(at);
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
      <td>${eur(it.expected_cents)}${it.contract_rent_cents != null ? `<small class="${differs ? 'late-text' : ''}">${differs ? 'Contract: ' : 'Contract '}${eur(it.contract_rent_cents)}</small>` : ''}</td>
      <td>${it.last_period ? `<strong>${e(MONTH(it.last_period))}</strong><small>${e(dateLabel(it.last_paid_on) || '')} · ${eur(it.last_paid_cents)}</small>` : '<span class="muted">No payments</span>'}</td></tr>`;
  }

  function showPreview() {
    const r = ui.preview, items = r.items;
    const sure = items.filter(i => i.sure).length, check = items.filter(i => i.property_id && !i.sure).length, none = items.filter(i => !i.property_id).length;
    const shown = items.filter(i => ui.only === 'all' || (ui.only === 'check' ? !i.sure : i.sure));
    modal('Starting point from the rent workbook', `<div class="rb-preview">
      <p class="modal-note"><span>${e(`${items.length} homes in the workbook: ${sure} matched, ${check} to check, ${none} not found in Pandt.`)}</span> <span>${e('Check the homes marked Check, pick a home for the ones not found (or leave them skipped), then save. Nothing is sent to tenants.')}</span></p>
      <div class="filters rb-filter">${[['all', 'All'], ['check', 'To check'], ['sure', 'Matched']].map(([k, l]) => `<button type="button" class="filter-button ${ui.only === k ? 'active' : ''}" data-rb-only="${k}">${e(l)}</button>`).join('')}</div>
      <div class="rb-table table-wrap"><table><thead><tr>${['', 'In the workbook', 'Home in Pandt', 'Rent', 'Last paid'].map(h => `<th>${e(h)}</th>`).join('')}</tr></thead>
        <tbody>${shown.map(i => rowHtml(i, r.homes)).join('') || '<tr><td colspan="5" class="muted">Nothing here.</td></tr>'}</tbody></table></div>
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
    if (el.dataset.rb === 'save' && ui.preview) {
      const chosen = ui.preview.items.filter(i => i.property_id && !i.off);
      const err = document.querySelector('.rb-preview .form-error');
      const twice = chosen.map(i => i.property_id).filter((id, k, a) => a.indexOf(id) !== k);
      if (twice.length) { const h = ui.preview.homes.find(x => x.id === twice[0]); err.textContent = `${h ? h.name : 'A home'} is chosen for two rows. Untick one of them.`; return; }
      if (!chosen.length) { err.textContent = 'Choose at least one home.'; return; }
      el.disabled = true;
      try {
        const r = await api('/api/rent-baseline', {method: 'POST', body: {company_id: state.company, items: chosen.map(i => ({property_id: i.property_id, title: i.title,
          expected_cents: i.expected_cents, last_period: i.last_period, last_paid_on: i.last_paid_on, last_paid_cents: i.last_paid_cents}))}});
        closeModal(); ui.preview = null; toast(`Starting point saved for ${r.saved} homes.`); await loadSaved();
      } catch (e2) { err.textContent = e2.message; el.disabled = false; }
    }
  });
})();
