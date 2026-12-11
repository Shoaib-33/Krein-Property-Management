'use strict';
/* Document folders (app/doc_folders.py): on the Documents page and on a home's Documents tab the office makes its own
   folders with a name ("Water damage Bethelstraat") and puts files in them. The folders are tiles above the list;
   a click opens one and shows only its files. Files go in when uploading, with "Folder" on a file, by ticking several
   files, or by dragging a file onto a folder. Deleting a folder keeps the files. Wraps window.kreinDocs.list. */
(() => {
  const DK = window.kreinDocs;
  if (!DK || typeof renderPage !== 'function') return;
  const canUse = () => ['admin', 'manager', 'property', 'finance'].includes(company().role);
  const views = {};   // per list: the open folder and the ticked files
  const homeLabel = pid => { const p = byId('properties', pid); return p && p.id ? (p.address || p.name) : ''; };
  const folders = () => rows('document_folders');

  // the folders that belong to a list: every folder on the Documents page; on a home, its own folders and the
  // company-wide folders that hold files of this home
  function foldersFor(id, docs) {
    if (id === 'all') return folders();
    const pid = Number(id.slice(5)), used = new Set(docs.map(d => d.folder_id).filter(Boolean));
    return folders().filter(f => f.property_id === pid || (!f.property_id && used.has(f.id)));
  }
  // the choices in an upload form: with a home, its own folders and the company-wide ones
  const options = pid => folders().filter(f => pid ? (!f.property_id || f.property_id === pid) : true)
    .map(f => [f.id, f.property_id && !pid ? `${f.name} · ${homeLabel(f.property_id)}` : f.name]);

  const baseList = DK.list;
  DK.list = (id, docs, heads, columns, emptyMsg) => {
    if (!canUse() || !(id === 'all' || /^home-\d+$/.test(id))) return baseList(id, docs, heads, columns, emptyMsg);
    const v = views[id] ||= {open: null, picked: new Set()};
    const list = foldersFor(id, docs);
    if (v.open && !list.some(f => f.id === v.open)) v.open = null;
    const count = fid => docs.filter(d => d.folder_id === fid).length;
    const pid = id === 'all' ? null : Number(id.slice(5));
    const known = new Set(list.map(f => f.id));
    const shown = v.open ? docs.filter(d => d.folder_id === v.open) : docs.filter(d => !d.folder_id || !known.has(d.folder_id));
    v.picked = new Set([...v.picked].filter(x => shown.some(d => d.id === x)));
    const open = v.open && list.find(f => f.id === v.open);

    const bar = open
      ? `<div class="df-open"><button type="button" class="button small" data-df="back" data-view="${id}">← All folders</button>
          <h3>${icon('folder')}<span>${e(open.name)}</span></h3><span class="muted df-count">Files: ${count(open.id)}</span>
          <span class="df-acts"><button type="button" class="button small primary" data-df="upload" data-view="${id}" data-id="${open.id}">${icon('plus')}Upload here</button>
          <button type="button" class="button small" data-df="rename" data-view="${id}" data-id="${open.id}">Rename</button>
          <button type="button" class="button small danger" data-df="delete" data-view="${id}" data-id="${open.id}">Delete folder</button></span></div>`
      : `<div class="df-tiles">${list.map(f => `<button type="button" class="df-tile" data-df="open" data-view="${id}" data-id="${f.id}" data-df-drop="${f.id}">
            ${icon('folder')}<span class="df-name">${e(f.name)}</span><small>Files: ${count(f.id)}</small>${f.property_id && id === 'all' ? `<small class="df-home">${e(homeLabel(f.property_id))}</small>` : ''}</button>`).join('')}
          <button type="button" class="df-tile df-new" data-df="new" data-view="${id}">${icon('plus')}<span class="df-name">New folder</span><small>For one subject</small></button></div>`
        + (list.length ? '<p class="df-loose">Files not in a folder</p>' : '');
    const picked = v.picked.size ? `<div class="df-picked"><strong>Selected: ${v.picked.size}</strong><button type="button" class="button small primary" data-df="move" data-view="${id}">Move to folder</button><button type="button" class="button small" data-df="clear" data-view="${id}">Clear</button></div>` : '';
    const cols = d => {
      const c = columns(d), last = c.length - 1;
      c[last] = String(c[last]).replace(/<\/div>\s*$/, `<button type="button" class="button small" data-df="move-one" data-view="${id}" data-id="${d.id}" title="Put this file in a folder">${icon('folder')}Folder</button></div>`);
      return [`<input type="checkbox" class="df-check" data-df-pick="${d.id}" data-view="${id}" aria-label="Select file ${e(d.name)}"${v.picked.has(d.id) ? ' checked' : ''}><span class="df-grip" draggable="true" data-df-drag="${d.id}" title="Drag onto a folder">⋮⋮</span>`, ...c];
    };
    return `<div class="df" data-df-view="${id}">${bar}${picked}</div>` + baseList(id, shown, ['', ...heads], cols, open ? 'This folder is empty. Upload a file here, or move files into it with Folder.' : emptyMsg);
  };

  const viewPid = id => id === 'all' ? null : Number(id.slice(5));
  async function done(id, msg) {
    await refresh();
    if (id !== 'all' && window.kreinPropertyReload) window.kreinPropertyReload(); else render();
    if (msg) toast(msg);
  }
  const fail = err => toast(err.message);
  function move(id, ids) {
    const pid = viewPid(id), opts = options(pid);
    if (!opts.length) { toast('Make a folder first with New folder.'); return; }
    formModal(ids.length === 1 ? 'Put the file in a folder' : `Move ${ids.length} files to a folder`, [selectField('folder_id', 'Folder', [['', 'No folder (back to the list)'], ...opts], {required: false, wide: true})],
      data => api('/api/documents/move-to-folder', {method: 'POST', body: {company_id: state.company, document_ids: ids, folder_id: data.folder_id ? Number(data.folder_id) : null}})
        .then(() => { if (views[id]) views[id].picked.clear(); if (id !== 'all' && window.kreinPropertyReload) window.kreinPropertyReload(); }),
      {submit: 'Move', success: ids.length === 1 ? 'File moved.' : 'Files moved.'});
  }

  document.addEventListener('click', ev => {
    const el = ev.target.closest('[data-df]');
    if (!el) return;
    const id = el.dataset.view, v = views[id], act = el.dataset.df, fid = Number(el.dataset.id);
    if (!v) return;
    ev.preventDefault();
    if (act === 'open') { v.open = fid; v.picked.clear(); render(); }
    else if (act === 'back') { v.open = null; v.picked.clear(); render(); }
    else if (act === 'clear') { v.picked.clear(); render(); }
    else if (act === 'move') move(id, [...v.picked]);
    else if (act === 'move-one') move(id, [fid]);
    else if (act === 'new') {
      const pid = viewPid(id), homes = rows('properties').filter(p => !p.archived_at).sort((a, b) => String(a.address || a.name).localeCompare(String(b.address || b.name)));
      formModal('New folder', [['name', 'Name or subject', 'text', {wide: true, placeholder: 'For example: Water damage Bethelstraat'}],
        ...(pid ? [] : [selectField('property_id', 'For one home (optional)', [['', 'The whole company'], ...homes.map(p => [p.id, [p.address || p.name, p.city].filter(Boolean).join(', ')])], {required: false, wide: true})])],
      data => api('/api/document-folders', {method: 'POST', body: {company_id: state.company, name: data.name, property_id: pid || (data.property_id ? Number(data.property_id) : null)}})
        .then(() => { if (pid && window.kreinPropertyReload) window.kreinPropertyReload(); }),
      {intro: pid ? 'A folder for this home. Put the files of one subject in it, for example photos, quotes and invoices of one repair.' : 'Put the files of one subject together, for example photos, quotes, invoices and letters about one repair.', submit: 'Make folder', success: 'Folder made.'});
    } else if (act === 'rename') {
      const f = byId('document_folders', fid);
      formModal('Rename folder', [['name', 'Name or subject', 'text', {wide: true, value: f.name}]],
        data => api(`/api/document-folders/${fid}`, {method: 'POST', body: {name: data.name}}), {submit: 'Save', success: 'Folder renamed.'});
    } else if (act === 'delete') {
      const f = byId('document_folders', fid);
      const T = window.kreinT || (x => x);
      if (!confirm(T('Delete the folder "{0}"? The files in it are not deleted: they go back to the list.').replace('{0}', f.name))) return;
      api(`/api/document-folders/${fid}`, {method: 'DELETE'}).then(() => { v.open = null; return done(id, 'Folder deleted. Its files are back in the list.'); }).catch(fail);
    } else if (act === 'upload') {
      const pid = viewPid(id);
      if (pid) {
        const b = document.createElement('button'); b.hidden = true; b.dataset.pf = 'upload'; b.dataset.folder = String(fid);
        document.getElementById('main').append(b); b.click(); b.remove();
      } else uploadDocument({folder: fid});
    }
  });
  document.addEventListener('change', ev => {
    const c = ev.target.closest && ev.target.closest('[data-df-pick]');
    if (!c) return;
    const v = views[c.dataset.view]; if (!v) return;
    const n = Number(c.dataset.dfPick);
    if (c.checked) v.picked.add(n); else v.picked.delete(n);
    render();
  });

  // drag a file (its grip) onto a folder tile
  let dragged = null;
  document.addEventListener('dragstart', ev => {
    const g = ev.target.closest && ev.target.closest('[data-df-drag]');
    if (!g) return;
    dragged = {doc: Number(g.dataset.dfDrag), view: g.closest('[data-docs-body]')?.dataset.docsBody};
    ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', String(dragged.doc));
  });
  document.addEventListener('dragover', ev => {
    const t = dragged && ev.target.closest && ev.target.closest('[data-df-drop]');
    if (!t) return;
    ev.preventDefault(); t.classList.add('df-over');
  });
  document.addEventListener('dragleave', ev => { const t = ev.target.closest && ev.target.closest('[data-df-drop]'); if (t) t.classList.remove('df-over'); });
  document.addEventListener('drop', ev => {
    const t = dragged && ev.target.closest && ev.target.closest('[data-df-drop]');
    if (!t) return;
    ev.preventDefault(); t.classList.remove('df-over');
    const {doc} = dragged, id = t.dataset.view; dragged = null;
    api('/api/documents/move-to-folder', {method: 'POST', body: {company_id: state.company, document_ids: [doc], folder_id: Number(t.dataset.dfDrop)}})
      .then(() => done(id, 'File moved.')).catch(fail);
  });
  document.addEventListener('dragend', () => { dragged = null; });

  window.kreinFolders = {options};
})();
