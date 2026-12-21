'use strict';
/* The browser's back and forward arrows walk through the portal (boss, 21-12: back closed the portal).
   Every page, home, tenant and building that is opened becomes a step in the browser history. This is the only file that
   writes those steps: the other files set state.page (or open a home, tenant or building) and call render().
   Back with a pop-up open closes the pop-up and stays on the page; a pop-up with something typed in it stays open.
   Loaded last, so it sees the page after every other file has drawn it. */
(() => {
  if (typeof render !== 'function' || typeof state === 'undefined') return;
  let current = null, restoring = 0;
  const place = () => {
    const p = {krein: 1, company: state.company, page: state.page};
    if (p.page === 'properties' && state.propertyView) p.home = Number(state.propertyView);
    else if (p.page === 'properties' && state.buildingView) p.building = Number(state.buildingView);
    if (p.page === 'tenants' && state.tenantView) p.tenant = Number(state.tenantView);
    return p;
  };
  const KEYS = ['company', 'page', 'home', 'building', 'tenant'];
  const same = (a, b) => !!a && !!b && KEYS.every(k => a[k] === b[k]);
  const url = p => '#' + p.page;

  function record(y) {
    if (restoring || !state.me || !state.page) return;
    const next = place();
    if (!current) {
      history.scrollRestoration = 'manual';   // only in the staff portal: scrollBack does it
      history.replaceState(next, '', url(next));
    } else if (!same(current, next)) {
      history.replaceState({...current, y}, '', url(current));   // where the list was, for coming back to it
      history.pushState(next, '', url(next));
    }
    current = next;
  }
  const baseRender = render;
  render = (...args) => { const y = window.scrollY, out = baseRender(...args); record(y); return out; };
  if (document.querySelector('.sidebar')) record(0);   // a fast reload can draw the page before this file is loaded

  function scrollBack(y) {   // lists load after the page is drawn: try again until the page is long enough
    let n = 0;
    const step = () => { if (!same(current, place())) return; window.scrollTo(0, y); if (y && Math.abs(window.scrollY - y) > 2 && ++n < 15) setTimeout(step, 100); };
    step();
  }

  async function restore(p) {
    const exists = (table, id) => id && byId(table, id).id ? id : null;
    restoring++;
    try {
      if (p.company !== state.company && (state.me.companies || []).some(c => c.id === p.company)) {
        state.company = p.company; state.propertyView = state.buildingView = state.tenantView = null; state.page = p.page;
        try { sessionStorage.setItem('krein_company', p.company); } catch { /* storage unavailable */ }
        await refresh();
      }
      state.page = p.page; state.filter = 'All';
      state.propertyView = null; state.buildingView = exists('buildings', p.building); state.tenantView = null;
      if (exists('properties', p.home)) showProperty(p.home);
      else if (exists('tenants', p.tenant) && window.kreinTenant) window.kreinTenant(p.tenant);
      else render();
    } catch (err) { toast(err.message); } finally { restoring--; }
    current = place();
    history.replaceState({...current, y: p.y || 0}, '', url(current));
    scrollBack(p.y || 0);
  }

  window.addEventListener('popstate', ev => {
    if (!state.me || !current) return;
    const modal = document.getElementById('modal');
    if (modal && modal.open) {
      history.pushState(current, '', url(current));
      if (modal.dataset.typed) toast('Save or cancel this window first.'); else modal.close();
      return;
    }
    const page = location.hash.slice(1);
    if (ev.state && ev.state.krein) restore(ev.state);
    else if (page && allowedPage(page)) restore({company: state.company, page});   // a plain link such as the logo (#overview)
  });
})();
