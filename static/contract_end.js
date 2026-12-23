'use strict';
/* Record the end of a contract. Invoices that run past the end date are listed first; an admin credits them (and removes
   drafts that were never sent) in the same step, others are told what to do (app/contract_end.py). */
function endContract(id) {
  let shown = null;   // the list the admin saw, for the date that was filled in
  const what = i => i.action === 'remove' ? badge(i.whole ? 'Draft, is removed' : 'Draft, made again up to the end date', 'gray')
    : i.action === 'credit' ? badge(i.whole ? 'Is credited' : 'Days after the end date are credited', 'amber') : i.action === 'settle' ? badge('Already paid, settle with the deposit', 'blue') : badge('Payment received', 'red');
  const submit = () => document.querySelector('#record-form button[type="submit"]');
  const error = t => { const x = document.querySelector('#record-form .form-error'); if (x) x.textContent = t ? kreinT(t) : ''; };
  const clear = () => { shown = null; document.querySelector('#end-invoices')?.remove(); const b = submit(); if (b) b.textContent = kreinT('Record termination'); };
  let turn = 0;   // only the answer for the last chosen date counts
  // the list appears as soon as the date is chosen, so the button is pressed once
  const look = async date => {
    const mine = ++turn; clear();
    const r = await api(`/api/contracts/${id}/end-check?end_date=${encodeURIComponent(date)}`);
    const field = document.querySelector('#record-form #f-end_date');
    if (mine !== turn || !field || field.value !== date) return;
    const work = r.items.some(i => !['settle', 'remove'].includes(i.action)), no = r.stop || (work && !r.can_credit ? 'These invoices must be credited first. Ask an admin to end the contract, or propose a credit note under Invoices.' : '');
    shown = {date, total: r.total_cents, work, no};
    if (!r.items.length) return;
    const box = document.createElement('div'); box.id = 'end-invoices'; box.className = 'end-invoices';
    box.innerHTML = `<h3>Invoices after the end date</h3><ul>${r.items.map(i => `<li><div><strong>${e(i.number)}</strong>${what(i)}</div><b>${money(i.cents || i.over_cents)}</b></li>`).join('')}</ul>
      ${no ? `<p class="late-text">${e(no)}</p>` : work ? '<p>You do not have to credit anything yourself: the button below does this and ends the contract.</p>' : '<p>Drafts that were never sent are removed when you end the contract.</p>'}`;
    document.querySelector('#record-form .form-error').before(box);
    if (work && !no) submit().textContent = kreinT('Credit and end contract');
  };
  formModal('Record tenancy termination', [dayField('end_date', 'Agreed end date', addDays(today(), 30)), ['reason', 'Reason / supporting agreement', 'textarea', {wide: true}]], async data => {
    if (!shown || shown.date !== data.end_date) {
      await look(data.end_date);
      if (shown && shown.work && !shown.no) throw new Error('Check the list above, then press the button again.');
    }
    if (shown && shown.no) throw new Error(shown.no);
    await api(`/api/contracts/${id}/end`, {method: 'POST', body: {...data, ...(shown && shown.work ? {credit_invoices: true, credit_total: shown.total} : {})}});
  }, {intro: 'Creates move-out and deposit review tasks. This records an agreed termination; it does not send a legal notice.', submit: 'Record termination'});
  const date = document.querySelector('#f-end_date'), start = () => { error(''); clear(); turn++; if (/^20\d\d-/.test(date.value)) look(date.value).catch(() => {}); };   // a failed check is tried again by the button
  if (date) { date.addEventListener('change', start); start(); }
}
