'use strict';
// the other companies this person administers (a home can move there; app/company_move.py)
const moveTargets = () => (state.me?.companies || []).filter(c => c.id !== state.company && c.role === 'admin');
/* Properties > one property's page: the internal note at the top (what is going on with this home), the tenants linked to
   it, its contracts and every document of the home. Data: GET /api/properties/{id}/file (app/property_file.py).
   "View details" on a property card, and "Rented home" on a tenant's page, open it. */
window.kreinCases = (() => {
  // "Open" alone is translated as the verb "Openen"; the invisible word joiner keeps the status word as it is
  const STATUS = {open: ['Open⁠', 'gray'], 'in progress': ['In progress', 'blue'], waiting: ['Waiting for response', 'amber'], completed: ['Completed', 'green']};
  const PRIORITY = {low: ['Low', 'gray'], medium: ['Medium', 'blue'], high: ['High', 'amber'], urgent: ['Urgent', 'red']};
  const pill = (map, v) => { const [label, tone] = map[v] || [v, 'gray']; return `<span class="badge ${tone}">${e(label)}</span>`; };
  const SOON = 14;   // days: an upcoming deadline is orange
  function due(k) {
    if (!k.next_deadline) return {n: null, cls: '', html: '<span class="muted">No deadline</span>'};
    const n = Math.round((new Date(k.next_deadline + 'T12:00:00') - new Date((state.data.today || today()) + 'T12:00:00')) / 864e5);
    const note = k.deadline_note ? `<small>${e(k.deadline_note)}</small>` : '';
    if (k.status === 'completed') return {n, cls: '', html: `${e(dateLabel(k.next_deadline))}${note}`};
    const when = n < 0 ? `${-n} ${-n === 1 ? 'day' : 'days'} overdue` : n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : `In ${n} days`;
    const cls = n < 0 ? 'is-overdue' : n <= SOON ? 'is-soon' : '';
    return {n, cls, html: `<strong class="case-date ${cls}">${e(dateLabel(k.next_deadline))}</strong><small class="case-when ${cls}">${e(when)}</small>${note}`};
  }
  const RANK = {urgent: 0, high: 1, medium: 2, low: 3};
  // overdue first, then the nearest deadline, then the most urgent
  const sort = list => list.slice().sort((a, b) => {
    const da = a.next_deadline || '9999', db_ = b.next_deadline || '9999';
    return da !== db_ ? da.localeCompare(db_) : (RANK[a.priority] ?? 2) - (RANK[b.priority] ?? 2);
  });
  return {STATUS, PRIORITY, status: v => pill(STATUS, v), priority: v => pill(PRIORITY, v || 'medium'), due, sort};
})();
(() => {
  if (typeof renderPage !== 'function') return;
  const ui = {id: null, file: null, loading: false, showDone: false};
  const eur = c => money(c || 0);
  const day = v => v ? dateLabel(String(v).slice(0, 10)) : '';
  const mb = (label, attrs, primary = false) => `<button type="button" class="button small${primary ? ' primary' : ''}" ${attrs}>${e(label)}</button>`;

  async function load() {
    if (ui.loading || !ui.id) return;
    ui.loading = true;
    const id = ui.id; let got;
    try { got = await api(`/api/properties/${id}/file`); } catch (err) { got = {error: err.message}; }
    ui.loading = false;
    if (ui.id !== id) return load();   // another home was opened in the meantime
    ui.file = got;
    if (state.page === 'properties' && state.propertyView === ui.id) render();
  }
  const open = id => { state.page = 'properties'; state.propertyView = Number(id); ui.id = Number(id); ui.file = null; ui.tab = 'overview'; render(); scrollTo(0, 0); load(); };
  showProperty = open;   // the old pop-up becomes this page
  window.kreinPropertyFile = () => ui.file;   // the open home's data, for responsibilities.js and keys.js
  window.kreinPropertyReload = () => { ui.file = null; load(); };   // after a change made elsewhere (doc_folders.js)

  function page() {
    const back = `<div class="tf-back"><button type="button" class="button small" data-pf-back>← All properties</button></div>`;
    const f = ui.file;
    if (!f) return back + heading('Property', 'Loading…', '', 'PROPERTY');
    if (f.error) return back + empty('Could not open this property', f.error);
    const p = f.property, role = company().role, staff = f.staff;
    const canContract = ['admin', 'manager', 'property'].includes(role), canPaper = canContract || role === 'landlord';
    const live = f.money ? f.contracts.find(c => c.id === f.money.contract_id) : f.contracts.find(c => ['active', 'notice given'].includes(c.status) && c.start_date <= today() && (!c.end_date || c.end_date >= today()));

    // header
    const specs = `<div class="pf-specs"><span>${e(p.kind)}</span><span>${icon('area')} ${e(p.area)} m²</span><span>${icon('home')} ${e(p.rooms)} rooms</span><span>${icon('leaf')} Label ${e(p.energy_label)}</span>${p.bag_id ? `<span>BAG ${e(p.bag_id)}</span>` : ''}</div>`;
    const status = live ? badge('Occupied', 'green') : f.contracts.some(c => c.start_date > today() && c.status !== 'ended') ? badge('Reserved', 'amber') : badge('Available', 'gray');
    const actions = [
      staff ? mb('Edit details', 'data-pf="edit"') : '',
      state.me.developer ? actionBtn('Delete permanently', 'property-delete-permanent', p.id, 'small danger') : ['admin', 'manager', 'property'].includes(role) ? actionBtn('Delete property', 'property-delete', p.id, 'small danger') : '',
    ].join('');
    const hf = window.kreinHomes ? window.kreinHomes.facts(byId('properties', p.id).id ? byId('properties', p.id) : p) : null;
    const HST = window.kreinHomes ? window.kreinHomes.STATUS : {};
    const stat = hf && HST[hf.status] ? `<span class="pf-status ${HST[hf.status][1]}">${e(HST[hf.status][0])}</span>` : status;
    const addItems = [
      staff ? ['upload', 'upload', 'Document'] : null, canPaper ? ['contract', 'file', 'Contract'] : null, staff ? ['note', 'message', 'Internal note'] : null,
      staff && live && ['admin', 'manager', 'property'].includes(role) ? ['repair', 'wrench', 'Maintenance report', `data-action="form" data-kind="repairs" data-preset-contract="${live.id}"`] : null, ['admin', 'manager', 'property'].includes(role) && window.kreinWork ? ['job', 'clipboard', 'Work order', `data-mw="job-new" data-pid="${p.id}"`] : null, staff ? ['label', 'leaf', 'Energy label'] : null,
      staff ? ['case-new', 'clipboard', 'Ongoing case'] : null, canContract ? ['sign', 'edit', 'Contract to sign online'] : null,
    ].filter(Boolean);
    const addMenu = addItems.length ? `<div class="pf-add"><button type="button" class="button primary" data-pf-addmenu aria-haspopup="true" aria-expanded="false">${icon('plus')}Add ▾</button>
      <div class="pf-add-menu" role="menu">${addItems.map(([act, ic, label, attrs]) => `<button type="button" role="menuitem" ${attrs || `data-pf="${act}"`}>${icon(ic)}${e(label)}</button>`).join('')}</div></div>` : '';
    const bld = p.building_id ? byId('buildings', p.building_id) : {};
    const fromBld = state.buildingView && bld.id === state.buildingView;
    const partOf = bld.id ? `<p class="pf-partof">${icon('building')} <span>${e(bld.kind === 'Shared house' ? 'Room in shared house' : 'Part of complex')}</span> <button type="button" class="button link small" data-bld-open="${bld.id}">${e(bld.name)}</button></p>` : '';
    const head = `<div class="tf-back"><button type="button" class="button small" data-pf-back>${fromBld ? `← ${e(bld.name)}` : '← All homes'}</button></div><div class="page-heading tf-head"><div><div class="eyebrow">HOME</div><h1>${e(window.kreinHomes ? window.kreinHomes.title(p) : p.address || p.name)}</h1>
      <p class="subtitle">${e([p.postcode, p.city].filter(Boolean).join(' '))}${p.name && !p.name.toLowerCase().includes(String(p.address || '').toLowerCase()) ? ' · ' + e(p.name) : ''}</p>${partOf}
      <div class="pf-specs"><span>${icon('building')} ${e(p.kind)}</span><span>${icon('area')} ${e(p.area)} m²</span><span>${icon('home')} ${e(p.rooms)} ${Number(p.rooms) === 1 ? 'room' : 'rooms'}</span><span>${icon('leaf')} Label ${e(p.energy_label === 'Unknown' ? '—' : p.energy_label)}</span>${stat}</div></div>
      <div class="actions">${staff ? mb('Edit', 'data-pf="edit"') : ''}${addMenu}</div></div>`;

    // the internal note: what is going on with this home
    const note = staff ? `<section class="pf-note ${p.note ? '' : 'is-empty'}"><div class="pf-note-head"><h2>${icon('message')} Internal note</h2><span class="pf-note-tag">Only for the management team</span>
        <button type="button" class="button small" data-pf="note">${p.note ? 'Edit note' : 'Write a note'}</button></div>
      ${p.note ? `<p class="pf-note-text">${e(p.note)}</p><small class="pf-note-meta">Last changed ${e(day(p.note_updated_at))}${p.note_updated_by_name ? ' by ' + e(p.note_updated_by_name) : ''}</small>`
        : '<p class="pf-note-text muted">No note yet. Write what is going on with this home, for example a repair that is planned, an agreement with the tenant, or where the keys are.</p>'}</section>` : '';

    // tenants of this home
    const tenants = panel('Tenants', 'The tenants of this home: by their address, or on a contract.', table(['Tenant', 'Contact', 'Status', ''], f.tenants.map(t => [
      `<strong>${e(t.name)}</strong>`, `${e(t.email)}${t.phone ? `<small>${e(t.phone)}</small>` : ''}`,
      t.has_active ? badge('Living here', 'green') : badge('No active contract', 'amber'),
      `<button type="button" class="button small" data-tenant="${t.id}">Open tenant</button>`]), 'No tenant yet.').replace(/<div class="empty">[\s\S]*$/, () =>
      empty('No tenant yet', 'Add a tenant with this address (Tenants > Add tenant), or add a contract for this home.', canPaper ? `<div class="actions tf-empty-acts">${mb('Add contract', 'data-pf="contract"', true)}</div>` : '')));

    // contracts of this home
    const addC = canPaper ? mb('Add contract', 'data-pf="contract"', true) : '', signC = canContract ? mb('Send contract for signature', 'data-pf="sign"') : '';
    const contracts = panel('Contracts', `${f.contracts.length} contract${f.contracts.length === 1 ? '' : 's'}`, table(['Tenant', 'Period', 'Rent / month', 'Deposit', 'Status', ''], f.contracts.map(c => [
      `<strong>${e(c.tenant_name)}</strong><small>${e(c.tenant_email)}</small>`, `${e(day(c.start_date))} – ${c.end_date ? e(day(c.end_date)) : 'open-ended'}`,
      c.basic_cents != null ? `<span class="amount">${eur((c.basic_cents || 0) + (c.service_cents || 0))}</span><small>basic ${eur(c.basic_cents)} + service ${eur(c.service_cents)}</small>${c.pay_at_end ? '<small>Paid at the end of the month</small>' : ''}${((f.rent || {}).history || []).filter(h => h.contract_id === c.id && h.effective_from > today()).map(h => `<small class="pf-coming"><span>Coming rent</span>: <span translate="no">${eur(h.basic_cents + h.service_cents)}</span> <span>from</span> <span translate="no">${e(day(h.effective_from))}</span></small>`).join('')}` : '—',
      eur(c.deposit_cents), badge(c.end_date && c.end_date < today() ? 'ended' : c.status),
      `<div class="actions"><button type="button" class="button small" data-action="contract-detail" data-id="${c.id}">Open file</button>${canContract ? mb('Edit', `data-pf="c-edit" data-id="${c.id}"`) : ''}${['admin', 'manager'].includes(role) ? mb('Delete', `data-pf="c-delete" data-id="${c.id}"`) : ''}</div>`]), 'No contracts yet.').replace(/<div class="empty">[\s\S]*$/, () =>
      empty('No contract yet', 'Record the contract of the tenant who lives here, or send one to sign online. This home is chosen for you.', `<div class="actions tf-empty-acts">${addC}${signC}</div>`))
      + (f.contracts.length && (addC || signC) ? `<div class="panel-body tf-more">${addC}${signC}</div>` : ''));

    // documents of this home (on the home itself, or on one of its contracts)
    const forWhat = d => d.case_id ? badge('Case', 'amber') : d.property_id ? badge('This home', 'blue') : badge(`Contract · ${(f.contracts.find(c => c.id === d.contract_id) || {}).tenant_name || ''}`, 'gray');
    const up = staff ? mb('Upload document', 'data-pf="upload"', true) : '';
    const DK = window.kreinDocs;
    const docs = `<section class="panel docs-panel"><div class="panel-header"><div><h2>Documents</h2><p>Rental agreements, Huurcommissie letters, invoices, maintenance, energy label, VvE and legal papers of this home.</p></div><div class="actions">${up}</div></div>`
      + (DK ? DK.list(`home-${p.id}`, f.documents, ['Document', 'Category', 'Filed on', 'Added', ''], d => [DK.nameCell(d), DK.catCell(d), forWhat(d),
          `${e(day(d.created_at))}${d.added_by ? `<small>${e(d.added_by)}</small>` : ''}`, `<div class="actions">${DK.fileBtns(d)}${DK.removeBtn(d)}</div>`], 'Upload the energy label, VvE papers, letters from the Huurcommissie or other papers of this home.')
        : table(['Document', 'Category', 'Filed on', 'Added', ''], f.documents.map(d => [`<strong>${e(d.name)}</strong>`, e(d.kind), forWhat(d), e(day(d.created_at)), `<a class="button small" href="/api/documents/${d.id}/file" target="_blank" rel="noopener">View</a>`]), 'No documents yet.'))
      + '</section>';

    // energy label: the current one, its expiry, the certificate
    const lbl = p.energy_label || 'Unknown', tone = /^A/.test(lbl) ? 'green' : /^[BCD]$/.test(lbl) ? 'amber' : /^[EFG]$/.test(lbl) ? 'red' : 'gray';
    const months = p.energy_label_expires ? Math.round((new Date(p.energy_label_expires) - new Date(today())) / (30.44 * 864e5)) : null;
    const expiry = !p.energy_label_expires ? '<span class="muted">—</span>' : months < 0 ? `${e(day(p.energy_label_expires))} ${badge('Expired', 'red')}`
      : months <= 6 ? `${e(day(p.energy_label_expires))} ${badge(`Expires in ${Math.max(months, 0)} months`, 'amber')}` : e(day(p.energy_label_expires));
    const energy = staff ? panel('Energy label', 'The current energy label of this home. It counts for the maximum rent (WWS points) and is valid for 10 years.',
      `<div class="panel-body pf-label"><span class="pf-label-badge tone-${tone}">${e(lbl === 'Unknown' ? '?' : lbl)}</span>
        <dl class="pf-facts"><div><dt>Label</dt><dd>${lbl === 'Unknown' ? 'Not known yet' : e(lbl)}</dd></div><div><dt>Issued</dt><dd>${p.energy_label_issued ? e(day(p.energy_label_issued)) : '<span class="muted">—</span>'}</dd></div>
        <div><dt>Valid until</dt><dd>${expiry}</dd></div><div><dt>Certificate</dt><dd>${p.energy_label_doc_id ? `<a href="/api/documents/${p.energy_label_doc_id}/file" target="_blank" rel="noopener">View certificate</a>` : '<span class="muted">Not uploaded</span>'}</dd></div></dl>
        <div class="pf-label-act">${mb(lbl === 'Unknown' ? 'Add energy label' : 'New energy label', 'data-pf="label"', lbl === 'Unknown')}</div></div>`) : '';

    // utilities: who arranges gas, electricity and water; the advance in the rent; the yearly settlement
    const UNAME = {gas: 'Gas', electricity: 'Electricity', water: 'Water'};
    const lastYear = new Date(today()).getFullYear() - 1;
    const setOf = k => (f.settlements || []).filter(x => x.kind === k).sort((a, b) => b.year - a.year);
    const resultText = x => x.amount_cents == null ? 'settled' : x.amount_cents < 0 ? `refund ${eur(-x.amount_cents)}` : x.amount_cents > 0 ? `tenant paid ${eur(x.amount_cents)} extra` : 'settled';
    const inRent = (f.utilities || []).filter(u => u.tenant_arranges === 0);
    const sumAdv = inRent.reduce((t, u) => t + (u.advance_cents || 0), 0);
    const mismatch = inRent.length && f.service_cents != null && sumAdv > f.service_cents
      ? `<div class="notice warning pf-adv-note">${icon('alert')}<span>The monthly advances for gas, electricity and water add up to <strong>${eur(sumAdv)}</strong>, more than the contract's service advance of <strong>${eur(f.service_cents)}</strong>. The invoice cannot show them like this. Lower the advances, or change the rent (Contracts &gt; Open file).</span></div>` : '';
    const utilities = staff ? panel('Gas, electricity and water', 'For each: does the tenant arrange it, or is it in the rent with a monthly advance and settled at the end of the year on actual use.',
      mismatch + table(['Utility', 'Who arranges it', 'Advance / month', 'Supplier / meter', 'Year-end settlement', ''], (f.utilities || []).map(u => {
        const list = setOf(u.kind), open = u.tenant_arranges === 0 && !list.some(x => x.year === lastYear && x.settled);
        return [`<strong>${UNAME[u.kind]}</strong>`,
          u.tenant_arranges == null ? '<span class="muted">Not set</span>' : u.tenant_arranges ? badge('Tenant arranges it', 'green') : badge('Included in the rent', 'amber'),
          u.tenant_arranges === 0 ? (u.advance_cents != null ? `<span class="amount">${eur(u.advance_cents)}</span>` : '<span class="muted">—</span>') : '<span class="muted">—</span>',
          u.supplier || u.meter_number ? `${u.supplier ? e(u.supplier) : '—'}${u.meter_number ? `<small>${e(u.meter_number)}</small>` : ''}` : '<span class="muted">—</span>',
          u.tenant_arranges === 0 ? `<div class="pf-years">${list.slice(0, 3).map(x => `<span class="pf-year ${x.settled ? 'is-done' : 'is-open'}">${x.year} ${x.settled ? '✓' : '✗'}<small>${x.settled ? e(resultText(x)) : 'not settled'}</small></span>`).join('')}${open ? `<span class="pf-year is-open">${lastYear} ✗<small>not settled yet</small></span>` : ''}</div>` : '<span class="muted">—</span>',
          u.tenant_arranges === 0 ? mb('Settlement', `data-pf="settle" data-kind="${u.kind}"`) : ''];
      })) + `<div class="panel-body tf-more">${mb('Edit gas, electricity and water', 'data-pf="utilities"', !(f.utilities || []).some(u => u.tenant_arranges != null))}</div>`) : '';

    // year-end settlement letters: made here, checked, approved (the result goes on the next invoice), sent to the tenant
    const canApprove = ['admin', 'manager'].includes(role);
    const ST = {draft: ['Draft: check and approve', 'amber'], approved: ['Approved: not sent yet', 'blue'], sent: ['Sent to the tenant', 'green']};
    const resTxt = c => c < 0 ? `${eur(-c)} back to the tenant` : c > 0 ? `${eur(c)} extra to pay` : 'nothing to pay';
    const letters = staff && inRent.length ? panel('Year-end settlement letters', 'Each year: the actual cost against the advances paid. After approval the result goes on the tenant\'s next invoice, and the letter is ready to send.',
      table(['Year', 'Tenant', 'Result', 'Status', ''], (f.statements || []).map(x => [`<strong>${x.year}</strong>`, `${e(x.tenant_name)}<small>${x.months} months</small>`,
        `<strong class="${x.total_cents > 0 ? 'late-text' : ''}">${e(resTxt(x.total_cents))}</strong>`, badge(...ST[x.status]),
        `<div class="actions">${x.status === 'draft' ? `<a class="button small" href="/api/utility-statements/${x.id}/preview.pdf" target="_blank" rel="noopener">Preview letter</a>${mb('Change', `data-pf="statement-edit" data-year="${x.year}" data-contract="${x.contract_id}"`)}${canApprove ? mb('Approve', `data-pf="statement-approve" data-id="${x.id}"`, true) : ''}${mb('Delete', `data-pf="statement-delete" data-id="${x.id}"`)}`
          : `<a class="button small" href="/api/documents/${x.document_id}/file" target="_blank" rel="noopener">View letter</a>${x.status === 'approved' ? mb('Send to tenant', `data-pf="statement-send" data-id="${x.id}"`, true) : ''}`}</div>`]),
        'No settlement made yet.').replace(/<div class="empty">[\s\S]*$/, () => empty('No settlement made yet', 'After the year ends, enter the actual costs from the supplier\'s yearly bill. The software works out the refund or extra payment and makes the letter.', `<div class="actions tf-empty-acts">${mb('Make year-end settlement', 'data-pf="statement-new"', true)}</div>`))
      + ((f.statements || []).length ? `<div class="panel-body tf-more">${mb('Make year-end settlement', 'data-pf="statement-new"', true)}</div>` : '')) : '';

    // rent and indexation: the rent of the current contract, its history, and increases that are proposed
    const canRent = ['admin', 'manager', 'finance'].includes(role);
    const rc = live || f.contracts[0];
    const hist = rc ? (f.rent.history || []).filter(h => h.contract_id === rc.id) : [];
    const props = rc ? (f.rent.proposals || []).filter(x => x.contract_id === rc.id) : [];
    const next = props.find(x => x.effective_from > today() && x.status !== 'rejected');
    const IX = window.kreinIndex, nx = IX && rc ? IX.next(rc) : null;
    const july = nx ? nx.date : '', letterBy = nx ? nx.letterBy : '';
    const daysLeft = nx ? Math.round((new Date(letterBy) - new Date(today())) / 864e5) : 999;
    const PS = {pending: ['Waiting for approval', 'amber'], approved: ['Approved', 'green'], rejected: ['Rejected', 'gray']};
    // a temporary rent (app/rent_override.py), e.g. during a Huurcommissie case: the invoices use it instead of the contract rent
    const temp = rc ? (f.rent.temporary || []).filter(t => t.contract_id === rc.id) : [];
    const tNow = temp.find(t => t.starts_on <= today() && (!t.ends_on || t.ends_on >= today()));
    const tState = t => t.ends_on && t.ends_on < today() ? ['Ended', 'gray'] : t.starts_on > today() ? ['Planned', 'blue'] : ['Running now', 'amber'];
    const tPeriod = t => `from ${day(t.starts_on)} ${t.ends_on ? 'until ' + day(t.ends_on) : 'until you stop it'}`;
    const tempBlock = temp.length ? `<div class="panel-body pf-temp"><h3 class="pf-sub">Temporary rent</h3>${temp.map(t => `<div class="pf-temp-row">${badge(...tState(t))} <strong>${eur(t.basic_cents + t.service_cents)}</strong>
        <span>${e(tPeriod(t))}</span><span>${e(t.reason)}</span>${t.note ? `<small>${e(t.note)}</small>` : ''}${canRent && !(t.ends_on && t.ends_on < today()) ? mb('Stop', `data-pf="temp-stop" data-id="${t.id}"`) : ''}</div>`).join('')}
        <p class="muted pf-temp-note">The monthly invoices for these days use this amount instead of the contract rent. Invoices that were already made keep their amount.</p></div>` : '';
    const rentPanel = staff ? panel('Rent and indexation', 'The rent of the current contract, how it changed over the years, and the next increase.',
      !rc ? empty('No contract yet', 'The rent comes from the contract. Add the contract first.', '') :
      `<div class="panel-body pf-rent">${tNow ? `<div class="pf-rent-now is-temp"><small>Rent now: temporary</small><strong>${eur(tNow.basic_cents + tNow.service_cents)}</strong><span>${e(tNow.reason)}</span> <span>${e(tNow.ends_on ? 'until ' + day(tNow.ends_on) : 'until you stop it')}</span> <span>${e('contract rent ' + eur((rc.basic_cents || 0) + (rc.service_cents || 0)))}</span></div>`
        : `<div class="pf-rent-now"><small>Rent now</small><strong>${eur((rc.basic_cents || 0) + (rc.service_cents || 0))}</strong><span>basic ${eur(rc.basic_cents)} + service ${eur(rc.service_cents)} · ${e(rc.tenant_name)}</span></div>`}
        <div class="pf-rent-next ${next ? 'is-set' : daysLeft <= 60 ? 'is-due' : ''}">${next ? `<small>Next increase</small><strong>${eur(next.basic_cents + next.service_cents)}</strong><span>from ${e(day(next.effective_from))} ${badge(...(PS[next.status] || [next.status, 'gray']))}</span>`
          : !nx ? (rc.increase_from ? `<small>Next yearly increase</small><strong>—</strong><span>The contract ends before the next increase date.</span>`
            : `<small>Next yearly increase</small><strong>Not set</strong><span>Enter from when the rent may go up to get a reminder 2 months before.</span>`)
          : `<small>Next yearly increase</small><strong>${e(day(july))}</strong><span>${daysLeft >= 0 ? `Send the letter by ${e(day(letterBy))} (at least 2 months before): ${daysLeft} days left` : `The letter for ${e(day(july))} should have gone out by ${e(day(letterBy))}`}</span>`}</div>
        <div class="pf-rent-type"><small>Contract type</small><strong>${e(IX ? IX.typeName(rc.contract_type) : '')}</strong><span>${nx && nx.rate != null ? `Indexation ${e(IX.pct(nx.rate))} in ${e(july.slice(0, 4))}` : nx ? `No indexation percentage set for ${e(july.slice(0, 4))}` : ''}</span>
          <div class="actions">${['admin', 'manager', 'finance', 'property'].includes(role) ? mb(rc.increase_from ? 'Change increase date' : 'Set increase date', `data-pf="ctype" data-id="${rc.id}"`, !rc.increase_from) : ''}${canRent && nx && nx.rate != null && !next ? mb('Propose indexation', `data-pf="index" data-id="${rc.id}"`, true) : ''}</div></div></div>`
      + table(['From', 'Basic rent', 'Service', 'Total', 'Increase'], hist.slice().reverse().map((h, i, arr) => {
          const tot = h.basic_cents + h.service_cents, prev = arr[i + 1], pt = prev ? prev.basic_cents + prev.service_cents : null;
          return [`<strong>${e(day(h.effective_from))}</strong>`, eur(h.basic_cents), eur(h.service_cents), `<span class="amount">${eur(tot)}</span>`,
            pt ? `<span class="${tot >= pt ? 'pf-up' : 'pf-down'}">${tot >= pt ? '+' : ''}${((tot - pt) / pt * 100).toFixed(1).replace('.', ',')}%</span>` : '<span class="muted">start</span>'];
        }), 'No rent history.')
      + tempBlock
      + (props.length ? `<div class="panel-body"><h3 class="pf-sub">Proposed changes</h3>${props.map(x => `<div class="pf-prop">${badge(...(PS[x.status] || [x.status, 'gray']))} <strong>${eur(x.basic_cents + x.service_cents)}</strong> from ${e(day(x.effective_from))}<small>${e(x.reason || '')}</small></div>`).join('')}</div>` : '')
      + (canRent ? `<div class="panel-body tf-more">${mb('Propose rent increase', `data-action="form" data-kind="rent_proposals" data-preset-contract="${rc.id}"`, true)}${['active', 'notice given'].includes(rc.status) ? mb('Set a temporary rent', `data-pf="temp-new" data-id="${rc.id}"`) : ''}</div>` : '')) : '';

    // ongoing cases (Lopende zaken): on the overview, below the home, the rent and the photos
    const C = window.kreinCases, allCases = f.cases || [];
    const docsOf = k => f.documents.filter(d => d.case_id === k.id);
    const liveCases = allCases.filter(k => k.status !== 'completed'), doneCases = allCases.filter(k => k.status === 'completed');
    const caseRow = k => {
      const due = C.due(k), docs_ = docsOf(k);
      return `<tr class="pf-case ${due.cls}">
        <td><strong>${e(k.subject)}</strong>${k.note ? `<small class="pf-case-note">${e(k.note)}</small>` : ''}${k.tenant_name ? `<small>${icon('users')} ${e(k.tenant_name)}</small>` : ''}
          ${docs_.map(d => `<a class="pf-doc-link" href="/api/documents/${d.id}/file" target="_blank" rel="noopener">${icon('file')} ${e(d.name)}</a>`).join('')}</td>
        <td>${e(k.kind)}<div class="case-prio">${C.priority(k.priority)}</div></td><td>${C.status(k.status)}</td><td>${due.html}</td>
        <td>${k.assignee_name ? `<span class="pf-who"><span class="avatar">${e(initials(k.assignee_name))}</span>${e(k.assignee_name)}</span>` : '<span class="muted">Unassigned</span>'}</td>
        <td><div class="case-acts">${mb('Edit', `data-pf="case-edit" data-id="${k.id}"`)}<button type="button" class="button link small" data-pf="case-doc" data-id="${k.id}">+ Document</button></div></td></tr>`;
    };
    const caseTable = list => `<div class="table-wrap"><table class="pf-cases"><thead><tr><th>Case</th><th>Category · priority</th><th>Status</th><th>Deadline</th><th>Assigned to</th><th></th></tr></thead>
      <tbody>${list.map(caseRow).join('')}</tbody></table></div>`;
    const overdueN = liveCases.filter(k => C.due(k).cls === 'is-overdue').length;
    const cases = !staff ? '' : `<section class="panel pf-cases-panel" id="pf-cases"><div class="panel-header"><div><h2>${icon('clipboard')} Ongoing cases</h2>
        <p>${liveCases.length ? `<span>${liveCases.length} ongoing</span>${overdueN ? ` · <strong class="late-text">${overdueN} past the deadline</strong>` : ''}` : 'Maintenance, Huurcommissie, financial and legal matters of this home, with their deadlines.'}</p></div>
        <div class="actions">${mb('New case', 'data-pf="case-new"', true)}</div></div>
      ${liveCases.length ? caseTable(liveCases) : '<p class="pf-cases-none">No ongoing cases for this home.</p>'}
      ${doneCases.length ? `<div class="panel-body tf-more"><button type="button" class="button link" data-pf-done>${ui.showDone ? 'Hide' : 'Show'} completed cases (${doneCases.length})</button></div>${ui.showDone ? caseTable(doneCases) : ''}` : ''}</section>`;

    // ---- the tabs ----
    const tab = ui.tab === 'tenants' ? 'contracts' : ui.tab || 'overview';
    const cids = new Set(f.contracts.map(c => c.id));
    const repairs = rows('repairs').filter(r => cids.has(r.contract_id)).sort((a, b) => String(b.reported_on).localeCompare(String(a.reported_on)));
    const openRepairs = repairs.filter(r => !['done', 'closed', 'cancelled', 'declined'].includes(r.status));
    const W = window.kreinWork && ['admin', 'manager', 'property', 'finance'].includes(role) ? window.kreinWork.technical(f, role) : null;
    const TABS = [['overview', 'Overview', 'grid', 0], ['finance', 'Rent & payments', 'wallet', 0], ['contracts', 'Tenant & contracts', 'users', 0],
      ['technical', 'Maintenance', 'wrench', openRepairs.length + (W ? W.openCount : 0)], ['documents', 'Documents', 'folder', f.documents.length],
      ...(staff && window.kreinResp ? [['responsible', 'Responsibilities', 'shield', 0]] : [])];
    const tabs = `<div class="pf-tabs" role="tablist">${TABS.map(([k, label, ic, n]) => `<button type="button" role="tab" class="pf-tab${tab === k ? ' active' : ''}" aria-selected="${tab === k}" data-pf-tab="${k}">${icon(ic)}${e(label)}${n ? `<span class="count">${n}</span>` : ''}</button>`).join('')}</div>`;

    // Overview: the main facts of the home, and what is going on
    const resident = live ? f.tenants.find(t => t.id === live.tenant_id) || {name: live.tenant_name, email: live.tenant_email} : f.tenants.find(t => !t.has_active) || null;
    const chip = (t, tone) => `<span class="pf-chip ${tone}">${e(t)}</span>`;
    const go2 = (t, title, ic, body) => `<button type="button" class="pf-card" data-pf-tab="${t}"><div class="pf-card-head"><span class="kcard-icon">${icon(ic)}</span><h3>${e(title)}</h3></div><span class="kcard-go">${icon('arrow')}</span>${body}</button>`;
    const kv = [['Address', p.address], ['City', [p.city, p.postcode].filter(Boolean).join(', ')], ['Type', p.kind], ['Floor area', `${p.area} m²`], ['Rooms', p.rooms],
      ['Status', stat], ['Owner', hf ? hf.owner : ''], ...(bld.id ? [['Complex / house', bld.name]] : []), ...(p.bag_id ? [['BAG', p.bag_id]] : [])];
    const delBtn = state.me.developer ? actionBtn('Delete permanently', 'property-delete-permanent', p.id, 'small danger') : ['admin', 'manager', 'property'].includes(role) ? actionBtn('Delete home', 'property-delete', p.id, 'small danger') : '';
    const details = `<div class="pf-card"><div class="pf-card-head"><span class="kcard-icon">${icon('building')}</span><h3>Home details</h3></div><table class="pf-kv"><tbody>${kv.map(([k, v]) => `<tr><td>${e(k)}</td><td>${k === 'Status' ? v : e(v ?? '')}</td></tr>`).join('')}</tbody></table>
      ${staff ? `<div class="actions pf-card-acts">${mb('Edit details', 'data-pf="edit"')}${window.kreinBuildings && ['admin', 'manager', 'property'].includes(role) ? mb(bld.id ? 'Change complex or house' : 'Put in a complex or shared house', `data-bld="home" data-pid="${p.id}"`) : ''}${moveTargets().length && role === 'admin' ? mb('Move to another company', 'data-pf="move"') : ''}${delBtn}</div>` : ''}</div>`;
    const tenantCard = go2('contracts', 'Tenant', 'users', resident ? `<p class="big">${e(resident.name)}</p>${resident.email ? `<p class="line">${icon('message')}${e(resident.email)}</p>` : ''}${resident.phone ? `<p class="line">${icon('info')}${e(resident.phone)}</p>` : ''}`
      : '<p class="muted">No tenant. This home is vacant.</p>');
    const lblCls = window.kreinHomes ? window.kreinHomes.labelClass(p.energy_label === 'Unknown' ? '' : p.energy_label) : 'n';
    const labelCard = go2('technical', 'Energy label', 'leaf', p.energy_label && p.energy_label !== 'Unknown'
      ? `<span class="pf-biglabel lbl ${lblCls}">${e(p.energy_label)}</span>${p.energy_label_issued ? `<p>Issued: ${e(day(p.energy_label_issued))}</p>` : ''}${p.energy_label_expires ? `<p>Valid until: ${e(day(p.energy_label_expires))}${hf && hf.labelState === 'expired' ? ' ' + chip('Expired', 'red') : hf && hf.labelState === 'expiring' ? ' ' + chip('Expiring', 'amber') : ''}</p>` : ''}`
      : `${chip('Missing', 'red')}<p>Add the valid energy label of this home.</p>`);
    const nextC = f.contracts.find(c => c.start_date > today() && c.status !== 'ended');
    const contractCard = go2('contracts', 'Contract status', 'file', live
      ? `${live.status === 'notice given' ? chip('Notice given', 'amber') : chip('✓ Active contract', 'green')}<p>Start date: ${e(day(live.start_date))}</p><p>End date: ${live.end_date ? e(day(live.end_date)) : 'open-ended'}</p>${live.basic_cents != null ? `<p>Rent: <strong>${eur((live.basic_cents || 0) + (live.service_cents || 0))}</strong> / month</p>` : ''}`
      : resident ? `${chip('Contract missing', 'red')}<p>${e(resident.name)} lives here, but no contract is registered yet.</p>` : nextC ? `${chip('Reserved', 'gray')}<p>Contract starts ${e(day(nextC.start_date))}</p>` : `${chip('No contract', 'gray')}<p>Vacant: no tenant and no contract.</p>`);
    const lastR = openRepairs[0];
    const repairCard = go2('technical', 'Open maintenance', 'wrench', openRepairs.length
      ? `${chip(openRepairs.length === 1 ? '1 report' : `${openRepairs.length} reports`, 'amber')}<p><strong>${e(lastR.title)}</strong></p><p>${badge(lastR.status)}</p><p>Deadline: ${e(day(lastR.due_date))}</p>` : `${chip('None', 'gray')}<p>No open maintenance reports.</p>`);

    // Technical: maintenance, energy label, utilities and meters, inspections
    const RS = {received: 'blue', 'in progress': 'blue', planned: 'blue', done: 'green', closed: 'gray'};
    const canOps = ['admin', 'manager', 'property'].includes(role);
    const maint = panel('Repair reports from tenants', 'Repair reports of this home, open and done.', table(['Repair', 'Reported', 'Urgency', 'Status', 'Deadline', ''], repairs.slice(0, 30).map(r => [
      `<strong>${e(r.title)}</strong><small>${e(r.category)}</small>`, e(day(r.reported_on)), e(r.urgency), badge(r.status, RS[r.status]), e(day(r.due_date)),
      `<button type="button" class="button small" data-action="repair-detail" data-id="${r.id}">Open</button>`]), 'No repair reports yet.'),
      // a repair report belongs to a tenancy; without a registered contract the repair is recorded as a work order on the home
      !canOps ? '' : live ? `<button type="button" class="button small primary" data-action="form" data-kind="repairs" data-preset-contract="${live.id}">${icon('plus')}Add repair report</button>`
        : window.kreinWork ? `<button type="button" class="button small primary" data-mw="job-new" data-pid="${p.id}" title="No contract is registered for this home: the repair is saved as a work order">${icon('plus')}Add repair</button>` : '');
    const insp = rows('inspections').filter(x => cids.has(x.contract_id)).sort((a, b) => String(b.inspected_on).localeCompare(String(a.inspected_on)));
    const inspections = panel('Inspections', 'Move-in, move-out and periodic inspections, with meter readings and keys.', table(['Inspection', 'Date', 'Status', ''], insp.slice(0, 20).map(x => [
      `<strong>${e(x.kind)}</strong>`, e(day(x.inspected_on)), badge(x.status), `<button type="button" class="button small" data-action="inspection-detail" data-id="${x.id}">Open</button>`]), 'No inspections yet.')
      + (canOps && live ? `<div class="panel-body tf-more">${mb('New inspection', `data-action="form" data-kind="inspections" data-preset-contract="${live.id}"`, true)}</div>` : ''));

    // ---- the money of this home, at the top of the page (app/property_file.py home_money)
    const M = f.money, box = (label, value, foot, act = '') => `<div class="stat"><div class="stat-top">${e(label)}</div><div class="stat-value">${value}</div><div class="stat-foot">${foot}</div>${act ? `<div class="stat-act">${act}</div>` : ''}</div>`;
    const tempCents = M ? M.temporary_cents : live && tNow ? tNow.basic_cents + tNow.service_cents : null;
    // Change rent corrects the rent (Edit contract or rent); finance, who cannot edit a contract, proposes a rent change instead
    const changeRent = canRent && staff && live ? (['admin', 'manager'].includes(role) ? mb('Change rent', `data-pf="c-edit" data-id="${live.id}"`) : mb('Change rent', `data-action="form" data-kind="rent_proposals" data-preset-contract="${live.id}"`)) : '';
    const pay = canRent && M && M.due ? kreinPaid.btn(M.due.invoice_id, M.due.amount_cents, M.due.number) || mb('Record payment', `data-action="staff-proof" data-id="${M.due.invoice_id}"`) : '';
    const earlier = M && M.earlier_cents > 0 ? `<span class="late-text">${eur(M.earlier_cents)}</span> <span>from earlier tenants</span>` : '';
    const figures = `<div class="summary-grid tf-stats pf-figures">
      ${box('Rent per month', live && live.basic_cents != null ? eur(tempCents ?? (live.basic_cents || 0) + (live.service_cents || 0)) : '—', !live ? (nextC ? `<span>Contract starts ${e(day(nextC.start_date))}</span>` : '<span>No running contract</span>')
        : tempCents != null ? '<span>Temporary rent</span>' : `<span>basic ${eur(live.basic_cents)} + service ${eur(live.service_cents)}</span>`, live ? changeRent : canPaper && !nextC ? mb('Add contract', 'data-pf="contract"', true) : '')}
      ${!M ? '' : box('Outstanding', `<span class="${M.open_cents ? 'late-text' : ''}">${eur(M.open_cents)}</span>`, (M.overdue_cents ? `<span class="late-text">${eur(M.overdue_cents)} overdue</span>` : M.open_cents ? '<span>Not overdue yet</span>' : live ? '<span>Everything is paid</span>' : '<span>No open invoices</span>') + (earlier ? `<br>${earlier}` : ''), mb('View invoices', 'data-pf-tab="finance"'))}
      ${!M || !live ? '' : box('To pay now', M.due ? eur(M.due.amount_cents) : 'Nothing due', M.due ? `<span>${e(dateLabel(M.due.date))}</span> · ${M.due.overdue ? `<span class="late-text">${-M.due.days} days late</span>` : M.due.days > 0 ? `<span>in ${M.due.days} days</span>` : '<span>due now</span>'}` : '<span>Up to date</span>', pay)
        + box('Last payment', M.last ? eur(M.last.amount_cents) : '—', M.last ? `<span>${e(dateLabel(M.last.paid_on))}</span> · <span>${e(M.last.how)}</span>` : '<span>No payment yet</span>')
        + box('Next payment', M.next ? e(dateLabel(M.next.date)) : '—', M.next ? `<span>${eur(M.next.amount_cents)}</span>${M.next.draft ? ' · <span>Draft invoice, not sent yet</span>' : ''}` : '<span>No further payments scheduled</span>')}
    </div>`;

    // Overview, middle: the rent, how it changed, and when it goes up
    const rr = rc && rc.basic_cents == null && hist.length ? hist[0] : rc;   // a contract that still has to start: its first rent
    const back3 = hist.slice().reverse().slice(0, 4);
    const rentCard = !staff ? '' : `<div class="pf-card"><div class="pf-card-head"><span class="kcard-icon">${icon('wallet')}</span><h3>${e(live || !rc ? 'Rent' : rc.start_date > today() ? 'Agreed rent' : 'Last rent')}</h3></div>${rc && !live ? `<p class="muted">${rc.start_date > today() ? `<span>Contract starts ${e(day(rc.start_date))}</span>` : '<span>No running contract</span>'}</p>` : ''}${!rc ? '<p class="muted">The rent comes from the contract. Add the contract first.</p>' : `
      <table class="pf-kv"><tbody><tr><td>Basic rent</td><td>${eur(rr.basic_cents)}</td></tr><tr><td>Service costs</td><td>${eur(rr.service_cents)}</td></tr><tr><td>Total per month</td><td><strong>${eur((rr.basic_cents || 0) + (rr.service_cents || 0))}</strong></td></tr>
        ${tNow ? `<tr><td>Temporary rent</td><td><strong>${eur(tNow.basic_cents + tNow.service_cents)}</strong> <small>${e(tNow.ends_on ? 'until ' + day(tNow.ends_on) : 'until you stop it')}</small></td></tr>` : ''}
        ${live ? `<tr><td>Next increase</td><td>${next ? `<strong>${e(day(next.effective_from))}</strong> <small>${eur(next.basic_cents + next.service_cents)}</small>` : nx ? `<strong>${e(day(july))}</strong> <small>letter by ${e(day(letterBy))}</small>` : '<span class="muted">Not set</span>'}</td></tr>` : ''}</tbody></table>
      <h4 class="pf-mini">Rent history</h4><ul class="pf-hist">${back3.map((h, i, arr) => { const tot = h.basic_cents + h.service_cents, pv = arr[i + 1] || hist.slice().reverse()[i + 1], pt = pv ? pv.basic_cents + pv.service_cents : 0;
        return `<li><span>${e(day(h.effective_from))}</span><b>${eur(tot)}</b>${pt ? `<em class="${tot >= pt ? 'pf-up' : 'pf-down'}">${tot >= pt ? '+' : ''}${((tot - pt) / pt * 100).toFixed(1).replace('.', ',')}%</em>` : '<em>start</em>'}</li>`; }).join('')}</ul>`}
      <div class="actions pf-card-acts">${changeRent}${rc ? mb('All about the rent', 'data-pf-tab="finance"') : ''}</div></div>`;

    // photos of the home itself
    const photos = f.photos || [], addPhoto = staff ? `<label class="button small primary pf-photo-add">${icon('plus')}<span>Add photos</span><input type="file" accept="image/jpeg,image/png,image/webp" multiple data-pf-photos hidden></label>` : '';
    const gallery = `<section class="panel pf-photos"><div class="panel-header"><div><h2>Photos of the home</h2><p>${photos.length ? `<span>${photos.length} ${photos.length === 1 ? 'photo' : 'photos'}</span>` : 'No photos yet. They stay with the home when the tenant changes.'}</p></div><div class="actions">${addPhoto}</div></div>
      ${photos.length ? `<div class="pf-photo-grid">${photos.map(x => `<button type="button" data-pf="photo" data-id="${x.id}" aria-label="${e(x.name)}"><img src="/api/documents/${x.id}/file" alt="${e(x.name)}" loading="lazy"></button>`).join('')}</div>` : ''}</section>`;

    // Rent & payments
    const year = today().slice(0, 4), invs = M ? M.invoices : [], thisYear = invs.filter(i => String(i.period).startsWith(year));
    const billed = thisYear.reduce((t, i) => t + i.total_cents + i.credit_cents, 0), received = thisYear.reduce((t, i) => t + i.paid_cents, 0);
    const who = id => e((f.contracts.find(c => c.id === id) || {}).tenant_name || '');
    const IS = i => i.balance_cents <= 0 ? (i.paid_cents <= 0 && i.credit_cents < 0 ? badge('Credited', 'gray') : badge('Paid', 'green')) : i.paid_cents > 0 ? badge('Paid too little', 'amber') : i.late ? badge('Overdue', 'red') : badge('Unpaid', 'amber');
    const fin = !M ? panel('Payments', '', '<p class="pf-coming">Only the finance team and managers see the payments of a home.</p>')
      : panel('Invoices of this home', `Invoiced in ${year}: ${eur(billed)} · received: ${eur(received)}`, table(['Month', 'Tenant', 'Amount', 'Still open', 'Status', ''], invs.slice(0, 24).map(i => [
        `<strong>${e(new Intl.DateTimeFormat(document.documentElement.lang === 'nl' ? 'nl-NL' : 'en-GB', {month: 'long', year: 'numeric'}).format(new Date(i.period + '-01T12:00:00')))}</strong><small>${e(i.number)}</small>`, who(i.contract_id), `<span class="amount">${eur(i.total_cents)}</span>`,
        i.balance_cents > 0 ? `<strong class="late-text">${eur(i.balance_cents)}</strong>` : '—', IS(i), `<div class="actions">${canRent && i.balance_cents > 0 ? kreinPaid.btn(i.id, i.balance_cents, i.number) || mb('Record payment', `data-action="staff-proof" data-id="${i.id}"`) : ''}<button type="button" class="button small" data-action="invoice-detail" data-id="${i.id}">Open</button></div>`]), 'No invoices yet.'))
      + panel('Payments received', '', table(['Date', 'Tenant', 'Amount', 'Invoice', 'How', ''], M.payments.slice(0, 24).map(x => [e(dateLabel(x.paid_on)), who(x.contract_id), `<strong class="${x.amount_cents < 0 ? 'late-text' : ''}">${eur(x.amount_cents)}</strong>`, e(x.number), `<span>${e(x.how)}</span>`, kreinPaid.undo(x)]), 'No payments yet.'))
      + (window.kreinWork ? window.kreinWork.finance(f, role, received) : '')
      + (window.kreinRentHistory ? window.kreinRentHistory.panel(p.id) : '');   // missing and short months from the rent workbook (static/rent_baseline.js)

    const mail = staff && window.kreinMail ? window.kreinMail.panel(p.id) : '';   // the emails about this home (static/mailbox.js)
    const complete = staff && window.kreinComplete ? window.kreinComplete.panel(p.id) : '';   // what this home still lacks (static/completeness.js)
    const overview = `<div class="pf-grid"><div class="pf-col">${rentCard}${staff ? '' : details}</div><div class="pf-col">${tenantCard}${contractCard}${repairCard}</div><div class="pf-col">${staff ? details : ''}${labelCard}</div></div>
      <div class="pf-below">${gallery}${cases}${note}${complete}${mail}</div>`;
    const body = {
      overview,
      contracts: `<div class="section-stack">${tenants}${contracts}</div>`,
      technical: `<div class="section-stack">${W ? W.jobs + W.plans : ''}${maint}${W ? W.history : ''}${inspections}${staff && window.kreinKeys ? window.kreinKeys.panel(f, role) : ''}${energy}${utilities}</div>`,
      finance: `<div class="section-stack">${rentPanel}${fin}${letters}</div>`,
      documents: docs,
      responsible: staff && window.kreinResp ? window.kreinResp.tab(f, role) : '',
    }[tab] || overview;
    return head + figures + tabs + body;
  }

  const baseRender = renderPage;
  renderPage = () => {
    if (state.page !== 'properties' || !state.propertyView) return baseRender();
    if (ui.id !== state.propertyView) { ui.id = state.propertyView; ui.file = null; ui.tab = 'overview'; setTimeout(load); }
    return page();
  };
  const baseRefresh = refresh;
  refresh = async (...a) => { const r = await baseRefresh(...a); if (state.propertyView && !byId('properties', state.propertyView).id) state.propertyView = null; else if (state.propertyView) { ui.file = null; load(); } return r; };

  // a form that opens with this home already chosen (the forms load their lists first, so look a few times)
  const preset = (pid) => {
    let tries = 0;
    const t = setInterval(() => {
      const sel = document.querySelector('#modal[open] select[name="property_id"], dialog[open] select[name="property_id"]');
      if (sel && [...sel.options].some(o => o.value === String(pid))) { sel.value = String(pid); sel.dispatchEvent(new Event('change', {bubbles: true})); clearInterval(t); }
      if (++tries > 30) clearInterval(t);
    }, 70);
  };

  // the contract edit form (end date, deposit, rent with the date it applies from), from the home's page and from the contract window
  function editContract(c, history, after) {
      const amt = v => v != null ? (v / 100).toFixed(2) : '';
      formModal(`Edit contract: ${c.tenant_name}`, [
        ['end_date', 'End date (empty: open-ended)', 'date', {value: c.end_date || '', required: false}],
        ['deposit', 'Agreed deposit (€)', 'number', {value: amt(c.deposit_cents) || '0', step: '0.01'}],
        ['basic_rent', 'Basic monthly rent (€)', 'number', {value: amt(c.basic_cents), step: '0.01'}], ['service_charge', 'Monthly service charge (€)', 'number', {value: amt(c.service_cents) || '0', step: '0.01'}],
        ['rent_from', 'A changed rent applies from (optional)', 'date', {value: '', required: false, hint: 'Leave empty: from this month. Invoices from then on that have no payment yet get the new amount. The rent history is kept.'}],
        selectField('service_settled', 'Service costs settled at the end of the year?', [['1', 'Yes: an advance, settled every year'], ['0', 'No: fixed in the rent (all-in), no settlement']], {value: c.service_settled === 0 ? '0' : '1', hint: 'No: the service costs are a fixed part of the rent (all-in). This tenancy is then left out of the year-end settlement.'}),
        selectField('pay_at_end', 'When is the rent paid? (as the contract says)', [['0', 'In advance, by the start of the month'], ['1', 'At the end of the month, for that month']], {value: c.pay_at_end ? '1' : '0', wide: true, hint: 'Invoices are then due on the first or on the last day of the month. Draft invoices not sent yet follow; sent invoices keep their date.'})],
        async data => { const r = await api(`/api/contracts/${c.id}/edit`, {method: 'POST', body: data}); if (after) after(); refresh();
          const T = t => window.kreinT ? kreinT(t) : t;
          if (r.rent_from) setTimeout(() => toast([T(r.corrected ? 'Rent corrected, from {0}.' : 'New rent saved, from {0}.').replace('{0}', day(r.rent_from)),
            (r.updated || []).length ? T('Invoices with the new amount: {0}.').replace('{0}', r.updated.join(', ')) : '',
            (r.kept || []).length ? T('Kept their amount because a payment is booked on them: {0}.').replace('{0}', r.kept.join(', ')) : ''].filter(Boolean).join(' ')), 50); },
        {intro: `${(history || []).filter(h => h.contract_id === c.id && h.effective_from > today()).map(h => `<p class="notice"><strong><span>Coming rent</span>: <span translate="no">${money(h.basic_cents + h.service_cents)}</span> <span>from</span> <span translate="no">${e(day(h.effective_from))}</span></strong><br><span>The amounts below are the current rent. To change the coming rent, enter its date again.</span></p>`).join('')}Signed ${e(day(c.signed_on))}, starts ${e(day(c.start_date))}. The signing and start date are locked: if one of them is wrong, delete the contract and record it again (possible until invoices were sent or payments came in).`,
          submit: 'Save', success: 'Contract saved.'});
  }
  window.kreinEditContract = editContract;
  // from the contract window (Contracts page, tenant page): the same form, with the rent that applies today
  document.addEventListener('click', ev => {
    const b = ev.target.closest('[data-ct-edit]');
    if (!b) return;
    ev.preventDefault();
    const c = contract(Number(b.dataset.ctEdit)), r = rentFor(c.id);
    if (!c || !c.id) return;
    editContract({...c, tenant_name: tenantFor(c.id).name, basic_cents: r.basic_cents, service_cents: r.service_cents}, rows('rent_versions'), () => { ui.file = null; });
  });

  document.addEventListener('click', async ev => {
    if (ev.target.closest('[data-pf-back]')) {
      ev.preventDefault();
      const b = state.buildingView && byId('properties', state.propertyView).building_id === state.buildingView;
      if (!b) state.buildingView = null;
      state.propertyView = null; ui.id = null; render(); return;
    }
    if (ev.target.closest('[data-pf-done]')) { ev.preventDefault(); ui.showDone = !ui.showDone; render(); return; }
    const tabBtn = ev.target.closest('[data-pf-tab]');
    if (tabBtn) { ev.preventDefault(); ui.tab = tabBtn.dataset.pfTab; render(); document.querySelector('.pf-tabs')?.scrollIntoView({block: 'nearest'}); return; }
    const menuBtn = ev.target.closest('[data-pf-addmenu]');
    document.querySelectorAll('.pf-add.open').forEach(m => { if (!menuBtn || !m.contains(menuBtn)) { m.classList.remove('open'); m.querySelector('[data-pf-addmenu]')?.setAttribute('aria-expanded', 'false'); } });
    if (menuBtn) { ev.preventDefault(); const box = menuBtn.closest('.pf-add'); box.classList.toggle('open'); menuBtn.setAttribute('aria-expanded', String(box.classList.contains('open'))); return; }
    const el = ev.target.closest('[data-pf]');
    if (!el || !ui.file || !ui.file.property) return;
    ev.preventDefault();
    const p = ui.file.property, act = el.dataset.pf;
    if (act === 'note') {
      formModal('Note for this home', [['note', 'What is going on with this home?', 'textarea', {value: p.note || '', wide: true, required: false}]],
        async data => { await api(`/api/properties/${p.id}/note`, {method: 'POST', body: data}); ui.file = null; load(); },
        {intro: 'Only the management team sees this note. It is shown at the top of the property page.', submit: 'Save note', success: 'Note saved.'});
    } else if (act === 'move') {
      formModal('Move this home to another company', [selectField('company_id', 'Company', moveTargets().map(c => [String(c.id), c.name]), {wide: true})],
        async data => {
          await api(`/api/properties/${p.id}/move`, {method: 'POST', body: data});
          state.company = Number(data.company_id); sessionStorage.setItem('krein_company', state.company);
          ui.file = null; await refresh(); showProperty(p.id);
        },
        {intro: 'Only a home without history can move: no contracts, costs, cases or work orders yet. Its documents, gas/water/electricity details and planned maintenance move along. The owner link is cleared: choose the owner again in the other company.', submit: 'Move home', success: 'Home moved.'});
    } else if (act === 'edit') {
      formModal('Edit property details', [['name', 'Name', 'text', {value: p.name, wide: true}], ['address', 'Street and house number', 'text', {value: p.address, wide: true}],
        ['postcode', 'Postcode', 'text', {value: p.postcode || '', required: false}], ['city', 'City', 'text', {value: p.city}],
        selectField('kind', 'Type', ['Apartment', 'House', 'Room', 'Parking', 'Storage'], {value: p.kind}), ['area', 'Floor area (m²)', 'number', {value: p.area, step: '0.1'}],
        ['rooms', 'Rooms', 'number', {value: p.rooms, step: '1'}], ['bag_id', 'BAG identifier', 'text', {value: p.bag_id || '', required: false}]],
        async data => { await api(`/api/properties/${p.id}/details`, {method: 'POST', body: data}); ui.file = null; load(); },
        {submit: 'Save', success: 'Property details saved.'});
    } else if (act === 'contract') {
      manualContractForm(); preset(p.id);
    } else if (act === 'c-edit') {
      const c = ui.file.contracts.find(x => x.id === Number(el.dataset.id));
      if (!c) return;
      editContract(c, (((ui.file.rent || {}).history) || []), () => { ui.file = null; load(); });
    } else if (act === 'c-delete') {
      const c = ui.file.contracts.find(x => x.id === Number(el.dataset.id));
      if (!c || !confirm(`Delete the contract of ${c.tenant_name} (${day(c.start_date)})? This is only for a contract entered by mistake. Its documents stay with the home.`)) return;
      try { await api(`/api/contracts/${c.id}/delete`, {method: 'POST', body: {}}); toast('Contract deleted.'); ui.file = null; load(); refresh(); }
      catch (err) { toast(err.message); }
    } else if (act === 'sign') {
      const b = document.createElement('button'); b.dataset.lease = 'send'; b.hidden = true; document.body.append(b); b.click(); b.remove(); preset(p.id);
    } else if (act === 'label') {
      formModal('Energy label of this home', [selectField('label', 'Energy label', ['A++++', 'A+++', 'A++', 'A+', 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'Unknown'], {value: p.energy_label && p.energy_label !== 'Unknown' ? p.energy_label : 'C'}),
        ['issued_on', 'Issue date', 'date', {value: p.energy_label_issued || '', required: false}],
        ['expires_on', 'Valid until (leave empty: 10 years after the issue date)', 'date', {value: '', required: false}],
        ['file', 'Certificate (PDF, optional)', 'file', {required: false, wide: true}]],
        async (data, fd) => { await api(`/api/properties/${p.id}/energy-label`, {method: 'POST', body: fd}); ui.file = null; load(); refresh(); },
        {intro: 'The new label replaces the current one. A certificate you upload is also kept under Documents.', submit: 'Save energy label', success: 'Energy label saved.'});
    } else if (act === 'utilities') {
      const U = Object.fromEntries((ui.file.utilities || []).map(u => [u.kind, u]));
      const NAME = {gas: 'Gas', electricity: 'Electricity', water: 'Water'};
      const fields = ['gas', 'electricity', 'water'].flatMap(k => [
        selectField(`${k}_tenant_arranges`, `${NAME[k]}: who arranges it?`, [['1', 'The tenant arranges it themselves'], ['0', 'Included in the rent (advance, settled yearly)']], {value: U[k] && U[k].tenant_arranges === 0 ? '0' : '1', wide: true}),
        [`${k}_advance`, `${NAME[k]}: monthly advance (€, if in the rent)`, 'number', {value: U[k] && U[k].advance_cents != null ? (U[k].advance_cents / 100).toFixed(2) : '', required: false}],
        [`${k}_supplier`, `${NAME[k]}: supplier`, 'text', {value: U[k] ? U[k].supplier : '', required: false}],
        [`${k}_meter_number`, `${NAME[k]}: meter / EAN number`, 'text', {value: U[k] ? U[k].meter_number : '', required: false, wide: true}]]);
      formModal('Gas, electricity and water', fields, async data => {
        const body = {};
        for (const k of ['gas', 'electricity', 'water']) body[k] = {tenant_arranges: data[`${k}_tenant_arranges`], advance: data[`${k}_advance`], supplier: data[`${k}_supplier`], meter_number: data[`${k}_meter_number`]};
        await api(`/api/properties/${p.id}/utilities`, {method: 'POST', body}); ui.file = null; load();
      }, {intro: 'If a utility is in the rent, the tenant pays a monthly advance and it is settled at the end of the year on actual use.', submit: 'Save', success: 'Saved.'});
    } else if (act === 'settle') {
      const kind = el.dataset.kind, NAME = {gas: 'Gas', electricity: 'Electricity', water: 'Water'}[kind];
      const y = new Date(today()).getFullYear(), years = [y - 1, y, y - 2, y - 3, y - 4];
      const prev = (ui.file.settlements || []).find(x => x.kind === kind && x.year === y - 1);
      formModal(`${NAME}: year-end settlement`, [selectField('year', 'Year', years.map(v => [String(v), String(v)]), {value: String(y - 1)}),
        selectField('settled', 'Settled with the tenant?', [['1', 'Yes, settled'], ['0', 'No, not yet']], {value: prev && !prev.settled ? '0' : '1'}),
        ['settled_on', 'Date settled', 'date', {value: prev && prev.settled_on ? prev.settled_on : today(), required: false}],
        selectField('result', 'Result', [['refund', 'The tenant gets money back'], ['extra', 'The tenant pays extra'], ['even', 'Nothing to pay either way']], {value: prev && prev.amount_cents < 0 ? 'refund' : prev && prev.amount_cents > 0 ? 'extra' : 'refund'}),
        ['amount', 'Amount (€)', 'number', {value: prev && prev.amount_cents != null ? (Math.abs(prev.amount_cents) / 100).toFixed(2) : '', required: false}],
        ['note', 'Note (optional)', 'text', {value: prev ? prev.note : '', required: false, wide: true}]],
        async data => { await api(`/api/properties/${p.id}/utilities/${kind}/settlement`, {method: 'POST', body: data}); ui.file = null; load(); },
        {intro: 'Settled on actual use. The amount shows whether the monthly advance should go up or down.', submit: 'Save', success: 'Settlement saved.'});
    } else if (act === 'statement-new' || act === 'statement-edit') {
      const y = new Date(today()).getFullYear(), years = [y - 1, y - 2, y - 3];
      const go = async (year, contractId) => {
        const pre = await api(`/api/properties/${p.id}/utility-statement/prefill?year=${year}`);
        if (!pre.contracts.length) { toast(`There was no tenancy for this home in ${year}.`); return; }
        if (!pre.utilities.length) { toast('No gas, electricity or water is in the rent for this home.'); return; }
        const NAME = {gas: 'Gas', electricity: 'Electricity', water: 'Water'};
        const prev = (ui.file.statements || []).find(x => x.year === Number(year) && x.contract_id === Number(contractId));
        const cid = contractId || pre.contracts[pre.contracts.length - 1].id, c0 = pre.contracts.find(c => c.id === Number(cid)) || pre.contracts[0];
        const months = prev ? prev.months : c0.months, old = k => prev && prev.lines.find(l => l.kind === k);
        formModal(`Year-end settlement ${year}`, [
          selectField('contract_id', 'Tenancy', pre.contracts.map(c => [c.id, `${c.tenant_name} · ${c.months} months in ${year}`]), {value: c0.id, wide: true}),
          ['months', 'Months the tenant lived here that year', 'number', {value: months, step: '1', min: 1, max: 12}],
          ...pre.utilities.flatMap(u => [[`actual_${u.kind}`, `${NAME[u.kind]}: actual cost for the year (€)`, 'number', {value: old(u.kind) ? (old(u.kind).actual_cents / 100).toFixed(2) : ''}],
            [`advances_${u.kind}`, `${NAME[u.kind]}: advances paid (€)`, 'number', {value: ((old(u.kind) ? old(u.kind).advances_cents : (u.advance_cents || 0) * months) / 100).toFixed(2),
              hint: `${u.advance_cents ? eur(u.advance_cents) + ' a month' : 'no monthly advance set'}. Change it if the tenant paid a different amount.`}]])],
          async data => {
            const lines = pre.utilities.map(u => ({kind: u.kind, actual: data[`actual_${u.kind}`], advances: data[`advances_${u.kind}`]}));
            await api(`/api/properties/${p.id}/utility-statements`, {method: 'POST', body: {year, contract_id: data.contract_id, months: data.months, lines}});
            ui.file = null; load();
          }, {intro: 'Enter the actual cost from the supplier\'s yearly bill. The advances are the monthly advance × months; change them when needed. Nothing is sent yet: you check the letter first.', submit: 'Save draft', success: 'Draft saved. Check the letter, then approve it.'});
        // another tenancy: its months and advances
        const sel = document.getElementById('f-contract_id');
        if (sel) sel.addEventListener('change', () => {
          const c = pre.contracts.find(x => x.id === Number(sel.value)); if (!c) return;
          document.getElementById('f-months').value = c.months;
          for (const u of pre.utilities) { const box = document.getElementById(`f-advances_${u.kind}`); if (box) box.value = (((u.advance_cents || 0) * c.months) / 100).toFixed(2); }
        });
      };
      const run = (...a) => go(...a).catch(err => toast(err.message));
      if (act === 'statement-edit') run(el.dataset.year, el.dataset.contract);
      else formModal('Year-end settlement', [selectField('year', 'Which year?', years.map(v => [String(v), String(v)]), {value: String(y - 1)})],
        async data => { setTimeout(() => run(data.year), 0); }, {intro: 'Choose the year to settle. It must have ended.', submit: 'Next', success: ' '});
    } else if (act === 'statement-approve') {
      if (!confirm('Approve this settlement? The letter is made, the result goes on the tenant\'s next invoice, and the year shows as settled. It cannot be changed afterwards.')) return;
      try { await api(`/api/utility-statements/${el.dataset.id}/approve`, {method: 'POST', body: {}}); toast('Approved. The letter is ready to send.'); ui.file = null; load(); } catch (err) { toast(err.message); }
    } else if (act === 'statement-send') {
      if (!confirm('Send the letter to the tenant? It appears in their portal under Documents, and they get a notice.')) return;
      try { const r = await api(`/api/utility-statements/${el.dataset.id}/send`, {method: 'POST', body: {}}); toast(r.emailed ? 'Sent: in the portal and by email.' : 'Sent to the tenant portal. No email went out: download the letter and send it if the tenant has no portal.'); ui.file = null; load(); } catch (err) { toast(err.message); }
    } else if (act === 'statement-delete') {
      if (!confirm('Delete this draft?')) return;
      try { await api(`/api/utility-statements/${el.dataset.id}`, {method: 'DELETE'}); ui.file = null; load(); } catch (err) { toast(err.message); }
    } else if (act === 'case-new' || act === 'case-edit') {
      const k = act === 'case-edit' ? (ui.file.cases || []).find(x => x.id === Number(el.dataset.id)) : null;
      const C = window.kreinCases, team = ui.file.case_team || [];
      formModal(k ? 'Edit case' : 'New case', [['subject', 'Title', 'text', {value: k ? k.subject : '', wide: true, placeholder: 'For example: tenant asks for a rent reduction because of defects'}],
        ['note', 'Short description', 'textarea', {value: k ? k.note : '', required: false, wide: true, placeholder: 'What is going on, what has been done so far'}],
        selectField('kind', 'Category', ui.file.case_kinds || ['Maintenance', 'Huurcommissie', 'Financial', 'Legal', 'Contract', 'Complaint', 'Other'], {value: k ? k.kind : 'Maintenance'}),
        selectField('priority', 'Priority', Object.entries(C.PRIORITY).map(([v, [label]]) => [v, label]), {value: k ? k.priority : 'medium'}),
        selectField('status', 'Status', Object.entries(C.STATUS).map(([v, [label]]) => [v, label]), {value: k ? k.status : 'open'}),
        selectField('assignee_id', 'Assigned to', team.map(m => [m.id, m.name]), {optional: true, required: false, value: k ? k.assignee_id || '' : (team.some(m => m.id === state.me.id) ? state.me.id : '')}),
        ['next_deadline', 'Deadline', 'date', {value: k ? k.next_deadline || '' : '', required: false}],
        ['deadline_note', 'What must be done by then?', 'text', {value: k ? k.deadline_note : '', required: false, placeholder: 'For example: send our response to the Huurcommissie'}],
        selectField('contract_id', 'Tenancy (optional)', ui.file.contracts.map(c => [c.id, `${c.tenant_name} · from ${day(c.start_date)}`]), {optional: true, required: false, value: k ? k.contract_id || '' : ((ui.file.contracts.find(c => ['active', 'notice given'].includes(c.status)) || {}).id || '')}),
        ['started_on', 'Started on', 'date', {value: k ? k.started_on : today()}]],
        async data => { await api(k ? `/api/property-cases/${k.id}` : `/api/properties/${p.id}/cases`, {method: 'POST', body: data}); ui.file = null; load(); if (window.kreinHomes && window.kreinHomes.reloadCases) window.kreinHomes.reloadCases(); },
        {submit: 'Save', success: 'Case saved.'});
    } else if (act === 'case-doc') {
      formModal('Add a document to this case', [['file', 'Letter, decision or other document (PDF, JPEG, PNG or WebP, max 10 MB)', 'file', {wide: true}]],
        async (data, fd) => { await api(`/api/property-cases/${el.dataset.id}/documents`, {method: 'POST', body: fd}); ui.file = null; load(); },
        {intro: 'The document is also listed under Documents of this home.', submit: 'Upload', success: 'Document added.'});
    } else if (act === 'temp-new') {
      const c = ui.file.contracts.find(x => x.id === Number(el.dataset.id)); if (!c) return;
      const first = today().slice(0, 8) + '01', euro = v => ((v || 0) / 100).toFixed(2);
      formModal('Set a temporary rent', [
        ['starts_on', 'From', 'date', {value: first < c.start_date ? c.start_date : first}],
        ['ends_on', 'Until (optional)', 'date', {required: false, hint: 'Leave empty when you do not know yet, for example while the case runs. You can stop it later.'}],
        ['basic_rent', 'Basic rent per month (€)', 'number', {value: euro(c.basic_cents)}],
        ['service_charge', 'Service charges per month (€)', 'number', {value: euro(c.service_cents)}],
        selectField('reason', 'Why', [['Huurcommissie case', 'Huurcommissie case'], ['Agreement with the tenant', 'Agreement with the tenant'], ['Other', 'Other']]),
        ['note', 'Note (optional)', 'textarea', {wide: true, required: false, placeholder: 'For example: case number, or what was agreed'}]],
        async data => { await api(`/api/contracts/${c.id}/rent-overrides`, {method: 'POST', body: data}); ui.file = null; load(); },
        {intro: `For a while ${e(c.tenant_name)} pays another amount than the contract rent of ${eur((c.basic_cents || 0) + (c.service_cents || 0))}. The monthly invoices for these days use this amount, so the payment matches and the tenant is not shown as paying too little. Afterwards the contract rent applies again by itself.`,
          submit: 'Save temporary rent', success: 'Temporary rent saved.'});
    } else if (act === 'temp-stop') {
      formModal('Stop the temporary rent', [['ends_on', 'Last day of the temporary rent', 'date', {value: today()}]],
        async data => { const r = await api(`/api/rent-overrides/${el.dataset.id}/stop`, {method: 'POST', body: data}); ui.file = null; load(); toast(r.removed ? 'Temporary rent removed.' : 'Temporary rent stopped. The contract rent applies from the next day.'); },
        {intro: 'From the next day the contract rent applies again. A day before it started removes it.', submit: 'Stop'});
    } else if (act === 'ctype' || act === 'index') {
      const c = ui.file.contracts.find(x => x.id === Number(el.dataset.id)); if (!c || !window.kreinIndex) return;
      const done = () => { ui.file = null; load(); };
      if (act === 'ctype') window.kreinIndex.chooseType(c, done); else window.kreinIndex.propose(c, done);
    } else if (act === 'photo') {
      const x = (ui.file.photos || []).find(y => y.id === Number(el.dataset.id)); if (!x) return;
      modal('Photo of the home', `<img class="pf-photo-big" src="/api/documents/${x.id}/file" alt="${e(x.name)}"><div class="modal-footer"><a class="button small" href="/api/documents/${x.id}/file?download=1">Download</a>${window.kreinDocs ? window.kreinDocs.removeBtn(x) : ''}</div>`);
    } else if (act === 'upload') {
      const folders = window.kreinFolders ? window.kreinFolders.options(p.id) : [];
      formModal('Upload a document for this home', [['file', 'Files (PDF, JPEG, PNG or WebP, up to 20 at once, max 25 MB each)', 'file', {wide: true, multiple: true, maxMb: 25, maxFiles: 20}], selectField('kind', 'Type', ui.file.doc_kinds || ['General'], {value: el.dataset.docKind || 'General'}),
        ...(folders.length ? [selectField('folder_id', 'Folder (optional)', [['', 'No folder'], ...folders], {required: false, value: el.dataset.folder || ''})] : [])],
        async (data, fd) => {
          const reload = () => { ui.file = null; load(); };
          if (window.kreinDocs) await window.kreinDocs.sendEach(document.getElementById('record-form'), fd, `/api/properties/${p.id}/documents`, reload);
          else await api(`/api/properties/${p.id}/documents`, {method: 'POST', body: fd});
          reload();
        },
        {intro: 'Choose one or more files: the type is suggested from each file name. The document stays with this home, also when the tenant changes. ID copies and payslips: choose the type "ID or income paper (private)". Only admins and managers can open those.', submit: 'Upload', success: 'Document uploaded.'});
      if (window.kreinDocs) window.kreinDocs.enhanceForm(ui.file.doc_kinds, el.dataset.docKind);
    }
  });
  // photos of the home: made smaller in the browser first, then sent one by one
  async function shrink(file) {
    try {
      const img = await createImageBitmap(file, {imageOrientation: 'from-image'}), k = Math.min(1, 1800 / Math.max(img.width, img.height)), c = document.createElement('canvas');
      c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(img, 0, 0, c.width, c.height);
      const blob = await new Promise(r => c.toBlob(r, 'image/jpeg', .85));
      return blob && blob.size < file.size ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', {type: 'image/jpeg'}) : file;
    } catch { return file; }   // the server checks the file and says what is wrong
  }
  document.addEventListener('change', async ev => {
    const inp = ev.target.closest('[data-pf-photos]');
    if (!inp || !ui.file || !ui.file.property) return;
    const pid = ui.file.property.id, files = [...inp.files], lbl = inp.closest('label'); let done = 0, wrong = '';
    lbl.classList.add('busy'); inp.disabled = true;
    for (const x of files) {
      try { const fd = new FormData(); fd.append('file', await shrink(x)); await api(`/api/properties/${pid}/photos`, {method: 'POST', body: fd}); done++; }
      catch (err) { wrong = err.message; }
    }
    if (ui.id === pid) { ui.file = null; load(); }
    toast(wrong || (done === 1 ? 'Photo added.' : 'Photos added.'));
  });
  // another page in the menu closes the open property
  document.addEventListener('click', ev => { const nav = ev.target.closest('.nav-item[data-page]'); if (nav) state.propertyView = null; }, true);
})();
