// Smartlists (myplaylists.py clean_rules): a playlist in My playlists that fills itself from rules, made and changed
// here. crateSmart.edit(box, list, ctx) opens the rules of `list` (null: a new one) in `box`:
//   ctx = { songs: () => the library's songs, toast(text, bad, fix), saved(answer) }
// Each rule: Genre, Tag, BPM, Key, Added or Playlist; Match all or any. The count beside Save is asked for as you go
// (op "preview": nothing is saved until Save).
(function () {
  const css = `
  .smartEd { display: flex; flex-direction: column; gap: 0.5rem; margin-top: 0.75rem; max-width: 52rem; padding: 0.75rem; border: 1px solid var(--line); border-radius: 0.75rem; }
  .smartEd[hidden] { display: none; }
  .smartEd .sRow { display: flex; align-items: center; gap: 0.45rem; flex-wrap: wrap; }
  .smartEd select, .smartEd input { padding: 0.4rem 0.6rem; font-size: 0.88rem; border-radius: 0.5rem; }
  .smartEd input.sName { flex: 1 1 14rem; }
  .smartEd input.sNum { width: 4.6rem; }
  .smartEd .sVals { display: inline-flex; gap: 0.3rem; flex-wrap: wrap; align-items: center; }
  .smartEd .sVal { display: inline-flex; align-items: center; gap: 0.15rem; font-size: 0.82rem; border: 1px solid var(--line); border-radius: 999px; padding: 0.1rem 0.2rem 0.1rem 0.6rem; white-space: nowrap; max-width: 14rem; }
  .smartEd .sVal span { overflow: hidden; text-overflow: ellipsis; }
  .smartEd button.x { background: none; border: 0; color: var(--dim); font-size: 1rem; padding: 0 0.35rem; cursor: pointer; }
  .smartEd button.x:hover { color: var(--text); }
  .smartEd .sDim { color: var(--dim); font-size: 0.85rem; }
  .smartEd .sN { color: var(--dim); font-size: 0.85rem; font-variant-numeric: tabular-nums; border: 1px solid var(--line); border-radius: 999px; padding: 0.1rem 0.6rem; white-space: nowrap; }
  .smartEd .sN.bad { color: var(--bad); border-color: var(--bad); }
  .smartEd .sEnd { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .smartEd .sEnd .grow { flex: 1; }
  .smartEd button.ghost { padding: 0.45rem 1rem; }
  .smartEd button.more { background: transparent; border: 1px dashed var(--line); color: var(--dim); padding: 0.35rem 0.9rem; font-weight: 600; font-size: 0.85rem; }
  `;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  const mk = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); kids.forEach(k => k != null && k !== false && e.append(k)); return e; };
  const FIELDS = [['genre', 'Genre'], ['tag', 'Tag'], ['bpm', 'BPM'], ['key', 'Key'], ['added', 'Added'], ['list', 'Playlist']];
  const WHEEL = { '1A': 'Abm', '2A': 'Ebm', '3A': 'Bbm', '4A': 'Fm', '5A': 'Cm', '6A': 'Gm', '7A': 'Dm', '8A': 'Am', '9A': 'Em', '10A': 'Bm', '11A': 'F#m', '12A': 'C#m',
    '1B': 'B', '2B': 'F#', '3B': 'C#', '4B': 'Ab', '5B': 'Eb', '6B': 'Bb', '7B': 'F', '8B': 'C', '9B': 'G', '10B': 'D', '11B': 'A', '12B': 'E' };
  const fresh = f => f === 'bpm' ? { f, min: '', max: '' } : f === 'added' ? { f, days: 30, not: false } : { f, is: [], not: false };
  const songsWord = n => n === 1 ? '1 song' : n.toLocaleString() + ' songs';

  // what a rule can pick: [[value, label, group]]
  function choices(f, ctx, self) {
    const songs = ctx.songs() || [];
    if (f === 'genre') return [...new Set(songs.flatMap(s => s.genres || []))].sort((a, b) => a.localeCompare(b)).map(g => [g, g]);
    if (f === 'tag') return ((window.crateTags && crateTags.now.groups) || []).flatMap(g => g.tags.map(t => [t.id, t.name, g.name]));
    if (f === 'key') return Object.keys(WHEEL).sort((a, b) => parseInt(a) - parseInt(b) || a.localeCompare(b)).map(k => [k, k + ' · ' + WHEEL[k]]);
    if (f === 'list') {
      const mine = ((window.myLists && myLists.now) || []).filter(p => !p.smart && p.id !== self).map(p => ['m:' + p.id, p.name, 'My playlists']);
      const came = [...new Set(songs.flatMap(s => [s.playlist, ...(s.lists || [])]).filter(Boolean))].sort((a, b) => a.localeCompare(b)).map(n => ['p:' + n, n, 'Came from']);
      return [...mine, ...came];
    }
    return [];
  }

  function edit(box, list, ctx) {
    const on = window.myLists && window.myLists.seen ? window.myLists.seen() : null;  // (the lists these rules are made on)
    list = (list && ((on && on.lists) || []).find(q => q.id === list.id)) || list;
    const self = list && list.id;
    const st = { name: list ? list.name : '', match: (list && list.rules && list.rules.match) || 'all',
      rules: list && list.rules ? list.rules.rules.map(r => ({ ...r, is: r.is ? [...r.is] : r.is, min: r.min == null ? '' : r.min, max: r.max == null ? '' : r.max })) : [fresh('genre')] };
    let timer = 0, asked = 0;
    const n = mk('span', { className: 'sN', textContent: '…' });
    n.setAttribute('role', 'status');
    const out = () => ({ match: st.match, rules: st.rules.map(r => r.f === 'bpm' ? { f: 'bpm', min: r.min === '' ? null : +r.min, max: r.max === '' ? null : +r.max }
      : r.f === 'added' ? { f: 'added', days: +r.days, not: !!r.not } : { f: r.f, is: r.is, not: !!r.not }) });
    function count() {  // how many songs these rules pick, a moment after the last change
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const me = ++asked;
        try {
          const j = await post(self ? { op: 'preview', rules: out(), id: self } : { op: 'preview', rules: out() });
          if (me === asked) { n.className = 'sN'; n.textContent = songsWord(j.n); }
        } catch (e) { if (me === asked) { n.className = 'sN bad'; n.textContent = e.message; } }
      }, 350);
    }
    function ruleRow(r, i) {
      const f = mk('select', { 'aria-label': 'What the rule looks at' }, ...FIELDS.map(([v, t]) => mk('option', { value: v, textContent: t })));
      f.value = r.f;
      f.onchange = () => { st.rules[i] = fresh(f.value); draw(); };
      const kids = [f];
      if (r.f === 'bpm') {
        const lo = mk('input', { className: 'sNum', type: 'number', min: 1, max: 999, step: 0.1, value: r.min, placeholder: 'From' });
        const hi = mk('input', { className: 'sNum', type: 'number', min: 1, max: 999, step: 0.1, value: r.max, placeholder: 'To' });
        lo.setAttribute('aria-label', 'Lowest BPM'); hi.setAttribute('aria-label', 'Highest BPM');
        lo.oninput = () => { r.min = lo.value; count(); }; hi.oninput = () => { r.max = hi.value; count(); };
        kids.push(lo, mk('span', { className: 'sDim', textContent: 'to' }), hi);
      } else if (r.f === 'added') {
        const how = mk('select', { 'aria-label': 'When' }, mk('option', { value: '', textContent: 'in the last' }), mk('option', { value: '1', textContent: 'before the last' }));
        how.value = r.not ? '1' : '';
        how.onchange = () => { r.not = !!how.value; count(); };
        const d = mk('input', { className: 'sNum', type: 'number', min: 1, max: 3650, step: 1, value: r.days });
        d.setAttribute('aria-label', 'Days');
        d.oninput = () => { r.days = d.value; count(); };
        kids.push(how, d, mk('span', { className: 'sDim', textContent: 'days' }));
      } else {
        const how = mk('select', { 'aria-label': 'Is or is not' }, mk('option', { value: '', textContent: 'is' }), mk('option', { value: '1', textContent: 'is not' }));
        how.value = r.not ? '1' : '';
        how.onchange = () => { r.not = !!how.value; count(); };
        const all = choices(r.f, ctx, self), label = new Map(all.map(([v, t, g]) => [v, r.f === 'tag' && g ? g + ': ' + t : t]));
        const vals = mk('span', { className: 'sVals' });
        r.is.forEach((v, k) => {
          const x = mk('button', { type: 'button', className: 'x', textContent: '×' });
          x.setAttribute('aria-label', 'Take out ' + (label.get(v) || v));
          x.onclick = () => { r.is.splice(k, 1); draw(); };
          vals.append(mk('span', { className: 'sVal', title: label.get(v) || v }, mk('span', { textContent: label.get(v) || (v.startsWith('m:') || v.startsWith('p:') ? v.slice(2) : v) }), x));
        });
        const left = all.filter(([v]) => !r.is.includes(v));
        const add = mk('select', { 'aria-label': 'Add one' }, mk('option', { value: '', textContent: r.is.length ? 'or…' : { genre: 'Pick a genre', tag: 'Pick a tag', key: 'Pick a key', list: 'Pick a playlist' }[r.f] }));
        const groups = new Map();
        for (const [v, t, g] of left) {
          const o = mk('option', { value: v, textContent: t });
          if (g) { if (!groups.has(g)) { groups.set(g, mk('optgroup', { label: g })); add.append(groups.get(g)); } groups.get(g).append(o); } else add.append(o);
        }
        add.onchange = () => { if (add.value) { r.is.push(add.value); draw(); } };
        add.disabled = !left.length;
        kids.push(how, vals, add);
      }
      const x = mk('button', { type: 'button', className: 'x', textContent: '×', title: 'Take this rule out' });
      x.setAttribute('aria-label', 'Take this rule out');
      x.onclick = () => { st.rules.splice(i, 1); draw(); };
      kids.push(x);
      return mk('div', { className: 'sRow' }, ...kids);
    }
    function draw() {
      const name = mk('input', { className: 'sName', maxLength: 80, value: st.name, placeholder: 'Smartlist name', autocomplete: 'off' });
      name.setAttribute('aria-label', 'Smartlist name');
      name.oninput = () => { st.name = name.value; };
      const match = mk('select', { 'aria-label': 'Which rules a song must meet' }, mk('option', { value: 'all', textContent: 'Songs that meet every rule' }), mk('option', { value: 'any', textContent: 'Songs that meet any rule' }));
      match.value = st.match;
      match.onchange = () => { st.match = match.value; count(); };
      const more = mk('button', { type: 'button', className: 'more', textContent: '+ Rule' });
      more.onclick = () => { st.rules.push(fresh('genre')); draw(); };
      const save = mk('button', { type: 'button', className: 'ghost go', textContent: list ? 'Save rules' : 'Make smartlist' });
      const no = mk('button', { type: 'button', className: 'ghost', textContent: 'Cancel' });
      no.onclick = () => close();
      save.onclick = async () => {
        save.disabled = true;
        try {
          const j = list ? await window.myLists.change({ op: 'rules', id: list.id, rules: out() }, false, on)
            : await window.myLists.change({ op: 'smart', name: st.name.trim(), rules: out() });
          close();
          ctx.toast && ctx.toast(list ? 'Saved. ' + list.name + ' fills itself from these rules.' : 'Made ' + j.name + '.');
          ctx.saved && ctx.saved(j, list);
        } catch (e) {  // (changed on another screen: Reload opens its newer rules here)
          const now = e.stale && ((window.myLists.now || []).find(q => q.id === self));
          ctx.toast && ctx.toast(e.message, true, e.stale ? { label: 'Reload', run: () => { close(); now && edit(box, now, ctx); } } : undefined);
          save.disabled = false;
        }
      };
      box.replaceChildren(
        mk('div', { className: 'sRow' }, list ? mk('b', { textContent: list.name }) : name, match),
        ...st.rules.map(ruleRow),
        mk('div', { className: 'sEnd' }, more, mk('span', { className: 'grow' }), n, no, save));
      count();
    }
    function close() { clearTimeout(timer); asked++; box.hidden = true; box.replaceChildren(); box.editing = null; }
    box.editing = self || 'new';
    box.hidden = false;
    draw();
    box.scrollIntoView({ block: 'nearest' });
  }
  async function post(body) {
    const r = await fetch('/api/my-playlists', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "That didn't go through. Try again.");
    return j;
  }
  // a Smartlist's rules in a few words, for its row ("Genre is House · BPM 120 to 128")
  function sum(rules, ctx) {
    if (!rules || !rules.rules) return '';
    const name = (f, v) => { const c = choices(f, ctx || { songs: () => [] }).find(x => x[0] === v); return c ? c[1] : v.replace(/^[mp]:/, ''); };
    return rules.rules.map(r => {
      const t = (FIELDS.find(x => x[0] === r.f) || [, r.f])[1];
      if (r.f === 'bpm') return 'BPM ' + (r.min != null && r.max != null ? r.min + ' to ' + r.max : r.min != null ? r.min + ' and up' : 'up to ' + r.max);
      if (r.f === 'added') return 'Added ' + (r.not ? 'before' : 'in') + ' the last ' + r.days + ' days';
      return t + (r.not ? ' is not ' : ' is ') + r.is.map(v => name(r.f, v)).join(' or ');
    }).join(rules.match === 'any' ? ' · or ' : ' · ');
  }
  window.crateSmart = { edit, sum };
})();
