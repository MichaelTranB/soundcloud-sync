// Your own playlists (myplaylists.py, /api/my-playlists), shared by the Library Manager's list, its ⋯ menus and the
// Cue Editor: myLists.get() reads them (a few seconds' copy), myLists.change(body) makes one change, and
// myLists.menu(files) is the "Add to playlist ▸" line for a song's ⋯ (songmenu.js: its playlists, then New playlist…).
// Every change fires a 'mylists' event on window with the new lists.
(function () {
  let lists = null, got = 0, asking = null, v;
  const tell = () => dispatchEvent(new CustomEvent('mylists', { detail: lists }));
  async function get(force) {
    if (!force && lists && Date.now() - got < 5000) return lists;
    if (asking) return asking;
    asking = fetch('/api/my-playlists').then(r => { if (!r.ok) throw new Error("Your playlists didn't load. Try again."); return r.json(); })
      .then(j => { lists = j.lists || []; got = Date.now(); v = j.v; myLists.folders = j.folders || []; myLists.busy = j.busy || []; myLists.problem = j.problem || ''; tell(); return lists; })
      .finally(() => { asking = null; });
    return asking;
  }
  // A reorder, a move, a rename or a Smartlist's rules says the version of the lists it was made on (oneflight.py).
  // Changed on another screen since: the newer lists come in, and yours goes on again by itself when the part it
  // changes is as you saw it; else it's kept (myLists.held, an error with held) until reload() puts it on the newer
  // lists. Rules are made on the lists their editor opened on (`on`: myLists.seen() then) and never go on newer
  // rules unseen: turned away (an error with stale), its editor opens the newer ones (smartlists.js).
  const part = (all, b) => { const p = (all || []).find(p => p.id === b.id) || {};
    return JSON.stringify(b.op === 'order' ? (all || []).map(p => p.id) : b.op === 'rename' ? p.name
      : b.op === 'rules' ? p.rules || null : (p.items || []).map(i => i.key)); };
  async function change(body, again, on) {
    const at = on || { v, lists }, mine = ['order', 'move', 'rename', 'rules'].includes(body.op), saw = mine && part(at.lists, body);
    const r = await fetch('/api/my-playlists', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(mine && at.v != null ? { ...body, v: at.v } : body) });
    const j = await r.json().catch(() => ({}));
    if (r.status === 409 && j.stale && !again) {
      const now = await get(true).catch(() => null);
      if (now && part(now, body) === saw) return change(body, true);
      if (body.op === 'rules') throw Object.assign(new Error('Changed on another screen.'), { stale: true });
      myLists.held = body; tell();
      throw Object.assign(new Error('Changed on another screen.'), { held: true });
    }
    if (!r.ok) throw new Error(j.error || "That didn't go through. Try again.");
    if (j.v != null) v = j.v;
    if (j.lists) { lists = j.lists; got = Date.now(); if (j.folders) myLists.folders = j.folders; tell(); }
    return j;
  }
  async function reload() {
    const b = myLists.held; if (!b) return null;
    myLists.held = null;
    try { await get(true); return await change(b, true); } catch (e) { myLists.held = b; tell(); throw e; }
  }
  const songs = n => n === 1 ? '1 song' : n + ' songs';
  // the playlists to put `files` in, and a new one; `done(line)` is told what happened
  function pick(files, done) {
    const say = done || (() => {});
    return get().then(lists => lists.filter(p => !p.smart)).then(all => [  // (a Smartlist fills itself from its rules)
      ...all.map(p => ({ label: p.name, hint: songs(p.n), run: () => change({ op: 'add', id: p.id, keys: files })
        .then(j => say(j.n ? (files.length > 1 ? songs(j.n) + ' added to ' : 'Added to ') + p.name + '.' : 'Already in ' + p.name + '.')) })),
      all.length ? '-' : null,
      { label: 'New playlist…', yes: 'Make', form: [{ name: 'name', label: 'Name', value: '' }],
        run: v => change({ op: 'create', name: v.name, keys: files }).then(j => say((files.length > 1 ? songs(files.length) + ' in ' : 'In ') + j.name + '.')) },
    ]);
  }
  const menu = (files, done) => ({ label: 'Add to playlist ▸', sub: () => pick(files, done) });
  // "Folder ▸" for a playlist's ⋯: the folder it is in on the decks, none, or a new one
  const folder = p => ({ label: 'Folder ▸', sub: () => [
    ...myLists.folders.map(f => ({ label: (p.folder === f.id ? '✓ ' : '') + f.name, run: () => change({ op: 'putIn', id: p.id, folder: f.id }) })),
    p.folder ? { label: 'No folder', run: () => change({ op: 'putIn', id: p.id, folder: '' }) } : null,
    myLists.folders.length ? '-' : null,
    { label: 'New folder…', yes: 'Make', form: [{ name: 'name', label: 'Name', value: '' }], run: v => change({ op: 'folder', name: v.name, ids: [p.id] }) },
  ] });
  window.myLists = { get, change, reload, pick, menu, folder, folders: [], busy: [], held: null, get now() { return lists; }, seen: () => ({ v, lists }) };
  if (window.addEventListener) addEventListener('beforeunload', e => { if (myLists.held) { e.preventDefault(); e.returnValue = ''; } });
})();
