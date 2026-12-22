'use strict';
/* Staff pages for owners, portfolios and monthly owner statements.
   Plugs into app.js (navigation, page rendering, helpers) without editing it. */
(() => {
  if (typeof navGroups === 'undefined' || typeof renderPage !== 'function') return;
  navGroups[0][1].push(['owners', 'Owners & VvE', 'building']);
  navGroups[1][1].push(['statements', 'Owner statements', 'file']);

  const baseAllowed = allowedPage;
  allowedPage = page => {
    const role = company().role;
    if (page === 'statements') return ['admin', 'manager', 'finance'].includes(role);
    if (page === 'owners') return role !== 'inspector';
    return baseAllowed(page);
  };
  const baseRender = renderPage;
  renderPage = () => state.page === 'owners' ? ownersPage() : state.page === 'statements' ? statementsPage() : baseRender();

  const own = (label, action, id = '', cls = 'small') => `<button type="button" class="button ${cls}" data-own="${action}" data-id="${id}">${e(label)}</button>`;
  const lastMonth = () => { const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1); return d.toLocaleDateString('en-CA').slice(0, 7); };
  const monthLabel = p => new Intl.DateTimeFormat('en-GB', {month: 'long', year: 'numeric'}).format(new Date(p + '-01T12:00:00'));
  const ownerOf = id => byId('owners', id);
  const isAdmin = () => company().role === 'admin';
  const staffOf = o => rows('staff').find(s => String(s.email || '').toLowerCase() === String(o.email || '').toLowerCase());
  const activePortfolios = () => rows('portfolios').filter(p => !p.archived_at);
  const activeOwners = () => rows('owners').filter(o => !o.archived_at);
  const unitsOf = pid => rows('properties').filter(p => p.portfolio_id === pid);
  const canManage = () => ['admin', 'manager', 'property', 'finance'].includes(company().role);
  const canFinance = () => ['admin', 'manager', 'finance'].includes(company().role);
  const statusTone = {draft: 'amber', published: 'blue', paid: 'green'};

  function portfolioCard(p) {
    const units = unitsOf(p.id);
    const occupied = units.filter(u => activeContract(u.id)).length;
    const pct = units.length ? Math.round(occupied / units.length * 100) : 0;
    const roll = units.reduce((s, u) => { const c = activeContract(u.id); if (!c) return s; const r = rentFor(c.id); return s + (r.basic_cents || 0) + (r.service_cents || 0); }, 0);
    const owner = ownerOf(p.owner_id);
    return `<article class="portfolio-card">
      <header><div><h3>${e(p.name)}</h3><small>${e(owner.name || 'No owner')} · ${p.fee_percent}% management fee</small></div>${canManage() ? own('Edit', 'edit-portfolio', p.id) + own('Remove', 'remove-portfolio', p.id, 'small danger') : ''}</header>
      <div class="pf-metrics"><div><strong>${units.length}</strong><small>units</small></div><div><strong>${pct}%</strong><small>occupied</small></div><div><strong>${money(roll)}</strong><small>monthly rent roll</small></div></div>
      <div class="pf-bar" role="img" aria-label="${pct}% occupied"><span data-width="${pct}"></span></div>
      <div class="pf-units">${units.length ? units.map(u => `<span class="unit-chip ${activeContract(u.id) ? '' : 'vacant'}">${e(u.name)}</span>`).join('') : '<small>No units yet. Edit the portfolio to add units.</small>'}</div>
    </article>`;
  }

  // removed owners and portfolios stay in the records (their statements do) and can be restored
  function removedPanel() {
    const owners = rows('owners').filter(o => o.archived_at), portfolios = rows('portfolios').filter(p => p.archived_at);
    if (!canManage() || (!owners.length && !portfolios.length)) return '';
    const list = [...owners.map(o => [`<strong>${e(o.name)}</strong><small>Owner · ${e(o.email)}</small>`, e(dateLabel(o.archived_at.slice(0, 10))), own('Restore', 'restore-owner-record', o.id)]),
      ...portfolios.map(p => [`<strong>${e(p.name)}</strong><small>Portfolio · ${e(ownerOf(p.owner_id).name || '')}</small>`, e(dateLabel(p.archived_at.slice(0, 10))), own('Restore', 'restore-portfolio', p.id)])];
    return panel('Removed owners and portfolios', 'Their statements stay in the records. A restored owner needs a new portal invitation; a restored portfolio needs its units chosen again.', table(['Name', 'Removed', ''], list));
  }
  const DOC_CATEGORIES = ['Insurance', 'Deed / title', 'Valuation', 'Energy label', 'Inspection report', 'Tax & levies', 'Other'];
  function ownerDocsPanel() {
    const list = rows('owner_documents').map(s => [`<strong>${e(s.title)}</strong><small>${e(s.category)}</small>`, e(ownerOf(s.owner_id).name || ''), s.from_owner ? badge('Uploaded by owner', 'blue') : badge('Shared by you', 'gray'), s.revoked ? badge('Revoked', 'gray') : e(dateLabel(s.shared_at)),
      `<div class="actions"><a class="button small" href="/api/documents/${s.document_id}/file" target="_blank" rel="noopener">Open</a>${s.revoked || !canManage() ? '' : own('Revoke', 'revoke-doc', s.id)}</div>`]);
    return panel('Owner documents', 'Insurance papers, deeds and valuations shared with owners. Owners can upload documents too.', table(['Document', 'Owner', 'Source', 'Shared', ''], list, 'Nothing shared yet.'), canManage() ? own('Share a document', 'share-doc', '', 'small primary') : '');
  }

  function statementsPage() {
    const statements = rows('owner_statements');
    const pending = statements.filter(s => s.status === 'draft').length;
    const toPay = statements.filter(s => s.status === 'published').reduce((sum, s) => sum + Math.max(0, s.net_cents), 0);
    const stats = `<div class="summary-grid"><div class="stat"><div class="stat-top"><span>Drafts to approve</span></div><div class="stat-value">${pending}</div></div><div class="stat"><div class="stat-top"><span>Payouts to make</span></div><div class="stat-value">${money(toPay)}</div><div class="stat-foot">Published, not yet recorded as paid</div></div><div class="stat"><div class="stat-top"><span>Statements</span></div><div class="stat-value">${statements.length}</div></div></div>`;
    const list = statements.map(s => {
      const p = byId('portfolios', s.portfolio_id);
      const actions = [`<a class="button small" href="/api/owner-statements/${s.id}/pdf" target="_blank" rel="noopener">PDF</a>`];
      if (s.status === 'draft') { actions.push(own('Approve & publish', 'publish', s.id, 'small primary')); actions.push(own('Delete', 'delete-draft', s.id)); }
      if (s.status === 'published') actions.push(own('Record payout', 'paid', s.id, 'small primary'));
      return [`<strong>${e(monthLabel(s.period))}</strong><small>${e(p.name || '')}</small>`, money(s.collected_cents), '−' + money(s.fee_cents), '−' + money(s.expenses_cents), `<strong>${money(s.net_cents)}</strong>`, badge(s.status[0].toUpperCase() + s.status.slice(1), statusTone[s.status]) + (s.paid_on ? `<small>${e(dateLabel(s.paid_on))} · ${e(s.payout_reference || '')}</small>` : ''), `<div class="actions">${actions.join('')}</div>`];
    });
    const expenses = rows('owner_expenses').slice(0, 25).map(x => [e(dateLabel(x.incurred_on)), e(byId('portfolios', x.portfolio_id).name || ''), e(x.category), e(x.description), money(x.amount_cents)]);
    return heading('Owner statements', 'Based on received rent. A second person approves each statement before the owner sees it.', own('Add expense', 'new-expense', '', '') + own('Generate statement', 'generate', '', 'primary'), 'FINANCE')
      + stats
      + panel('Statements', 'Frozen once created; fix mistakes by deleting a draft and generating it again', table(['Month', 'Collected', 'Fee', 'Expenses', 'Net to owner', 'Status', ''], list, 'No statements yet. Generate one for the last completed month.'))
      + panel('Expenses paid for owners', 'Included in the statement for the month they were incurred', table(['Date', 'Portfolio', 'Category', 'Description', 'Amount'], expenses, 'No expenses recorded.'));
  }

  const ownerFields = (o = {}) => [['name', 'Owner or company name', 'text', {value: o.name || ''}], ['email', 'Email (also used for their portal login)', 'email', {value: o.email || ''}], ['phone', 'Phone', 'text', {value: o.phone || '', required: false}], ['payout_details', 'Payout notes (shown to staff only, no bank integration)', 'textarea', {value: o.payout_details || '', required: false, wide: true}]];
  const ownerOptions = () => activeOwners().map(o => [o.id, o.name]);

  function unitCheckboxes(pid) {
    return rows('properties').map(p => {
      const taken = p.portfolio_id && p.portfolio_id !== pid;   // already belongs to another owner's portfolio: it cannot be picked here
      const holder = taken ? byId('portfolios', p.portfolio_id) : null, who = holder ? (byId('owners', holder.owner_id) || {}).name : '';
      return [`unit_${p.id}`, `${p.name}${taken ? ' (already in ' + (holder && holder.name || 'another portfolio') + (who ? ' of ' + who : '') + ')' : ''}`, 'checkbox', {value: p.portfolio_id === pid && pid ? 1 : '', required: false, disabled: !!taken}];
    });
  }
  const chosenUnits = data => Object.keys(data).filter(k => k.startsWith('unit_') && data[k] === true).map(k => Number(k.slice(5)));

  // Statements are calculated per portfolio (an owner's group of properties), so one must exist first.
  const needPortfolio = () => {
    const hasOwner = rows('owners').length > 0;
    toast(hasOwner ? 'A statement is made for a portfolio (the properties one owner owns). Create one here first.' : 'First add the property owner, then a portfolio with their properties. Then statements can be generated.');
    state.page = 'owners'; state.filter = 'All'; render(); window.scrollTo(0, 0);
  };
  const actions = {
    'new-owner': () => formModal('New owner', ownerFields(), d => api('/api/owners', {method: 'POST', body: {...d, company_id: state.company}}), {submit: 'Add owner', success: 'Owner added.'}),
    'edit-owner': id => { const o = ownerOf(id); formModal('Edit owner', ownerFields(o), d => api(`/api/owners/${id}`, {method: 'PATCH', body: d}), {submit: 'Save changes'}); },
    'invite-owner': id => createInvitation('owner', Number(id)),
    'full-access-on': id => {
      const o = ownerOf(id), n = activePortfolios().filter(p => p.owner_id === o.id).flatMap(p => unitsOf(p.id)).length;
      if (!confirm(`Give ${o.name} management access? He can then run his own ${n} unit${n === 1 ? '' : 's'} of ${company().name}: dashboard, tenants, contracts, invoices, payments, repairs and documents. He sees nothing of the other units, owners or settings of the company.`)) return;
      return api(`/api/owners/${id}/full-access`, {method: 'POST', body: {enabled: true}}).then(refresh).then(() => toast(`${o.name} can now manage his own units. He signs in at /landlord with the same email and password.`));
    },
    'rent-owner': id => {
      const o = ownerOf(id);
      if (!confirm(`Do ${o.name}'s tenants pay the rent into ${o.name}'s own bank account? Then ${o.name} uploads his own bank statements (with management access, under Bank statements) and books the payments of his own tenants. The company no longer books payments for these tenants.`)) return;
      return api(`/api/owners/${id}/collects-rent`, {method: 'POST', body: {enabled: true}}).then(refresh).then(() => toast(`${o.name} now books his own tenants' payments from his bank statements.`));
    },
    'rent-company': id => {
      const o = ownerOf(id);
      if (!confirm(`Do ${o.name}'s tenants pay into the company's bank account again? The company then books their payments from its own bank statements.`)) return;
      return api(`/api/owners/${id}/collects-rent`, {method: 'POST', body: {enabled: false}}).then(refresh).then(() => toast("The company books these tenants' payments again."));
    },
    'full-access-off': id => {
      const o = ownerOf(id);
      if (!confirm(`Take management access away from ${o.name}? His owner portal (units, statements, documents) stays.`)) return;
      return api(`/api/owners/${id}/full-access`, {method: 'POST', body: {enabled: false}}).then(refresh).then(() => toast('Management access removed. The owner portal stays.'));
    },
    'remove-owner': id => {
      const o = ownerOf(id);
      if (!confirm(`Remove ${o.name}? Their portal login is closed. Statements already made stay in the records. You can restore the owner later.`)) return;
      return api(`/api/owners/${id}/archive`, {method: 'POST', body: {}}).then(refresh).then(() => toast('Owner removed.'));
    },
    'restore-owner-record': id => api(`/api/owners/${id}/restore`, {method: 'POST', body: {}}).then(refresh).then(() => toast('Owner restored. Invite them again to give them portal access.')),
    'remove-portfolio': id => {
      const p = byId('portfolios', id), n = unitsOf(p.id).length;
      if (!confirm(`Remove the portfolio "${p.name}"? ${n} unit${n === 1 ? ' is' : 's are'} freed from it. Statements already made stay in the records.`)) return;
      return api(`/api/portfolios/${id}/archive`, {method: 'POST', body: {}}).then(refresh).then(() => toast('Portfolio removed.'));
    },
    'restore-portfolio': id => api(`/api/portfolios/${id}/restore`, {method: 'POST', body: {}}).then(refresh).then(() => toast('Portfolio restored. Edit it to choose its units again.')),
    'pause-owner': id => api('/api/accounts/access', {method: 'POST', body: {kind: 'owner', target_id: Number(id), enabled: false}}).then(refresh).then(() => toast('Portal access paused.')),
    'restore-owner': id => api('/api/accounts/access', {method: 'POST', body: {kind: 'owner', target_id: Number(id), enabled: true}}).then(refresh).then(() => toast('Portal access restored.')),
    'share-doc': () => {
      if (!activeOwners().length) return toast('Add an owner first.');
      const docs = rows('documents').filter(d => !['payment proof', 'supplier invoice', 'deposit evidence', 'contractor agreement'].includes(String(d.kind).toLowerCase())).map(d => [d.id, `#${d.id} · ${d.name}`]);
      if (!docs.length) return toast('Upload the document on the Documents page first.');
      formModal('Share a document with an owner', [selectField('owner_id', 'Owner', ownerOptions()), selectField('document_id', 'Document', docs), selectField('category', 'Category', DOC_CATEGORIES), ['title', 'Title shown to the owner (optional)', 'text', {required: false}]],
        d => api('/api/owner-documents', {method: 'POST', body: {company_id: state.company, owner_id: Number(d.owner_id), document_id: Number(d.document_id), category: d.category, title: d.title}}), {submit: 'Share with owner', success: 'Shared. The owner has been notified.', intro: 'Financial evidence such as payment receipts and supplier invoices cannot be shared with owners.'});
    },
    'revoke-doc': id => { if (confirm('Remove the owner\'s access to this document?')) return api(`/api/owner-documents/${id}/revoke`, {method: 'POST', body: {}}).then(refresh).then(() => toast('Access removed.')); },
    'new-portfolio': () => {
      if (!activeOwners().length) return toast('Add an owner first.');
      formModal('New portfolio', [['name', 'Portfolio name', 'text'], selectField('owner_id', 'Owner', ownerOptions()), ['fee_percent', 'Management fee (% of collected rent)', 'number', {value: '6', step: '0.1'}], ...unitCheckboxes(0)],
        d => api('/api/portfolios', {method: 'POST', body: {company_id: state.company, name: d.name, owner_id: Number(d.owner_id), fee_percent: d.fee_percent, property_ids: chosenUnits(d)}}), {submit: 'Create portfolio', intro: 'Choose which units belong to this owner. A unit can be in one portfolio at a time.'});
    },
    'edit-portfolio': id => {
      const p = byId('portfolios', id);
      formModal('Edit portfolio', [['name', 'Portfolio name', 'text', {value: p.name}], selectField('owner_id', 'Owner', ownerOptions(), {value: p.owner_id}), ['fee_percent', 'Management fee (%)', 'number', {value: p.fee_percent, step: '0.1'}], ...unitCheckboxes(p.id)],
        d => api(`/api/portfolios/${id}`, {method: 'PATCH', body: {name: d.name, owner_id: Number(d.owner_id), fee_percent: d.fee_percent, property_ids: chosenUnits(d)}}), {submit: 'Save portfolio'});
    },
    'generate': () => {
      if (!activePortfolios().length) return needPortfolio();
      formModal('Generate owner statement', [selectField('portfolio_id', 'Portfolio', activePortfolios().map(p => [p.id, p.name])), ['period', 'Month', 'month', {value: lastMonth(), max: lastMonth()}]],
        d => api('/api/owner-statements/generate', {method: 'POST', body: {company_id: state.company, portfolio_id: Number(d.portfolio_id), period: d.period}}),
        {submit: 'Calculate draft', intro: 'Krein adds up payments verified in that month, subtracts the management fee and recorded expenses, and saves a draft for a second person to approve.'});
    },
    'publish': id => formModal('Approve and publish', [['confirmed', 'I checked the collected rent, expenses and management fee.', 'checkbox']], () => api(`/api/owner-statements/${id}/publish`, {method: 'POST', body: {confirmed: true}}), {submit: 'Publish to owner', intro: 'The owner is notified and can download the PDF. Figures are frozen from this moment. Someone other than the person who generated it must approve.', success: 'Statement published.'}),
    'paid': id => {
      const s = byId('owner_statements', id);
      formModal('Record payout', [dayField('paid_on', 'Date paid'), ['reference', 'Your payment reference', 'text'], ['confirmed', `I paid ${money(Math.max(0, s.net_cents))} to the owner outside Krein.`, 'checkbox', {required: s.net_cents > 0}]], d => api(`/api/owner-statements/${id}/paid`, {method: 'POST', body: {paid_on: d.paid_on, reference: d.reference, confirmed: !!d.confirmed}}), {submit: 'Mark as paid', success: 'Payout recorded.'});
    },
    'delete-draft': id => { if (confirm('Delete this draft? You can generate it again afterwards.')) api(`/api/owner-statements/${id}`, {method: 'DELETE'}).then(refresh).then(() => toast('Draft deleted.')); },
    'new-expense': () => {
      if (!activePortfolios().length) return needPortfolio();
      formModal('Record an owner expense', [selectField('portfolio_id', 'Portfolio', activePortfolios().map(p => [p.id, p.name])), selectField('property_id', 'Unit (optional)', rows('properties').filter(p => p.portfolio_id).map(p => [p.id, p.name]), {optional: true, required: false}), dayField('incurred_on', 'Date', today()), selectField('category', 'Category', ['Repairs & maintenance', 'Insurance', 'Taxes & levies', 'Owners association (VvE)', 'Cleaning & utilities', 'Other']), ['description', 'Description', 'text'], amountField('amount', 'Amount (€)'), selectField('document_id', 'Invoice or receipt (optional)', docOptions(), {optional: true, required: false})],
        d => api('/api/owner-expenses', {method: 'POST', body: {...d, company_id: state.company, portfolio_id: Number(d.portfolio_id)}}), {submit: 'Save expense', intro: 'It will appear on the owner statement for the month of the date you choose.'});
    },
  };
  // ---- Owners & VvE (boss's design, aanpassingen 16-12-2026): tabs Owners / VvE, the owners with their portfolio, contact,
  // number of homes and open points, the VvE's with building, manager, contribution, documents and next meeting, and the
  // latest minutes, MJOP and budget at the side. The VvE's come from app/vve.py.
  let vve = null, vveFor = null, vveBusy = false;
  const canVve = () => ['admin', 'manager', 'property', 'finance'].includes(company().role);
  const canEditVve = () => ['admin', 'manager', 'property'].includes(company().role);
  async function loadVve() {
    if (!canVve() || vveBusy) return;
    vveBusy = true;
    const cid = state.company;
    try { vve = await api(`/api/vves?company_id=${cid}`); } catch { vve = {vves: [], latest: {}, documents: 0, failed: true}; }
    finally { vveBusy = false; }
    vveFor = cid;
    if (state.page === 'owners') render();
  }
  const vveList = () => (vve && vveFor === state.company ? vve.vves : []);
  const homesOfOwner = o => activePortfolios().filter(p => p.owner_id === o.id).flatMap(p => unitsOf(p.id));
  function openPoints(homes) {
    const F = window.kreinHomes && window.kreinHomes.facts;
    return homes.reduce((n, h) => { if (F) { const f = F(h); return n + f.repairs.length + f.cases.length; }
      const ids = new Set(rows('contracts').filter(c => c.property_id === h.id).map(c => c.id));
      return n + rows('repairs').filter(r => ids.has(r.contract_id) && !['done', 'closed', 'cancelled', 'declined'].includes(r.status)).length; }, 0);
  }
  const pts = n => `<span class="tl-pay ${n === 0 ? 'green' : n < 3 ? 'amber' : 'red'} ov-pts" translate="no">${n}</span>`;
  const more = (kind, id, label) => `<button type="button" class="hl-more" data-own="${kind}" data-id="${id}" aria-label="${e(label)}" title="${e(label)}">${icon('more')}</button>`;
  const mi = (label, action, id, extra = '') => `<button type="button" class="ov-mi ${extra}" data-own="${action}" data-id="${id}">${e(label)}</button>`;

  function ownerMenu(id) {
    const o = ownerOf(id), acc = rows('owner_accounts').find(a => a.owner_id === o.id), full = staffOf(o);
    const items = [mi('Edit', 'edit-owner', o.id)];
    if (canManage()) items.push(acc ? mi(acc.enabled ? 'Pause access' : 'Restore access', acc.enabled ? 'pause-owner' : 'restore-owner', o.id) : mi('Invite to the owner portal', 'invite-owner', o.id));
    if (isAdmin() && (full || (acc && acc.enabled))) items.push(full ? mi('Remove management access', 'full-access-off', o.id) : mi('Give management access', 'full-access-on', o.id));
    if (isAdmin()) items.push(o.collects_rent ? mi('Rent to company account', 'rent-company', o.id) : mi("Rent to owner's own account", 'rent-owner', o.id));
    if (canManage() && acc && acc.enabled) items.push(`<button type="button" class="ov-mi" data-reset-link="owner:${o.id}">Reset link</button>`);
    if (canManage()) items.push(mi('Remove', 'remove-owner', o.id, 'danger'));
    const access = acc ? (acc.enabled ? badge('Portal active', 'green') : badge('Access paused', 'amber')) : badge('Not invited', 'gray');
    modal(o.name, `<div class="ov-menu"><p>${access}${full ? ' ' + badge('Manages own units', 'blue') : ''}${o.collects_rent ? ' ' + badge('Collects rent himself', 'amber') : ''}</p>${items.join('')}</div>`);
  }
  function vveMenu(id) {
    const v = vveList().find(x => x.id === Number(id)); if (!v) return;
    const items = [mi('Documents', 'vve-docs', v.id)];
    if (canEditVve()) items.push(mi('Upload a document', 'vve-upload', v.id), mi('Edit', 'vve-edit', v.id), v.archived_at ? mi('Restore', 'vve-restore', v.id) : mi('Remove', 'vve-remove', v.id, 'danger'));
    modal(v.name, `<div class="ov-menu">${items.join('')}</div>`);
  }

  const contact = o => `<div class="ov-contact">${o.email ? `<span>${icon('message')}<span>${e(o.email)}</span></span>` : ''}${o.phone ? `<span>${icon('bell')}<span translate="no">${e(o.phone)}</span></span>` : ''}</div>`;
  function ownersTable() {
    const list = activeOwners().map(o => {
      const homes = homesOfOwner(o), pf = activePortfolios().filter(p => p.owner_id === o.id).map(p => p.name);
      return [`<div class="ov-who"><span class="avatar">${e(initials(o.name))}</span><strong>${e(o.name)}</strong></div>`, pf.length ? e(pf.join(', ')) : '<span class="muted">—</span>', contact(o),
        `<span translate="no">${homes.length}</span>`, pts(openPoints(homes)), more('owner-menu', o.id, 'Actions')];
    });
    return table(['Owner', 'Portfolio', 'Contact', 'Number of homes', 'Open points', ''], list, 'No owners yet. Add the first owner.');
  }
  const head = (ic, title, sub, actions = '') => `<div class="ov-head"><span class="kcard-icon">${icon(ic)}</span><div><h2>${e(title)}</h2><p>${e(sub)}</p></div><div class="actions">${actions}</div></div>`;
  function docsBox() {
    if (!canVve()) return '';
    const L = (vve && vve.latest) || {};
    const row = (kind, label, ic) => {
      const d = L[kind];
      const sub = d ? `<small>Latest: <span translate="no">${e(dateLabel(String(d.created_at).slice(0, 10)))}</span>${d.vve_name ? ` · ${e(d.vve_name)}` : ''}</small>` : '<small>None yet</small>';
      return d ? `<a class="ov-doc" href="/api/documents/${d.id}/file" target="_blank" rel="noopener"><span class="kcard-icon">${icon(ic)}</span><span><strong>${e(label)}</strong>${sub}</span>${icon('arrow')}</a>`
        : `<div class="ov-doc none"><span class="kcard-icon">${icon(ic)}</span><span><strong>${e(label)}</strong>${sub}</span></div>`;
    };
    return `<aside class="panel ov-docs">${head('file', 'Important documents', "Central documents for owners and VvE's.")}
      <div class="ov-doclist">${row('VvE minutes', 'Minutes', 'file')}${row('MJOP', 'MJOP', 'clipboard')}${row('VvE budget', 'Budget', 'chart')}</div>
      <button type="button" class="button ov-all" data-action="navigate" data-page="documents">All documents →</button></aside>`;
  }
  function vveTable() {
    const all = vveList(), live = all.filter(v => !v.archived_at), gone = all.filter(v => v.archived_at);
    const managerOf = v => v.manager || company().name || '';
    const where = v => [v.building_address || v.address || v.building_name, v.building_city || v.city].filter(Boolean).join(', ');
    const rowsOf = list => list.map(v => [`<strong>${e(v.name)}</strong>${v.building_name && !v.name.includes(v.building_name) && !where(v).includes(v.building_name) ? `<small>${e(v.building_name)}</small>` : ''}`,
      where(v) ? `<span class="ov-pin">${icon('pin')}<span>${e(where(v))}</span></span>` : '<span class="muted">—</span>',
      `${e(managerOf(v))}${v.manager_contact ? `<small>${e(v.manager_contact)}</small>` : ''}`,
      v.contribution_cents != null ? `<span translate="no">${money(v.contribution_cents)}</span> <span class="muted">p/m</span>` : '<span class="muted">—</span>',
      `<button type="button" class="ov-count" data-own="vve-docs" data-id="${v.id}">${icon('file')}<span translate="no">${v.documents}</span></button>`,
      v.meeting_date ? `<span class="ov-pin">${icon('calendar')}<span translate="no">${e(dateLabel(v.meeting_date))}</span></span>` : '<span class="muted">—</span>',
      more('vve-menu', v.id, 'Actions')]);
    const heads = ['VvE', 'Building', 'Manager', 'Contribution', 'Documents', 'Meeting', ''];
    const loading = !vve || vveFor !== state.company;
    return table(heads, rowsOf(live), loading ? 'Loading…' : "No VvE's yet. Add the VvE of a building you manage homes in.")
      + (gone.length ? `<details class="ov-gone"><summary>Removed (<span translate="no">${gone.length}</span>)</summary>${table(heads, rowsOf(gone))}</details>` : '');
  }

  function ownersPage() {
    if (canVve() && (vveFor !== state.company) && !vveBusy) loadVve();
    const tab = canVve() && state.ownTab === 'vve' ? 'vve' : 'owners';
    const nV = vveList().filter(v => !v.archived_at).length;
    const tabs = canVve() ? `<div class="tl-tabs ov-tabs">${[['owners', 'Owners', 'users', activeOwners().length], ['vve', 'VvE', 'building', nV]].map(([k, l, ic, n]) => `<button type="button" class="tl-tab ${tab === k ? 'on' : ''}" data-own="tab" data-id="${k}">${icon(ic)}<span>${l}</span><span class="tl-n" translate="no">${n}</span></button>`).join('')}</div>` : '';
    const top = heading('Owners & VvE', "Manage your owners and owners' associations (VvE) in one place. See portfolios, contributions, documents and meetings.", '', 'OWNERS & VVE') + tabs;
    if (tab === 'vve') {
      return top + `<div class="ov-grid"><section class="panel ov-main">${head('building', 'VvE', "All owners' associations, with their contribution, documents and meetings.", canEditVve() ? own('+ Add VvE', 'vve-new', '', 'primary') : '')}<div class="ov-body">${vveTable()}</div></section>${docsBox()}</div>`;
    }
    const portfolios = activePortfolios();
    return top + `<div class="ov-grid${canVve() ? '' : ' solo'}"><section class="panel ov-main">${head('users', 'Owners', 'All property owners and their portfolio.', canManage() ? own('New portfolio', 'new-portfolio', '', '') + own('+ Add owner', 'new-owner', '', 'primary') : '')}<div class="ov-body">${ownersTable()}</div></section>${docsBox()}</div>`
      + (portfolios.length ? `<h3 class="ov-sub">Portfolios</h3><div class="portfolio-grid">${portfolios.map(portfolioCard).join('')}</div>` : '')
      + removedPanel()
      + ownerDocsPanel();
  }

  function vveFields(v = {}) {
    const buildings = rows('buildings').map(b => [b.id, [b.name, b.city].filter(Boolean).join(', ')]);
    return [['name', 'Name of the VvE', 'text', {value: v.name || '', wide: true, placeholder: 'For example: VvE Sterrelaan 64'}],
      selectField('building_id', 'Building (complex)', [['', '— Not linked to a complex —'], ...buildings], {value: v.building_id || '', required: false, wide: true}),
      ['address', 'Address (when it is not a complex in Krein)', 'text', {value: v.address || '', required: false}], ['city', 'City', 'text', {value: v.city || '', required: false}],
      ['manager', 'Manager', 'text', {value: v.manager || '', required: false, hint: 'Leave empty when we manage it ourselves.'}], ['manager_contact', 'Manager email or phone', 'text', {value: v.manager_contact || '', required: false}],
      ['contribution', 'Contribution per month (€)', 'text', {value: v.contribution_cents != null ? (v.contribution_cents / 100).toFixed(2).replace('.', ',') : '', required: false, placeholder: '312,50'}],
      ['meeting_date', 'Next meeting', 'date', {value: v.meeting_date || '', required: false}],
      ['note', 'Note', 'textarea', {value: v.note || '', required: false, wide: true}]];
  }
  const afterVve = msg => () => loadVve().then(() => toast(msg));
  Object.assign(actions, {
    tab: id => { state.ownTab = id; render(); },
    'owner-menu': id => ownerMenu(id),
    'vve-menu': id => vveMenu(id),
    'vve-new': () => formModal('Add VvE', vveFields(), d => api('/api/vves', {method: 'POST', body: {...d, company_id: state.company}}).then(afterVve('VvE added.')), {submit: 'Add VvE'}),
    'vve-edit': id => { const v = vveList().find(x => x.id === Number(id)); formModal('Edit VvE', vveFields(v), d => api(`/api/vves/${id}`, {method: 'POST', body: d}).then(afterVve('VvE saved.')), {submit: 'Save changes'}); },
    'vve-remove': id => { const v = vveList().find(x => x.id === Number(id)); if (!confirm(`Remove ${v.name}? Its documents stay. You can restore it later.`)) return; return api(`/api/vves/${id}/remove`, {method: 'POST', body: {}}).then(afterVve('VvE removed.')); },
    'vve-restore': id => api(`/api/vves/${id}/remove`, {method: 'POST', body: {restore: true}}).then(afterVve('VvE restored.')),
    'vve-upload': id => formModal('Upload a VvE document', [selectField('kind', 'Type', [['VvE minutes', 'Minutes (notulen)'], ['MJOP', 'Maintenance plan (MJOP)'], ['VvE budget', 'Budget (begroting)'], ['VvE', 'Other VvE document']]),
      ['file', 'File (PDF or photo, max 25 MB)', 'file', {wide: true, maxMb: 25}]],
      async (d, fd) => { await api(`/api/vves/${id}/documents`, {method: 'POST', body: fd}); await loadVve(); }, {submit: 'Upload', success: 'Document uploaded.'}),
    'vve-docs': async id => {
      const v = vveList().find(x => x.id === Number(id)), docs = await api(`/api/vves/${id}/documents`);
      const LBL = {'VvE minutes': 'Minutes', MJOP: 'MJOP', 'VvE budget': 'Budget', VvE: 'VvE document'};
      modal(`${v.name}: documents`, docs.length ? `<ul class="ov-dl">${docs.map(d => `<li><a href="/api/documents/${d.id}/file" target="_blank" rel="noopener">${icon('file')}<span>${e(d.name)}</span></a><small>${e(LBL[d.kind] || d.kind)} · <span translate="no">${e(dateLabel(String(d.created_at).slice(0, 10)))}</span></small></li>`).join('')}</ul>`
        + (canEditVve() ? `<p>${own('Upload a document', 'vve-upload', v.id, 'small primary')}</p>` : '') : `<p class="muted">No documents yet.</p>${canEditVve() ? `<p>${own('Upload a document', 'vve-upload', v.id, 'small primary')}</p>` : ''}`);
    },
  });
  document.addEventListener('click', ev => {
    const el = ev.target.closest('[data-own]');
    if (!el || !actions[el.dataset.own]) return;
    ev.preventDefault();
    if (el.closest('dialog')) closeModal();   // a choice in the ⋯ menu or the documents list: that window closes first
    Promise.resolve(actions[el.dataset.own](el.dataset.id)).catch(err => toast(err.message));
  });
})();
