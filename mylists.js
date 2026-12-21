// Your own playlists (myplaylists.py, /api/my-playlists), shared by the Library Manager's list, its ⋯ menus and the
// Cue Editor: myLists.get() reads them (a few seconds' copy), myLists.change(body) makes one change, and
// myLists.menu(files) is the "Add to playlist ▸" line for a song's ⋯ (songmenu.js: its playlists, then New playlist…).
// Every change fires a 'mylists' event on window with the new lists.
(function () {
  let lists = null, got = 0, asking = null;
  const tell = () => dispatchEvent(new CustomEvent('mylists', { detail: lists }));
  async function get(force) {
    if (!force && lists && Date.now() - got < 5000) return lists;
    if (asking) return asking;
    asking = fetch('/api/my-playlists').then(r => { if (!r.ok) throw new Error("Your playlists didn't load. Try again."); return r.json(); })
      .then(j => { lists = j.lists || []; got = Date.now(); myLists.busy = j.busy || []; myLists.problem = j.problem || ''; tell(); return lists; })
      .finally(() => { asking = null; });
    return asking;
  }
  async function change(body) {
    const r = await fetch('/api/my-playlists', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "That didn't go through. Try again.");
    if (j.lists) { lists = j.lists; got = Date.now(); tell(); }
    return j;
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
  window.myLists = { get, change, pick, menu, busy: [], get now() { return lists; } };
})();
