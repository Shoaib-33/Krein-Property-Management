'use strict';
/* Inspections (app/inspection_report.py): a structured report filled in on a phone during the inspection.
   Meter readings, installations, room by room checks with photos and defects, keys and a summary; it saves as you go.
   Finishing it asks for the tenant's signature, makes the PDF and shares it with the tenant.
   The checklist comes from the server, so the screens and the PDF ask the same questions.
   Texts are Dutch or English by the language switch (L(en, nl)); the checklist carries both languages. */
(() => {
  if (typeof renderPage !== 'function') return;
  const NL = () => window.kreinLang !== 'en';
  const L = (en, nl) => NL() ? nl : en;
  const lab = x => x ? (NL() ? x.nl : x.en) : '';
  const OPS = ['admin', 'manager', 'property'];
  const KIND = {'Move-in': ['Move-in', 'Ingangsinspectie'], 'Move-out': ['Move-out', 'Eindinspectie'], 'Periodic': ['Periodic', 'Periodieke inspectie'], 'Repair': ['After a repair', 'Na reparatie']};
  const kindL = k => KIND[k] ? L(...KIND[k]) : k;
  const parse = i => { try { return i && i.report ? JSON.parse(i.report) : null; } catch { return null; } };
  let T = null;
  const tpl = async () => T || (T = await api('/api/inspections/template'));
  const roomT = type => T.rooms.find(r => r.type === type);
  const CAM = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>';
  const PIC = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/></svg>';
  const uid = () => 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

  /* ---------- the list page ---------- */
  function progress(i) {
    const r = parse(i);
    if (!r) return i.document_id ? `<span class="muted">${e(L('Report file', 'Rapportbestand'))}</span>` : `<span class="muted">—</span>`;
    const total = r.rooms.reduce((n, x) => n + (roomT(x.type)?.checks.length || 0), 0), done = r.rooms.reduce((n, x) => n + Object.keys(x.checks || {}).length, 0);
    return `<progress class="insp-prog" max="${total || 1}" value="${done}"></progress> <small>${r.rooms.length} ${e(L('rooms', 'ruimtes'))}</small>`;
  }
  const statusL = s => s === 'final' ? badge(L('Final', 'Definitief'), 'green') : badge(L('Draft', 'Concept'), 'amber');
  window.inspectionsPage = inspectionsPage = function () {
    if (!T) tpl().then(() => state.page === 'inspections' && render()).catch(() => {});
    const list = rows('inspections');
    const btn = (label, a, cls = '') => `<button type="button" class="button ${cls}" data-insp="${a}">${e(label)}</button>`;
    return heading(L('A record of every room', 'Elke ruimte vastgelegd'),
      L('Inspect room by room on your phone: checks, photos, meter readings, keys and a summary. When you finish, the signed PDF is kept with the tenancy and shared with the tenant.',
        'Inspecteer per ruimte op je telefoon: controles, foto’s, meterstanden, sleutels en een samenvatting. Na afronden staat het ondertekende PDF-rapport bij de huur en krijgt de huurder het ook.'),
      btn(L('New inspection', 'Nieuwe inspectie'), 'new', 'primary') + button(L('Add a report file', 'Rapportbestand toevoegen'), 'form', 'data-kind="inspections"'), 'INSPECTIONS')
      + (['admin', 'manager'].includes(company().role) ? panel(L('Inspector property access', 'Toegang voor inspecteurs'), L('Assign inspection staff to the properties they cover.', 'Wijs inspecteurs toe aan de woningen die zij doen.'), button(L('Assign inspector', 'Inspecteur toewijzen'), 'inspector-assignment', '', 'small')) : '')
      + panel(L('Inspections', 'Inspecties'), L('Open a draft to continue where you left off.', 'Open een concept om verder te gaan waar je was.'),
        table([L('Tenant', 'Huurder'), L('Home', 'Woning'), L('Type', 'Soort'), L('Date', 'Datum'), L('Progress', 'Voortgang'), 'Status', ''],
          list.map(i => [e(tenantFor(i.contract_id).name), e(propertyFor(i.contract_id).name), e(kindL(i.kind)), dateLabel(i.inspected_on), progress(i), statusL(i.status),
            `<button type="button" class="button small ${i.status === 'draft' ? 'primary' : ''}" data-insp="open" data-id="${i.id}">${e(i.status === 'draft' ? L('Continue', 'Verder') : L('View', 'Bekijken'))}</button>`]),
          L('No inspections yet.', 'Nog geen inspecties.')));
  };
  window.showInspection = showInspection = id => open(Number(id));

  function newInspection(preset = {}) {
    formModal(L('New inspection', 'Nieuwe inspectie'), [
      selectField('contract_id', L('Tenancy', 'Huurovereenkomst'), contractOptions(), {wide: true, value: preset.contract_id || ''}),
      selectField('kind', L('Type of inspection', 'Soort inspectie'), Object.keys(KIND).map(k => [k, kindL(k)])),
      dayField('inspected_on', L('Inspection date', 'Datum inspectie')),
    ], async data => {
      const r = await api('/api/records/inspections', {method: 'POST', body: {...data, company_id: state.company}});
      await refresh();
      setTimeout(() => open(r.id), 50);
    }, {intro: L('Then fill in the report on site, on your phone or tablet. It is saved as you go.', 'Daarna vul je het rapport ter plekke in, op je telefoon of tablet. Alles wordt meteen opgeslagen.'),
      submit: L('Start inspection', 'Inspectie starten'), success: L('Inspection started.', 'Inspectie gestart.')});
  }

  /* ---------- the editor ---------- */
  let ed = null;
  function dialog() {
    let d = document.getElementById('insp-ed');
    if (!d) {
      d = document.createElement('dialog');
      d.id = 'insp-ed'; d.className = 'insp-ed';
      document.body.appendChild(d);
      d.addEventListener('cancel', ev => { ev.preventDefault(); close(); });
      d.addEventListener('click', ev => { const b = ev.target.closest('[data-x]'); if (b) { ev.preventDefault(); safe(() => act(b)); } });
      d.addEventListener('input', ev => { const f = ev.target.closest('[data-f]'); if (f) field(f); });
      d.addEventListener('change', ev => {
        const f = ev.target.closest('[data-f]'); if (f) field(f);
        const p = ev.target.closest('input[data-photo]'); if (p) safe(() => upload(p));
      });
    }
    return d;
  }

  async function open(id) {
    await tpl();
    const row = byId('inspections', id);
    if (!row.id) return;
    let rep = parse(row);
    if (!rep && row.status === 'final') { legacy(row); return; }
    if (row.status === 'final') { finalView(row, rep); return; }
    if (!rep) {
      const home = propertyFor(row.contract_id);
      rep = {rooms: [], meters: {}, install: {photos: []}, keys: {}, summary: {actions: []}};
      // the usual rooms for the kind of home; rooms can be added and removed on site
      const only = {Storage: 'storage', Parking: 'garage', Room: 'bedroom'}[home.kind];
      if (only) rep.rooms.push(blankRoom(only));
      else {
        const beds = Math.max(1, Math.min(5, (home.rooms || 2) - 1));
        for (const type of T.default_rooms.filter(t => t !== 'bedroom')) rep.rooms.push(blankRoom(type));
        for (let n = 1; n <= beds; n++) rep.rooms.push(blankRoom('bedroom', n));
      }
    }
    ed = {row, rep, view: 'home', timer: null, saving: null, state: 'saved', before: before(row)};
    const d = dialog();
    draw();
    if (!d.open) d.showModal();
  }
  function blankRoom(type, n) {
    const t = roomT(type), base = NL() ? t.nl : t.en;
    return {id: uid(), type, name: n ? `${base} ${n}` : base, checks: {}, remarks: '', photos: [], findings: []};
  }
  // the move-in report of the same tenancy, to compare a move-out with
  function before(row) {
    if (row.kind !== 'Move-out') return null;
    const prev = rows('inspections').filter(i => i.contract_id === row.contract_id && i.kind === 'Move-in' && i.status === 'final' && i.report).sort((a, b) => b.inspected_on.localeCompare(a.inspected_on))[0];
    return parse(prev);
  }
  function earlier(room, code) {
    if (!ed.before) return '';
    const same = ed.rep.rooms.filter(r => r.type === room.type), idx = same.indexOf(room);
    const prev = ed.before.rooms.filter(r => r.type === room.type)[idx];
    const a = prev && prev.checks[code];
    return a ? `<small class="insp-before">${e(L('At move-in', 'Bij intrek'))}: ${e(ans(a))}</small>` : '';
  }
  const ans = a => ({yes: L('Yes', 'Ja'), no: L('No', 'Nee'), na: L('N/a', 'N.v.t.')})[a] || '';

  async function close() {
    await flush();
    const d = document.getElementById('insp-ed');
    if (d && d.open) d.close();
    ed = null;
    if (state.page === 'inspections') render();
  }

  /* saving: shortly after every change, and when closing */
  function changed() {
    ed.state = 'dirty'; mark();
    clearTimeout(ed.timer);
    ed.timer = setTimeout(() => save().catch(() => {}), 700);
  }
  async function save() {
    if (!ed) return;
    const cur = ed;
    clearTimeout(cur.timer);
    if (cur.saving) await cur.saving.catch(() => {});
    if (cur.state !== 'dirty') return;
    cur.state = 'saving'; mark();
    const body = JSON.parse(JSON.stringify(cur.rep));
    cur.saving = api(`/api/inspections/${cur.row.id}/report`, {method: 'POST', body: {report: body}});
    try {
      await cur.saving;
      const r = rows('inspections').find(x => x.id === cur.row.id);
      if (r) r.report = JSON.stringify(body);
      if (cur.state === 'saving') cur.state = 'saved';
    } catch (err) {
      cur.state = 'dirty';
      toast(L('Not saved: ', 'Niet opgeslagen: ') + err.message);
      throw err;
    } finally { cur.saving = null; mark(); }
  }
  const flush = () => ed && ed.state === 'dirty' ? save().catch(() => {}) : (ed && ed.saving ? ed.saving.catch(() => {}) : Promise.resolve());
  function mark() {
    const m = document.querySelector('#insp-ed .insp-saved');
    if (m) m.textContent = {saved: L('Saved', 'Opgeslagen'), saving: L('Saving…', 'Opslaan…'), dirty: L('Changes…', 'Wijzigingen…')}[ed.state] || '';
  }

  /* path helpers: data-f="rooms.2.remarks" */
  function at(path, make) {
    const parts = path.split('.'); let o = ed.rep;
    for (let i = 0; i < parts.length - 1; i++) {
      const k = /^\d+$/.test(parts[i]) ? Number(parts[i]) : parts[i];
      if (o[k] == null) { if (!make) return [null, null]; o[k] = /^\d+$/.test(parts[i + 1]) ? [] : {}; }
      o = o[k];
    }
    return [o, parts[parts.length - 1]];
  }
  const get = path => { const [o, k] = at(path, false); return o ? o[k] : undefined; };
  const put = (path, v) => { const [o, k] = at(path, true); o[k] = v; };
  function field(f) {
    let v = f.type === 'checkbox' ? f.checked : f.value;
    if (f.dataset.num !== undefined) v = v === '' ? '' : Math.max(0, Math.min(99, parseInt(v, 10) || 0));
    put(f.dataset.f, v);
    changed();
    if (f.dataset.redraw !== undefined) draw();
  }

  /* ---------- drawing ---------- */
  const yn = (path, value, extra = '') => `<div class="insp-yn" role="group">${['yes', 'no', 'na'].map(a => `<button type="button" class="${value === a ? 'on ' + a : ''}" data-x="ans" data-p="${path}" data-v="${a}" ${extra} aria-pressed="${value === a}">${e(ans(a))}</button>`).join('')}</div>`;
  function photoBox(path, small = false) {
    const ids = get(path) || [];
    const name = 'ph' + Math.random().toString(36).slice(2, 8);
    return `<div class="insp-photos ${small ? 'small' : ''}">${ids.map(id => `<span class="insp-thumb"><a href="/api/documents/${id}/file" target="_blank" rel="noopener"><img src="/api/documents/${id}/file" alt="" loading="lazy"></a><button type="button" data-x="unphoto" data-p="${path}" data-id="${id}" aria-label="${e(L('Remove photo', 'Foto verwijderen'))}">×</button></span>`).join('')}</div>
      <div class="insp-photo-btns"><label class="button small">${CAM} ${e(L('Take photo', 'Foto nemen'))}<input type="file" accept="image/*" capture="environment" data-photo="${path}" hidden></label>
      <label class="button small">${PIC} ${e(L('From library', 'Fotobibliotheek'))}<input type="file" accept="image/*" multiple data-photo="${path}" name="${name}" hidden></label></div>`;
  }
  const area = (path, label, ph = '') => `<label class="insp-field"><span>${e(label)}</span><textarea data-f="${path}" rows="3" placeholder="${e(ph)}">${e(get(path) || '')}</textarea></label>`;
  const input = (path, label, opts = {}) => `<label class="insp-field ${opts.cls || ''}"><span>${e(label)}</span><input type="${opts.type || 'text'}" ${opts.mode ? `inputmode="${opts.mode}"` : ''} ${opts.num ? 'data-num min="0" max="99"' : ''} data-f="${path}" value="${e(get(path) ?? '')}" placeholder="${e(opts.ph || '')}"></label>`;

  function roomCount(r) { const t = roomT(r.type); return [Object.keys(r.checks || {}).length, t ? t.checks.length : 0]; }
  function sections() {
    const rep = ed.rep;
    const meterDone = T.meters.some(m => rep.meters?.[m.code]?.value);
    const ins = T.install.filter(x => rep.install?.[x.code]).length;
    const [a, b] = rep.rooms.reduce(([x, y], r) => { const [p, q] = roomCount(r); return [x + p, y + q]; }, [0, 0]);
    const keys = T.keys.filter(k => rep.keys?.[k.code]).length;
    return [
      ['meters', '1', L('Meter readings', 'Meterstanden'), meterDone ? L('Filled in', 'Ingevuld') : L('Not yet', 'Nog niet'), meterDone],
      ['install', '2', L('Installations', 'Installaties'), `${ins}/${T.install.length}`, ins === T.install.length],
      ['rooms', '3', L('Rooms', 'Ruimtes'), `${a}/${b} · ${rep.rooms.length} ${L('rooms', 'ruimtes')}`, b > 0 && a === b],
      ['keys', '4', L('Keys', 'Sleutels'), keys ? `${keys}` : L('Not yet', 'Nog niet'), keys > 0],
      ['summary', '5', L('Summary', 'Samenvatting'), rep.summary?.condition ? L('Filled in', 'Ingevuld') : L('Not yet', 'Nog niet'), !!rep.summary?.condition],
    ];
  }
  function missing() {
    const out = [], rep = ed.rep;
    if (!rep.rooms.length) out.push(L('Add at least one room.', 'Voeg minstens één ruimte toe.'));
    for (const r of rep.rooms) { const [a, b] = roomCount(r); if (a < b) out.push(`${r.name}: ${b - a} ${L('question(s) not answered', 'vraag/vragen niet beantwoord')}`); }
    if (!T.meters.some(m => rep.meters?.[m.code]?.value)) out.push(L('Meter readings: fill in at least one reading.', 'Meterstanden: vul minstens één stand in.'));
    if (!rep.summary?.condition) out.push(L('Summary: choose the overall condition.', 'Samenvatting: kies de algemene staat.'));
    return out;
  }

  function draw() {
    const d = dialog(), row = ed.row, v = ed.view;
    const title = v === 'home' ? `${kindL(row.kind)} · ${propertyFor(row.contract_id).name || ''}` : v.startsWith('room:') ? (ed.rep.rooms.find(r => r.id === v.slice(5)) || {}).name
      : ({meters: L('Meter readings', 'Meterstanden'), install: L('Installations', 'Installaties'), rooms: L('Rooms', 'Ruimtes'), keys: L('Keys', 'Sleutels'), summary: L('Summary', 'Samenvatting'), finish: L('Finish and sign', 'Afronden en ondertekenen')})[v];
    const back = v === 'home' ? `<button type="button" class="insp-back" data-x="close">‹ ${e(L('Save & close', 'Opslaan & sluiten'))}</button>`
      : `<button type="button" class="insp-back" data-x="go" data-v="${v.startsWith('room:') ? 'rooms' : 'home'}">‹ ${e(L('Back', 'Terug'))}</button>`;
    const body = v === 'home' ? home() : v === 'meters' ? meters() : v === 'install' ? install() : v === 'rooms' ? roomsView() : v.startsWith('room:') ? room(v.slice(5)) : v === 'keys' ? keys() : v === 'summary' ? summary() : finish();
    d.innerHTML = `<div class="insp-top">${back}<span class="insp-saved"></span></div><div class="insp-body"><h2>${e(title || '')}</h2>${body}</div>`;
    mark();
    const sc = d.querySelector('.insp-body'); if (sc && ed.scrollTop == null) sc.scrollTop = 0;
    if (v === 'finish') bindFinish();
  }

  function home() {
    const row = ed.row, t = tenantFor(row.contract_id);
    return `<p class="insp-sub">${e(t.name || '')} · ${dateLabel(row.inspected_on)}</p>
      ${input('summary.present', L('Present at the inspection (optional)', 'Aanwezig bij de inspectie (optioneel)'), {ph: L('e.g. tenant and inspector', 'bijv. huurder en inspecteur')})}
      <div class="insp-sections">${sections().map(([k, n, label, sub, done]) => `<button type="button" class="insp-section ${done ? 'done' : ''}" data-x="go" data-v="${k}"><span class="insp-num">${done ? '✓' : n}</span><span><strong>${e(label)}</strong><small>${e(sub)}</small></span><span class="insp-chev">›</span></button>`).join('')}</div>
      <div class="insp-actions"><a class="button" href="/api/inspections/${row.id}/preview" target="_blank" rel="noopener" data-x="preview">${e(L('Preview PDF', 'Voorbeeld PDF'))}</a>
      <button type="button" class="button primary" data-x="go" data-v="finish">${e(L('Finish and sign', 'Afronden en ondertekenen'))}</button></div>`;
  }

  function meters() {
    const m = ed.rep.meters || {}, feed = m.feed_in === 'yes';
    const one = x => `<div class="insp-card"><strong>${e(lab(x))}</strong><div class="insp-row2">${input(`meters.${x.code}.value`, L('Reading', 'Stand'), {mode: 'decimal'})}${input(`meters.${x.code}.number`, L('Meter number (optional)', 'Meternummer (optioneel)'))}</div>${photoBox(`meters.${x.code}.photos`, true)}</div>`;
    return `<p class="insp-sub">${e(L('Go to the meter cupboard. Leave a meter empty when it is not there.', 'Ga naar de meterkast. Laat een meter leeg als die er niet is.'))}</p>
      ${T.meters.filter(x => x.code.startsWith('elec')).map(one).join('')}
      <div class="insp-card"><strong>${e(L('Is electricity fed back (solar panels)?', 'Wordt er elektra teruggeleverd (zonnepanelen)?'))}</strong>${yn('meters.feed_in', m.feed_in, 'data-redraw')}</div>
      ${feed ? T.meters.filter(x => x.code.startsWith('feed')).map(one).join('') : ''}
      ${T.meters.filter(x => !x.code.startsWith('elec') && !x.code.startsWith('feed')).map(one).join('')}
      ${area('meters.remarks', L('Remarks', 'Opmerkingen'))}`;
  }

  function install() {
    const i = ed.rep.install || {};
    return `<p class="insp-sub">${e(L('Electrics, heating, detectors and other installations.', 'Elektra, verwarming, melders en andere installaties.'))}</p>
      ${T.install.map(x => `<div class="insp-q"><span>${e(lab(x))}</span>${yn(`install.${x.code}`, i[x.code])}</div>`).join('')}
      ${input('install.boiler_service', L('Last boiler service (month/year)', 'Laatste onderhoud CV-ketel (maand/jaar)'), {ph: '03-2026'})}
      ${area('install.remarks', L('Remarks', 'Opmerkingen'))}
      <div class="insp-card"><strong>${e(L('Photos', 'Foto’s'))}</strong>${photoBox('install.photos')}</div>`;
  }

  function roomsView() {
    const beds = ed.rep.rooms.filter(r => r.type === 'bedroom').length;
    return `<div class="insp-card"><strong>${e(L('Number of bedrooms', 'Aantal slaapkamers'))}</strong><div class="insp-yn insp-beds">${[0, 1, 2, 3, 4, 5].map(n => `<button type="button" class="${beds === n ? 'on yes' : ''}" data-x="beds" data-v="${n}">${n}</button>`).join('')}</div></div>
      <div class="insp-sections">${ed.rep.rooms.map(r => { const [a, b] = roomCount(r); const done = b > 0 && a === b; const issues = (r.findings || []).length;
        return `<button type="button" class="insp-section ${done ? 'done' : ''}" data-x="go" data-v="room:${r.id}"><span class="insp-num">${done ? '✓' : a}</span><span><strong>${e(r.name)}</strong><small>${a}/${b} ${e(L('answered', 'beantwoord'))}${issues ? ` · ${issues} ${e(L('defect(s)', 'gebrek(en)'))}` : ''}</small></span><span class="insp-chev">›</span></button>`; }).join('')}</div>
      <div class="insp-card"><strong>${e(L('Add a room', 'Ruimte toevoegen'))}</strong><div class="insp-add">${T.rooms.map(t => `<button type="button" class="button small" data-x="addroom" data-v="${t.type}">+ ${e(lab(t))}</button>`).join('')}</div></div>`;
  }

  function room(id) {
    const idx = ed.rep.rooms.findIndex(r => r.id === id);
    if (idx < 0) return '';
    const r = ed.rep.rooms[idx], t = roomT(r.type), p = `rooms.${idx}`;
    return `${input(`${p}.name`, L('Name of the room', 'Naam van de ruimte'))}
      <h3 class="insp-h">${e(L('Condition', 'Staat'))}</h3>
      ${t.checks.map(c => `<div class="insp-q"><span>${e(lab(T.checks[c]))}${earlier(r, c)}</span>${yn(`${p}.checks.${c}`, r.checks[c], `data-room="${idx}" data-check="${c}"`)}</div>`).join('')}
      <button type="button" class="button small link" data-x="allyes" data-v="${idx}">${e(L('Everything else is fine (answer the open questions with Yes)', 'De rest is in orde (open vragen op Ja)'))}</button>
      <h3 class="insp-h">${e(L('Overview photos', 'Overzichtsfoto’s'))}</h3>${photoBox(`${p}.photos`)}
      ${area(`${p}.remarks`, L('General remarks', 'Algemene opmerkingen'))}
      <h3 class="insp-h">${e(L('Defects and action points', 'Gebreken en actiepunten'))}</h3>
      ${(r.findings || []).map((f, j) => finding(`${p}.findings.${j}`, f, idx, j)).join('') || `<p class="muted insp-sub">${e(L('No defects. Answer “No” on a question, or add one.', 'Geen gebreken. Antwoord “Nee” op een vraag, of voeg er een toe.'))}</p>`}
      <button type="button" class="button small" data-x="addfinding" data-v="${idx}">+ ${e(L('Add defect', 'Gebrek toevoegen'))}</button>
      <div class="insp-actions"><button type="button" class="button small danger" data-x="delroom" data-v="${idx}">${e(L('Remove this room', 'Deze ruimte verwijderen'))}</button>
      <button type="button" class="button primary" data-x="go" data-v="rooms">${e(L('Done', 'Klaar'))}</button></div>`;
  }
  function finding(p, f, ri, j) {
    return `<div class="insp-card insp-finding">${f.check ? `<small class="muted">${e(lab(T.checks[f.check]))}</small>` : ''}
      <label class="insp-field"><span>${e(L('What is wrong?', 'Wat is er mis?'))}</span><textarea data-f="${p}.text" rows="2">${e(f.text || '')}</textarea></label>
      ${photoBox(`${p}.photos`, true)}
      <div class="insp-row2"><label class="insp-check"><input type="checkbox" data-f="${p}.action" data-redraw ${f.action ? 'checked' : ''}> ${e(L('Action point', 'Actiepunt'))}</label>
      ${f.action ? `<label class="insp-field"><span>${e(L('Who', 'Wie'))}</span><select data-f="${p}.who"><option value="">—</option>${T.who.map(w => `<option value="${w.code}" ${f.who === w.code ? 'selected' : ''}>${e(lab(w))}</option>`).join('')}</select></label>` : ''}</div>
      <button type="button" class="button small link danger" data-x="delfinding" data-v="${ri}" data-j="${j}">${e(L('Remove', 'Verwijderen'))}</button></div>`;
  }

  function keys() {
    return `<p class="insp-sub">${e(L('How many keys were handed over or received?', 'Hoeveel sleutels zijn overgedragen of ontvangen?'))}</p>
      <div class="insp-keys">${T.keys.map(k => input(`keys.${k.code}`, lab(k), {type: 'number', mode: 'numeric', num: true, ph: '0'})).join('')}</div>
      ${area('keys.remarks', L('Remarks (e.g. key numbers, remote controls, passes)', 'Opmerkingen (bijv. sleutelnummers, afstandsbedieningen, pasjes)'))}`;
  }

  function summary() {
    const s = ed.rep.summary || (ed.rep.summary = {actions: []});
    const fromRooms = ed.rep.rooms.flatMap(r => (r.findings || []).filter(f => f.action).map(f => `<li><strong>${e(r.name)}:</strong> ${e(f.text || '—')}${f.who ? ` <small>(${e(lab(T.who.find(w => w.code === f.who)))})</small>` : ''}</li>`));
    return `<h3 class="insp-h">${e(L('Overall condition', 'Algemene staat'))}</h3>
      <div class="insp-yn">${T.condition.map(c => `<button type="button" class="${s.condition === c.code ? 'on ' + (c.code === 'good' ? 'yes' : c.code === 'poor' ? 'no' : 'na') : ''}" data-x="cond" data-v="${c.code}">${e(lab(c))}</button>`).join('')}</div>
      ${area('summary.impression', L('Brief overall impression', 'Korte algemene indruk'))}
      <h3 class="insp-h">${e(L('Action points from the rooms', 'Actiepunten uit de ruimtes'))}</h3>
      ${fromRooms.length ? `<ul class="insp-list">${fromRooms.join('')}</ul>` : `<p class="muted insp-sub">${e(L('None. Mark a defect as action point in a room.', 'Geen. Markeer een gebrek in een ruimte als actiepunt.'))}</p>`}
      <h3 class="insp-h">${e(L('Other action points', 'Overige actiepunten'))}</h3>
      ${(s.actions || []).map((a, j) => `<div class="insp-card insp-row2"><label class="insp-field"><span>${e(L('Action', 'Actie'))}</span><input data-f="summary.actions.${j}.text" value="${e(a.text || '')}"></label>
        <label class="insp-field"><span>${e(L('Who', 'Wie'))}</span><select data-f="summary.actions.${j}.who"><option value="">—</option>${T.who.map(w => `<option value="${w.code}" ${a.who === w.code ? 'selected' : ''}>${e(lab(w))}</option>`).join('')}</select></label>
        <button type="button" class="button small link danger" data-x="delaction" data-v="${j}">${e(L('Remove', 'Verwijderen'))}</button></div>`).join('')}
      <button type="button" class="button small" data-x="addaction">+ ${e(L('Add action point', 'Actiepunt toevoegen'))}</button>
      ${area('summary.next_steps', L('Next steps', 'Vervolgstappen'))}`;
  }

  function finish() {
    const gaps = missing(), t = tenantFor(ed.row.contract_id);
    if (gaps.length) return `<div class="notice warning">${icon('info')}<span>${e(L('Not complete yet:', 'Nog niet compleet:'))}</span></div><ul class="insp-list">${gaps.map(g => `<li>${e(g)}</li>`).join('')}</ul>
      <div class="insp-actions"><button type="button" class="button primary" data-x="go" data-v="home">${e(L('Back to the report', 'Terug naar het rapport'))}</button></div>`;
    return `<p class="insp-sub">${e(L('After signing, the report can no longer be changed. The PDF is kept with the tenancy and shared with the tenant.', 'Na ondertekenen kan het rapport niet meer worden gewijzigd. Het PDF-rapport wordt bij de huur bewaard en met de huurder gedeeld.'))}</p>
      <form id="insp-finish">
      <label class="insp-field"><span>${e(L('Inspector (name)', 'Inspecteur (naam)'))}</span><input name="signature_name" required value="${e(state.me.name || '')}"></label>
      <label class="insp-check"><input type="checkbox" name="present" checked data-sig-toggle> ${e(L('The tenant is present and signs', 'De huurder is aanwezig en tekent'))}</label>
      <div data-sig-wrap><label class="insp-field"><span>${e(L('Name of the person who signs', 'Naam van degene die tekent'))}</span><input name="tenant_name" value="${e(t.name || '')}"></label>
      ${window.KreinSignature ? KreinSignature.html(t.name || '') : ''}</div>
      <p class="form-error" role="alert"></p>
      <div class="insp-actions"><button type="button" class="button" data-x="go" data-v="home">${e(L('Back', 'Terug'))}</button><button type="submit" class="button primary">${e(L('Sign and finish', 'Ondertekenen en afronden'))}</button></div></form>`;
  }
  function bindFinish() {
    const f = document.getElementById('insp-finish');
    if (!f) return;
    const wrap = f.querySelector('[data-sig-wrap]');
    const pad = window.KreinSignature ? KreinSignature.bind(wrap, tenantFor(ed.row.contract_id).name || '', () => {}) : null;
    f.querySelector('[data-sig-toggle]').addEventListener('change', ev => { wrap.hidden = !ev.target.checked; });
    f.addEventListener('submit', async ev => {
      ev.preventDefault();
      const err = f.querySelector('.form-error'), btn = f.querySelector('button[type=submit]');
      const fd = new FormData(f), present = fd.has('present');
      const body = {signature_name: fd.get('signature_name')};
      if (present) {
        if (!pad || !pad.ready()) { err.textContent = L('Ask the tenant to sign first.', 'Laat de huurder eerst tekenen.'); return; }
        const sig = await pad.data();
        body.tenant_name = fd.get('tenant_name'); body.tenant_signature = sig && sig.dataUrl;
      }
      btn.disabled = true;
      try {
        await flush();
        await api(`/api/inspections/${ed.row.id}/finalize`, {method: 'POST', body});
        const d = document.getElementById('insp-ed'); if (d.open) d.close();
        ed = null;
        await refresh();
        toast(L('Inspection finished. The PDF is shared with the tenant.', 'Inspectie afgerond. Het PDF-rapport is met de huurder gedeeld.'));
      } catch (x) { err.textContent = x.message; btn.disabled = false; }
    });
  }

  /* ---------- actions in the editor ---------- */
  async function act(b) {
    const x = b.dataset.x, v = b.dataset.v;
    if (x === 'close') return close();
    if (x === 'preview') { const w = window.open('about:blank', '_blank'); await flush(); if (w) w.location = b.href; else location.href = b.href; return; }
    if (x === 'go') { await flush(); ed.view = v; return draw(); }
    if (x === 'ans') {
      const p = b.dataset.p, was = get(p), now = was === v ? '' : v;
      put(p, now);
      if (b.dataset.room !== undefined) autoFinding(Number(b.dataset.room), b.dataset.check, now);
      changed();
      if (b.dataset.redraw !== undefined || b.dataset.room !== undefined) return keepScroll(draw);
      b.parentElement.querySelectorAll('button').forEach(o => { const on = o.dataset.v === now; o.className = on ? 'on ' + now : ''; o.setAttribute('aria-pressed', on); });
      return;
    }
    if (x === 'cond') { ed.rep.summary.condition = ed.rep.summary.condition === v ? '' : v; changed(); return keepScroll(draw); }
    if (x === 'allyes') { const r = ed.rep.rooms[Number(v)]; for (const c of roomT(r.type).checks) if (!r.checks[c]) r.checks[c] = 'yes'; changed(); return keepScroll(draw); }
    if (x === 'beds') return beds(Number(v));
    if (x === 'addroom') {
      const n = ed.rep.rooms.filter(r => r.type === v).length;
      const r = blankRoom(v, v === 'bedroom' || n ? n + 1 : 0);
      ed.rep.rooms.push(r); changed(); ed.view = 'room:' + r.id; return draw();
    }
    if (x === 'delroom') {
      const r = ed.rep.rooms[Number(v)];
      const used = Object.keys(r.checks).length || r.photos.length || r.findings.length || r.remarks;
      if (used && !confirm(L(`Remove ${r.name} with everything filled in?`, `${r.name} verwijderen met alles wat is ingevuld?`))) return;
      ed.rep.rooms.splice(Number(v), 1); changed(); ed.view = 'rooms'; return draw();
    }
    if (x === 'addfinding') { ed.rep.rooms[Number(v)].findings.push({text: '', action: false, who: '', photos: []}); changed(); return keepScroll(draw); }
    if (x === 'delfinding') { ed.rep.rooms[Number(v)].findings.splice(Number(b.dataset.j), 1); changed(); return keepScroll(draw); }
    if (x === 'addaction') { (ed.rep.summary.actions ||= []).push({text: '', who: ''}); changed(); return keepScroll(draw); }
    if (x === 'delaction') { ed.rep.summary.actions.splice(Number(v), 1); changed(); return keepScroll(draw); }
    if (x === 'unphoto') {
      const id = Number(b.dataset.id);
      await api(`/api/inspections/${ed.row.id}/photos/${id}/remove`, {method: 'POST'});
      put(b.dataset.p, (get(b.dataset.p) || []).filter(i => i !== id));
      changed(); return keepScroll(draw);
    }
  }
  function keepScroll(fn) {
    const sc = document.querySelector('#insp-ed .insp-body'), top = sc ? sc.scrollTop : 0;
    ed.scrollTop = top; fn(); ed.scrollTop = null;
    const n = document.querySelector('#insp-ed .insp-body'); if (n) n.scrollTop = top;
  }
  // "No" on a question opens a defect for it; changing the answer back removes it while it is still empty
  function autoFinding(ri, code, a) {
    const r = ed.rep.rooms[ri];
    const i = r.findings.findIndex(f => f.check === code);
    if (a === 'no' && i < 0) r.findings.push({check: code, text: '', action: false, who: '', photos: []});
    if (a !== 'no' && i >= 0 && !r.findings[i].text && !r.findings[i].photos.length) r.findings.splice(i, 1);
  }
  function beds(n) {
    const list = ed.rep.rooms.filter(r => r.type === 'bedroom');
    if (n > list.length) {
      for (let k = list.length + 1; k <= n; k++) ed.rep.rooms.push(blankRoom('bedroom', k));
    } else {
      const extra = list.slice(n);
      if (extra.some(r => Object.keys(r.checks).length || r.photos.length || r.findings.length || r.remarks) &&
          !confirm(L('Some of these bedrooms are already filled in. Remove them?', 'Een aantal van deze slaapkamers is al ingevuld. Verwijderen?'))) return;
      ed.rep.rooms = ed.rep.rooms.filter(r => !extra.includes(r));
    }
    changed(); keepScroll(draw);
  }

  /* photos: made smaller on the phone first (max. 1600 px), then uploaded one by one */
  async function shrink(file) {
    if (!/^image\/(jpeg|png|webp)$/.test(file.type) || typeof createImageBitmap !== 'function') return file;
    try {
      const bmp = await createImageBitmap(file);
      const s = Math.min(1, 1600 / Math.max(bmp.width, bmp.height));
      const c = document.createElement('canvas');
      c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
      c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
      const blob = await new Promise(r => c.toBlob(r, 'image/jpeg', .82));
      return blob && blob.size < file.size ? new File([blob], 'foto.jpg', {type: 'image/jpeg'}) : file;
    } catch { return file; }
  }
  async function upload(inp) {
    const path = inp.dataset.photo, files = [...inp.files];
    if (!files.length) return;
    const lbl = inp.closest('label'); lbl.classList.add('busy');
    const cur = ed;
    try {
      for (const f of files) {
        const fd = new FormData();
        fd.append('file', await shrink(f));
        const r = await api(`/api/inspections/${cur.row.id}/photos`, {method: 'POST', body: fd});
        if (ed !== cur) return;
        put(path, [...(get(path) || []), r.id]);
        changed();
      }
    } catch (err) { toast(err.message); }
    finally { if (ed === cur) keepScroll(draw); }
  }

  /* ---------- a finished report ---------- */
  function finalView(row, rep) {
    const acts = rep.rooms.flatMap(r => (r.findings || []).filter(f => f.action).map(f => ({room: r.name, text: f.text, who: f.who}))).concat((rep.summary.actions || []).map(a => ({room: '', text: a.text, who: a.who})));
    const canJob = OPS.includes(company().role) && window.kreinWork && kreinWork.newJob;
    const cond = T.condition.find(c => c.code === rep.summary.condition);
    modal(`${kindL(row.kind)} · ${propertyFor(row.contract_id).name || ''}`, `<p class="modal-note">${e(tenantFor(row.contract_id).name)} · ${dateLabel(row.inspected_on)} · ${statusL(row.status)}${row.signature_name ? ' · ' + e(row.signature_name) : ''}</p>
      ${cond ? `<p><strong>${e(L('Overall condition', 'Algemene staat'))}:</strong> ${e(lab(cond))}</p>` : ''}${rep.summary.impression ? `<p class="pre-wrap">${e(rep.summary.impression)}</p>` : ''}
      <h3>${e(L('Action points', 'Actiepunten'))}</h3>
      ${acts.length ? `<ul class="insp-list">${acts.map((a, i) => `<li>${a.room ? `<strong>${e(a.room)}:</strong> ` : ''}${e(a.text)}${a.who ? ` <small>(${e(lab(T.who.find(w => w.code === a.who)))})</small>` : ''}
        ${canJob ? ` <button type="button" class="button small" data-insp="job" data-id="${row.id}" data-i="${i}">${e(L('Make work order', 'Werkorder maken'))}</button>` : ''}</li>`).join('')}</ul>` : `<p class="muted">${e(L('No action points.', 'Geen actiepunten.'))}</p>`}
      <div class="modal-footer">${row.document_id ? `<a class="button primary" href="/api/documents/${row.document_id}/file" target="_blank" rel="noopener">${e(L('Open the PDF report', 'PDF-rapport openen'))}</a>` : ''}</div>`);
    finalView.acts = acts;
  }
  function legacy(i) {
    modal(`${kindL(i.kind)}`, `<p class="modal-note">${e(tenantFor(i.contract_id).name)} · ${dateLabel(i.inspected_on)} · ${statusL(i.status)}</p><p class="pre-wrap">${e(i.findings)}</p>${i.document_id ? `<a class="button" href="/api/documents/${i.document_id}/file">${e(L('View attached report', 'Bijgevoegd rapport bekijken'))}</a>` : ''}<div class="modal-footer">${i.status === 'draft' ? actionBtn(L('Finalize report', 'Rapport afronden'), 'inspection-finalize', i.id, 'primary') : e(`${L('Attested by', 'Ondertekend door')} ${i.signature_name}`)}</div>`);
  }

  document.addEventListener('click', ev => {
    const b = ev.target.closest('[data-insp]');
    if (!b) return;
    ev.preventDefault();
    const a = b.dataset.insp;
    if (a === 'new') safe(() => newInspection());
    else if (a === 'open') {
      const row = byId('inspections', b.dataset.id);
      if (!parse(row) && row.document_id && row.status === 'draft') return legacy(row);   // an old inspection with a report file
      safe(() => open(Number(b.dataset.id)));
    } else if (a === 'job') {
      const row = byId('inspections', b.dataset.id), x = finalView.acts[Number(b.dataset.i)];
      closeModal();
      kreinWork.newJob(contract(row.contract_id).property_id, {title: (x.room ? x.room + ': ' : '') + x.text.slice(0, 150), category: 'General',
        description: `${L('From the inspection of', 'Uit de inspectie van')} ${dateLabel(row.inspected_on)}. ${x.text}`});
    }
  });
})();
