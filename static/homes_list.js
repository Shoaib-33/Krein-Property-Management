'use strict';
/* Homes (Properties): five figures at the top, filters (city, owner, rental status, missing data), and a compact list
   with the tenant, rent, energy label and open issues of every home; or the tiles, with a switch. Opening a home shows
   its page (property_file.js). The facts per home are shared with the dashboard (home_dashboard.js) via window.kreinHomes.

   Rental status keeps real vacancy apart from a missing contract registration:
   - Rented: a contract runs today.
   - Rented, contract missing: a tenant lives here (linked by address) but no contract is registered yet.
   - Reserved: no tenant today, a contract starts later.
   - Vacant: no tenant and no contract. */
(() => {
  if (typeof renderPage !== 'function') return;
  const STAFF = ['admin', 'manager', 'property', 'finance'];
  let openCases = [], casesKey = '';
  const LEGAL = ['Huurcommissie', 'Legal'];
  const todayStr = () => state.data.today || today();
  const addMonths = (d, n) => { const x = new Date(d + 'T12:00:00'); x.setMonth(x.getMonth() + n); return x.toLocaleDateString('en-CA'); };
  const initials = name => String(name || '').split(/\s+/).filter(Boolean).map(w => w[0]).filter(ch => /[A-Za-z]/.test(ch)).slice(-2).join('').toUpperCase() || '?';

  async function loadCases() {
    if (!state.me || !state.company || !STAFF.includes(company().role)) { openCases = []; return; }
    try {
      const list = await api(`/api/property-cases?company_id=${state.company}`);
      const key = JSON.stringify(list);
      if (key !== casesKey) { casesKey = key; openCases = list; if (['overview', 'properties'].includes(state.page)) render(); }
    } catch { openCases = []; }
  }
  const baseRefresh = refresh;
  refresh = async (...a) => { const r = await baseRefresh(...a); loadCases(); return r; };

  // the current, ended or future contract of a tenant (with the partner's contracts: contractsOfTenant)
  const contractsOf = tid => (window.contractsOfTenant ? contractsOfTenant(tid) : rows('contracts').filter(c => c.tenant_id === tid));
  const running = c => c.start_date <= todayStr() && (!c.end_date || c.end_date >= todayStr()) && !['ended', 'cancelled'].includes(c.status);
  const comingUp = c => c.start_date > todayStr() && !['ended', 'cancelled'].includes(c.status);
  const activeTenants = () => rows('tenants').filter(t => !t.archived_at && !t.erased_at);
  /** Tenants who live in one of our homes (or have no home yet) without a running or coming contract. Partners count with their main tenant. */
  const withoutContract = () => activeTenants().filter(t => !(t.co_of && byId('tenants', t.co_of).id) && !contractsOf(t.id).some(c => running(c) || comingUp(c)));

  function facts(p) {
    const live = rows('contracts').find(c => c.property_id === p.id && running(c));
    const next = live ? null : rows('contracts').filter(c => c.property_id === p.id && comingUp(c)).sort((a, b) => a.start_date.localeCompare(b.start_date))[0];
    const resident = live ? null : activeTenants().find(t => t.home_property_id === p.id && !(t.co_of && byId('tenants', t.co_of).id) && !contractsOf(t.id).some(running));
    const tenant = live ? tenantFor(live.id) : resident || null;
    const r = live ? rentFor(live.id) : {};
    const rent = live ? (r.basic_cents || 0) + (r.service_cents || 0) : null;
    const status = live ? 'rented' : resident ? 'nocontract' : next ? 'reserved' : 'vacant';
    const label = p.energy_label && p.energy_label !== 'Unknown' ? p.energy_label : '';
    const exp = p.energy_label_expires || '';
    const labelState = !label ? 'missing' : exp && exp < todayStr() ? 'expired' : exp && exp <= addMonths(todayStr(), 6) ? 'expiring' : 'ok';
    const ids = new Set(rows('contracts').filter(c => c.property_id === p.id).map(c => c.id));
    const repairs = rows('repairs').filter(x => ids.has(x.contract_id) && !['done', 'closed', 'cancelled', 'declined'].includes(x.status));
    const cases = openCases.filter(k => k.property_id === p.id);
    const legal = cases.filter(k => LEGAL.includes(k.kind));   // boss, 23-12-2026: a Huurcommissie or legal case colours the home red
    const portfolio = p.portfolio_id ? byId('portfolios', p.portfolio_id) : null;
    const owner = portfolio && portfolio.id ? (byId('owners', portfolio.owner_id).name || portfolio.name) : (company().name || '');
    const missing = {contract: status === 'nocontract', label: !label, area: !Number(p.area), postcode: !String(p.postcode || '').trim()};
    const issues = [];
    if (status === 'nocontract') issues.push(['Contract missing', 'red']);
    if (status === 'vacant') issues.push(['Vacant', 'amber']);
    if (status === 'reserved') issues.push([`Reserved from ${dateLabel(next.start_date)}`, 'gray']);
    if (live && live.status === 'notice given') issues.push(['Notice given', 'amber']);
    if (labelState === 'missing') issues.push(['No energy label', 'amber']);
    if (labelState === 'expired') issues.push(['Energy label expired', 'red']);
    if (labelState === 'expiring') issues.push(['Energy label expiring', 'amber']);
    if (repairs.length) issues.push([repairs.length === 1 ? 'Maintenance report' : `${repairs.length} maintenance reports`, 'blue']);
    if (cases.length) issues.push([cases.length === 1 ? `${cases[0].kind} case` : `${cases.length} ongoing cases`, 'blue']);
    if ((missing.area || missing.postcode) && !issues.length) issues.push(['Details incomplete', 'gray']);
    if (!issues.length) issues.push(['No open issues', 'green']);
    const open = repairs.length > 0 || cases.length > 0 || ['expired', 'expiring'].includes(labelState) || (live && live.status === 'notice given');
    const state_ = legal.length ? 'case' : ['rented', 'nocontract'].includes(status) ? 'rented' : 'vacant';
    return {p, live, next, tenant, rent, status, state: state_, legal, label, labelState, exp, repairs, cases, owner, missing, issues, open, anyMissing: Object.values(missing).some(Boolean)};
  }
  const allFacts = () => rows('properties').map(facts);
  /** The line a home is known by: its address, or its name when that is the address plus more (a room: "Oude Delft 10 K1"). */
  const title = p => { const a = String(p.address || '').trim(), n = String(p.name || '').trim(); return n && a && n.length > a.length && n.toLowerCase().startsWith(a.toLowerCase()) ? n : a || n; };
  /** The one occupancy rule, used on Homes, the dashboard and All companies (app/team.py counts the same way):
      rented = a contract runs today, or a tenant lives here without a registered contract ("contract missing");
      vacant = every other home, of which "reserved" have a contract that starts later. */
  function occupancy(all = allFacts()) {
    const n = s => all.filter(x => x.status === s).length;
    const total = all.length, contract = n('rented'), nocontract = n('nocontract'), reserved = n('reserved'), rented = contract + nocontract;
    return {total, rented, contract, nocontract, reserved, vacant: total - rented, pct: total ? Math.round(rented / total * 100) : 0};
  }
  window.kreinHomes = {facts, allFacts, withoutContract, occupancy, openCases: () => openCases, reloadCases: loadCases, running, comingUp, title};

  const STATUS = {rented: ['Rented', 'green'], nocontract: ['Rented, contract missing', 'amber'], reserved: ['Reserved', 'blue'], vacant: ['Vacant', 'amber']};
  /* The status the boss asked for (23-12-2026), from the contracts and the open cases, so it cannot go out of date:
     green = rented (also a tenant without a registered contract), yellow = vacant (also reserved for a later start), red = an open Huurcommissie or legal case. */
  const STATE = {rented: ['Rented', 'green', '●'], vacant: ['Vacant', 'amber', '○'], case: ['Ongoing case', 'red', '!']};
  const stateCell = x => { const [t, tone, mark] = STATE[x.state]; return `<span class="issue ${tone} hl-pay hl-state"${x.legal.length ? ` title="${e(x.legal.map(k => `${k.kind}: ${k.subject}`).join(' · '))}"` : ''}><span aria-hidden="true">${mark}</span><span>${e(t)}</span></span>`; };

  window.kreinHomes.STATUS = STATUS;
  const labelClass = l => !l ? 'n' : /^A/.test(l) ? 'g' : l === 'B' ? 'y' : /^[CD]$/.test(l) ? 'a' : 'r';
  window.kreinHomes.labelClass = labelClass;

  const T = s => (window.kreinT ? window.kreinT(s) : s);
  const KIND = {Apartment: 'violet', House: 'amber', Room: 'violet', Parking: 'gray', Storage: 'gray'};
  const typeBadge = (label, tone) => `<span class="hl-type t-${tone}">${e(label)}</span>`;
  const DAY = 864e5;
  /** Payment status per contract: the oldest released invoice that is past the grace days and not fully paid. */
  function payState() {
    const role = company().role;
    if (!['admin', 'manager', 'finance'].includes(role)) return null;
    const paid = new Map();
    for (const l of rows('ledger')) if (l.invoice_id) paid.set(l.invoice_id, (paid.get(l.invoice_id) || 0) + l.amount_cents);
    const from = lateFrom(), oldest = new Map();
    for (const i of rows('invoices')) {
      if (!i.released_at || !(i.due_date < from) || (paid.get(i.id) || 0) <= 0) continue;
      if (!oldest.has(i.contract_id) || i.due_date < oldest.get(i.contract_id)) oldest.set(i.contract_id, i.due_date);
    }
    return oldest;
  }
  const daysSince = d => Math.max(1, Math.round((Date.parse(todayStr()) - Date.parse(d)) / DAY));
  /** [sort value, html] of the payment column for one home. */
  function payOf(x, late) {
    if (!late) return [0, '<span class="muted">—</span>'];
    if (!x.live) return x.status === 'nocontract' ? [1, '<span class="muted">—</span>'] : [0, `<span class="issue amber hl-pay"><span aria-hidden="true">○</span><span>${e('Vacant')}</span></span>`];
    const due = late.get(x.live.id);
    if (!due) return [2, `<span class="issue green hl-pay"><span aria-hidden="true">✓</span><span>${e('On time')}</span></span>`];
    const n = daysSince(due);
    return [3 + n, `<span class="issue ${n > 30 ? 'red' : 'amber'} hl-pay"><span aria-hidden="true">◷</span><span>${e(T(n === 1 ? 'Late (1 day)' : `Late (${n} days)`))}</span></span>`];
  }
  const casesOf = x => x.repairs.length + x.cases.length;
  const casesCell = n => n ? `<span class="hl-cnt" title="${e(T(n === 1 ? '1 open case' : `${n} open cases`))}"><span aria-hidden="true">!</span><span translate="no">${n}</span></span>` : '<span class="muted">—</span>';
  const pageList = (cur, n) => {
    const out = [];
    for (let i = 1; i <= n; i++) if (i === 1 || i === n || Math.abs(i - cur) <= 1) { if (out.length && i - out[out.length - 1] > 1) out.push('…'); out.push(i); }
    return out;
  };

  function page() {
    const f = state.homes || (state.homes = {q: '', city: '', owner: '', status: '', label: '', missing: '', view: 'list', sort: 'address', dir: 1, page: 1});
    try { if (!state.homes.viewSet) { state.homes.view = localStorage.getItem('krein_homes_view') === 'tiles' ? 'tiles' : 'list'; state.homes.size = Number(localStorage.getItem('krein_homes_size')) || 10; state.homes.viewSet = true; } } catch { /* storage unavailable */ }
    // Links from the dashboard still say missing: 'label' / 'labelexp' / 'contract' / 'open' / 'any'
    if (f.missing) {
      const m = f.missing; f.missing = '';
      if (m === 'label') f.label = 'none'; else if (m === 'labelexp') f.label = 'exp';
      else f.status = m === 'contract' ? 'nocontract' : m === 'open' ? 'open' : 'missing';
    }
    f.label = f.label || '';
    const size = [10, 25, 50, 100, 100000].includes(f.size) ? f.size : 10;
    const all = allFacts();
    const can = ['admin', 'manager', 'property'].includes(company().role);
    const late = payState();
    const {total, rented, vacant} = occupancy(all);
    const pct = n => total ? Math.round(n / total * 100) : 0;
    const card = (key, title, value, ic, tone, extra = '') => `<button type="button" class="kcard ${tone}${(key === 'rented' && f.status === 'notvacant') || (key === 'vacant' && f.status === 'empty') ? ' on' : ''}" data-hl-card="${key}"><span class="kcard-icon">${icon(ic)}</span><span class="kcard-body"><span class="kcard-title">${e(title)}</span><span class="kcard-value"><span translate="no">${e(value)}</span>${extra}</span></span></button>`;
    const cards = `<div class="kcards three">${card('', 'Total homes', total, 'building', 'k-green')}${card('rented', 'Rented', rented, 'check', 'k-green', `<span class="kcard-pct" translate="no">${pct(rented)}%</span>`)}
      ${card('vacant', 'Vacant', vacant, 'home', 'k-amber', `<span class="kcard-pct" translate="no">${pct(vacant)}%</span>`)}</div>`;

    const cities = [...new Set(all.map(x => String(x.p.city || '').trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    const owners = [...new Set(all.map(x => x.owner).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    const labels = [...new Set(all.map(x => x.label).filter(Boolean))].sort();
    const sel = (key, label, first, opts) => `<div class="hl-filter"><label for="hl-${key}">${e(label)}</label><select id="hl-${key}" data-hl-filter="${key}"><option value="">${e(first)}</option>${opts.map(([v, t]) => `<option value="${e(v)}" ${f[key] === v ? 'selected' : ''}>${e(t)}</option>`).join('')}</select></div>`;
    const statusOpts = [['notvacant', 'Rented'], ['nocontract', 'Rented, contract missing'], ['empty', 'Vacant'], ['reserved', 'Reserved'], ['case', 'Ongoing case'], ...(late ? [['late', 'Payment late']] : []), ['open', 'Has open cases'], ['missing', 'Details incomplete']];
    const filtered = f.q || f.city || f.owner || f.status || f.label;
    const filters = `<div class="hl-filters hl-bar"><label class="hl-search">${icon('search')}<input type="search" id="hl-q" placeholder="Search by address, complex or tenant…" value="${e(f.q)}" aria-label="Search homes"></label>
      ${sel('city', 'City', 'All cities', cities.map(c => [c, c]))}${sel('owner', 'Owner', 'All owners', owners.map(o => [o, o]))}
      ${sel('status', 'Status', 'All statuses', statusOpts)}
      ${sel('label', 'Energy label', 'All labels', [...labels.map(l => [l, l]), ['none', 'No energy label'], ['exp', 'Expiring or expired']])}
      <button type="button" class="hl-reset" data-hl-clear ${filtered ? '' : 'disabled'}><span aria-hidden="true">↺</span><span>Reset</span></button>
      <div class="hl-view" role="group" aria-label="View"><button type="button" data-hl-view="list" class="${f.view === 'list' ? 'active' : ''}" aria-label="List">${icon('menu')}</button><button type="button" data-hl-view="tiles" class="${f.view === 'tiles' ? 'active' : ''}" aria-label="Tiles">${icon('grid')}</button></div></div>`;

    const q = f.q.toLowerCase().trim();
    const blds = new Map(rows('buildings').map(b => [b.id, b]));
    const bOf = x => (x.p.building_id && blds.get(x.p.building_id)) || null;
    const names = x => x.live && window.coNames ? [x.tenant && x.tenant.name, ...window.coNames(x.live.id)].filter(Boolean) : x.tenant ? [x.tenant.name] : [];
    const st = f.status;
    const list = all.filter(x => (!q || `${x.p.name} ${x.p.address} ${x.p.postcode} ${x.p.city} ${names(x).join(' ')} ${x.p.bag_id || ''} ${bOf(x) ? bOf(x).name : ''}`.toLowerCase().includes(q))
      && (!f.city || String(x.p.city || '').trim() === f.city) && (!f.owner || x.owner === f.owner)
      && (!st || x.status === st || (st === 'notvacant' && ['rented', 'nocontract'].includes(x.status)) || (st === 'empty' && ['reserved', 'vacant'].includes(x.status))
        || (st === 'late' && late && x.live && late.has(x.live.id)) || (st === 'case' && x.state === 'case') || (st === 'open' && casesOf(x) > 0) || (st === 'missing' && x.anyMissing))
      && (!f.label || (f.label === 'none' ? !x.label : f.label === 'exp' ? ['expired', 'expiring'].includes(x.labelState) : x.label === f.label)));
    const key = {address: x => `${x.p.address} ${x.p.name}`.toLowerCase(), tenant: x => (names(x)[0] || '~').toLowerCase(), rent: x => x.rent ?? -1,
      type: x => (bOf(x) ? 'Complex' : x.p.kind || ''), state: x => ({case: 0, vacant: 1, rented: 2})[x.state], pay: x => payOf(x, late)[0], cases: x => casesOf(x)};
    const k = key[f.sort] || key.address;
    list.sort((a, b) => { const va = k(a), vb = k(b); return (va < vb ? -1 : va > vb ? 1 : 0) * f.dir; });
    const entries = [], groups = new Map();
    for (const x of list) {
      const b = bOf(x);
      if (!b) { entries.push({x}); continue; }
      if (!groups.has(b.id)) { const g = {b, units: []}; groups.set(b.id, g); entries.push(g); }
      groups.get(b.id).units.push(x);
    }
    const pages = Math.max(1, Math.ceil(entries.length / size));
    f.page = Math.min(Math.max(1, f.page), pages);
    const first = (f.page - 1) * size;
    const shownEntries = entries.slice(first, first + size);
    const opened = f.open || (f.open = {});
    const isOpen = b => (q || f.status || f.label) || opened[b.id];

    const th = (id, label, cls = '') => `<th class="${cls}${id ? ' sortable' : ''}"${id ? ` data-hl-sort="${id}" tabindex="0" aria-sort="${f.sort === id ? (f.dir > 0 ? 'ascending' : 'descending') : 'none'}"` : ''}>${e(label)}${id ? `<span class="hl-sorti" aria-hidden="true">${f.sort === id ? (f.dir > 0 ? '▲' : '▼') : '⇅'}</span>` : ''}</th>`;
    const tenantCell = x => {
      const n = names(x);
      if (n.length) return `<span class="hl-who">${e(n.join(' & '))}${x.status === 'nocontract' ? `<small>${e('no contract yet')}</small>` : ''}</span>`;
      return `<span class="muted hl-who">${x.status === 'reserved' ? e(T(`From ${dateLabel(x.next.start_date)}: ${tenantFor(x.next.id).name}`)) : `— <i>${e('(vacant)')}</i>`}</span>`;
    };
    const flagChips = x => x.issues.filter(([t, tone]) => (tone === 'red' || tone === 'amber') && t !== 'Vacant' && !/maintenance|case/i.test(t)).map(([t, tone]) => `<span class="issue ${tone} hl-flag">${e(t)}</span>`).join('');
    const sub = x => [x.p.postcode, x.p.city].filter(Boolean).join(' ') + (x.label ? ` · ${T('Label')} ${x.label}` : '');
    const homeRow = (x, unit) => `<tr class="hl-row-click${unit ? ' hl-unit' : ''}" data-hl-open="${x.p.id}">
        <td class="hl-addr"><span class="hl-addr-in">${unit ? '' : '<span class="hl-caret-sp" aria-hidden="true"></span>'}<span class="hl-ic">${icon(x.p.kind === 'Room' ? 'home' : 'building')}</span><span><strong>${e(title(x.p))}</strong><small>${e(sub(x))}</small>${flagChips(x) ? `<span class="hl-flags">${flagChips(x)}</span>` : ''}</span></span></td>
        <td>${tenantCell(x)}</td>
        <td>${stateCell(x)}</td>
        <td class="hl-rent">${x.rent != null ? `<span class="amount">${money(x.rent)}</span>` : '<span class="muted">—</span>'}</td>
        <td>${typeBadge(x.p.kind || 'Apartment', KIND[x.p.kind] || 'violet')}</td>
        <td>${payOf(x, late)[1]}</td>
        <td>${casesCell(casesOf(x))}</td>
        <td class="hl-act"><button type="button" class="hl-more" data-action="property-detail" data-id="${x.p.id}" aria-label="${e(T('Open') + ' ' + title(x.p))}" title="${e('Open')}">${icon('more')}</button></td></tr>`;
    const KB = window.kreinBuildings;
    const groupRow = g => {
      const s = KB.summary(g.b), on = isOpen(g.b);
      const lateN = late ? g.units.filter(x => x.live && late.has(x.live.id)).length : 0;
      const pay = !late ? '<span class="muted">—</span>' : lateN ? `<span class="issue amber hl-pay"><span aria-hidden="true">◷</span><span>${e(T(lateN === 1 ? '1 late' : `${lateN} late`))}</span></span>`
        : s.rented ? `<span class="issue green hl-pay"><span aria-hidden="true">✓</span><span>${e('On time')}</span></span>` : `<span class="issue amber hl-pay"><span aria-hidden="true">○</span><span>${e('Vacant')}</span></span>`;
      const kindTxt = g.b.kind === 'Shared house' ? 'Shared house' : 'Complex';
      return `<tr class="hl-bld${on ? ' is-open' : ''}" data-hl-bld="${g.b.id}">
        <td class="hl-addr"><span class="hl-addr-in"><button type="button" class="hl-caret" data-hl-bld-toggle="${g.b.id}" aria-expanded="${on ? 'true' : 'false'}" aria-label="${e(on ? 'Fold in' : 'Fold out')}">${on ? '▾' : '▸'}</button><span class="hl-ic">${icon('building')}</span><span><strong>${e(g.b.name)} <span class="hl-kind">(<span>${e(kindTxt)}</span>)</span></strong>
          <small>${KB.where(g.b) ? '<span>' + e(KB.where(g.b)) + '</span> · ' : ''}<span>${e(`${s.n} ${KB.unitWord(g.b, s.n)}`)}</span></small></span></span></td>
        <td><span class="hl-who">${e(T(`${s.rented} of ${s.n} rented`))}</span></td>
        <td>${(() => { const c = g.units.filter(x => x.state === 'case').length, v = g.units.filter(x => x.state === 'vacant').length;
          return c ? `<span class="issue red hl-pay hl-state"><span aria-hidden="true">!</span><span>${e('Ongoing case')}</span> <span translate="no">${c}</span></span>`
            : v ? `<span class="issue amber hl-pay hl-state"><span aria-hidden="true">○</span><span>${e('Vacant')}</span> <span translate="no">${v}</span></span>`
            : `<span class="issue green hl-pay hl-state"><span aria-hidden="true">●</span><span>${e('Rented')}</span></span>`; })()}</td>
        <td class="hl-rent">${s.rent ? `<span class="amount">${money(s.rent)}</span><small>${e('(total)')}</small>` : '<span class="muted">—</span>'}</td>
        <td>${typeBadge(kindTxt, 'complex')}</td><td>${pay}</td>
        <td>${casesCell(g.units.reduce((n, x) => n + casesOf(x), 0))}</td>
        <td class="hl-act"><button type="button" class="hl-more" data-bld-open="${g.b.id}" aria-label="${e(T('Open') + ' ' + g.b.name)}" title="${e('Open')}">${icon('more')}</button></td></tr>`
        + (on ? g.units.map(x => homeRow(x, true)).join('') : '');
    };
    const rows_ = shownEntries.map(en => en.b ? groupRow(en) : homeRow(en.x, false)).join('');
    const tableHtml = `<div class="table-wrap hl-table" data-enh="1"><table><thead><tr>${th('address', 'Address / complex')}${th('tenant', 'Tenant(s)')}${th('state', 'Status')}${th('rent', 'Rent p/m')}${th('type', 'Type')}${th('pay', 'Payment status')}${th('cases', 'Open cases')}${th('', 'Action', 'hl-act')}</tr></thead><tbody>${rows_}</tbody></table></div>`;
    const bTile = (g, i) => {
      const s = KB.summary(g.b);
      return `<article class="property-card hl-bld-tile"><div class="property-art tone-${i % 3}">${houseArt(i)}${badge(g.b.kind === 'Shared house' ? 'Shared house' : 'Complex', 'blue')}</div><div class="property-content"><h3>${e(g.b.name)}</h3><p>${e(KB.where(g.b))}</p>
        <div class="property-specs"><span>${icon('building')} ${e(`${s.n} ${KB.unitWord(g.b, s.n)}`)}</span><span>${icon('users')} ${e(`${s.rented} of ${s.n} rented`)}</span></div>
        <div class="property-bottom"><div><strong>${s.rent ? money(s.rent) : '—'}</strong> ${s.rent ? '<small>/ month</small>' : ''}</div><button type="button" class="button" data-bld-open="${g.b.id}">Open</button></div></div></article>`;
    };
    const homeTile = (x, i) => `<article class="property-card"><div class="property-art tone-${i % 3}">${houseArt(i)}${badge(STATE[x.state][0], STATE[x.state][1])}</div><div class="property-content"><h3>${e(title(x.p))}</h3><p>${e([x.p.postcode, x.p.city].filter(Boolean).join(' '))}</p>
        <div class="property-specs"><span>${icon('users')} ${e(names(x).join(' & ') || 'No tenant')}</span><span>${icon('leaf')} Label ${e(x.label || '—')}</span></div>
        <div>${x.issues.map(([t, tone]) => `<span class="issue ${tone}">${e(t)}</span>`).join('')}</div>
        <div class="property-bottom"><div><strong>${x.rent != null ? money(x.rent) : '—'}</strong> ${x.rent != null ? '<small>/ month</small>' : ''}</div>${actionBtn('Open', 'property-detail', x.p.id)}</div></div></article>`;
    const tiles = `<div class="property-grid">${shownEntries.map((en, i) => en.b ? bTile(en, i) : homeTile(en.x, i)).join('')}</div>`;
    const nums = pageList(f.page, pages).map(p => p === '…' ? '<span class="hl-gap" aria-hidden="true">…</span>' : `<button type="button" class="hl-pg${p === f.page ? ' on' : ''}" data-hl-page="${p}" ${p === f.page ? 'aria-current="page"' : ''} translate="no">${p}</button>`).join('');
    const pager = `<div class="hl-pager2"><span class="result-count">${e(T(`${entries.length ? first + 1 : 0}–${first + shownEntries.length} of ${entries.length} ${entries.length === list.length ? 'homes' : 'rows'}`))}${entries.length !== list.length ? ` <span class="muted">· ${e(T(`${list.length} homes`))}</span>` : ''}</span>
      <div class="hl-pages">${pages > 1 ? `<button type="button" class="hl-pg" data-hl-page="${f.page - 1}" ${f.page <= 1 ? 'disabled' : ''} aria-label="${e('Previous')}">‹</button>${nums}<button type="button" class="hl-pg" data-hl-page="${f.page + 1}" ${f.page >= pages ? 'disabled' : ''} aria-label="${e('Next')}">›</button>` : ''}
      <label class="hl-size"><span>Show</span><select data-hl-size aria-label="${e('Rows per page')}">${[10, 25, 50, 100, 100000].map(n => `<option value="${n}" ${n === size ? 'selected' : ''}>${e(n === 100000 ? T('All') : T(`${n} per page`))}</option>`).join('')}</select></label></div></div>`;
    const body = !total ? empty('No homes yet', 'Add your first home to start your portfolio.', can ? button('Add home', 'form', 'data-kind="properties"', 'primary') : '')
      : !list.length ? `<section class="panel hl-empty">${empty('No homes found', filtered ? 'No home matches these filters. Change or clear the filters.' : 'There are no homes in this list.', filtered ? '<button type="button" class="button small" data-hl-clear>Clear filters</button>' : '')}</section>`
      : (f.view === 'tiles' ? tiles + `<section class="panel">${pager}</section>` : `<section class="panel hl-panel">${tableHtml}${pager}</section>`);
    const staff = ['admin', 'manager', 'property', 'finance'].includes(company().role);
    const more = staff || (can && KB) ? `<details class="hl-menu"><summary class="button">${icon('more')}<span>More</span></summary><div class="hl-menu-list">
      ${staff ? `<button type="button" data-map-open>${icon('home')}<span>Map</span></button><button type="button" data-cp-open>${icon('clipboard')}<span>Completeness check</span></button>` : ''}
      ${can && KB ? `<button type="button" data-bld="new">${icon('building')}<span>Add complex or shared house</span></button>` : ''}</div></details>` : '';
    const exp = total ? `<button type="button" class="button" data-hl-export>${icon('down')}<span>Export</span></button>` : '';
    homesShown = list;
    return heading('Homes', 'Overview of all your homes and complexes. Manage renting, tenants, payments and open cases.', more + exp + (can ? `<button type="button" class="button primary" data-action="form" data-kind="properties">${icon('plus')}<span>Add home</span></button>` : ''), company().name || 'HOMES') + cards + filters + body;
  }
  let homesShown = [];
  /** Export the homes that match the filters (all pages) as a CSV file. */
  function exportHomes() {
    const late = payState();
    const cell = v => '"' + String(v ?? '').replace(/\s+/g, ' ').trim().replace(/"/g, '""').replace(/^([=+\-@])/, "'$1") + '"';
    const head = ['Address', 'Postcode', 'City', 'Complex', 'Type', 'Status', 'Tenant(s)', 'Rent p/m', 'Energy label', 'Payment status', 'Open cases', 'Owner'].map(h => T(h));
    const blds = new Map(rows('buildings').map(b => [b.id, b]));
    const lines = [head.map(cell).join(',')];
    for (const x of homesShown) {
      const pay = payOf(x, late)[1].replace(/<[^>]+>/g, ' ').replace('✓', '').replace('◷', '').replace('○', '').trim();
      const names = x.live && window.coNames ? [x.tenant && x.tenant.name, ...window.coNames(x.live.id)].filter(Boolean) : x.tenant ? [x.tenant.name] : [];
      lines.push([title(x.p), x.p.postcode, x.p.city, (blds.get(x.p.building_id) || {}).name || '', T(x.p.kind || ''), T(STATUS[x.status][0]), names.join(' & '),
        x.rent != null ? (x.rent / 100).toFixed(2).replace('.', ',') : '', x.label, pay === '—' ? '' : pay, casesOf(x) || '', x.owner].map(cell).join(','));
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\ufeff' + lines.join('\r\n')], {type: 'text/csv'}));
    a.download = 'krein-homes.csv'; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast(T(`Exported ${lines.length - 1} homes.`));
  }

  window.kreinHomes.page = page;   // app.js propertiesPage() shows this list, so #properties never opens the old card view
  const baseRender = renderPage;
  renderPage = () => (state.page === 'properties' && !state.propertyView ? page() : baseRender());

  const redraw = (keepFocus) => {
    const pos = keepFocus ? document.activeElement?.selectionStart : null;
    render();
    if (keepFocus) { const box = document.getElementById(keepFocus); if (box) { box.focus(); if (pos != null) box.setSelectionRange(pos, pos); } }
  };
  document.addEventListener('input', ev => {
    if (ev.target.id !== 'hl-q' || !state.homes) return;
    state.homes.q = ev.target.value; state.homes.page = 1; redraw('hl-q');
  });
  document.addEventListener('change', ev => {
    if (ev.target.matches?.('[data-hl-size]') && state.homes) { state.homes.size = Number(ev.target.value) || 10; state.homes.page = 1; try { localStorage.setItem('krein_homes_size', state.homes.size); } catch { /* storage unavailable */ } render(); return; }
    const k = ev.target.dataset?.hlFilter;
    if (!k || !state.homes) return;
    state.homes[k] = ev.target.value; state.homes.page = 1; render();
  });
  const sortBy = id => { const f = state.homes; if (f.sort === id) f.dir = -f.dir; else { f.sort = id; f.dir = 1; } render(); };
  document.addEventListener('keydown', ev => { const th = ev.target.closest?.('[data-hl-sort]'); if (th && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); sortBy(th.dataset.hlSort); } });
  document.addEventListener('click', ev => {
    if (!state.homes && !ev.target.closest('[data-hl-card]')) return;
    const f = state.homes;
    const t = ev.target;
    if (t.closest('[data-hl-sort]')) { sortBy(t.closest('[data-hl-sort]').dataset.hlSort); return; }
    const v = t.closest('[data-hl-view]');
    if (v) { f.view = v.dataset.hlView; try { localStorage.setItem('krein_homes_view', f.view); } catch { /* storage unavailable */ } render(); return; }
    const pg = t.closest('[data-hl-page]');
    if (pg) { f.page = Number(pg.dataset.hlPage); render(); scrollTo(0, 0); return; }
    if (t.closest('[data-hl-clear]')) { Object.assign(f, {q: '', city: '', owner: '', status: '', label: '', missing: '', page: 1}); render(); return; }
    if (t.closest('[data-hl-export]')) { exportHomes(); return; }
    const c = t.closest('[data-hl-card]');
    if (c) { const k = c.dataset.hlCard, st = k === 'rented' ? 'notvacant' : k === 'vacant' ? 'empty' : ''; Object.assign(f, {status: f.status === st ? '' : st, label: k ? f.label : '', missing: '', page: 1}); render(); return; }
    const bRow = t.closest('[data-hl-bld]');
    if (bRow && !t.closest('[data-bld-open]') && (t.closest('[data-hl-bld-toggle]') || !t.closest('button,a'))) { const id = bRow.dataset.hlBld; f.open = f.open || {}; f.open[id] = !f.open[id]; render(); return; }
    const row = t.closest('[data-hl-open]');
    if (row && !t.closest('button,a')) showProperty(Number(row.dataset.hlOpen));
  });
  // The "More" menu closes when you click elsewhere or pick an item
  document.addEventListener('click', ev => { document.querySelectorAll('details.hl-menu[open]').forEach(d => { if (!d.contains(ev.target) || ev.target.closest('.hl-menu-list button')) d.open = false; }); });
  /** Open the homes list with a filter (used by the dashboard). */
  window.kreinHomes.openWith = filter => {
    state.homes = {...(state.homes || {q: '', view: 'list', sort: 'address', dir: 1}), city: '', owner: '', status: '', label: '', missing: '', q: '', page: 1, ...filter};
    state.page = 'properties'; state.propertyView = null; render(); scrollTo(0, 0);
  };
})();
