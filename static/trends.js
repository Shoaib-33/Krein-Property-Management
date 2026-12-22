'use strict';
/* "Compared with last month" chips on the figure cards (boss's mock-ups, 22-12-2026).
   Every past figure is worked out from business dates (reported_on / completed_at, start_date / end_date,
   due_date / paid_on), never from created_at, because imported data all carries the import date.
   Figures that cannot be rebuilt for an earlier day get no chip. */
(() => {
  const T = s => (window.kreinT ? window.kreinT(s) : s);
  const day = s => String(s || '').slice(0, 10);
  const todayS = () => (state.data && state.data.today) || today();
  const shift = (s, months) => {
    const [y, m, d] = s.split('-').map(Number);
    const last = new Date(Date.UTC(y, m - 1 + months + 1, 0)).getUTCDate();   // 31 March -> 28/29 February
    const x = new Date(Date.UTC(y, m - 1 + months, Math.min(d, last)));
    return x.toISOString().slice(0, 10);
  };
  const addDays = (s, n) => { const x = new Date(s + 'T12:00:00Z'); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
  const ago = () => shift(todayS(), -1);

  // ---- repairs: open on a given day ----
  const gone = r => r.review === 'declined' || ['cancelled', 'declined'].includes(r.status);   // no date kept for these: left out of both days
  const finished = r => ['done', 'closed'].includes(r.status);
  function openOn(r, d) {
    if (gone(r)) return false;
    const from = day(r.reported_on || r.created_at);
    if (!from || from > d) return false;
    const done = day(r.completed_at) || (finished(r) ? from : '');
    return !done || done > d;
  }

  // ---- contracts: active on a given day (by their own dates) ----
  const activeOn = (c, d) => !!c.start_date && c.start_date <= d && (!c.end_date || c.end_date >= d) && c.status !== 'cancelled';

  // ---- invoices: what was still unpaid on a given day ----
  const grace = () => {   // the grace days before rent counts as late, as the server uses them today
    const a = new Date(todayS() + 'T12:00:00Z'), b = new Date(lateFrom() + 'T12:00:00Z');
    return Math.max(0, Math.round((a - b) / 864e5));
  };
  const issuedOn = i => { const r = day(i.released_at); return r && i.due_date && i.due_date < r ? i.due_date : r; };
  function balanceOn(i, d) {
    let n = 0;
    for (const l of rows('ledger')) {
      if (l.invoice_id !== i.id) continue;
      const when = l.kind === 'invoice' ? '' : l.kind === 'payment' ? day(l.paid_on || l.created_at) : day(l.created_at);
      if (!when || when <= d) n += l.amount_cents;
    }
    return n;
  }
  // unpaid invoices on day d, split into overdue and not yet late (the same split the pages use today)
  function unpaidOn(d) {
    const late = addDays(d, -grace());
    const out = {overdue: [], notLate: []};
    for (const i of rows('invoices')) {
      const from = i.released_at ? issuedOn(i) : '';
      if (!from || from > d) continue;
      const b = balanceOn(i, d);
      if (b <= 0) continue;
      (i.due_date < late ? out.overdue : out.notLate).push({i, open: b});
    }
    return out;
  }
  const sumOpen = list => list.reduce((s, x) => s + x.open, 0);
  // money received between two days (payments by their payment date; a reversal counts on the payment's date)
  function receivedBetween(from, to) {
    const pay = new Map(rows('ledger').filter(l => l.kind === 'payment').map(l => [l.id, l]));
    let n = 0;
    for (const l of rows('ledger')) {
      const p = l.kind === 'payment' ? l : l.kind === 'reversal' && l.reverses_id ? pay.get(l.reverses_id) : null;
      if (!p) continue;
      const when = day(p.paid_on || p.created_at);
      if (when >= from && when <= to) n -= l.amount_cents;
    }
    return n;
  }

  // ---- the chip ----
  const loc = () => (window.kreinLang || document.documentElement.lang) === 'nl' ? 'nl-NL' : 'en-GB';
  const fmtN = (v, digits) => new Intl.NumberFormat(loc(), {maximumFractionDigits: digits, minimumFractionDigits: digits}).format(v);
  const fmtEuro = v => new Intl.NumberFormat(loc(), {style: 'currency', currency: 'EUR', maximumFractionDigits: 0}).format(v / 100);
  /* now / before: numbers (cents for money). opts.better 'up' or 'down'; opts.kind 'count' | 'money' | 'pct';
     opts.tip: the hover text. Returns '' when there is nothing honest to compare with. */
  function chip(now, before, opts = {}) {
    if (before == null || !isFinite(before) || !isFinite(now)) return '';
    const kind = opts.kind || 'count', diff = now - before;
    let txt;
    if (kind === 'pct') {
      if (before === 0) return '';
      const p = diff / Math.abs(before) * 100;
      txt = (p > 0 ? '+' : p < 0 ? '−' : '') + fmtN(Math.abs(p), 1) + '%';
    } else if (kind === 'money') txt = (diff > 0 ? '+' : diff < 0 ? '−' : '') + fmtEuro(Math.abs(diff));
    else txt = (diff > 0 ? '+' : diff < 0 ? '−' : '') + fmtN(Math.abs(diff), 0);
    const tone = diff === 0 ? 'flat' : (diff > 0) === (opts.better !== 'down') ? 'good' : 'bad';
    const arrow = tone === 'flat' ? '' : `<span aria-hidden="true">${diff > 0 ? '↑' : '↓'}</span>`;
    const tip = T(opts.tip || 'Compared with the same day last month');
    return `<span class="kt kt-${tone}" title="${e(tip)}"><span class="screen-reader">${e(tip)}: </span>${arrow}<span translate="no">${e(txt)}</span></span>`;
  }
  const none = () => `<span class="kt kt-flat" title="${e(T('No comparison with last month'))}" aria-hidden="true">–</span>`;

  window.kreinTrend = {ago, shift, addDays, openOn, activeOn, unpaidOn, sumOpen, receivedBetween, chip, none, todayS};
})();
