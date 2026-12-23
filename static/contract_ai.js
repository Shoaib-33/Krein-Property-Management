'use strict';
/* "Who is responsible?" in the repair window, for staff (boss, 22 and 23-12-2026): the AI reads the rental contract of that
   tenancy and says whether the tenant or the landlord must fix and pay for it, with the article from the contract. When the
   contract says nothing, it uses the general rules (Besluit kleine herstellingen, Huurcommissie). The answer is only shown
   here, to staff; it is a suggestion to check, never sent to the tenant. Backend: app/contract_ai.py. */
(() => {
  const WHO = {tenant: ['Tenant', 'amber'], landlord: ['Landlord', 'blue'], vve: ['VvE', 'blue'], insurer: ['Insurer', 'blue'], shared: ['Shared', 'gray'], unclear: ['Not clear', 'gray']};
  const staff = () => ['admin', 'manager', 'property', 'landlord'].includes(company().role);
  const lang = () => (window.kreinLang || document.documentElement.lang) === 'nl' ? 'nl' : 'en';

  function result(r) {
    const [label, tone] = WHO[r.who] || WHO.unclear;
    const src = r.basis === 'recorded'
      ? `<p class="cai-src"><strong>${e(kreinT('From what was recorded for this home'))}:</strong> <span>${e(kreinT('see the tab Responsibilities on the page of the home.'))}</span></p>`
      : r.basis === 'contract'
      ? `<p class="cai-src"><strong>${e(kreinT('From the contract'))}:</strong> ${r.article ? `<span>${e(r.article)}</span>` : ''}${r.page ? ` <span>(${e(kreinT('page'))} ${r.page})</span>` : ''}</p>${r.quote ? `<blockquote class="cai-quote" translate="no">${e(r.quote)}</blockquote>` : ''}`
      : `<p class="cai-src"><strong>${e(kreinT('From the general rules'))}:</strong> <span>${e(kreinT(r.contract_found ? 'The contract does not cover this; the law (Besluit kleine herstellingen) and the Huurcommissie rules apply.' : 'No contract PDF was found for this tenancy, so the law (Besluit kleine herstellingen) and the Huurcommissie rules apply.'))}</span></p>`;
    const open = r.document ? `<a class="button small" href="/api/documents/${r.document.id}/file" target="_blank" rel="noopener">${icon('file')}<span>${e(kreinT('Open the contract'))}</span></a>` : '';
    return `<div class="cai-answer"><p><span>${e(kreinT('Responsible'))}:</span> ${badge(label, tone)}</p><p>${e(r.answer)}</p>${src}
      <p class="modal-note">${e(kreinT('A suggestion from the AI: check it in the contract before you tell the tenant.'))}</p>${open}</div>`;
  }

  function panel(r) {
    const q = [r.title, r.description].filter(Boolean).join('. ');
    return `<section class="cai" id="cai"><h3>${e(kreinT('Who is responsible?'))}</h3>
      <p class="modal-note">${e(kreinT('The AI reads the rental contract of this home and says whether the tenant or the landlord must fix and pay for it. Only you see the answer.'))}</p>
      <textarea id="cai-q" rows="3" maxlength="800" aria-label="${e(kreinT('Question'))}">${e(q)}</textarea>
      <div class="actions"><button type="button" class="button small primary" data-cai-ask="${r.contract_id}">${e(kreinT('Ask the AI'))}</button></div>
      <div id="cai-out" aria-live="polite"></div></section>`;
  }

  const baseShow = showRepair;
  showRepair = id => {
    baseShow(id);
    const r = byId('repairs', id), foot = document.querySelector('#modal .modal-body .modal-footer');
    if (!r || !foot || !r.contract_id || !staff()) return;
    foot.insertAdjacentHTML('afterbegin', `<button type="button" class="button small" data-cai-open="${id}">${icon('message')}<span>${e(kreinT('Who is responsible?'))}</span></button>`);
  };

  document.addEventListener('click', async ev => {
    const o = ev.target.closest('[data-cai-open]');
    if (o) {
      const r = byId('repairs', Number(o.dataset.caiOpen)), foot = o.closest('.modal-footer');
      if (!r || !foot) return;
      document.getElementById('cai')?.remove();
      foot.insertAdjacentHTML('beforebegin', panel(r));
      document.getElementById('cai-q')?.focus();
      return;
    }
    const b = ev.target.closest('[data-cai-ask]');
    if (!b || b.disabled) return;
    const out = document.getElementById('cai-out'), q = document.getElementById('cai-q');
    b.disabled = true;
    out.innerHTML = `<p class="modal-note">${e(kreinT('Reading the contract… this can take up to a minute.'))}</p>`;
    try {
      const r = await api(`/api/contracts/${b.dataset.caiAsk}/responsibility`, {method: 'POST', body: {question: q.value, lang: lang()}});
      out.innerHTML = result(r);
    } catch (err) {
      out.innerHTML = `<p class="late-text">${e(err.message || 'Something went wrong.')}</p>`;
    } finally { b.disabled = false; }
  });
})();
