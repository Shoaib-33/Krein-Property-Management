'use strict';
/* Settings overview (boss's design, aanpassingen 16-12-2026): eight cards at the top of the Settings page: Company, Users &
   roles, Portal access, Email templates, Automations (three switches), Document templates, Integrations and Notifications.
   Each card leads to the settings that already exist; the panels of the old Settings page stay below the cards and the
   card buttons jump to them. Email templates, Integrations and Notifications show what Krein does today: the email texts,
   the links to other systems and the notification choices cannot be changed per company yet (boss's choice, 22-12-2026). */
(() => {
  if (typeof renderPage !== 'function') return;
  const prev = renderPage;
  renderPage = () => {
    const html = prev();
    return state.page === 'settings' && company().role === 'admin' ? overview(html) : html;
  };

  const ROLES = [
    ['admin', 'Administrator', 'Full access to everything.', 'green'],
    ['manager', 'Manager', 'Homes, tenants, contracts, finances and maintenance.', 'blue'],
    ['property', 'Property manager', 'Homes, tenants, contracts and maintenance.', 'violet'],
    ['finance', 'Financial', 'Invoices, payments, bank and reports.', 'amber'],
    ['inspector', 'Inspector', 'Only the inspections assigned to them.', 'gray'],
    ['landlord', 'Landlord', 'Only their own homes.', 'gray'],
  ];
  // the three switches: each is one kind of automation rule (static/tools.js, app/automation.py); switching on adds the
  // standard rule when there is none yet
  const AUTO = [
    ['invoice_overdue', 'Rent reminder', 'An in-app reminder to the tenant when rent is 3 days late.', 'calendar',
      {name: 'Friendly in-app reminder at 3 days late', trigger: 'invoice_overdue', days: 3, action: 'notify_tenant', title: 'Rent reminder', body: 'Invoice {invoice} still shows {amount} open. Please pay, or send your proof of payment in Krein.', owner: 'Finance team'}],
    ['contract_ending', 'Contract renewal', 'A task 60 days before a contract ends.', 'file',
      {name: 'Plan the move-out 60 days before a lease ends', trigger: 'contract_ending', days: 60, action: 'create_task', title: 'Plan move-out for {tenant} at {property} (ends {date})', body: '', owner: 'Property team'}],
    ['repair_open', 'Maintenance follow-up', 'The team gets a notice when a repair is open for 14 days.', 'wrench',
      {name: 'Flag repairs open for 14 days', trigger: 'repair_open', days: 14, action: 'notify_staff', title: 'Repair still open after {days} days: {invoice}', body: '{tenant} at {property} is still waiting.', owner: 'Property team'}],
  ];
  const EMAILS = [['Invoice', 'with the PDF and how to pay'], ['Payment reminder', 'first and second friendly reminder'], ['Portal invitation', 'for tenants, owners and suppliers'],
    ['Password reset', 'a one-time link'], ['Year-end statement', 'service and utility costs'], ['Deadlines coming up', 'a summary for the team']];

  const go = (label, attrs) => `<button type="button" class="st-go" ${attrs}><span>${e(label)}</span>${icon('arrow')}</button>`;
  const card = (cls, ic, tone, title, sub, body, foot, side = '') => `<section class="st-card ${cls}"><header><span class="kcard-icon ${tone}">${icon(ic)}</span><div><h2>${e(title)}</h2><p>${e(sub)}</p></div>${side}</header>${body}${foot ? `<footer>${foot}</footer>` : ''}</section>`;
  const allowed = p => typeof allowedPage === 'function' && allowedPage(p);
  const nav = p => `data-action="navigate" data-page="${p}"`;

  function overview(html) {
    const c = company(), staff = rows('staff');
    const roles = ROLES.filter(([k], i) => i < 4 || staff.some(s => s.role === k)).map(([k, label, text, tone]) =>
      `<tr><td><span class="st-role ${tone}">${e(label)}</span></td><td>${e(text)}</td><td translate="no">${staff.filter(s => s.role === k).length}</td></tr>`).join('');
    const tenants = rows('tenants').filter(t => !t.archived_at), active = new Set(rows('portal_accounts').filter(a => a.enabled).map(a => a.tenant_id));
    const ownersOn = rows('owner_accounts').filter(a => a.enabled).length, suppliersOn = rows('contractor_accounts').length;
    const rules = rows('automation_rules');
    const switches = AUTO.map(([trigger, title, text, ic]) => {
      const on = rules.some(r => r.trigger === trigger && r.enabled);
      return `<li><span class="st-ic">${icon(ic)}</span><div><strong>${e(title)}</strong><small>${e(text)}</small></div><button type="button" class="st-switch ${on ? 'on' : ''}" role="switch" aria-checked="${on}" aria-label="${e(title)}" data-st-auto="${trigger}"><span></span></button></li>`;
    }).join('');
    const templates = rows('doc_templates').filter(t => !t.archived).length;
    const links = [['Bank statements', 'Import the bank statement to match payments.', 'bank', 'wallet'], ['Mailbox', 'The company mailbox, linked to homes and tenants.', 'mailbox', 'message'],
      ['Reports & export', 'Download the ledger and reports for your accountant.', 'reports', 'chart']].filter(([, , p]) => allowed(p));
    const cards = `<div class="st-grid">
      ${card('st-company', 'building', 'k-green', 'Company', 'Manage your company details, address, contact details, logo and house style.',
        `<dl class="st-facts"><div><dt>Name</dt><dd>${e(c.name || '')}</dd></div><div><dt>KvK number</dt><dd translate="no">${e(c.kvk || '—')}</dd></div><div><dt>Address</dt><dd>${e(c.address || '—')}</dd></div></dl>`,
        go('Manage company details', 'data-action="company-edit"'))}
      ${card('st-users', 'users', 'k-violet', 'Users & roles', 'Manage users, roles and their rights.',
        `<table class="st-roles"><thead><tr><th>Role</th><th>Description</th><th>Users</th></tr></thead><tbody>${roles}</tbody></table>`, '', go('Manage users', 'data-st-go="st-team"'))}
      ${card('st-portal', 'grid', 'k-blue', 'Portal access', 'Set up access to the tenant and owner portal.',
        `<ul class="st-list"><li><span>Tenants with an active portal</span><b translate="no">${tenants.filter(t => active.has(t.id)).length} / ${tenants.length}</b></li><li><span>Owners with an active portal</span><b translate="no">${ownersOn}</b></li><li><span>Suppliers with a login</span><b translate="no">${suppliersOn}</b></li></ul>`,
        go('Manage portal access', 'data-st-go="st-tenants"') + (allowed('access') ? go('Access control', nav('access')) : ''))}
      ${card('st-mail', 'message', 'k-green', 'Email templates', 'The emails Krein sends to tenants, owners and suppliers.',
        `<ul class="st-list">${EMAILS.map(([t, s]) => `<li><span><strong>${e(t)}</strong> <small>${e(s)}</small></span></li>`).join('')}</ul><p class="st-note">These texts are fixed for now, in Dutch and English. Letters and contracts you write yourself under Document templates.</p>`, '')}
      ${card('st-auto', 'clock', 'k-amber', 'Automations', 'Set up automatic actions, such as reminders, notifications and recurring tasks.',
        `<ul class="st-switches">${switches}</ul>`, '', allowed('automation') ? go('Manage automations', nav('automation')) : '')}
      ${card('st-docs', 'file', 'k-violet', 'Document templates', 'Manage templates for contracts, letters and other documents.',
        `<p class="st-big"><b translate="no">${templates}</b> <span>${templates === 1 ? 'template' : 'templates'}</span></p>`, allowed('templates') ? go('Manage templates', nav('templates')) : '')}
      ${card('st-links', 'settings', 'k-blue', 'Integrations', 'Krein works with your bank, mailbox and accountant like this.',
        `<ul class="st-list">${links.map(([t, s, p, ic]) => `<li><button type="button" class="st-link" ${nav(p)}>${icon(ic)}<span><strong>${e(t)}</strong><small>${e(s)}</small></span>${icon('arrow')}</button></li>`).join('')}</ul>`, '')}
      ${card('st-notes', 'bell', 'k-red', 'Notifications', 'How you and your team get notifications.',
        `<p class="st-text">Everyone gets notifications in Krein (the bell at the top): tenant messages, repairs, payments to check and deadlines. Tenants get their invoices and reminders by email.</p><p class="st-note">Choosing per person which notifications they get is not available yet.</p>`,
        go('Open my notifications', 'data-action="notifications"'))}
    </div>`;
    // the old Settings page follows, as "All settings", with anchors for the card buttons
    const marked = html
      .replace(/<section class="panel"><div class="panel-header"><div><h2>Team access<\/h2>/, '<section class="panel" id="st-team"><div class="panel-header"><div><h2>Team access</h2>')
      .replace(/<section class="panel"><div class="panel-header"><div><h2>Tenant access<\/h2>/, '<section class="panel" id="st-tenants"><div class="panel-header"><div><h2>Tenant access</h2>');
    const m = marked.match(/^<div class="page-heading">[\s\S]*?<div class="actions">([\s\S]*?)<\/div><\/div>/);
    const top = heading('Settings', 'Manage the settings of your organisation, users, communication and integrations.', m ? m[1] : '', (c.name || 'SETTINGS').toUpperCase());
    return top + cards + `<h2 class="st-all">All settings</h2>` + (m ? marked.slice(m[0].length) : marked);
  }

  document.addEventListener('click', async ev => {
    const to = ev.target.closest('[data-st-go]');
    if (to) { ev.preventDefault(); document.getElementById(to.dataset.stGo)?.scrollIntoView({behavior: 'smooth', block: 'start'}); return; }
    const sw = ev.target.closest('[data-st-auto]');
    if (!sw || sw.disabled) return;
    ev.preventDefault();
    const trigger = sw.dataset.stAuto, def = AUTO.find(a => a[0] === trigger), mine = rows('automation_rules').filter(r => r.trigger === trigger);
    const on = mine.some(r => r.enabled);
    sw.disabled = true;
    try {
      if (on) { for (const r of mine.filter(x => x.enabled)) await api(`/api/automation-rules/${r.id}/toggle`, {method: 'POST', body: {enabled: false}}); }
      else if (mine.length) await api(`/api/automation-rules/${mine[0].id}/toggle`, {method: 'POST', body: {enabled: true}});
      else await api('/api/automation-rules', {method: 'POST', body: {...def[4], company_id: state.company}});
      await refresh();
      toast(on ? 'Switched off.' : 'Switched on.');
    } catch (err) { toast(err.message); sw.disabled = false; }
  });
})();
