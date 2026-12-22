'use strict';
/* Paged, searchable lists for the big tables (invoices, ledger, audit trail).
   The server sends one page at a time, so screens stay fast with hundreds of tenants. Rows that are loaded
   are also merged into state.data so the existing detail dialogs (Manage, receipts) keep working.
   Months outside the recent window are fetched when you open them on the Overview. */
(() => {
  if (typeof renderPage !== 'function' || typeof render !== 'function') return;
  const SIZES = [25, 50, 100];
  const fmt = n => new Intl.NumberFormat('en-GB').format(n);
  const SPECS = {
    invoices: {
      title: 'Rental invoices', sub: 'Issued invoices retain the original rent and tenant details. Search all of them, any month.', endpoint: '/api/invoices', merge: true,
      placeholder: 'Search invoice number, tenant or property', tabs: [['all', 'All'], ['draft', 'Draft'], ['sent', 'Sent'], ['overdue', 'Overdue'], ['short', 'Paid too little'], ['found', 'Payment found'], ['paid', 'Paid']],
      filters: [['email', 'Email', ['All', 'Drafts', 'Sent', 'Queued', 'Failed', 'Not emailed']], ['period', 'Month', 'month']],
      head: ['Invoice', 'Tenant / property', 'Amount', 'Outstanding', 'Due', 'Status', 'Email', ''],
      row: i => [`<strong>${e(i.number)}</strong><small>${e(i.period)}</small>`, peopleCell(i), `<span class="amount">${money(i.total_cents)}</span>`,
        money(i.balance_cents) + partsCell(i), dateLabel(i.due_date), payCell(i), emailCell(i), `<div class="actions"><a class="button small" href="/api/invoices/${i.id}/pdf">View PDF</a>${actionBtn('Manage', 'invoice-detail', i.id)}</div>`],
      replace: ['Rental invoices', 'Invoice credit adjustments']
    },
    ledger: {
      title: 'Tenant ledger', sub: 'Charges are positive; verified payments are negative. Newest first.', endpoint: '/api/ledger', placeholder: 'Search tenant, invoice or note',
      filters: [['kind', 'Type', 'kinds'], ['period', 'Month', 'month']], head: ['Entry', 'Recorded', 'Tenant', 'Type', 'Amount', 'Note'],
      row: l => [`#${l.id}`, dateLabel(l.created_at), e(l.tenant_name || '—'), badge(l.kind, 'gray'), money(l.amount_cents), e((l.note || '').slice(0, 70))],
      replace: ['Tenant ledger', 'Audit trail']
    },
    audit: {
      title: 'Audit trail', sub: 'Every recorded action for this company. Search by person, action or record.', endpoint: '/api/audit', placeholder: 'Search person, action or record number',
      filters: [], head: ['When', 'Who', 'Action', 'Record'],
      row: a => [e(a.created_at.replace('T', ' ').slice(0, 19)), e(a.user_name || 'Tenant'), e(a.action.replaceAll('_', ' ')), `${e(a.entity.replaceAll('_', ' '))} #${a.entity_id ?? '—'}`],
      replace: ['Audit trail', null]
    }
  };
  // a shared home: everyone on the contract in one row, each person's own part, and the email each of them got
  // the names open the tenant's page and the address the home's page
  const who = (id, name, cls = '') => id ? `<button type="button" class="pg-link ${cls}" data-tenant="${id}">${e(name)}</button>` : `<strong class="${cls}">${e(name)}</strong>`;
  const home = i => i.property_id ? `<button type="button" class="pg-link pg-home" data-action="property-detail" data-id="${i.property_id}">${e(i.property_name)}</button>` : e(i.property_name);
  const peopleCell = i => (i.people || []).length > 1
    ? `${i.people.map((n, k) => who((i.people_ids || [])[k], n, 'pg-person')).join('')}<small>${home(i)} · shared bill</small>`
    : `${who(i.tenant_id, i.tenant_name)}<small>${home(i)}</small>`;
  const partsCell = i => (i.shares || []).length ? `<div class="co-shares">${i.shares.map(s => `<small class="${s.paid_cents >= s.share_cents ? 'ok' : ''}">${e(s.name.split(' ')[0])}: ${s.paid_cents >= s.share_cents ? 'paid ✓' : money(s.share_cents - s.paid_cents) + ' open'}</small>`).join('')}</div>` : '';
  // Status column: red overdue, yellow paid too little, green paid; a payment in the bank statement that nobody confirmed yet can be checked here
  const payCell = i => {
    const got = i.found_cents || i.paid_cents, some = ['short', 'found'].includes(i.tab);
    return `<div class="pg-email">${badge(i.status)}${some ? `<small><span translate="no">${money(got)}</span> ${e(i.found_cents ? 'in the bank statement' : 'received')}</small>` : ''}${some && i.found_cents ? `<button type="button" class="button small${i.tab === 'found' ? ' primary' : ''}" data-pg-found="${i.id}">Check payment</button>` : ''}</div>`;
  };
  const FOUND = {};   // the invoices on the screen, for the Check payment window
  // the figures above the invoice list (like the Homes page): paid, behind, paid too little and payments waiting for a check.
  // They follow the month and the search of the list; a click shows those invoices, a second click shows all again.
  const FIGS = [['paid', 'Paid', 'check', 'k-green', 'received', x => x.received], ['overdue', 'Overdue', 'clock', 'k-red', 'open', x => x.open],
    ['short', 'Paid too little', 'info', 'k-amber', 'still open', x => x.open], ['found', 'Payment found', 'search', 'k-blue', 'to confirm', x => x.found]];
  function figsHtml(id) {
    const s = st(id), sums = s.sums || {}, month = s.f.period;
    const when = month ? new Date(+month.slice(0, 4), +month.slice(5, 7) - 1, 15).toLocaleDateString(window.kreinLang === 'nl' ? 'nl-NL' : 'en-GB', {month: 'long', year: 'numeric'}) : '';
    return FIGS.map(([k, title, ic, tone, what, amount]) => `<button type="button" class="kcard ${tone}${s.tab === k ? ' on' : ''}" data-pg-card="${k}" aria-pressed="${s.tab === k}"><span class="kcard-icon">${icon(ic)}</span>
      <span class="kcard-body"><span class="kcard-title">${e(title)}</span><span class="kcard-value">${s.counts ? fmt(s.counts[k] || 0) : '·'}</span>
      <span class="kcard-foot"><span translate="no">${money(amount(sums[k] || {}) || 0)}</span> <span>${e(what)}</span></span></span></button>`).join('')
      + `<p class="inv-figs-note">${month ? `<span>Figures for</span> <span translate="no">${e(when)}</span>` : '<span>Figures for all months. Choose a month in the list to see one month.</span>'}</p>`;
  }
  const oneMail = m => {
    const tag = m.status === 'sent' ? badge('Sent', 'green') : ['queued', 'sending'].includes(m.status) ? badge('Queued', 'amber') : m.status === 'failed' ? badge('Failed', 'red') : badge(m.status, 'gray');
    return `<div class="pg-mail"><span>${e((m.name || m.recipient).split(' ')[0])}</span>${tag}<small title="${e(m.last_error || m.recipient)}">${m.status === 'sent' ? e(dateLabel(m.sent_at)) : m.status === 'failed' ? e((m.last_error || 'Could not send').slice(0, 30)) : 'sending soon'}</small></div>`;
  };
  // Email column: what happened to the invoice email, with the action that fits
  const emailCell = i => {
    if (i.released_at && (i.emails || []).length > 1) {   // one email per person on the contract
      const busy = i.emails.every(m => ['queued', 'sending'].includes(m.status)), failed = i.emails.some(m => m.status === 'failed');
      return `<div class="pg-email">${i.emails.map(oneMail).join('')}${busy ? '' : `<button type="button" class="button small" data-pg-email="${i.id}">${failed ? 'Retry' : 'Resend to all'}</button>`}</div>`;
    }
    const st = i.email_status, act = (label, cls = 'small') => `<button type="button" class="button ${cls}" data-pg-email="${i.id}">${e(label)}</button>`;
    if (!i.released_at) return `<div class="pg-email">${badge('Draft', 'amber')}<small>Not sent to the tenant yet</small><button type="button" class="button small primary" data-pg-release="${i.id}">Send to tenant</button></div>`;
    if (st === 'sent') return `<div class="pg-email">${badge('Sent', 'green')}<small title="${e(i.email_to || '')}">${e(dateLabel(i.email_sent_at))}</small>${act('Resend')}</div>`;
    if (st === 'queued' || st === 'sending') return `<div class="pg-email">${badge('Queued', 'amber')}<small>Sending soon</small></div>`;
    if (st === 'failed') return `<div class="pg-email">${badge('Failed', 'red')}<small title="${e(i.email_error || '')}">${e((i.email_error || 'Could not send').slice(0, 40))}</small>${act('Retry')}</div>`;
    return `<div class="pg-email">${badge('Not emailed', 'gray')}<small>${e(i.email_note || '')}</small>${i.email_note && i.email_note === 'Not sent yet' ? act('Send email') : ''}</div>`;
  };
  const PAGER = {};
  const st = id => PAGER[id] ||= {page: 1, size: 50, q: '', f: {}, tab: 'all', counts: null, seq: 0, html: '', foot: '', kinds: []};
  // read the list's filters, or set some (and start at page 1): pagerFilter('invoices', {email: 'Drafts', period: '2026-11'})
  window.pagerTab = (id, k) => { const s = st(id); s.tab = k; s.page = 1; };   // open a list on one tab (the dashboard's 'follow up rent payments')
  window.pagerFilter = (id, f) => { const s = st(id); if (f) { Object.assign(s.f, f); s.page = 1; } return s.f; };

  const panelStart = title => `<section class="panel"><div class="panel-header"><div><h2>${title}</h2>`;
  function swapPanel(html, id) {
    const spec = SPECS[id], a = html.indexOf(panelStart(spec.replace[0]));
    if (a < 0) return html;
    const b = spec.replace[1] ? html.indexOf(panelStart(spec.replace[1])) : html.lastIndexOf('</section>') + '</section>'.length;
    return b < 0 ? html : html.slice(0, a) + shell(id) + html.slice(spec.replace[1] ? b : b);
  }
  function shell(id) {
    const spec = SPECS[id], s = st(id);
    const filters = spec.filters.map(([key, label, kind]) => {
      if (kind === 'month') return `<label class="pg-f">${e(label)}<input type="month" data-pg-f="${key}" value="${e(s.f[key] || '')}"></label>`;
      const options = Array.isArray(kind) ? kind : ['All', ...s.kinds];
      return `<label class="pg-f">${e(label)}<select data-pg-f="${key}">${options.map(o => `<option ${((s.f[key] || 'All') === o) ? 'selected' : ''}>${e(o)}</option>`).join('')}</select></label>`;
    }).join('');
    return `${id === 'invoices' ? `<div class="kcards inv-figs" data-pg-figs="${id}">${figsHtml(id)}</div>` : ''}<section class="panel pager" data-pager="${id}"><div class="panel-header"><div><h2>${e(spec.title)}</h2><p>${e(spec.sub)}</p></div></div>
      ${spec.tabs ? `<div class="pg-tabs" role="tablist">${tabsHtml(id)}</div>` : ''}
      <div class="pg-tools"><label class="ib-search">${icon('search')}<input type="search" data-pg-q placeholder="${e(spec.placeholder)}" value="${e(s.q)}" autocomplete="off"></label>${filters}<span class="pg-count" aria-live="polite"></span></div>
      <div class="pg-body">${s.html || '<div class="pg-loading">Loading…</div>'}</div><div class="pg-foot">${s.foot}</div></section>`;
  }

  // status tabs (Alle · Concept · Verstuurd · Achterstallig · Betaald) with how many invoices each holds
  function tabsHtml(id) {
    const s = st(id);
    return SPECS[id].tabs.map(([k, label]) => `<button type="button" role="tab" class="pg-tab${s.tab === k ? ' active' : ''}${k === 'overdue' && s.counts && s.counts.overdue ? ' late' : ''}" aria-selected="${s.tab === k}" data-pg-tab="${k}">${e(label)}<span>${s.counts ? fmt(s.counts[k] || 0) : '·'}</span></button>`).join('');
  }
  function upsert(list, items) {
    const index = new Map(list.map((x, i) => [x.id, i]));
    for (const item of items || []) { if (index.has(item.id)) list[index.get(item.id)] = item; else list.push(item); }
  }
  function mergeRecords(r) {
    const d = state.data;
    if (r.invoices) upsert(d.invoices ||= [], r.invoices);
    if (r.items && r.items.length && r.items[0].number && r.items[0].period) upsert(d.invoices ||= [], r.items.map(({tenant_name, property_name, balance_cents, status, tab, tenant_id, property_id, people_ids, ...rest}) => rest));
    upsert(d.ledger ||= [], r.ledger); upsert(d.payment_proofs ||= [], r.payment_proofs);
  }

  function paint(box, id, r) {
    const spec = SPECS[id], s = st(id);
    if (r.kinds) s.kinds = r.kinds;
    if (r.tabs) { s.counts = r.tabs; s.sums = r.sums; const bar = box.querySelector('.pg-tabs'); if (bar) bar.innerHTML = tabsHtml(id); }
    const figs = document.querySelector(`[data-pg-figs="${id}"]`);
    if (figs) figs.innerHTML = figsHtml(id);
    if (id === 'invoices') r.items.forEach(i => { FOUND[i.id] = i; });
    s.html = r.items.length ? table(spec.head, r.items.map(spec.row)) : `<div class="empty"><h3>Nothing found</h3><p>${s.q || Object.values(s.f).some(v => v && v !== 'All') ? 'Try a different search or clear the filters.' : 'There are no records yet.'}</p></div>`;
    const from = r.total ? (r.page - 1) * r.page_size + 1 : 0, to = Math.min(r.total, r.page * r.page_size);
    s.foot = `<span>Showing <strong>${fmt(from)}–${fmt(to)}</strong> of <strong>${fmt(r.total)}</strong></span><span class="pg-nav"><label>Rows <select data-pg-size>${SIZES.map(n => `<option ${n === s.size ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
      <button type="button" class="button small" data-pg-go="${r.page - 1}" ${r.page <= 1 ? 'disabled' : ''}>‹ Previous</button><span class="pg-page">Page ${fmt(r.page)} of ${fmt(r.pages)}</span><button type="button" class="button small" data-pg-go="${r.page + 1}" ${r.page >= r.pages ? 'disabled' : ''}>Next ›</button></span>`;
    box.querySelector('.pg-body').innerHTML = s.html;
    box.querySelector('.pg-foot').innerHTML = s.foot;
    box.querySelector('.pg-count').textContent = `${fmt(r.total)} result${r.total === 1 ? '' : 's'}`;
    if (spec.filters.some(f => f[2] === 'kinds')) box.querySelectorAll('select[data-pg-f="kind"]').forEach(sel => { if (sel.options.length <= 1 && s.kinds.length) sel.innerHTML = ['All', ...s.kinds].map(o => `<option ${(s.f.kind || 'All') === o ? 'selected' : ''}>${e(o)}</option>`).join(''); });
    box.classList.remove('loading');
  }
  async function load(id) {
    const box = document.querySelector(`[data-pager="${id}"]`);
    if (!box) return;
    const spec = SPECS[id], s = st(id), seq = ++s.seq;
    const params = new URLSearchParams({company_id: state.company, page: s.page, page_size: s.size, q: s.q});
    for (const [k, v] of Object.entries(s.f)) if (v && v !== 'All') params.set(k, v);
    if (spec.tabs && s.tab !== 'all') params.set('tab', s.tab);
    box.classList.add('loading');
    try {
      const r = await api(`${spec.endpoint}?${params}`);
      if (seq !== s.seq) return;
      if (spec.merge) mergeRecords(r);
      paint(box, id, r);
    } catch (err) {
      box.classList.remove('loading');
      box.querySelector('.pg-body').innerHTML = `<div class="empty"><h3>Could not load this list</h3><p>${e(err.message)}</p></div>`;
    }
  }

  /* ---------- hook into the page ---------- */
  const baseRenderPage = renderPage;
  renderPage = () => {
    const html = baseRenderPage();
    if (!state.company) return html;
    if (state.page === 'invoices' && ['admin', 'manager', 'finance'].includes(company().role)) return swapPanel(html, 'invoices');
    if (state.page === 'reports' && ['admin', 'manager'].includes(company().role)) return swapPanel(swapPanel(html, 'ledger'), 'audit');
    return html;
  };

  const hydrated = new WeakMap();
  function ensurePeriod(baseRender) {
    const p = state.overviewPeriod, w = state.data && state.data.invoice_window;
    if (state.page !== 'overview' || !p || !w || p >= w.from) return;
    const done = hydrated.get(state.data) || new Set();
    if (done.has(p)) return;
    done.add(p); hydrated.set(state.data, done);
    api(`/api/periods/${p}?company_id=${state.company}`).then(r => { mergeRecords(r); baseRender(); }).catch(() => done.delete(p));
  }
  const baseRender = render;
  render = () => {
    baseRender();
    document.querySelectorAll('[data-pager]').forEach(box => load(box.dataset.pager));
    ensurePeriod(baseRender);
  };

  /* ---------- interaction ---------- */
  const boxOf = el => el.closest('[data-pager]');
  let timer;
  document.addEventListener('input', ev => {
    const q = ev.target.closest && ev.target.closest('[data-pg-q]');
    if (!q) return;
    const box = boxOf(q), id = box.dataset.pager, s = st(id);
    clearTimeout(timer);
    timer = setTimeout(() => { s.q = q.value.trim(); s.page = 1; load(id); }, 280);
  });
  document.addEventListener('change', ev => {
    const el = ev.target;
    if (!el.closest || !boxOf(el)) return;
    const id = boxOf(el).dataset.pager, s = st(id);
    if (el.matches('[data-pg-f]')) { s.f[el.dataset.pgF] = el.value; s.page = 1; load(id); }
    else if (el.matches('[data-pg-size]')) { s.size = Number(el.value); s.page = 1; load(id); }
  });
  document.addEventListener('click', ev => {
    const t = ev.target.closest && ev.target.closest('[data-pg-tab]');
    if (!t) return;
    const id = boxOf(t).dataset.pager, s = st(id);
    s.tab = t.dataset.pgTab; s.page = 1;
    boxOf(t).querySelector('.pg-tabs').innerHTML = tabsHtml(id);
    load(id);
  });
  // a figure above the list opens its tab (a second click: all invoices again)
  document.addEventListener('click', ev => {
    const c = ev.target.closest && ev.target.closest('[data-pg-card]');
    if (!c) return;
    const id = c.closest('[data-pg-figs]').dataset.pgFigs, s = st(id), box = document.querySelector(`[data-pager="${id}"]`);
    s.tab = s.tab === c.dataset.pgCard ? 'all' : c.dataset.pgCard; s.page = 1;
    c.parentElement.innerHTML = figsHtml(id);
    if (!box) return;
    box.querySelector('.pg-tabs').innerHTML = tabsHtml(id);
    load(id);
  });
  document.addEventListener('click', ev => {
    const b = ev.target.closest && ev.target.closest('[data-pg-go]');
    if (!b || b.disabled) return;
    const id = boxOf(b).dataset.pager;
    st(id).page = Math.max(1, Number(b.dataset.pgGo));
    load(id);
    boxOf(b).scrollIntoView({block: 'start', behavior: 'smooth'});
  });
  // Check payment: the bank payment next to the invoice; Confirm books it, exactly like Confirm under Bank statements
  document.addEventListener('click', ev => {
    const btn = ev.target.closest && ev.target.closest('[data-pg-found]');
    const i = btn && FOUND[btn.dataset.pgFound];
    if (!i) return;
    ev.preventDefault();
    const short = i.balance_cents - i.found_cents;
    const line = (label, value) => `<div class="detail-item"><label>${e(label)}</label><strong>${value}</strong></div>`;
    formModal('Check payment', [], () => api(`/api/bank/lines/${i.found_line_id}/confirm`, {method: 'POST', body: {invoice_id: i.id}}), {
      intro: `<div class="detail-grid">${line('Invoice', `${e(i.number)}<br>${e(i.tenant_name)}<br>${e(i.property_name)}`)}${line('Bank payment', `${e(i.found_name || '—')}<br>${e(dateLabel(i.found_on))}`)}${line('Outstanding', money(i.balance_cents))}${line('Amount received', money(i.found_cents))}</div>${i.found_text ? `<p translate="no">${e(i.found_text)}</p>` : ''}<p>${short > 0 ? `<strong><span>Paid too little</span>: <span>${money(short)}</span></strong><br><span>After confirming, this part stays open. If the rent in Pandt is wrong, change it on the page of the home.</span>` : e('Confirm when this payment is from this tenant. For another tenant, choose the right invoice under Bank statements.')}</p>`,
      submit: 'Confirm payment', success: 'Payment confirmed.'});
  });
  // Send a draft invoice to the tenant
  document.addEventListener('click', async ev => {
    const btn = ev.target.closest && ev.target.closest('[data-pg-release]');
    if (!btn) return;
    ev.preventDefault(); btn.disabled = true;
    try { await api(`/api/invoices/${btn.dataset.pgRelease}/release`, {method: 'POST', body: {}}); toast('Invoice sent to the tenant.'); } catch (err) { toast(err.message); }
    await refresh();
  });
  // Send, resend or retry an invoice email from the Email column
  document.addEventListener('click', async ev => {
    const btn = ev.target.closest && ev.target.closest('[data-pg-email]');
    if (!btn) return;
    ev.preventDefault(); btn.disabled = true;
    try {
      const r = await api(`/api/invoices/${btn.dataset.pgEmail}/email`, {method: 'POST', body: {}});
      toast('Email queued. It is sent within a few minutes.');
    } catch (err) { toast(err.message); }
    await refresh();
  });
  // After a record changes (refresh), the lists should show the current data.
  const baseRefresh = typeof refresh === 'function' ? refresh : null;
  if (baseRefresh) refresh = async (...args) => { Object.values(PAGER).forEach(s => { s.html = ''; s.foot = ''; }); return baseRefresh(...args); };
})();
