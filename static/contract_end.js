'use strict';
/* Record the end of a contract. Invoices that run past the end date are listed first; an admin credits them (and removes
   drafts that were never sent) in the same step, others are told what to do (app/contract_end.py). */
function endContract(id) {
  let shown = null;   // the list the admin saw, for the date that was filled in
  const what = i => i.action === 'remove' ? badge(i.whole ? 'Draft, is removed' : 'Draft, made again up to the end date', 'gray')
    : i.action === 'credit' ? badge(i.whole ? 'Is credited' : 'Days after the end date are credited', 'amber') : i.action === 'settle' ? badge('Already paid, settle with the deposit', 'blue') : badge('Payment received', 'red');
  const submit = () => document.querySelector('#record-form button[type="submit"]');
  const clear = () => { shown = null; document.querySelector('#end-invoices')?.remove(); const b = submit(); if (b) b.textContent = kreinT('Record termination'); };
  formModal('Record tenancy termination', [dayField('end_date', 'Agreed end date', addDays(today(), 30)), ['reason', 'Reason / supporting agreement', 'textarea', {wide: true}]], async data => {
    if (!shown || shown.date !== data.end_date) {
      clear();
      const r = await api(`/api/contracts/${id}/end-check?end_date=${encodeURIComponent(data.end_date)}`);
      if (r.items.length) {
        const box = document.createElement('div'); box.id = 'end-invoices'; box.className = 'end-invoices';
        box.innerHTML = `<h3>Invoices after the end date</h3><ul>${r.items.map(i => `<li><div><strong>${e(i.number)}</strong>${what(i)}</div><b>${money(i.cents || i.over_cents)}</b></li>`).join('')}</ul>`;
        document.querySelector('#record-form .form-error').before(box);
        if (r.stop) throw new Error(r.stop);
        const work = r.items.some(i => i.action !== 'settle');
        if (work && !r.can_credit) throw new Error('These invoices must be credited first. Ask an admin to end the contract, or propose a credit note under Invoices.');
        shown = {date: data.end_date, total: r.total_cents, work};
        submit().textContent = kreinT(work ? 'Credit and end contract' : 'Record termination');
        throw new Error('Check the list above, then press the button again.');
      }
    }
    await api(`/api/contracts/${id}/end`, {method: 'POST', body: {...data, ...(shown && shown.work ? {credit_invoices: true, credit_total: shown.total} : {})}});
  }, {intro: 'Creates move-out and deposit review tasks. This records an agreed termination; it does not send a legal notice.', submit: 'Record termination'});
  document.querySelector('#f-end_date')?.addEventListener('change', () => { clear(); document.querySelector('#record-form .form-error').textContent = ''; });
}
