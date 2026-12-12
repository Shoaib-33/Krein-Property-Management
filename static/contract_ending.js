'use strict';
/* Dashboard: the contracts that end in the next 3 months, so the office gives notice or extends in time and looks for the
   next tenant. The same date is in the calendar ("Contract ends in 3 months", app/agenda.py) with reminders 7, 3 and 1
   days before it. */
(() => {
  if (typeof renderPage !== 'function') return;
  const prevRender = renderPage;
  const MONTHS = 3;

  const horizon = () => {
    const d = new Date((state.data.today || today()) + 'T12:00:00');
    d.setMonth(d.getMonth() + MONTHS);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };
  const daysLeft = end => Math.round((new Date(end + 'T12:00:00') - new Date((state.data.today || today()) + 'T12:00:00')) / 864e5);

  function ending() {
    const t = state.data.today || today(), until = horizon();
    return rows('contracts').filter(c => ['active', 'notice given'].includes(c.status) && c.end_date && c.end_date >= t && c.end_date <= until)
      .sort((a, b) => a.end_date.localeCompare(b.end_date));
  }

  function nextTenant(c) {   // the home already has a contract that starts after this one
    return rows('contracts').some(x => x.property_id === c.property_id && x.id !== c.id && x.start_date > c.end_date && x.status !== 'ended');
  }

  function panelHtml() {
    const list = ending();
    const body = list.map(c => {
      const home = byId('properties', c.property_id), left = daysLeft(c.end_date);
      const what = nextTenant(c) ? badge('Next tenant found', 'green') : c.status === 'notice given' ? badge('Notice given', 'amber') : badge('Fixed term ends', 'amber');
      return [`<strong>${e(home.name || '—')}</strong>`, e(byId('tenants', c.tenant_id).name || '—'), e(dateLabel(c.end_date)),
        `<span class="${left <= 31 ? 'ce-soon' : ''}">${e(left === 1 ? '1 day' : `${left} days`)}</span>`, what,
        button('Open', 'contract-detail', `data-id="${c.id}"`)];
    });
    return `<div class="ce-panel">${panel('Contracts ending soon', 'Contracts that end in the next 3 months: give notice or extend in time, and find the next tenant.',
      table(['Home', 'Tenant', 'Ends', 'Left', 'Status', ''], body, 'No contract ends in the next 3 months.'))}</div>`;
  }

  renderPage = () => {
    const html = prevRender();
    if (state.page !== 'overview' || !state.company || !rows('contracts').length) return html;
    const at = html.indexOf('<div class="overview-grid">');
    return at < 0 ? html + panelHtml() : html.slice(0, at) + panelHtml() + html.slice(at);
  };
})();
