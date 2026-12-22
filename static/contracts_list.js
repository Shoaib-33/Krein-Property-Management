'use strict';
/* Contracts list (app.js contractsPage): search, filters, paging and the CSV export. */
(() => {
  if (typeof render !== 'function') return;
  const f = () => state.ctf || (state.ctf = {q: '', city: '', term: ''});
  document.addEventListener('input', ev => {
    if (ev.target.id !== 'ct-q') return;
    f().q = ev.target.value;
    const pos = ev.target.selectionStart;
    render();
    const box = document.getElementById('ct-q');
    if (box) { box.focus(); box.setSelectionRange(pos, pos); }
  });
  document.addEventListener('change', ev => {
    const k = ev.target.dataset?.ctf;
    if (k) { f()[k] = ev.target.value; render(); return; }
    if (ev.target.matches?.('[data-ct-size]')) { state.ctSize = Number(ev.target.value) || 10; state.ctPage = 1; render(); }
  });
  document.addEventListener('click', ev => {
    const t = ev.target;
    if (t.closest('[data-ctf-clear]')) { state.ctf = {q: '', city: '', term: ''}; render(); return; }
    const pg = t.closest('[data-ct-page]');
    if (pg && !pg.disabled) { state.ctPage = Number(pg.dataset.ctPage); render(); scrollTo(0, 0); return; }
    if (t.closest('[data-ct-export]')) exportList();
  });
  function exportList() {
    const T = s => (window.kreinT ? window.kreinT(s) : s);
    const cell = v => '"' + String(v ?? '').replace(/\s+/g, ' ').trim().replace(/"/g, '""').replace(/^([=+\-@])/, "'$1") + '"';
    const lines = [['Home', 'Postcode', 'City', 'Tenant', 'Contract type', 'Start date', 'End date', 'Rent p/m', 'Next indexation', 'Status'].map(h => cell(T(h))).join(',')];
    for (const c of window.kreinCtList || []) {
      const p = propertyFor(c.id), r = rentFor(c.id), t = tenantFor(c.id), co = window.coNames ? coNames(c.id) : [];
      const n = window.kreinIndex && kreinIndex.next(c);
      lines.push([p.address || p.name, p.postcode, p.city, [t.name, ...co].filter(Boolean).join(' & '), T(c.end_date ? 'Fixed term' : 'Indefinite'), c.start_date, c.end_date || '',
        (((r.basic_cents || 0) + (r.service_cents || 0)) / 100).toFixed(2).replace('.', ','), n ? n.date : '', T(window.kreinCtStatus ? kreinCtStatus(c) : c.status)].map(cell).join(','));
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\ufeff' + lines.join('\r\n')], {type: 'text/csv'}));
    a.download = 'krein-contracts.csv'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast(T(`Exported ${lines.length - 1} contracts.`));
  }
})();
