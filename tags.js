// Your own tags (tags.py, /api/tags): groups like Mood, Set and Venue with tags in them, on songs. Shared by the
// Library Manager (the Tags bar, the song rows, a song's ⋯, the ticked songs) and the Cue Editor's ⋯.
//   crateTags.set(v)         the tags the app sent (S.tags)
//   crateTags.match(song)    the filter picked in the bar: tags in one group OR, groups AND (Lexicon's way)
//   crateTags.chips(song)    small chips for a song's row
//   crateTags.menu(files)    the "Tags ▸" line for a ⋯ (songmenu.js); pick(files) its list
//   crateTags.bar(box, songs, redraw)  the Tags bar: pick tags to filter, make, rename, delete
//   crateTags.hook({songs, fix})  where the page keeps its songs (file -> key); fix(error): a button for a refusal
// Every change fires a 'cratetags' event on window with the new tags.
(function () {
  const css = `
  .tgBar { display: flex; flex-direction: column; gap: 0.45rem; }
  .tgRow { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .tgRow .tgName { color: var(--dim); font-size: 0.8rem; font-weight: 600; min-width: 4.2rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 9rem; }
  .tgRow .pills { gap: 0.4rem; }
  .tgRow .pills button { padding: 0.3rem 0.75rem; font-size: 0.85rem; }
  .tgRow .pills button.dots { padding: 0.15rem 0.5rem; border-color: transparent; font-size: 1.05rem; }
  .tgRow input.tgIn { width: 9rem; padding: 0.3rem 0.7rem; font-size: 0.85rem; border-radius: 999px; }
  .tgBad { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; color: var(--bad); font-size: 0.9rem; }
  .gs .g.tg { background: transparent; color: var(--dim); font-weight: 500; font-size: 0.78rem; padding: 0.1rem 0.5rem; }
  `;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  let data = { groups: [], songs: {}, problem: '' }, hooks = { songs: () => [] }, adding = '';
  let on = new Set();
  try { on = new Set(JSON.parse(localStorage.getItem('crate-tags-on') || '[]')); } catch (e) { /* a private window */ }
  const keep = () => { try { localStorage.setItem('crate-tags-on', JSON.stringify([...on])); } catch (e) { /* fine */ } };
  const tell = () => dispatchEvent(new CustomEvent('cratetags', { detail: data }));
  const mk = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); kids.forEach(k => k && e.append(k)); return e; };
  const songsWord = n => n === 1 ? '1 song' : n + ' songs';

  function set(v) {
    if (!v || !Array.isArray(v.groups)) return;
    data = { groups: v.groups, songs: v.songs || {}, problem: v.problem || '' };
    const ids = new Set(data.groups.flatMap(g => g.tags.map(t => t.id)));
    let gone = false;
    for (const i of [...on]) if (!ids.has(i)) { on.delete(i); gone = true; }
    if (gone) keep();
  }
  const groupOf = id => data.groups.find(g => g.tags.some(t => t.id === id));
  const nfc = k => String(k || '').normalize('NFC');  // (keys are kept as NFC: tags.py)
  const idsOf = song => (song && data.songs[nfc(song.key)]) || [];

  function match(song) {
    if (!on.size) return true;
    const by = new Map();
    for (const id of on) { const g = groupOf(id); if (g) { if (!by.has(g.id)) by.set(g.id, new Set()); by.get(g.id).add(id); } }
    const have = new Set(idsOf(song));
    for (const want of by.values()) if (![...want].some(i => have.has(i))) return false;
    return true;
  }
  const names = song => idsOf(song).map(id => { const g = groupOf(id); const t = g && g.tags.find(x => x.id === id); return t ? [g.name, t.name] : null; }).filter(Boolean);
  function chips(song) {
    const n = names(song);
    if (!n.length) return [];
    const all = n.map(([g, t]) => g + ': ' + t).join(', ');
    const out = n.slice(0, 3).map(([, t]) => mk('span', { className: 'g tg', textContent: t, title: all }));
    if (n.length > 3) out.push(mk('span', { className: 'g tg', textContent: '+' + (n.length - 3), title: all }));
    return out;
  }

  async function change(body) {
    const r = await fetch('/api/tags', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || "That didn't go through. Try again."); throw hooks.fix ? hooks.fix(e) : e; }
    if (j.tags) { set(j.tags); tell(); }
    return j;
  }
  // a new tag (and its group, when that is new too), on `files` when given
  async function make(group, name, files) {
    group = (group || '').trim(); name = (name || '').trim();
    if (!name) throw new Error('Type a tag.');
    const g = data.groups.find(x => x.id === group || x.name.toLowerCase() === group.toLowerCase());
    let gid = g && g.id;
    if (!gid) { if (!group) throw new Error('Type a group.'); gid = (await change({ op: 'group', name: group })).made; }
    return change({ op: 'tag', group: gid, name, ...(files && files.length ? { files } : {}) });
  }

  // the tags to put on (or take off) `files`: ✓ where every one of them has it
  function pick(files, done) {
    const say = done || (() => {});
    if (data.problem) return Promise.resolve([{ note: data.problem }]);
    const by = new Map((hooks.songs() || []).map(s => [nfc(s.file), nfc(s.key)]));
    const keys = files.map(f => by.get(nfc(f))).filter(Boolean);
    const has = id => keys.length && keys.every(k => (data.songs[k] || []).includes(id));
    const out = [];
    for (const g of data.groups) {
      if (!g.tags.length) continue;
      out.push({ note: g.name });
      for (const t of g.tags) {
        const yes = has(t.id);
        out.push({ label: (yes ? '✓ ' : '') + t.name, hint: yes ? 'Take it off' : '',
          run: () => change({ op: 'put', files, [yes ? 'remove' : 'add']: [t.id] }).then(j => say(j.say)) });
      }
    }
    if (out.length) out.push('-');
    out.push({ label: 'New tag…', yes: 'Make', form: [{ name: 'group', label: 'Group', value: (data.groups[0] || {}).name || 'Mood' }, { name: 'name', label: 'Tag', value: '' }],
      run: v => make(v.group, v.name, files).then(j => say(j.say)) });
    return Promise.resolve(out);
  }
  const menu = (files, done) => ({ label: 'Tags ▸', sub: () => pick(files, done) });

  // ---- the Tags bar (Library Manager) ----
  function tagItems(t, here, say) {
    const n = here[t.id] || 0;
    return [
      { label: 'Rename', yes: 'Rename', form: [{ name: 'name', label: 'Name', value: t.name }],
        run: v => change({ op: 'tag-rename', id: t.id, name: v.name }).then(j => say(j.say)) },
      { label: 'Delete tag', yes: 'Delete', ask: 'Delete ' + t.name + '? ' + (n ? songsWord(n) + (n === 1 ? ' loses' : ' lose') + ' it.' : 'No song has it.'),
        run: () => change({ op: 'tag-delete', id: t.id }).then(j => say(j.say)) },
    ];
  }
  function groupItems(g, here, say) {
    const n = (hooks.songs() || []).filter(s => idsOf(s).some(i => g.tags.some(t => t.id === i))).length;
    return [
      { label: 'New tag…', yes: 'Make', form: [{ name: 'name', label: 'Tag', value: '' }], run: v => make(g.id, v.name).then(j => say(j.say)) },
      { label: 'Rename group', yes: 'Rename', form: [{ name: 'name', label: 'Name', value: g.name }],
        run: v => change({ op: 'group-rename', id: g.id, name: v.name }).then(j => say(j.say)) },
      { label: 'Delete group', yes: 'Delete', ask: 'Delete ' + g.name + (g.tags.length ? ' and its ' + (g.tags.length === 1 ? 'tag' : g.tags.length + ' tags') : '') + '? ' +
          (n ? songsWord(n) + (n === 1 ? ' loses' : ' lose') + ' them.' : 'No song has them.'),
        run: () => change({ op: 'group-delete', id: g.id }).then(j => say(j.say)) },
      ...(g.tags.length ? ['-', ...g.tags.map(t => ({ label: t.name + ' ▸', sub: () => tagItems(t, here, say) }))] : []),
    ];
  }
  function input(box, place, save, redraw) {  // an inline box for a new name: Enter makes it, Escape or away leaves it
    const i = mk('input', { className: 'tgIn', maxLength: 40, placeholder: place, autocomplete: 'off' });
    i.setAttribute('aria-label', place);
    let busy = false;
    const stop = () => { adding = ''; i.onblur = null; i.blur(); redraw(); };
    i.onkeydown = async e => {
      if (e.key === 'Escape') return stop();
      if (e.key !== 'Enter' || busy || !i.value.trim()) return;
      busy = true; i.disabled = true;
      try { await save(i.value.trim()); } catch (err) { box.say(err.message, true); i.disabled = false; busy = false; i.focus(); return; }
      stop();
    };
    i.onblur = () => { if (!busy && !i.value.trim()) setTimeout(stop); };
    requestAnimationFrame(() => i.focus());
    return i;
  }
  function bar(box, songs, redraw, toast) {
    const say = (t, bad) => toast && t && toast(t, bad);
    box.say = say;
    const typing = box.querySelector('input.tgIn');
    if (adding && typing && document.activeElement === typing) return;  // (a name half typed isn't lost to a background update)
    if (data.problem) {
      const b = mk('button', { className: 'ghost', textContent: 'Start fresh', title: 'Your tags start empty. The file that can\'t be read stays beside it.' });
      b.onclick = async () => {
        if (!b.dataset.sure) { b.dataset.sure = '1'; b.className = 'ghost go'; b.textContent = 'Yes, start fresh'; return; }  // (one more press: it can't be undone here)
        b.disabled = true;
        try { say((await change({ op: 'fresh' })).say); redraw(); } catch (e) { say(e.message, true); b.disabled = false; }
      };
      box.replaceChildren(mk('div', { className: 'tgBad' }, mk('span', { textContent: data.problem }), b));
      return;
    }
    const here = {};
    for (const s of songs) for (const i of idsOf(s)) here[i] = (here[i] || 0) + 1;
    const rows = data.groups.map(g => {
      const pills = mk('div', { className: 'pills' });
      for (const t of g.tags) {
        const b = mk('button', { textContent: t.name, title: t.name }, mk('em', { textContent: String(here[t.id] || 0) }));
        b.setAttribute('aria-pressed', on.has(t.id));
        b.onclick = () => { on.has(t.id) ? on.delete(t.id) : on.add(t.id); keep(); redraw(); };
        b.oncontextmenu = e => { e.preventDefault(); if (window.songMenuOpen) songMenuOpen('tag:' + t.id, t.name, tagItems(t, here, say), b, e.clientX); };
        pills.append(b);
      }
      if (adding === g.id) pills.append(input(box, 'New ' + g.name.toLowerCase() + ' tag', name => make(g.id, name).then(j => say(j.say)), redraw));
      else { const add = mk('button', { className: 'more', textContent: '+', title: 'New ' + g.name + ' tag' }); add.setAttribute('aria-label', 'New ' + g.name + ' tag');
        add.onclick = () => { adding = g.id; redraw(); }; pills.append(add); }
      if (window.songMenu) { const d = songMenu('tags:' + g.id, g.name, () => groupItems(g, here, say)); d.title = g.name + ' options'; pills.append(d); }
      return mk('div', { className: 'tgRow' }, mk('span', { className: 'tgName', textContent: g.name, title: g.name }), pills);
    });
    const end = mk('div', { className: 'pills' });
    if (adding === ' group') end.append(input(box, 'New group', name => change({ op: 'group', name }).then(j => say(j.say)), redraw));
    else { const add = mk('button', { className: 'more', textContent: '+ Group' }); add.onclick = () => { adding = ' group'; redraw(); }; end.append(add); }
    if (on.size) { const clr = mk('button', { className: 'more', textContent: 'Clear' }); clr.title = 'Show every song again'; clr.onclick = () => { on.clear(); keep(); redraw(); }; end.append(clr); }
    rows.push(mk('div', { className: 'tgRow' }, mk('span', { className: 'tgName' }), end));
    box.replaceChildren(...rows);
  }

  window.crateTags = { set, match, chips, change, pick, menu, bar, make, names,
    hook(h) { Object.assign(hooks, h); }, get picked() { return [...on]; }, get now() { return data; } };
})();
