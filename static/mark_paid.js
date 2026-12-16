'use strict';
/* Mark an invoice as paid, and take that back. Only an admin: the payment is recorded at once (app/manual_paid.py).
   Others record a payment with a receipt, which a second person checks. */
window.kreinPaid = (() => {
  const can = () => company().role === 'admin';
  const btn = (id, cents, number) => can() && cents > 0 ? `<button type="button" class="button small primary" data-paid="${Number(id)}" data-cents="${Number(cents)}" data-number="${e(number)}">Mark as paid</button>` : '';
  const undo = p => can() && p.can_undo ? `<button type="button" class="button small" data-paid-undo="${Number(p.id)}" data-cents="${Number(p.amount_cents)}">Take back</button>` : '';
  document.addEventListener('click', ev => {
    const pay = ev.target.closest('[data-paid]'), back = ev.target.closest('[data-paid-undo]');
    if (pay) formModal('Mark as paid', [
      amountField('amount', 'Amount paid (€)', (Number(pay.dataset.cents) / 100).toFixed(2)), dayField('paid_on', 'Date the money was received', today()),
      selectField('method', 'Payment method', ['Bank transfer', 'Mobile payment', 'Cash', 'Other']), ['note', 'Note (optional)', 'text', {required: false}],
      ['receipt_confirmed', 'I checked that this money was received.', 'checkbox', {wide: true}],
    ], data => api(`/api/invoices/${pay.dataset.paid}/paid`, {method: 'POST', body: data}),
    {intro: `<p><strong>${e(pay.dataset.number)}</strong></p><p>The payment is recorded at once and the balance changes with it. If it appears on a bank statement later, it is not counted twice.</p><p>The tenant gets a message that the payment was received (not for an invoice marked as sent without telling the tenant).</p>`, submit: 'Mark as paid', success: 'Payment recorded.'});
    else if (back) formModal('Take payment back', [['note', 'Reason', 'textarea', {wide: true}]],
      data => api(`/api/payments/${back.dataset.paidUndo}/undo`, {method: 'POST', body: data}),
      {intro: `<p><strong>${money(Number(back.dataset.cents))}</strong></p><p>The invoice is open again for this amount. The payment stays visible in the history as taken back.</p>`, submit: 'Take back', success: 'Payment taken back.'});
  });
  return {btn, undo, can};
})();
