'use strict';
/* Finances > Overview, in the boss's design (aanpassingen, Dec 2026): rent this month, received, open and overdue,
   the rent received in the last 6 months, and the invoices that are not (fully) paid. The other Finance pages are
   the tabs next to it. Plugs into app.js without editing it. */
(() => {
  if (typeof renderPage !== 'function') return;
  const MONEY = ['admin', 'manager', 'finance'];
  const T = s => (window.kreinT ? window.kreinT(s) : s);
  const fin = navGroups.find(g => g[1].some(n => n[0] === 'invoices'));
  if (fin && !fin[1].some(n => n[0] === 'finance-home')) fin[1].splice(fin[1].findIndex(n => n[0] === 'invoices'), 0, ['finance-home', 'Overview', 'chart']);
  const baseAllowed = allowedPage;
  allowedPage = page => page === 'finance-home' ? MONEY.includes(company().role) && baseAllowed('invoices') : baseAllowed(page);

  const month = (d, n) => { const x = new Date(d.slice(0, 7) + '-15T12:00:00'); x.setMonth(x.getMonth() + n); return x.toLocaleDateString('en-CA').slice(0, 7); };
  const monthName = ym => new Date(ym + '-15T12:00:00').toLocaleDateString(window.kreinLang === 'nl' || document.documentElement.lang === 'nl' ? 'nl-NL' : 'en-GB', {month: 'short', year: 'numeric'});

  function figures() {
    const now = (state.data && state.data.today) || today(), ym = now.slice(0, 7), late = lateFrom();
    const paid = new Map(), received = new Map();
    const pay = new Map(rows('ledger').filter(l => l.kind === 'payment').map(l => [l.id, l]));
    for (const l of rows('ledger')) {
      if (l.invoice_id) paid.set(l.invoice_id, (paid.get(l.invoice_id) || 0) + l.amount_cents);
      const p = l.kind === 'payment' ? l : l.kind === 'reversal' && l.reverses_id && pay.get(l.reverses_id) ? pay.get(l.reverses_id) : null;
      if (!p) continue;
      const m = String(p.paid_on || p.created_at || '').slice(0, 7);   // a reversal counts in the month of the payment it undoes
      received.set(m, (received.get(m) || 0) - l.amount_cents);
    }
    const released = rows('invoices').filter(i => i.released_at);
    const thisMonth = released.filter(i => String(i.period || '').slice(0, 7) === ym);
    const openInv = released.map(i => ({i, open: paid.get(i.id) || 0})).filter(x => x.open > 0);
    const overdue = openInv.filter(x => x.i.due_date < late), notLate = openInv.filter(x => !(x.i.due_date < late));
    const payments = rows('ledger').filter(l => l.kind === 'payment' && String(l.paid_on || l.created_at || '').slice(0, 7) === ym).length;
    const months = [...Array(6)].map((_, k) => month(now, k - 5)).map(m => ({m, v: Math.max(0, received.get(m) || 0)}));
    return {ym, thisMonth, payments, received: received.get(ym) || 0, openInv, overdue, notLate, months};
  }
  const sum = list => list.reduce((s, x) => s + (x.open != null ? x.open : x.total_cents), 0);

  // a round top value for the € scale on the left (1, 2, 2.5 or 5 times a power of ten per step)
  function scale(maxCents) {
    const raw = Math.max(1, maxCents / 100) / 5, p = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map(f => f * p).find(s => s >= raw);
    return {step, top: step * 5};
  }
  function chart(months, ym) {
    const {step, top} = scale(Math.max(...months.map(x => x.v)));
    const euro = v => new Intl.NumberFormat('en-NL', {style: 'currency', currency: 'EUR', maximumFractionDigits: 0}).format(v);
    const ticks = [0, 1, 2, 3, 4, 5].map(i => `<div class="fh-tick" data-b="${i * 20}"><span translate="no">${euro(i * step)}</span></div>`).join('');
    const bars = months.map(x => {
      const h = Math.round(x.v / 100 / top * 1000) / 10;
      return `<div class="fh-bar${x.m === ym ? ' now' : ''}"><span class="fh-col" data-h="${h}" aria-hidden="true"><span class="fh-val" translate="no">${x.v ? money(x.v) : '—'}</span></span><span class="fh-m" translate="no">${e(monthName(x.m))}</span></div>`;
    }).join('');
    return `<div class="fh-plot" role="img" aria-label="${e(T('Rent received per month'))}: ${months.map(x => `${e(monthName(x.m))} ${x.v ? money(x.v) : '0'}`).join(', ')}"><div class="fh-ticks" aria-hidden="true">${ticks}</div><div class="fh-chart">${bars}</div></div>`;
  }

  function page() {
    const d = figures();
    const KT = window.kreinTrend, now = KT ? KT.todayS() : '', ago = KT ? KT.ago() : '';
    const tr = {};
    if (KT) {
      const prev = month(now, -1), billed = m => rows('invoices').filter(i => i.released_at && String(i.period || '').slice(0, 7) === m).reduce((s, i) => s + i.total_cents, 0);
      const u0 = KT.unpaidOn(now), u1 = KT.unpaidOn(ago);
      tr.rent = KT.chip(billed(d.ym), billed(prev), {kind: 'pct', better: 'up', tip: 'Compared with last month'});
      tr.recv = KT.chip(KT.receivedBetween(d.ym + '-01', now), KT.receivedBetween(prev + '-01', ago), {kind: 'pct', better: 'up', tip: 'Compared with the same days last month'});
      tr.open = KT.chip(KT.sumOpen(u0.notLate), KT.sumOpen(u1.notLate), {kind: 'pct', better: 'down'});
      tr.late = KT.chip(KT.sumOpen(u0.overdue), KT.sumOpen(u1.overdue), {kind: 'pct', better: 'down'});
    }
    const fig = (title, value, sub, ic, tone, go, chip = '') => `<button type="button" class="kcard ${tone}" ${go}><span class="kcard-icon">${icon(ic)}</span><span class="kcard-body"><span class="kcard-title">${e(title)}</span><span class="kcard-value fh-money"><span translate="no">${money(value)}</span>${chip}</span><span class="kcard-foot">${e(T(sub))}</span></span></button>`;
    const figs = `<div class="kcards fh-figs">
      ${fig('Rent this month', sum(d.thisMonth), d.thisMonth.length === 1 ? '1 invoice' : `${d.thisMonth.length} invoices`, 'file', 'k-green', 'data-fh-go="invoices"', tr.rent)}
      ${fig('Received', d.received, d.payments === 1 ? '1 payment' : `${d.payments} payments`, 'check', 'k-green', 'data-fh-go="payments"', tr.recv)}
      ${fig('Outstanding', sum(d.notLate), d.notLate.length === 1 ? '1 invoice' : `${d.notLate.length} invoices`, 'clock', 'k-amber', 'data-fh-go="invoices"', tr.open)}
      ${fig('Overdue', sum(d.overdue), d.overdue.length === 1 ? '1 invoice' : `${d.overdue.length} invoices`, 'shield', 'k-red', 'data-fh-go="invoices" data-fh-tab="overdue"', tr.late)}</div>`;
    const late = lateFrom();
    // invoices still in draft after their due date (boss, 24-12-2026: November of Edisonstraat 108-K2 was never sent, so it never
    // showed as late): they are not sent to the tenant and do not count as late anywhere, so they are listed here per month
    const drafts = rows('invoices').filter(i => !i.released_at && i.due_date && i.due_date < late);
    const per = [...drafts.reduce((m, i) => m.set(String(i.period || i.due_date).slice(0, 7), (m.get(String(i.period || i.due_date).slice(0, 7)) || 0) + 1), new Map())].sort();
    const draftNote = drafts.length ? `<div class="notice fh-drafts"><p><strong translate="no">${drafts.length}</strong> <span>${e(drafts.length === 1 ? 'invoice is still a draft after its due date' : 'invoices are still drafts after their due date')}</span>
      (${per.map(([m, n]) => `<span translate="no">${e(monthName(m))}: ${n}</span>`).join(', ')}). <span>${e('They were never sent to the tenant, so they do not count as late.')}</span></p>
      <button type="button" class="button small" data-fh-go="invoices" data-fh-tab="draft"><span>${e('Show drafts')}</span></button></div>` : '';
    const list = d.openInv.slice().sort((a, b) => String(a.i.due_date).localeCompare(String(b.i.due_date))).slice(0, 8);
    const body = list.map(({i, open}) => {
      const p = propertyFor(i.contract_id) || {}, t = tenantFor(i.contract_id) || {}, isLate = i.due_date < late;
      return [`<button type="button" class="tenant-link" data-tenant="${t.id}">${e(t.name || '—')}</button>`,
        `<span class="fh-home">${icon('home')}<span>${e([p.address || p.name, p.city].filter(Boolean).join(', '))}</span></span>`,
        `<span class="amount">${money(open)}</span>`, `<span translate="no">${dateLabel(i.due_date)}</span>`,
        `<span class="tl-pay ${isLate ? 'red' : 'amber'}"><span>${e(isLate ? 'Overdue' : 'Outstanding')}</span></span>`,
        `<button type="button" class="button small" data-action="invoice-detail" data-id="${i.id}">${e('Open invoice')}</button>`];
    });
    const exp = `<a class="button" href="/api/export?company_id=${state.company}">${icon('down')}<span>Export</span></a>`;
    return heading('Finances', 'Overview of your rental income, payments and outstanding invoices.', exp + (['admin', 'finance', 'manager'].includes(company().role) ? `<button type="button" class="button" data-fh-remind="1">${icon('bell')}<span>Remind late tenants</span></button>` : '') + `<button type="button" class="button primary" data-fh-go="invoicing">${icon('file')}<span>Make invoices</span></button>`, company().name || 'FINANCE')
      + figs + draftNote
      + `<section class="panel fh-panel"><header class="fh-head"><span class="kcard-icon">${icon('chart')}</span><div><h2>${e('Rent received, last 6 months')}</h2><p>${e('Received per month (in €)')}</p></div></header>${chart(d.months, d.ym)}</section>`
      + `<section class="panel fh-panel no-table-filter"><header class="fh-head"><span class="kcard-icon">${icon('file')}</span><div><h2>${e('Outstanding invoices')}</h2><p>${e('Invoices that are not (fully) paid.')}</p></div>
        ${d.openInv.length ? `<button type="button" class="ct-all" data-fh-go="invoices"><span>${e('All outstanding invoices')}</span> →</button>` : ''}</header>
        ${table(['Tenant', 'Home', 'Amount', 'Due date', 'Status', 'Action'], body, 'Every invoice is paid.')}</section>`;
  }

  const baseRender = renderPage;
  renderPage = () => state.page === 'finance-home' ? page() : baseRender();
  // bar heights are set from JS (the page's security rules do not allow inline styles)
  const baseShell = render;
  render = (...a) => { const r = baseShell(...a); document.querySelectorAll('.fh-col[data-h]').forEach(b => { b.style.height = Number(b.dataset.h) + '%'; }); document.querySelectorAll('.fh-tick[data-b]').forEach(t => { t.style.bottom = t.dataset.b + '%'; }); return r; };
  // "Remind late tenants" (boss, 23-12-2026): first an overview of who gets an email and who is left out and why, then send
  async function remindLate(send) {
    const r = await api('/api/finance/remind-late', {method: 'POST', body: {company_id: state.company, send}});
    if (send) { modal('Reminders sent', `<p><span>${e('Reminders queued:')}</span> <strong>${r.reminders}</strong> (${r.tenancies} <span>${e('tenancies')}</span>, ${money(r.open_cents)}).</p><div class="modal-footer"><button type="button" class="button primary" data-action="close-modal">OK</button></div>`); return; }
    const rows = r.rows.map(x => `<li class="rl-row"><div><strong>${e(x.tenant || '—')}</strong><small>${e(x.home || '')} · <span translate="no">${e(x.number)}</span></small></div>
      <div class="rl-num"><span class="amount">${money(x.balance_cents)}</span><small>${x.days_late} <span>${e('days late')}</span></small></div>
      ${x.reason ? `<span class="tl-pay amber"><span>${e(x.reason_label)}</span></span>` : `<span class="tl-pay red"><span>${e('Gets a reminder')}</span></span>`}</li>`).join('');
    const skipped = r.skipped.map(s => `<li><span>${e(s.label)}</span>: <strong>${s.count}</strong></li>`).join('');
    modal('Remind late tenants', `<p>${e('Every tenant with a late invoice gets the payment reminder by email, and an alert in the tenant portal.')}</p>
      ${r.email_ready ? '' : `<div class="notice"><span>${e('Email is not set up on this server, so no reminders can be sent.')}</span></div>`}
      <p><strong>${r.reminders}</strong> <span>${e('reminders')}</span> · <strong>${r.tenancies}</strong> <span>${e('tenancies')}</span> · <strong>${money(r.open_cents)}</strong> <span>${e('outstanding')}</span></p>
      ${skipped ? `<p>${e('Left out:')}</p><ul>${skipped}</ul>` : ''}
      ${rows ? `<ul class="rl-list">${rows}</ul>` : `<p>${e('No tenant is late.')}</p>`}
      <div class="modal-footer"><button type="button" class="button" data-action="close-modal">Cancel</button><button type="button" class="button primary" data-fh-remind-send="1" ${r.reminders && r.email_ready ? '' : 'disabled'}><span>${e('Send reminders')}</span> (${r.reminders})</button></div>`);
  }
  document.addEventListener('click', ev => {
    const rb = ev.target.closest('[data-fh-remind],[data-fh-remind-send]');
    if (!rb) return;
    if (rb.disabled) return;
    rb.disabled = true;
    remindLate(rb.hasAttribute('data-fh-remind-send')).catch(err => toast(err.message || 'Something went wrong.')).finally(() => { rb.disabled = false; });
  });
  document.addEventListener('click', ev => {
    const g = ev.target.closest('[data-fh-go]');
    if (!g) return;
    if (g.dataset.fhTab && window.pagerTab) pagerTab(g.dataset.fhGo, g.dataset.fhTab);
    state.page = g.dataset.fhGo; render(); scrollTo(0, 0);
  });
})();
