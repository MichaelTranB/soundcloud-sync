/* The Cue Editor's playlist box (dj.html, under the decks), as rekordbox's browser: pick one of The Crate's
 * playlists (/api/dj/playlists, the decks' own, in their order) and its songs scroll past in short rows: cover
 * (/art), title, artist, BPM, key, genre and a small waveform (/wave). A row clicked (or the ▲ ▼ buttons) puts that
 * song on the deck picked here (the one last touched), its waveform and cues with it; nothing plays by itself. As in
 * rekordbox, ↑ ↓ move through the list and ⇧← ⇧→ load the song there onto deck 1 or 2 (cueeditor.js), and a row
 * can be dragged onto a deck. A column's name sorts by it (again: the other way); # is the playlist's own order. Only the rows on screen
 * are made, and their covers and waveforms are asked for once the list stops moving. The box's height (the grip
 * under it), the playlist and the sort are kept in this browser (localStorage).
 */
(() => {
  const $ = id => document.getElementById(id);
  const mk = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); kids.forEach(k => k != null && e.append(k)); return e; };
  const root = $('cueEditor'), C = window.crateCue;
  if (!root || !C) return;
  const KEEP = 'crate.cuePlaylist', ALL = 'All songs', CHECK = 'Drops to check';
  const WHEEL = { C: '8B', G: '9B', D: '10B', A: '11B', E: '12B', B: '1B', 'F#': '2B', 'C#': '3B', Ab: '4B', Eb: '5B', Bb: '6B', F: '7B',
    Am: '8A', Em: '9A', Bm: '10A', 'F#m': '11A', 'C#m': '12A', Abm: '1A', Ebm: '2A', Bbm: '3A', Fm: '4A', Cm: '5A', Gm: '6A', Dm: '7A' };
  const phone = matchMedia('(max-width: 640px)');
  const row = () => phone.matches ? 42 : 34;  // a row's height (px): on a phone the artist goes under the title
  const LOOK = 6;  // rows made above and below the ones on screen

  let kept = {};
  try { kept = JSON.parse(localStorage.getItem(KEEP)) || {}; } catch (e) { kept = {}; }
  let lists = null, got = 0, asking = null, failed = false, name = kept.list || ALL, by = kept.sort || '#', dir = kept.dir === -1 ? -1 : 1;
  let view = null, shownKey = null, at = -1, shown = new Map(), was = null, files = new Map(), settle = 0, going = 0;
  let guess = new Map();  // Drops to check: each song's best guess {say, s: where to listen} (droplayout.py to_check)
  const save = () => { if (list.offsetHeight) kept.h = list.offsetHeight;  // (hidden on the Library tab: the height kept stays)
    try { localStorage.setItem(KEEP, JSON.stringify({ list: name, sort: by, dir, h: kept.h, bold: [...bold] })); } catch (e) { /* private window */ } };
  const bold = new Set(Array.isArray(kept.bold) ? kept.bold : []);  // songs shown in bold (rekordbox's ⌘B: marked to come back to)

  // ---- what's in the list ----------------------------------------------------------------------------------------
  const songs = () => (typeof S !== 'undefined' && S && S.songs) || null;
  const text = (a, b) => (a || '').localeCompare(b || '', undefined, { sensitivity: 'base', numeric: true });
  const cam = t => { const w = WHEEL[t]; return w ? parseInt(w, 10) * 2 + (w.endsWith('B') ? 1 : 0) : 0; };
  const genre = s => (name === CHECK ? (guess.get(s.file) || {}).say : (s.genres || [])[0]) || '';  // (Drops to check: its guess in that column)
  // by: how two songs compare going up; a song without the value goes last either way
  const SORTS = {
    '#': null,
    title: (a, b) => text(a.title, b.title) || text(a.artist, b.artist),
    artist: (a, b) => text(a.artist, b.artist) || text(a.title, b.title),
    bpm: (a, b) => (a.bpm || 0) - (b.bpm || 0),
    key: (a, b) => cam(a.tone) - cam(b.tone),
    genre: (a, b) => text(genre(a), genre(b)) || text(a.title, b.title),
  };
  const empty = { bpm: s => !s.bpm, key: s => !cam(s.tone), genre: s => !genre(s), artist: s => !s.artist };
  function items() {  // the playlist's songs in its own order; null while it's still coming
    const all = songs(); if (!all) return null;
    if (files.size !== all.length || was !== all) { files = new Map(all.map(s => [s.file, s])); was = all; }
    // (All songs: the page's own list, always now, less the songs kept only on the USB, as on the decks;
    //  also when the playlists didn't come: no endless placeholders)
    if (name === ALL || !lists) return name === ALL || failed ? all.filter(s => s.only !== 'usb') : null;
    const l = lists.find(x => x.name === name);
    return l ? l.files.map(f => files.get(f)).filter(Boolean) : all;
  }
  function order(list, by, dir) {  // the rows: each song with its place in the playlist (n)
    const v = list.map((s, n) => ({ s, n }));
    const f = SORTS[by], none = empty[by];
    if (!f) return dir < 0 ? v.reverse() : v;
    return v.sort((a, b) => { const x = none && none(a.s), y = none && none(b.s);
      if (x !== y) return x ? 1 : -1;  // (missing ones at the bottom, both ways)
      return (f(a.s, b.s) || a.n - b.n) * dir; });
  }

  // ---- the box ---------------------------------------------------------------------------------------------------
  const pick = mk('select', { className: 'cePlPick' }); pick.setAttribute('aria-label', 'Playlist');
  const count = mk('span', { className: 'cePlCount' });
  const spin = mk('span', { className: 'spin', hidden: true }); spin.setAttribute('aria-label', 'Loading the playlists');
  const up = mk('button', { className: 'ceMini', textContent: '▲', title: 'Previous song' }); up.setAttribute('aria-label', 'Previous song');
  const down = mk('button', { className: 'ceMini', textContent: '▼', title: 'Next song' }); down.setAttribute('aria-label', 'Next song');
  up.onclick = () => step(-1); down.onclick = () => step(1);
  const to = [0, 1].map(n => { const b = mk('button', { className: 'ceMini', textContent: n + 1 });
    b.setAttribute('aria-label', 'Load to deck ' + (n + 1)); b.onclick = () => { C.active = n; mark(); }; return b; });
  const seg = mk('span', { className: 'ceSeg', title: 'The deck a song goes to' }, ...to);
  seg.setAttribute('role', 'group'); seg.setAttribute('aria-label', 'Load to deck');
  const q = mk('button', { className: 'q', textContent: '?' });
  q.setAttribute('aria-label', 'How the playlist box works'); q.setAttribute('aria-expanded', 'false');
  const help = mk('div', { className: 'help', hidden: true },
    mk('p', { textContent: "Your decks' playlists, in their order. ↑ ↓ pick a song, ⇧← ⇧→ load it onto deck 1 or 2 (or drag it there); click a heading to sort." }),
    mk('p', { textContent: 'It only reads: no playlist, song or file is changed here. Sorting is just this view; # puts the playlist order back.' }),
    mk('p', { textContent: '' }));
  q.onclick = () => { help.hidden = !help.hidden; q.setAttribute('aria-expanded', !help.hidden); };
  // the playlist's ⋯: Redo auto cues or Fill in from my drops on its songs, or keep their cues (dj.html redoCues, dropsAsk; All songs: every song)
  const its = () => name === ALL ? { scope: 'all' } : name === CHECK ? { scope: 'files', files: [...guess.keys()] } : { scope: 'list', list: name };
  const one = () => name !== ALL && name !== CHECK && lists && lists.find(l => l.name === name);
  const keepCues = async () => {  // (no Redo auto cues or cue layout changes its songs that have cues: dj.py kept_songs)
    const l = one(), on = !l.keep;
    if (await post('/api/dj/options', { cueKeep: { list: l.name, on } })) { l.keep = on; say(on ? 'Its cues stay as they are.' : 'Its auto cues can be redone.'); }
  };
  const more = window.songMenu ? window.songMenu('cue-playlist', 'Playlist', () => [{ label: 'Redo auto cues',
    run: () => { setTimeout(() => window.crateRedo && window.crateRedo(its())); } },
  ...(window.crateDrops && window.crateDrops.on() ? [{ label: 'Fill in from my drops', run: () => { setTimeout(() => window.crateDrops(its())); } }] : []),
  ...(one() ? [{ label: (one().keep ? '✓ ' : '') + 'Keep its cues as they are', run: keepCues }] : [])]) : null;
  if (more) more.title = 'Playlist options';
  const top = mk('div', { className: 'cePlTop' }, pick, count, spin, more, mk('span', { className: 'cePlNav' }, up, down, mk('span', { className: 'ceDim', textContent: 'to deck' }), seg), q);
  const COLS = [['#', '#', 'pN'], [null, '', 'pCov'], ['title', 'Title', 'pT'], ['artist', 'Artist', 'pA'], ['bpm', 'BPM', 'pB'], ['key', 'Key', 'pK'], ['genre', 'Genre', 'pG'], [null, '', 'pW']];
  const head = mk('div', { className: 'cePlHead' }); head.setAttribute('role', 'row');
  for (const [k, label, cls] of COLS) {
    if (!k) { head.append(mk('span', { className: cls })); continue; }
    const b = mk('button', { className: cls, textContent: label }); b.dataset.k = k;
    b.title = k === '#' ? 'Playlist order' : 'Sort by ' + label;
    b.setAttribute('role', 'columnheader');
    b.onclick = () => { if (by === k) dir = -dir; else { by = k; dir = 1; } save(); fill(true); };
    head.append(b);
  }
  const inner = mk('div', { className: 'cePlIn' });
  const list = mk('div', { className: 'cePlBody', tabIndex: 0 }, inner);
  list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'Songs in the playlist');
  const grip = mk('div', { className: 'cePlGrip', tabIndex: 0, title: 'Drag to make the list taller or shorter' });
  grip.setAttribute('role', 'separator'); grip.setAttribute('aria-orientation', 'horizontal'); grip.setAttribute('aria-label', 'List height');
  const box = mk('section', { className: 'cePl' }, top, help, head, list, grip);
  box.setAttribute('aria-label', 'Playlist');
  root.append(box);
  if (kept.h > 0) list.style.height = Math.round(Math.max(row() * 3, Math.min(innerHeight * 0.8, kept.h))) + 'px';

  function names() {
    if (document.activeElement === pick) return;  // (its menu may be open: done when it closes)
    const want = lists ? lists.map(l => l.name) : failed ? [ALL] : [...new Set([ALL, name])];  // (didn't load: says All songs, as shown; the pick stays for later)
    const label = n => { const l = lists && lists.find(x => x.name === n); return l && l.mine ? l.label : n; };
    const key = want.map(n => n + '\t' + label(n)).join('\n');
    if (pick.dataset.k !== key) {  // your own playlists (myplaylists.py) under their own heading, by their own names
      pick.dataset.k = key; pick.textContent = '';
      let group = null;
      want.forEach(n => {
        const l = lists && lists.find(x => x.name === n), o = mk('option', { value: n, textContent: label(n) });
        if (l && l.mine) { if (!group) pick.append(group = mk('optgroup', { label: 'My playlists' })); group.append(o); }
        else pick.append(o);
      });
    }
    if (lists && !want.includes(name)) name = ALL;
    pick.value = !lists && failed ? ALL : name;
  }
  pick.onchange = () => { name = pick.value; save(); fill(true); pick.blur(); };
  top.addEventListener('pointerenter', () => ask());  // (a playlist made meanwhile shows, before the menu opens)
  pick.addEventListener('blur', () => names());

  addEventListener('mylists', () => { got = 0; setTimeout(() => ask(true), 600); });  // (one of yours changed: the box has it too)
  async function ask(force) {  // the decks' playlists, now and then: they change with a sync or a genre picked
    if (asking || (!force && lists && Date.now() - got < 30000)) return asking;
    spin.hidden = false;
    asking = fetch('/api/dj/playlists').then(r => r.ok ? r.json() : null).then(j => {
      if (!j || !Array.isArray(j.lists)) throw new Error('no lists');
      if (failed && document.activeElement === pick) pick.blur();  // (its menu showed All songs only: the real one now)
      lists = j.lists; got = Date.now(); guess = new Map((j.check || []).map(x => [x.f, x]));
      if (guess.size) lists.splice(1, 0, { name: CHECK, files: [...guess.keys()] });  // (under All songs)
      failed = false; help.lastChild.textContent = ''; names(); fill(false);
    }).catch(() => {  // (All songs still shows; asked again on the next hover)
      failed = true; help.lastChild.textContent = lists ? "The playlists didn't refresh just now, so the last ones show. They're asked for again when you point at this bar."
        : "The playlists didn't load just now, so All songs shows. They're asked for again when you point at this bar.";
      names(); fill(false);
    }).finally(() => { spin.hidden = true; asking = null; });
    return asking;
  }

  // ---- drawing the rows ------------------------------------------------------------------------------------------
  function fill(fresh) {  // the list again: another playlist, another sort, or the songs changed
    names();
    const l = items(); box.classList.toggle('check', name === CHECK);
    head.querySelectorAll('button').forEach(b => { const on = b.dataset.k === by;
      b.classList.toggle('on', on); b.setAttribute('aria-sort', on ? (dir > 0 ? 'ascending' : 'descending') : 'none');
      b.dataset.arrow = on ? (dir > 0 ? '▲' : '▼') : ''; if (b.dataset.k === 'genre') b.textContent = name === CHECK ? 'Drop' : 'Genre'; });
    const next = l && order(l, by, dir), key = next && next.map(v => v.s.file).join('\n');
    if (!fresh && next && view && key === shownKey) {  // the same rows (a poll, a tag read): a click on one still lands
      const old = view; view = next; let swapped = false;
      shown.forEach((el, i) => { if (look(old[i].s) !== look(next[i].s)) { const e2 = make(i); el.replaceWith(e2); shown.set(i, e2); swapped = true; } });
      if (swapped) fetchShown();  // (a swapped row's cover and waveform)
      mark(); return;
    }
    shownKey = key;
    shown.forEach(el => el.remove()); shown.clear();
    inner.querySelectorAll('.cePlNone, .cePlSkel').forEach(e => e.remove());
    if (!l) { view = null; count.textContent = ''; inner.style.height = '';
      for (let i = 0; i < 8; i++) inner.append(mk('div', { className: 'cePlSkel' }, mk('span', { className: 'skel' }), mk('span', { className: 'skel' }), mk('span', { className: 'skel' })));
      return; }
    view = next;
    count.textContent = view.length === 1 ? '1 song' : view.length + ' songs';
    inner.style.height = view.length * row() + 'px';
    if (!view.length) inner.append(mk('div', { className: 'cePlNone', textContent: 'No songs in this playlist.' }));
    if (fresh) list.scrollTop = 0;
    at = where(C.song(C.active));
    draw();
    if (fresh && at >= 0) into(at);
  }
  const look = s => [s.title, s.artist, s.bpm, s.tone, genre(s), (s.genres || []).join()].join('\t');
  const where = s => s && view ? view.findIndex(v => v.s.file === s.file) : -1;
  function draw() {
    if (!view) return;
    const h = row(), y = list.scrollTop, a = Math.max(0, Math.floor(y / h) - LOOK), b = Math.min(view.length, Math.ceil((y + list.clientHeight) / h) + LOOK);
    shown.forEach((el, i) => { if (i < a || i >= b) { el.remove(); shown.delete(i); } });
    for (let i = a; i < b; i++) if (!shown.has(i)) { const el = make(i); inner.append(el); shown.set(i, el); }
    mark();
    clearTimeout(settle); settle = setTimeout(fetchShown, 120);  // covers and waveforms once it stops moving
  }
  const covered = new Set(), bare = new Set();  // bare: songs without a cover (not asked again)  // covers this page has shown: the browser has them, so at once
  function make(i) {
    const { s, n } = view[i], f = encodeURIComponent(s.file);
    const cov = mk('span', { className: 'pCov' });
    if (covered.has(s.file)) cov.append(img(s.file, f));
    const w = mk('span', { className: 'pW' });
    const g = name === CHECK ? [genre(s)] : s.genres || [];
    const el = mk('div', { className: 'cePlRow' },
      mk('span', { className: 'pN', textContent: n + 1 }), cov,
      mk('span', { className: 'pT', title: s.title }, mk('b', { textContent: s.title }), mk('small', { textContent: name === CHECK ? genre(s) : s.artist || '' })),
      mk('span', { className: 'pA', textContent: s.artist || '', title: s.artist || '' }),
      mk('span', { className: 'pB', textContent: s.bpm ? String(Math.round(s.bpm * 10) / 10) : '' }),
      mk('span', { className: 'pK', textContent: WHEEL[s.tone] || '', title: s.tone || '' }),
      mk('span', { className: 'pG', textContent: g[0] || '', title: g.join(', ') }), w);
    el.style.transform = `translateY(${i * row()}px)`;
    el.dataset.i = i; el.setAttribute('role', 'option');
    el.onclick = () => choose(i, true); el.ondblclick = () => choose(i, true, true);
    if (window.myLists && window.songMenu && s.only !== 'usb') {  // its ⋯ (and a right-click): Add to playlist ▸
      const say = t => window.crateToast && window.crateToast(t);
      const add = () => [window.myLists.menu([s.file], say), window.crateTags && window.crateTags.menu([s.file], say)].filter(Boolean);  // and Tags ▸ (tags.js)
      const dots = window.songMenu('cue-row:' + s.file, s.title || 'Song', add);
      dots.classList.add('pDots'); dots.title = 'Song options';
      dots.ondblclick = e => e.stopPropagation();
      el.append(dots);
      el.oncontextmenu = e => { e.preventDefault(); window.songMenuOpen('cue-row:' + s.file, s.title || 'Song', add, dots, e.clientX); };
    }
    el.draggable = true;  // onto a deck: loaded there (cueeditor.js)
    el.ondragstart = e => { e.dataTransfer.setData('application/x-crate-song', s.file); e.dataTransfer.setData('text/plain', s.title || '');
      e.dataTransfer.effectAllowed = 'copy'; window.crateDragSong = s; };
    el.ondragend = () => { window.crateDragSong = null; };
    const wv = waves.get(s.file);
    if (wv && wv !== 'none' && wv !== 'wait') paint(w, wv); else if (wv !== 'none') w.classList.add('skel');
    return el;
  }
  function img(file, f) {  // (a cover the browser already has: at once; else through the queue below)
    const im = mk('img', { alt: '', decoding: 'async' });
    im.onload = () => { covered.add(file); done(im); };
    im.onerror = () => { bare.add(file); im.remove(); done(im); };
    if (covered.has(file)) im.src = '/art?f=' + f; else { im.dataset.src = '/art?f=' + f; coverQ.push(im); }  // (pumped once it is on the page)
    return im;
  }
  const coverQ = [], loading = new Set();
  function done(im) { if (loading.delete(im)) pumpCovers(); }
  function pumpCovers() {  // two at a time, so the page's own requests don't wait behind them
    while (loading.size < 2 && coverQ.length) {
      const im = coverQ.shift();
      if (!im.isConnected) continue;  // (scrolled past)
      loading.add(im); im.src = im.dataset.src;
    }
  }
  function mark() {  // the row the arrows are on, and the songs on the decks
    const d0 = C.song(0), d1 = C.song(1);
    to.forEach((b, n) => b.setAttribute('aria-pressed', C.active === n));
    shown.forEach((el, i) => { const s = view[i].s, on = i === at;
      el.classList.toggle('on', on); el.setAttribute('aria-selected', on); el.classList.toggle('bold', bold.has(s.file));
      const deck = [d0, d1].map((d, n) => d && d.file === s.file ? n + 1 : 0).filter(Boolean);
      const nb = el.firstChild; nb.textContent = deck.length ? '▶' + deck.join('') : view[i].n + 1; nb.classList.toggle('deck', !!deck.length); });
  }
  function into(i) {  // row i on screen
    const h = row(), y = i * h;
    if (y < list.scrollTop) list.scrollTop = y;
    else if (y + h > list.scrollTop + list.clientHeight) list.scrollTop = y + h - list.clientHeight;
  }
  list.addEventListener('scroll', () => requestAnimationFrame(draw), { passive: true });

  // ---- covers and waveforms of the rows on screen: two at a time, the ones still showing first -------------------
  const waves = new Map(), queue = [];
  function fetchShown() {
    queue.length = 0;  // (covers keep their queue: one scrolled away is skipped there)
    shown.forEach((el, i) => { const s = view[i].s;
      const cov = el.querySelector('.pCov'); if (!cov.firstChild && !bare.has(s.file)) cov.append(img(s.file, encodeURIComponent(s.file)));
      if (!waves.has(s.file)) queue.push(s.file); });
    pumpCovers(); pump();
  }
  function pump() {
    while (going < 2 && queue.length) {
      const file = queue.shift();
      if (waves.has(file) || ![...shown.keys()].some(i => view && view[i] && view[i].s.file === file)) continue;  // (its row scrolled away)
      going++; waves.set(file, 'wait');
      fetch('/wave?f=' + encodeURIComponent(file)).then(r => r.ok ? r.json() : null).then(w => {
        waves.set(file, w && w.top ? w : 'none');
      }).catch(() => waves.delete(file)).finally(() => {
        going--;
        shown.forEach((el, i) => { if (view && view[i] && view[i].s.file === file) { const c = el.querySelector('.pW'), w = waves.get(file);
          c.classList.remove('skel'); if (w && w !== 'none' && w !== 'wait') paint(c, w); } });
        pump();
      });
    }
  }
  function paint(cell, w) {  // the whole song, small: the loudest point dim, the average bright (as the Library's)
    const cv = mk('canvas'), dpr = devicePixelRatio || 1, W = cell.clientWidth || 110, H = cell.clientHeight || 18;
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    const g = cv.getContext('2d'), n = w.top.length, mid = cv.height / 2;
    for (let x = 0; x < cv.width; x++) {
      const k = Math.min(n - 1, Math.floor(x / cv.width * n)), t = w.top[k] / 255 * mid, a = (w.avg[k] || 0) / 255 * mid;
      g.fillStyle = '#35548a'; g.fillRect(x, mid - t, 1, Math.max(1, t * 2));
      g.fillStyle = '#8fb4ff'; g.fillRect(x, mid - a, 1, Math.max(1, a * 2));
    }
    cell.textContent = ''; cell.classList.remove('skel'); cell.append(cv);
  }

  // ---- one song at a time ----------------------------------------------------------------------------------------
  let soon = 0;
  function choose(i, now, force) {  // row i onto the deck: at once for a click, a moment after the last ↑ ↓ (held down: not each)
    if (!view || !view[i]) return;
    at = i; mark(); into(i);
    const s = view[i].s, n = C.active;
    clearTimeout(soon);
    if (!force && C.playing && C.playing(n)) return;  // (the deck is playing: picked only, as rekordbox's browser; a double-click, ⇧← ⇧→ or a drag puts it on)
    soon = setTimeout(() => { const d = C.song(n); if (!d || d.file !== s.file) C.load(n, s); else if (spot(s.file) != null) C.at(n, spot(s.file)); }, now ? 0 : 160);
  }
  const spot = file => name === CHECK && guess.has(file) ? guess.get(file).s : null;  // (a song put on a deck from Drops to check starts there)
  async function check() { box.scrollIntoView({ block: 'nearest' }); await ask(true); name = CHECK; by = '#'; dir = 1; fill(true); save(); }  // (the Library's "N to check")
  function step(d) {
    if (!view || !view.length) return;
    const from = at >= 0 ? at : where(C.song(C.active));
    choose(from < 0 ? (d > 0 ? 0 : view.length - 1) : Math.max(0, Math.min(view.length - 1, from + d)));
  }
  document.addEventListener('keydown', e => {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) return;
    if (!window.crateTab || window.crateTab() !== 'cues' || !view || !view.length) return;
    // a name being typed, a menu, the bar box or the grip keep their arrows (as the Cue Editor's own keys)
    if (e.target.closest && e.target.closest('input, select, textarea, dialog, [role=dialog], [role=menu], .songmenu, [contenteditable], .cePlGrip')) return;
    if ([...document.querySelectorAll('dialog[open], [aria-modal="true"], [role=menu]')].some(m => m.offsetParent || m.getClientRects().length)) return;  // (the tour, a menu)
    e.preventDefault(); move(e.key === 'ArrowDown' ? 1 : -1);
  });
  function move(d) {  // ↑ ↓: the list's cursor only, as rekordbox's browser (⇧← ⇧→ load the song there)
    const from = at >= 0 ? at : where(C.song(C.active));
    at = from < 0 ? (d > 0 ? 0 : view.length - 1) : Math.max(0, Math.min(view.length - 1, from + d)); mark(); into(at);
  }
  document.addEventListener('crate:deckload', e => { if (!view) return;
    const i = view.findIndex(v => v.s.file === e.detail.file); if (e.detail.n === C.active && i >= 0) at = i; mark(); });
  root.addEventListener('pointerdown', () => setTimeout(() => { if (view) mark(); }), true);
  const cursor = () => view && view[at] ? view[at].s : null;
  function near(file, d) {  // the song before or after this one (none on the list: the cursor's), the cursor moved there
    if (!view || !view.length) return null;
    const i = file ? view.findIndex(v => v.s.file === file) : -1, from = i >= 0 ? i : at;
    const j = from < 0 ? 0 : from + d; if (j < 0 || j >= view.length) return null;
    at = j; mark(); into(j); return view[j].s;
  }
  function locate(file) { const i = view ? view.findIndex(v => v.s.file === file) : -1; if (i >= 0) { at = i; mark(); into(i); } return i >= 0; }

  // ---- the grip: the box taller or shorter -----------------------------------------------------------------------
  const tall = h => { list.style.height = Math.round(Math.max(row() * 3, Math.min(innerHeight * 0.8, h))) + 'px'; draw(); };
  grip.addEventListener('pointerdown', e => {
    e.preventDefault(); grip.setPointerCapture(e.pointerId);
    const y0 = e.clientY, h0 = list.offsetHeight;
    grip.onpointermove = m => tall(h0 + m.clientY - y0);
    grip.onpointerup = grip.onpointercancel = () => { grip.onpointermove = grip.onpointerup = grip.onpointercancel = null; save(); };
  });
  grip.onkeydown = e => { if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); tall(list.offsetHeight + (e.key === 'ArrowDown' ? 1 : -1) * row()); save(); } };

  // ---- coming in -------------------------------------------------------------------------------------------------
  phone.addEventListener('change', () => fill(false));
  new IntersectionObserver(es => { if (es.some(x => x.isIntersecting)) { ask(); draw(); } }).observe(box);
  if (typeof window.draw === 'function') { const prev = window.draw; window.draw = function () { const r = prev.apply(this, arguments);
    const all = songs(); if (all && all !== was) { const k = all.map(s => s.file).sort().join('\n');
      if (k !== known) { if (known !== null && lists) ask(true); known = k; } fill(false); }
    const n = typeof S !== 'undefined' && S && (S.fix || {}).check || 0; if (n !== toCheck) { if (toCheck !== null && lists) ask(true); toCheck = n; }  // (a song checked: off the list)
    return r; }; }
  let known = null, toCheck = null;
  fill(false);
  // ⌘B: the song under the cursor in bold, or back to plain
  function toBold() { const s = cursor(); if (!s) return null; const on = !bold.has(s.file); on ? bold.add(s.file) : bold.delete(s.file); save(); mark(); return on; }
  window.cratePlaylist = { fill, step, view: () => view, ask, order, cursor, near, locate, bold: toBold, spot, check };  // (tests; the iPhone page)
})();
