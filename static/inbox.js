'use strict';
/* Staff helpdesk "Communication" (boss's design, aanpassingen 16-12-2026): one list of everything a tenant writes
   (messages, repairs, requests, complaints) in three panes: folders and filters, the conversations, the open conversation.
   Folders: New (waits for our answer), Waiting for reply (we answered, the tenant is next), Finished (resolved).
   The old separate Inbox page (tenant-messages) opens this same list, so old links and notifications keep working. */
(() => {
  if (typeof renderPage !== 'function' || typeof navGroups === 'undefined') return;
  const prevRender = renderPage;
  const PAGES = ['portal-inbox', 'tenant-messages'];
  const mode = () => 'all';
  const onPage = () => PAGES.includes(state.page);
  const prevRenderAll = render;
  render = (...args) => { if (state.page === 'tenant-messages') state.page = 'portal-inbox'; return prevRenderAll(...args); };
  renderPage = () => onPage() ? inboxView() : prevRender();
  if (typeof paths === 'object' && !paths.pin) paths.pin = 'M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11zM12 12.4a2.4 2.4 0 1 0 0-4.8 2.4 2.4 0 0 0 0 4.8z';
  const opsGroup = navGroups.find(g => g[1].some(n => n[0] === 'portal-inbox'));
  if (opsGroup) {
    const entry = opsGroup[1].find(n => n[0] === 'portal-inbox');
    opsGroup[1].splice(opsGroup[1].indexOf(entry), 1);
    opsGroup[1].unshift(['portal-inbox', 'Conversations', 'message']);
  }
  // The repair board stays under Maintenance (its first page); Tickets is the list of conversations (boss, 14-12).
  const prevAllowed = allowedPage;
  allowedPage = page => PAGES.includes(page) ? ['admin', 'manager', 'property'].includes(company().role) : prevAllowed(page);

  const ui = {selected: null, filter: 'new', type: 'all', q: '', limit: 40, mode: 'all', prio: 'all', sort: 'newest', flag: ''};
  // what this person has opened: a conversation is unread when the tenant wrote after the last time it was opened here
  const seenKey = () => `krein_seen_${state.company}_${(state.me || {}).id}`;
  let seen = null;
  const seenMap = () => { if (!seen) { try { seen = JSON.parse(localStorage.getItem(seenKey()) || '{}'); } catch { seen = {}; } } return seen; };
  const markSeen = it => { const s = seenMap(); s[it.key] = it.last; try { localStorage.setItem(seenKey(), JSON.stringify(s)); } catch { /* storage unavailable */ } };
  const lastFromTenant = it => { const m = it.messages.filter(x => !x.system && !x.mine).pop(); return m ? m.at : null; };
  const isUnread = it => { const at = lastFromTenant(it); return !it.resolved && !!at && !(Date.parse(seenMap()[it.key] || 0) >= Date.parse(at)); };
  const hasFile = it => it.messages.some(m => m.doc);
  const isUrgent = it => ['Emergency', 'Urgent'].includes(it.priority) && !it.resolved;
  const folderOf = it => it.resolved ? 'done' : it.needsReply ? 'new' : 'waiting';
  const FOLDERS = [['new', 'New', 'green'], ['waiting', 'Waiting for reply', 'amber'], ['done', 'Finished', 'gray']];
  const isManager = () => ['admin', 'manager'].includes(company().role);
  // one priority scale for every ticket (repairs store it as their urgency); Routine is shown as Normal
  const PRIO = ['Emergency', 'Urgent', 'Routine', 'Low'];
  const PRIO_LABEL = {Emergency: 'Emergency', Urgent: 'Urgent', Routine: 'Normal', Low: 'Low'};
  const PRIO_WEIGHT = {Emergency: 3, Urgent: 2, Routine: 1, Low: 0};
  const prioTag = p => p === 'Routine' ? '' : `<span class="ib-tag prio-${p.toLowerCase()} ${p === 'Emergency' ? 'bad' : p === 'Urgent' ? 'warn' : ''}">${e(PRIO_LABEL[p])}</span>`;
  const REPAIR_STATUS = ['received', 'triaged', 'planned', 'in progress', 'waiting', 'reopened'];
  const TICKET_TYPES = ['Repair', 'Request', 'Complaint', 'Payment plan', 'Move-out'];
  const typeOf = it => it.type === 'repair' ? 'Repair' : it.type === 'thread' ? 'Message' : ({'Complaint': 'Complaint', 'Payment plan': 'Payment plan', 'Termination notice': 'Move-out'}[it.kind] || 'Request');
  const number = it => ({thread: 'MSG', request: 'REQ', repair: 'REP'}[it.type]) + '-' + it.id;
  const DEFAULT_SLA = {Emergency: [4, 2], Urgent: [48, 14], Routine: [120, 42]};
  const slaHours = u => { const p = rows('sla_policies').find(x => x.urgency === u); return p ? p.response_hours : (DEFAULT_SLA[u] || DEFAULT_SLA.Routine)[0]; };
  function repairSla(r) {
    const dueAt = Date.parse(r.response_due_at || '') || (Date.parse(r.created_at) + slaHours(r.urgency) * 36e5);
    const late = !r.responded_at && Date.now() > dueAt;
    const overdue = !['done', 'closed', 'requested'].includes(r.status) && Date.parse(r.due_date + 'T23:59:59') < Date.now();   // a request has no resolve-by date yet
    return {late, overdue};
  }
  const draftKey = k => `krein_draft_${state.company}_${k}`;
  const readDraft = k => { try { return sessionStorage.getItem(draftKey(k)) || ''; } catch { return ''; } };
  const saveDraft = (k, v) => { try { v ? sessionStorage.setItem(draftKey(k), v) : sessionStorage.removeItem(draftKey(k)); } catch { /* storage unavailable */ } };
  const isTyping = () => document.activeElement?.matches?.('input,textarea,select');

  const ago = iso => {
    const ms = Date.now() - Date.parse(iso || '');
    if (!isFinite(ms)) return '';
    const m = Math.round(ms / 6e4);
    if (m < 1) return 'now';
    if (m < 60) return `${m}m`;
    const h = Math.round(m / 60);
    if (h < 24) return `${h}h`;
    const d = Math.round(h / 24);
    return d < 14 ? `${d}d` : dateLabel(iso);
  };
  const clock = iso => new Intl.DateTimeFormat('en-GB', {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'}).format(new Date(iso));
  const staffName = id => (rows('staff').find(s => s.id === id) || {}).name || '';
  const tenantUser = tenantId => (rows('portal_accounts').find(a => a.tenant_id === tenantId) || {}).user_id;
  // the logins of everyone renting the home (main tenant and co-tenants): their messages are the tenant side, never "You"
  const homeUsers = contractId => new Set([tenantFor(contractId).id, ...rows('co_tenants').filter(x => x.contract_id === contractId && !x.removed_at).map(x => x.tenant_id)].map(tenantUser).filter(u => u !== undefined));
  const writer = (contractId, userId) => { const t = byId('tenants', (rows('portal_accounts').find(a => a.user_id === userId) || {}).tenant_id); return t.id ? t : tenantFor(contractId); };
  const firstName = n => String(n || '').split(' ')[0];

  function buildItems() {
    const msgs = rows('portal_messages').slice().sort((a, b) => a.id - b.id);
    const reqs = rows('requests');
    const inbox = true, tickets = true;
    const answered = new Map(reqs.filter(r => r.response).map(r => [`${r.contract_id}|Response: ${r.subject}`, r]));
    const hidden = new Map();  // the reply a manager gave to a request lives inside that request, so a tenant answer to it must too
    const threads = new Map();
    for (const m of msgs) {
      if (!m.thread_id && answered.has(`${m.contract_id}|${m.subject}`)) { hidden.set(m.id, answered.get(`${m.contract_id}|${m.subject}`)); continue; }
      const id = m.thread_id || m.id;
      if (!threads.has(id)) threads.set(id, []);
      threads.get(id).push(m);
    }
    const items = [];
    const followUps = new Map();
    for (const [id, list] of threads) {
      if (hidden.has(id)) { const r = hidden.get(id); followUps.set(r.id, (followUps.get(r.id) || []).concat(list)); continue; }
      if (!inbox) continue;
      const root = list[0], home = homeUsers(root.contract_id), tenant = writer(root.contract_id, list.find(m => home.has(m.sender_id))?.sender_id), last = list[list.length - 1];
      const st = rows('thread_states').find(t => t.thread_id === id);
      items.push({key: `t:${id}`, type: 'thread', id, contract_id: root.contract_id, subject: String(root.subject).replace(/^Response:\s*/i, ''), tenant, last: last.created_at,
        messages: list.map(m => ({mine: !home.has(m.sender_id), name: m.sender_name, body: m.body, at: m.created_at, doc: m.document_id})),
        needsReply: home.has(last.sender_id) && !(st && st.status === 'resolved'), resolved: !!(st && st.status === 'resolved'), assignee: st ? st.assignee_id : null, priority: (st && st.priority) || 'Routine'});
    }
    for (const r of tickets ? reqs : []) {
      const tenant = tenantFor(r.contract_id);
      const msgsR = [{mine: false, name: tenant.name, body: `${r.kind}${r.requested_date ? ` (requested date ${dateLabel(r.requested_date)})` : ''}\n${r.body}`, at: r.created_at, doc: r.video_document_id || null}];
      const home = homeUsers(r.contract_id);
      // every answer the team gave is kept as its own message; the single r.response field only holds the latest one
      const answers = [...hidden].filter(([, rq]) => rq.id === r.id).map(([id]) => msgs.find(m => m.id === id)).filter(Boolean);
      const talk = answers.concat(followUps.get(r.id) || []).sort((x, y) => x.id - y.id);
      if (!talk.length && r.response) msgsR.push({mine: true, name: 'Property team', body: r.response, at: r.responded_at || r.created_at});
      for (const m of talk) msgsR.push({mine: !home.has(m.sender_id), name: m.sender_name, body: m.body, at: m.created_at, doc: m.document_id});
      const lastTalk = talk[talk.length - 1];
      const tenantLast = !!lastTalk && home.has(lastTalk.sender_id) && Date.parse(lastTalk.created_at) > Date.parse(r.responded_at || r.created_at);
      items.push({priority: r.priority || 'Routine', key: `r:${r.id}`, type: 'request', id: r.id, contract_id: r.contract_id, subject: r.subject, kind: r.kind, tenant, last: lastTalk && Date.parse(lastTalk.created_at) > Date.parse(r.responded_at || 0) ? lastTalk.created_at : r.responded_at || r.created_at, messages: msgsR, needsReply: r.status === 'open' || tenantLast, resolved: ['resolved', 'declined'].includes(r.status) && !tenantLast, status: r.status});
    }
    for (const r of tickets ? rows('repairs') : []) {
      const tenant = tenantFor(r.contract_id), home = homeUsers(r.contract_id);
      const updates = rows('repair_updates').filter(u => u.repair_id === r.id && !String(u.message).startsWith('Tenant reported: ')).slice().sort((a, b) => a.id - b.id);
      const log = [{mine: false, name: tenant.name, body: r.description, at: r.created_at, doc: null}];
      for (const u of updates) {
        const fromTenant = home.has(u.user_id);
        const isStatus = String(u.message).startsWith('Status: ') || String(u.message).startsWith('Priority: ');
        const staff = staffName(u.user_id);
        log.push({mine: !fromTenant, name: fromTenant ? writer(r.contract_id, u.user_id).name : (staff || (String(u.message).startsWith('Contractor update') ? 'Contractor' : 'Property team')), body: u.message, at: u.created_at, doc: u.document_id, system: isStatus, internal: !u.tenant_visible});
      }
      const lastTalk = log.filter(m => !m.system).pop();
      const done = ['done', 'closed'].includes(r.status);
      const sla = repairSla(r);
      items.push({key: `p:${r.id}`, type: 'repair', id: r.id, contract_id: r.contract_id, subject: r.title, kind: r.category, tenant, last: log[log.length - 1].at, messages: log, urgency: r.urgency, priority: r.urgency || 'Routine', status: r.status, repair: r, sla,
        needsReply: !done && !lastTalk.mine, resolved: done});
    }
    const rank = it => (it.needsReply ? 8 : 0) + (it.sla && (it.sla.late || it.sla.overdue) ? 4 : 0) + PRIO_WEIGHT[it.priority] ;
    const newest = (a, b) => Date.parse(b.last) - Date.parse(a.last);
    const order = {attention: (a, b) => (rank(b) - rank(a)) || newest(a, b), priority: (a, b) => (PRIO_WEIGHT[b.priority] - PRIO_WEIGHT[a.priority]) || (b.needsReply - a.needsReply) || newest(a, b),
                   newest, oldest: (a, b) => -newest(a, b)}[ui.sort] || newest;
    return items.sort(order);
  }

  // folder (New / Waiting for reply / Finished / all) plus the left-hand filters: type, unread, with attachment, urgent
  const matches = (it, f) => (ui.prio === 'all' || it.priority === ui.prio) && (ui.type === 'all' || typeOf(it) === ui.type)
    && (f === 'all' || folderOf(it) === f)
    && (!ui.flag || (ui.flag === 'unread' && isUnread(it)) || (ui.flag === 'file' && hasFile(it)) || (ui.flag === 'urgent' && isUrgent(it)));
  const initialsOf = n => initials(n || '?');
  const tr = t => (window.kreinT ? window.kreinT(t) : t);
  const pill = it => { const [k, l, tone] = FOLDERS.find(f => f[0] === folderOf(it)); return `<span class="tl-pay ${tone} cm-pill" data-f="${k}">${e(l)}</span>`; };
  const homeLine = it => { const p = propertyFor(it.contract_id); return [p.address || p.name, p.city].filter(Boolean).join(', '); };

  function listHtml(items) {
    const filtered = items.filter(it => matches(it, ui.filter));
    // Draw 40 at a time so a long history stays fast; a search shows every match.
    const shown = ui.q.trim() ? filtered : filtered.slice(0, ui.limit);
    const more = shown.length < filtered.length ? `<li class="ib-more"><button type="button" class="button small" data-in="more">Show ${Math.min(40, filtered.length - shown.length)} more <span>(${filtered.length - shown.length} older)</span></button></li>` : '';
    return filtered.length ? shown.map(it => {
      const lastMsg = it.messages.filter(m => !m.system).pop() || it.messages[it.messages.length - 1];   // priority/status notes are not a message
      const late = it.sla && (it.sla.late || it.sla.overdue) && !it.resolved;
      return `<li><button type="button" class="ib-item cm-item ${ui.selected === it.key ? 'active' : ''} ${isUnread(it) ? 'unread' : ''}" data-in="select" data-key="${it.key}" data-search="${e((it.tenant.name || '') + ' ' + it.subject + ' ' + homeLine(it) + ' ' + number(it) + ' ' + lastMsg.body).toLowerCase()}">
        <span class="avatar">${e(initialsOf(it.tenant.name))}</span>
        <span class="ib-main"><span class="ib-top"><strong class="cm-title">${e(it.subject)}</strong>${pill(it)}</span>
          <span class="cm-addr">${icon('pin')}<span>${e(homeLine(it))}</span></span>
          <span class="cm-who"><span>${e(it.tenant.name || 'Unknown')} <span class="muted">(<span>Tenant</span>)</span></span><time>${e(ago(it.last))}</time></span>
          <span class="ib-tags"><span class="ib-tag type-${e(typeOf(it).replace(/\W/g, '').toLowerCase())}">${e(typeOf(it))}</span>${!it.resolved ? prioTag(it.priority) : ''}${late ? '<span class="ib-tag bad">Past the deadline</span>' : ''}${hasFile(it) ? `<span class="ib-tag" title="With attachment">${icon('file')}</span>` : ''}${it.assignee ? `<span class="ib-tag">${e(initialsOf(staffName(it.assignee)))}</span>` : ''}</span></span></button></li>`;
    }).join('') + more : `<li class="ib-none">${ui.filter === 'new' && !ui.flag ? 'Nothing new. Everyone has an answer.' : 'No conversations here.'}</li>`;
  }

  function contextHtml(it) {
    const c = contract(it.contract_id), p = propertyFor(it.contract_id), t = it.tenant, r = rentFor(it.contract_id);
    const due = rows('invoices').filter(i => i.contract_id === it.contract_id && i.released_at).reduce((s, i) => s + Math.max(0, balance(i)), 0);
    const repairs = rows('repairs').filter(x => x.contract_id === it.contract_id && !['done', 'closed'].includes(x.status));
    return `<aside class="ib-context"><h4>Tenant</h4><p><strong>${e(t.name)}</strong><br><small>${e(t.email || '')}${t.phone ? '<br>' + e(t.phone) : ''}</small></p>
      <h4>Home</h4><p>${e(p.name || '')}<br><small>${e(p.address || '')}, ${e(p.city || '')}</small></p>
      <h4>Rent</h4><p>${r.basic_cents != null ? money((r.basic_cents || 0) + (r.service_cents || 0)) + ' / month' : '—'}<br>${due ? `<span class="ib-tag warn">${money(due)} open</span>` : '<span class="ib-tag ok">Paid up</span>'}</p>
      <h4>Open repairs</h4>${repairs.length ? `<ul>${repairs.slice(0, 3).map(x => `<li>${e(x.title)} <small>${e(x.status)}</small></li>`).join('')}</ul>` : '<p><small>None</small></p>'}
      ${it.type === 'repair' ? `<h4>Ticket</h4><p><small>Reported ${e(dateLabel(it.repair.reported_on))}<br>Resolve by ${e(dateLabel(it.repair.due_date))}<br>${it.repair.assigned_to ? 'Assigned: ' + e(it.repair.assigned_to) : 'Not assigned'}</small></p>` : ''}
      <h4>Tenancy</h4><p><small>${e(dateLabel(c.start_date))} → ${c.end_date ? e(dateLabel(c.end_date)) : 'open-ended'}</small></p></aside>`;
  }

  const prioPicker = it => `<label class="ib-prio"><span>Priority</span><select data-in-priority aria-label="Priority" title="${e(tr('Priority'))}">${PRIO.map(p => `<option value="${p}" ${p === it.priority ? 'selected' : ''}>${PRIO_LABEL[p]}</option>`).join('')}</select></label>`;
  function headActions(it, staff) {
    return prioPicker(it) + headActionsBase(it, staff);
  }
  function headActionsBase(it, staff) {
    if (it.type === 'thread') {
      return `<select data-in-assign aria-label="Assign to"><option value="">Unassigned</option>${staff.map(s => `<option value="${s.id}" ${s.id === it.assignee ? 'selected' : ''}>${e(s.name)}</option>`).join('')}</select>${button(it.resolved ? 'Reopen' : 'Mark resolved', 'noop', 'data-in="toggle-resolved"', it.resolved ? '' : 'primary')}`;
    }
    if (it.type === 'repair') {
      const r = it.repair, closed = it.resolved;
      if (r.status === 'requested') return `${it.sla.late ? '<span class="ib-tag bad">First response late</span>' : ''}<span class="ib-tag">Repair request: waiting for your review</span>${button('Decline', 'noop', 'data-in="repair-decline"', '')}${button('Approve', 'noop', 'data-in="repair-approve"', 'primary')}`;
      if (r.review === 'declined') return `${badge('Declined', 'gray')}<span class="ib-tag">${e(r.review_note || '')}</span>`;
      const RB = window.kreinRepairBoard;   // the same five steps as the repair board
      const sel = closed || r.status === 'requested' ? '' : RB ? `<select data-in-repair-status aria-label="Repair status">${RB.COLS.map(([k, label]) => `<option value="${k}" ${k === RB.colOf(r) ? 'selected' : ''}>${e(label)}</option>`).join('')}</select>`
        : `<select data-in-repair-status aria-label="Repair status">${REPAIR_STATUS.map(v => `<option ${v === r.status ? 'selected' : ''}>${v}</option>`).join('')}</select>`;
      return `${it.sla.late ? '<span class="ib-tag bad">First response late</span>' : ''}${it.sla.overdue ? '<span class="ib-tag bad">Resolve-by passed</span>' : ''}${sel}${closed ? badge(r.status) + button('Reopen', 'noop', 'data-in="repair-reopen"', '') : (rows('work_orders').some(w => w.repair_id === r.id && !['completed', 'closed', 'cancelled'].includes(w.status)) ? `<span class="ib-tag ok">${e((byId('contractors', (rows('work_orders').find(w => w.repair_id === r.id && !['completed', 'closed', 'cancelled'].includes(w.status)) || {}).contractor_id) || {}).name || 'Contractor')} assigned</span>` : button('Assign contractor', 'noop', 'data-in="repair-assign"', '')) + button('Mark resolved…', 'noop', 'data-in="repair-complete"', 'primary')}`;
    }
    // request / complaint: talk in the thread, then close it with Mark resolved
    return `${badge(it.status)}${isManager() ? (it.resolved ? button('Reopen', 'noop', 'data-in="request-state" data-status="open"', '') : (it.status === 'in progress' ? '' : button('Start work', 'noop', 'data-in="request-state" data-status="in progress"', '')) + button('Decline', 'noop', 'data-in="request-state" data-status="declined"', '') + button('Mark resolved', 'noop', 'data-in="request-state" data-status="resolved"', 'primary')) : ''}`;
  }

  function detailHtml(it) {
    if (!it) return `<div class="ib-empty"><div class="ib-empty-art">${icon('message')}</div><h3>Select a conversation</h3><p>Pick a conversation on the left, or press <kbd>j</kbd> / <kbd>k</kbd> to move through them.</p></div>`;
    const staff = rows('staff').filter(s => ['admin', 'manager', 'property', 'finance'].includes(s.role));
    const canned = rows('canned_replies');
    const bubbles = it.messages.map(m => m.system ? `<div class="ib-system">${e(m.body.replace(/^Status: /, 'Status changed to '))} · ${e(clock(m.at))}</div>` : `<div class="ib-row ${m.mine ? 'mine' : 'theirs'}"><span class="ib-av" aria-hidden="true">${e(initials(m.mine ? (m.name || company().name || 'P') : (m.name || '?')))}</span><div class="ib-bubble ${m.internal ? 'internal' : ''}"><div class="ib-meta"><strong>${e(m.mine ? (m.name || 'You') : m.name)}${m.internal ? ' · internal note' : ''}</strong><time>${e(clock(m.at))}</time></div><p>${e(m.body)}</p>${m.doc ? `<a href="/api/documents/${m.doc}/file" target="_blank" rel="noopener">${icon('file')} Attachment</a>` : ''}</div></div>`).join('');
    const status = it.type === 'request'
      ? `<select id="ib-status" aria-label="Request status">${[['in progress', 'Keep in progress'], ['resolved', 'Send and resolve'], ['declined', 'Send and decline']].map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select>` : '';
    const p = propertyFor(it.contract_id), internal = it.type === 'repair' && ui.note;
    const acts = `<button type="button" class="button small primary" data-in="focus-reply" title="${e(tr('Send reply'))}">${icon('message')}<span class="cm-lab">Send reply</span></button>`
      + (it.tenant.id ? `<button type="button" class="button small" data-tenant="${it.tenant.id}" title="${e(tr('Tenant file'))}">${icon('folder')}<span class="cm-lab">Tenant file</span></button>` : '')
      + (isManager() || company().role === 'property' ? `<button type="button" class="button small" data-action="form" data-kind="tasks" data-preset-contract="${it.contract_id}" title="${e(tr('Create task'))}">${icon('check')}<span class="cm-lab">Create task</span></button>` : '')
      + (p.id ? `<button type="button" class="button small" data-action="property-detail" data-id="${p.id}" title="${e(tr('Open home'))}">${icon('home')}<span class="cm-lab">Open home</span></button>` : '');
    return `<div class="ib-head cm-head"><button type="button" class="icon-button ib-back" data-in="back" aria-label="Back to list">${icon('arrow')}</button><div class="ib-title"><h2>${e(it.subject)}</h2><small class="cm-addr">${icon('pin')}<span>${e(homeLine(it))}</span> · <span>${e(it.tenant.name || '')}</span></small></div>${pill(it)}<em class="ib-num" translate="no">${e(number(it))}</em></div>
      <div class="cm-acts">${acts}<span class="ib-spacer"></span><div class="ib-head-actions">${headActions(it, staff)}</div></div>
      <div class="ib-body"><div class="ib-chat"><div class="ib-thread" id="ib-thread">${bubbles}</div>
        <form id="ib-form" class="ib-composer ${internal ? 'cm-internal' : ''}" data-key="${it.key}">
          <div class="cm-tabs" role="tablist"><button type="button" role="tab" class="cm-tab ${internal ? '' : 'on'}" data-in="note" data-key="">Answer</button>${it.type === 'repair' ? `<button type="button" role="tab" class="cm-tab ${internal ? 'on' : ''}" data-in="note" data-key="1">Internal note</button>` : ''}</div>
          <div class="ib-quick" aria-label="Quick replies">${canned.length ? canned.map(c => `<button type="button" class="ib-chip" data-in="quick" data-id="${c.id}" title="${e(c.body)}">${e(c.title)}</button>`).join('') + '<button type="button" class="ib-chip ghost" data-in="manage-replies">Manage</button>' : '<button type="button" class="ib-chip ghost" data-in="starter-replies">+ Add starter quick replies</button>'}</div>
          <textarea id="ib-body" rows="3" maxlength="5000" placeholder="${e(tr(internal ? 'Only your team sees this note… (Ctrl+Enter to save)' : 'Write a reply… (Ctrl+Enter to send)'))}" required>${e(readDraft(it.key))}</textarea>
          <div class="ib-actions">${it.type === 'repair' ? `<input type="checkbox" id="ib-visible" hidden ${internal ? '' : 'checked'}>` : ''}<label class="ib-attach ${it.type === 'request' ? 'hidden' : ''}">${icon('upload')} Attach<input type="file" id="ib-file" accept="application/pdf,image/png,image/jpeg,image/webp" hidden></label><span id="ib-filename" class="ib-filename"></span>
            <span class="ib-spacer"></span><button type="button" class="button small" data-in="save-reply">Save as quick reply</button>${status}<button class="button primary" type="submit" ${it.type === 'request' && !isManager() ? 'disabled title="A manager must respond to requests"' : ''}>${internal ? 'Save note' : 'Send reply'}</button></div>
          <p class="form-error" id="ib-error" role="alert"></p></form></div>${contextHtml(it)}</div>`;
  }

  const scopedOf = items => items.filter(i => (ui.type === 'all' || typeOf(i) === ui.type) && (ui.prio === 'all' || i.priority === ui.prio));
  const newCount = items => scopedOf(items).filter(i => folderOf(i) === 'new').length;
  const newBadge = n => n ? `<span class="tl-pay green"><span translate="no">${n}</span> <span>new</span></span>` : '';
  function sideHtml(items) {
    const scoped = scopedOf(items);
    const nFolder = k => scoped.filter(i => folderOf(i) === k).length;
    const types = ['Message', ...TICKET_TYPES].map(t => [t, items.filter(i => typeOf(i) === t && !i.resolved).length]).filter(([t, n]) => n || ui.type === t);
    const flags = [['unread', 'Unread', items.filter(isUnread).length, 'bell'], ['file', 'With attachment', items.filter(hasFile).length, 'file'], ['urgent', 'Urgent', items.filter(isUrgent).length, 'info']];
    return `<aside class="cm-side"><nav class="cm-folders">${FOLDERS.map(([k, l, tone]) => `<button type="button" class="cm-folder ${ui.filter === k ? 'on' : ''}" data-in="filter" data-key="${k}"><span class="cm-dot ${tone}"></span><span>${l}</span><b translate="no">${nFolder(k)}</b></button>`).join('')}<button type="button" class="cm-folder ${ui.filter === 'all' ? 'on' : ''}" data-in="filter" data-key="all"><span class="cm-dot"></span><span>All</span><b translate="no">${scoped.length}</b></button></nav>
      <h4>Filters</h4><nav class="cm-filters"><button type="button" class="cm-folder ${ui.type === 'all' ? 'on' : ''}" data-in="type" data-key="all">${icon('message')}<span>All conversations</span></button>${types.map(([t, n]) => `<button type="button" class="cm-folder ${ui.type === t ? 'on' : ''}" data-in="type" data-key="${e(t)}">${icon(t === 'Repair' ? 'wrench' : t === 'Message' ? 'message' : 'clipboard')}<span>${e(t)}</span><b translate="no">${n}</b></button>`).join('')}</nav>
      <nav class="cm-filters cm-flags">${flags.map(([k, l, n, ic]) => `<button type="button" class="cm-folder ${ui.flag === k ? 'on' : ''}" data-in="flag" data-key="${k}">${icon(ic)}<span>${l}</span><b translate="no">${n}</b></button>`).join('')}</nav></aside>`;
  }

  function inboxView() {
    const items = buildItems();
    if (ui.selected && !items.some(i => i.key === ui.selected)) ui.selected = null;
    const sel = items.find(i => i.key === ui.selected);
    const side = sideHtml(items), newN = newCount(items);
    const list = `<section class="inbox-list"><div class="ib-tools"><div class="cm-listhead"><h3>Conversations</h3><span id="cm-newn">${newBadge(newN)}</span></div>
        <label class="ib-search">${icon('search')}<input type="search" id="ib-search" placeholder="Search tenant, address or message" value="${e(ui.q)}" autocomplete="off"></label>
        <div class="ib-order"><select data-in-prio-filter aria-label="Filter by priority"><option value="all">All priorities</option>${PRIO.map(p => `<option value="${p}" ${ui.prio === p ? 'selected' : ''}>${PRIO_LABEL[p]} (${items.filter(i => i.priority === p && !i.resolved).length})</option>`).join('')}</select>
          <select data-in-sort aria-label="Sort conversations">${[['newest', 'Recent'], ['attention', 'Needs attention first'], ['priority', 'Highest priority first'], ['oldest', 'Oldest first']].map(([v, l]) => `<option value="${v}" ${ui.sort === v ? 'selected' : ''}>${l}</option>`).join('')}</select></div></div>
        <ul class="ib-items" id="ib-items">${listHtml(items)}</ul></section>`;
    const top = heading('Communication', 'Manage all communication with your tenants in one place: messages, repairs, requests and complaints.',
      button('Log a repair', 'form', 'data-kind="repairs"', '') + button('New message', 'staff-message-new', '', 'primary'), 'COMMUNICATION');
    return top + `<div class="inbox cm-inbox ${sel ? 'has-sel' : ''}" id="inbox-root">${side}${list}<section class="inbox-detail" id="ib-detail">${detailHtml(sel)}</section></div>`;
  }

  function redraw() {
    const root = document.getElementById('inbox-root');
    if (!root) return render();
    const items = buildItems();
    const sel = items.find(i => i.key === ui.selected);
    root.classList.toggle('has-sel', !!sel);
    document.getElementById('ib-items').innerHTML = listHtml(items);
    document.getElementById('ib-detail').innerHTML = detailHtml(sel);
    const side = root.querySelector('.cm-side'); if (side) side.outerHTML = sideHtml(items);
    const nn = document.getElementById('cm-newn'); if (nn) nn.innerHTML = newBadge(newCount(items));
    applySearch();
    const th = document.getElementById('ib-thread'); if (th) th.scrollTop = th.scrollHeight;
  }
  function applySearch() {
    const q = ui.q.toLowerCase().split(/\s+/).filter(Boolean);
    document.querySelectorAll('#ib-items .ib-item').forEach(b => { b.parentElement.hidden = !q.every(w => b.dataset.search.includes(w)); });
  }
  const current = () => buildItems().find(i => i.key === ui.selected);

  async function send(form) {
    const it = current(); if (!it) return;
    const body = $('#ib-body').value.trim(), err = $('#ib-error'), btn = form.querySelector('button[type=submit]');
    err.textContent = ''; btn.disabled = true;
    try {
      if (it.type === 'request') {
        await api(`/api/requests/${it.id}/respond`, {method: 'POST', body: {response: body, status: $('#ib-status').value}});
      } else if (it.type === 'repair') {
        let document_id;
        const file = $('#ib-file').files[0];
        if (file) {
          const fd = new FormData(); fd.append('company_id', state.company); fd.append('kind', 'Repair evidence'); fd.append('contract_id', it.contract_id); fd.append('file', file);
          document_id = (await api('/api/documents', {method: 'POST', body: fd})).id;
        }
        await api(`/api/repairs/${it.id}/update`, {method: 'POST', body: {message: body, tenant_visible: $('#ib-visible').checked, ...(document_id ? {document_id} : {})}});
      } else {
        let document_id;
        const file = $('#ib-file').files[0];
        if (file) {
          const fd = new FormData(); fd.append('company_id', state.company); fd.append('kind', 'Message attachment'); fd.append('contract_id', it.contract_id); fd.append('file', file);
          document_id = (await api('/api/documents', {method: 'POST', body: fd})).id;
        }
        await api('/api/portal/messages', {method: 'POST', body: {contract_id: it.contract_id, thread_id: it.id, body, ...(document_id ? {document_id} : {})}});
      }
      saveDraft(it.key, '');
      state.data = await api(`/api/data?company_id=${state.company}`);
      redraw(); toast('Reply sent.');
      refreshBadgeSoon();
    } catch (ex) { err.textContent = ex.message; btn.disabled = false; }
  }
  const refreshBadgeSoon = () => setTimeout(() => { if (typeof pollMessageBadge === 'function') pollMessageBadge(); }, 500);

  async function setState(it, patch) {
    await api(`/api/threads/${it.id}/state`, {method: 'POST', body: {status: it.resolved ? 'resolved' : 'open', assignee_id: it.assignee || null, ...patch}});
    state.data = await api(`/api/data?company_id=${state.company}`);
    redraw();
  }

  const handlers = {
    select: el => { ui.selected = el.dataset.key; const it = current(); if (it) markSeen(it); redraw(); if (it) { const unread = rows('notifications').filter(n => PAGES.includes(n.target) && !n.is_read); unread.forEach(n => api(`/api/notifications/${n.id}/read`, {method: 'POST', body: {}}).catch(() => {})); } },
    back: () => { ui.selected = null; redraw(); },
    more: () => { ui.limit += 40; redraw(); },
    filter: el => { ui.filter = el.dataset.key; ui.limit = 40; render(); },
    type: el => { ui.type = el.dataset.key; ui.limit = 40; render(); },
    flag: el => { ui.flag = ui.flag === el.dataset.key ? '' : el.dataset.key; if (ui.flag) ui.filter = 'all'; ui.limit = 40; render(); },
    note: el => { ui.note = !!el.dataset.key; redraw(); $('#ib-body')?.focus(); },
    'focus-reply': () => { if (ui.note) { ui.note = false; redraw(); } $('#ib-body')?.focus(); },
    'repair-assign': () => assignWork(current().id),
    'repair-approve': () => showRepairReview(current().id, 'approve'),
    'repair-decline': () => showRepairReview(current().id, 'decline'),
    'repair-complete': () => showRepairStatus(current().id, 'done'),
    'repair-reopen': () => api(`/api/repairs/${current().id}/status`, {method: 'POST', body: {status: 'reopened'}}).then(() => api(`/api/data?company_id=${state.company}`)).then(d => { state.data = d; redraw(); toast('Ticket reopened.'); }),
    'toggle-resolved': () => { const it = current(); return setState(it, {status: it.resolved ? 'open' : 'resolved'}).then(() => toast(it.resolved ? 'Conversation reopened.' : 'Marked resolved. The tenant was notified.')); },
    'request-state': el => {
      const it = current(), status = el.dataset.status;
      return api(`/api/requests/${it.id}/status`, {method: 'POST', body: {status}}).then(() => api(`/api/data?company_id=${state.company}`)).then(d => { state.data = d; redraw(); toast(status === 'resolved' ? 'Ticket resolved. The tenant was notified.' : status === 'open' ? 'Ticket reopened.' : status === 'declined' ? 'Ticket declined. The tenant was notified.' : 'Ticket marked in progress.'); });
    },
    quick: el => {
      const reply = rows('canned_replies').find(c => c.id === Number(el.dataset.id)), it = current(); if (!reply || !it) return;
      const text = reply.body.replace(/\{tenant\}/g, firstName(it.tenant.name)).replace(/\{property\}/g, propertyFor(it.contract_id).name || 'your home');
      const ta = $('#ib-body'); ta.value = ta.value.trim() ? ta.value.trimEnd() + '\n\n' + text : text; ta.dispatchEvent(new Event('input')); ta.focus();
    },
    'starter-replies': () => api('/api/canned-replies/starters', {method: 'POST', body: {company_id: state.company}}).then(() => api(`/api/data?company_id=${state.company}`)).then(d => { state.data = d; redraw(); toast('Quick replies added. {tenant} and {property} are filled in automatically.'); }),
    'save-reply': () => {
      const text = $('#ib-body').value.trim();
      if (!text) return toast('Write the reply first, then save it.');
      formModal('Save as quick reply', [['title', 'Title', 'text'], ['body', 'Text', 'textarea', {value: text, wide: true}]], d => api('/api/canned-replies', {method: 'POST', body: {...d, company_id: state.company}}), {submit: 'Save quick reply', intro: 'Use {tenant} for the first name and {property} for the home.'});
    },
    'manage-replies': () => {
      modal('Quick replies', `<ul class="ib-manage">${rows('canned_replies').map(c => `<li><div><strong>${e(c.title)}</strong><small>${e(c.body)}</small></div><button class="button small" data-in="delete-reply" data-id="${c.id}">Delete</button></li>`).join('')}</ul>`);
    },
    'delete-reply': el => api(`/api/canned-replies/${el.dataset.id}`, {method: 'DELETE'}).then(() => api(`/api/data?company_id=${state.company}`)).then(d => { state.data = d; closeModal(); redraw(); toast('Quick reply deleted.'); }),
  };
  document.addEventListener('click', ev => {
    const el = ev.target.closest('[data-in]');
    if (!el || !onPage() || !handlers[el.dataset.in]) return;
    ev.preventDefault(); ev.stopPropagation();
    Promise.resolve(handlers[el.dataset.in](el)).catch(err => toast(err.message));
  }, true);
  document.addEventListener('input', ev => {
    if (!onPage()) return;
    if (ev.target.id === 'ib-search') { const had = ui.q.trim(); ui.q = ev.target.value; if (!!had !== !!ui.q.trim()) redraw(); else applySearch(); }
    if (ev.target.id === 'ib-body') saveDraft(ui.selected, ev.target.value);
  });
  document.addEventListener('change', ev => {
    if (!onPage()) return;
    if (ev.target.id === 'ib-file') $('#ib-filename').textContent = ev.target.files[0] ? ev.target.files[0].name : '';
    if (ev.target.matches('[data-in-repair-status]') && window.kreinRepairBoard) { const it = current(), to = ev.target.value; Promise.resolve(window.kreinRepairBoard.move(it.id, to)).catch(err => toast(err.message)); if (['tenant', 'contractor', 'done'].includes(to)) redraw(); return; }
    if (ev.target.matches('[data-in-repair-status]')) { const it = current(); api(`/api/repairs/${it.id}/status`, {method: 'POST', body: {status: ev.target.value}}).then(() => api(`/api/data?company_id=${state.company}`)).then(d => { state.data = d; redraw(); toast('Status updated. The tenant was notified.'); }).catch(err => { toast(err.message); redraw(); }); }
    if (ev.target.matches('[data-in-prio-filter]')) { ui.prio = ev.target.value; ui.limit = 40; redraw(); return; }
    if (ev.target.matches('[data-in-sort]')) { ui.sort = ev.target.value; redraw(); return; }
    if (ev.target.matches('[data-in-priority]')) {
      const it = current(), to = ev.target.value, kind = it.type;
      const ask = to !== it.priority && (PRIO_WEIGHT[to] < PRIO_WEIGHT[it.priority]) ? prompt(`Lower the priority to ${PRIO_LABEL[to]}. Reason (optional, the tenant sees it for a repair):`, '') : '';
      if (ask === null) { ev.target.value = it.priority; return; }
      api(`/api/tickets/${kind}/${it.id}/priority`, {method: 'POST', body: {priority: to, reason: ask || ''}}).then(() => api(`/api/data?company_id=${state.company}`))
        .then(d => { state.data = d; redraw(); toast(`Priority set to ${PRIO_LABEL[to]}.${kind === 'thread' ? '' : ' The tenant was notified.'}`); }).catch(err => { ev.target.value = it.priority; toast(err.message); });
      return;
    }
    if (ev.target.matches('[data-in-assign]')) { const it = current(); setState(it, {assignee_id: ev.target.value ? Number(ev.target.value) : null}).then(() => toast(ev.target.value ? 'Assigned.' : 'Unassigned.')).catch(err => toast(err.message)); }
  });
  document.addEventListener('submit', ev => { if (ev.target.id === 'ib-form') { ev.preventDefault(); send(ev.target); } });
  document.addEventListener('keydown', ev => {
    if (!onPage()) return;
    if (ev.target.id === 'ib-body' && (ev.ctrlKey || ev.metaKey) && ev.key === 'Enter') { ev.preventDefault(); $('#ib-form').requestSubmit(); return; }
    if (isTyping() || ev.ctrlKey || ev.metaKey || ev.altKey || document.querySelector('dialog[open]')) return;
    if (ev.key === 'j' || ev.key === 'k') {
      const keys = [...document.querySelectorAll('#ib-items .ib-item')].filter(b => !b.parentElement.hidden).map(b => b.dataset.key);
      if (!keys.length) return;
      const i = keys.indexOf(ui.selected);
      ui.selected = keys[Math.max(0, Math.min(keys.length - 1, i + (ev.key === 'j' ? 1 : -1)))] || keys[0];
      redraw(); document.querySelector('.ib-item.active')?.scrollIntoView({block: 'nearest'});
    }
  });
  // Scroll the open conversation to the newest message after each full render.
  const fit = () => { const r = document.getElementById('inbox-root'); if (!r) return; const top = r.getBoundingClientRect().top + window.scrollY; r.style.height = Math.max(560, window.innerHeight - top - 16) + 'px'; };
  window.addEventListener('resize', () => { if (onPage()) fit(); });
  new MutationObserver(() => { fit(); const th = document.getElementById('ib-thread'); if (th && !th.dataset.scrolled) { th.dataset.scrolled = '1'; th.scrollTop = th.scrollHeight; } }).observe(document.getElementById('app'), {childList: true, subtree: true});
})();
