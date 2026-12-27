/* The Crate's guided tour: one script for both pages (The Crate "/" and the Library Manager "/dj").
 *
 * - Each step highlights a real button or section and says what it does in one short lead and a few points,
 *   each button it names drawn like that button (words()).
 * - Next from the last step on "/" carries on at the first step of "/dj" (the address ends in #tour), and Back from
 *   there returns to the last step of "/".
 * - A step whose element isn't on screen on this setup (no USB, nothing synced yet) is skipped, or shown with a short
 *   note when it has one: it never points at nothing.
 * - Who has seen it lives on the server (tour.py, tour.json), per page. A first-time user gets it by itself; an
 *   install that already worked gets a one-line offer instead (or nothing). "Take the tour" replays it any time.
 * - Keys: ← → move, Esc skips, Tab stays on the card. Motion is off when the system asks for reduced motion.
 */
(() => {
  'use strict';
  if (window.__crateTour) return;
  window.__crateTour = true;

  const PAGE = location.pathname.replace(/\/+$/, '') === '/dj' ? 'dj' : 'home';
  const NAME = { home: 'The Crate', dj: 'Library Manager' };
  const q = s => document.querySelector(s);
  const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const phone = () => innerWidth < 700;

  // ---- what each step points at -------------------------------------------------------------------------------
  const field = sel => () => { const e = q(sel); return e && e.closest('.field'); };
  // A section on the Library Manager page is a small heading row (.hd) followed by its content.
  const section = sel => () => {
    const e = q(sel); let h = e && e.previousElementSibling;
    while (h && !h.classList.contains('hd')) h = h.previousElementSibling;
    return e && (h ? [h, e] : e);
  };

  // Each step: one short lead, then a line per point (\n). {Name} a button, {!Name} the red one, {^Name} a Cue Editor or
  // switch button, {#Name} a tab, {@Key} a key: drawn like the real thing (words() below).
  const STEPS = {
    home: [
      { title: 'Welcome to The Crate', app: 'Your songs, ready for your decks, USB and phone.\nPick your USB\nOpen the {Library Manager}: tempo, key, genres and cues\nEverything else is optional', text: 'Your SoundCloud playlist as real files, on your Mac and your DJ USB.\nPaste a playlist link\nPick your USB\nPress {!Sync Now}. Everything else is optional, under {More}' },
      { target: () => q('#starter'), title: 'Set it up', text: 'Three questions, then one button.\nYour DJ app, your USB and where your music is\n{!Set it up} shows what will change before anything is sent\n{More} shows every option' },
      { target: () => q('#start'), title: 'Your checklist', text: 'Your first steps. Each one ticks itself when it\'s done.\n{Hide} puts the list away\n{Setup} under the title brings it back' },
      { dl: 1, target: field('#url'), title: 'Add a playlist', text: 'Paste a SoundCloud, Spotify or Apple Music link, then press {Add}.\nSpotify Liked Songs work too: copy them, paste them here\nTap a saved playlist to sync it' },
      { dl: 1, target: () => { const e = q('#profile'); return e && e.closest('details'); }, title: 'Or find yours on SoundCloud',
        text: 'Type your SoundCloud name to see all your playlists.\nIt uses the SoundCloud sign-in already in your browser' },
      { target: field('#usb'), title: 'Your DJ USB', app: 'Pick your USB once.\nNew songs copy over each night, and when you plug it in\nIt only adds songs, never deletes', text: 'Pick your USB once.\nNew songs copy over after every sync, and when you plug it in\nIt only adds songs, never deletes' },
      { dl: 1, target: () => q('#sync'), title: 'Sync Now', text: 'Gets new songs right away.\nThen updates your USB and your DJ apps\nThe first sync takes a while' },
      { target: () => q('#q'), title: 'Your tracks', app: 'Search all your songs here.\n{⋯} beside a song: everything you can do with it', text: 'Search all your songs here.\nLeft: songs already on your Mac\nRight: songs still to get, with free links and shops\n{⋯} beside a song: everything you can do with it\n{✨ Have Claude download them}: gets the free ones' },
      { dl: 1, target: field('#scplUsb'), open: () => q('#moreSetup'), title: 'More: USB to SoundCloud', text: 'Turns the folders on a USB into private SoundCloud playlists.\nIt never uploads your files to SoundCloud or changes the USB' },
      { dl: 1, target: field('#slskUser'), open: () => q('#moreSetup'), title: 'Soulseek', text: 'Finds the songs SoundCloud won\'t let you download.\nOnly lossless, or a real 320 kbps MP3; fakes are thrown back\nSign in once; it shares your music back while The Crate is open' },
      { dl: 1, target: field('#syncTime'), open: () => q('#moreSetup'), title: 'Daily sync', text: 'Pick when it syncs each day.\nLeave your Mac on then; if it\'s asleep, it syncs when it wakes' },
      { target: () => q('#djOpen'), title: 'Cues set for you',
        text: 'Intro, Build-up, Drop, Breakdown, Outro on every song.\nLearnt from how you cue\nSongs you cued yourself are never touched' },
      { target: () => q('#djOpen'), title: 'Next: the Library Manager', next: 'Show me',
        text: 'The other half of the tour.\nYour songs get tempo, key, genres and cues\nThen they go onto your DJ apps and USB' },
    ],
    dj: [
      { title: 'The Library Manager', app: 'Every song with its tempo, key and genres.\nEach night they go onto your DJ apps by themselves', text: 'Every song with its tempo, key and genres.\nAfter each sync they go onto your DJ apps by themselves' },
      { target: () => q('.strip'), title: 'At a glance', text: 'Songs, genres, and whether your DJ apps are up to date.\nClick it to see each app\nIt opens by itself when something needs you' },
      { target: section('#decks'), open: () => q('#deckFold'), ready: () => q('#decks') && q('#decks').children.length,
        note: 'Engine DJ, rekordbox and Serato show here once songs are synced and a USB is picked.',
        title: 'Your decks', text: 'Your songs in rekordbox, Engine DJ and Serato.\nOn your USB too: its rekordbox libraries, for CDJs\nSame cues, grids and playlists everywhere\nYour own playlists are never touched' },
      { target: () => q('#smartBar'), title: 'Smart cues',
        text: 'The Crate sets cues for you: Intro, Build-up, Drop, Breakdown, Outro.\nThe number is the bar: Drop (37.1) starts on bar 37\nWhich songs: {^Off} / {^New songs} / {^All songs}\nSongs you cued yourself are never touched' },
      { target: () => q('#smartBar'), title: 'Make them yours',
        text: 'Teach The Crate how you cue, in the {#Cue Editor}.\nCue one song your way, then press {^Learn from my cues}\nSongs with no cues then get cued the same way\n{^Fill empty pads} adds to free pads; {^Replace all cues…} asks first\n{^↶}: undo' },
      { target: section('#folders'), open: () => q('#moreUsb'), title: 'USB folders', text: 'Where songs go on your USB, under {USB folders, checks & backup}.\n{One folder}: all songs together\n{EDM and Other} or {By genre}: a folder each\nIt asks before moving anything; {One folder} puts it all back' },
      { target: () => q('#club'), open: () => q('#moreUsb'), title: 'Club check', text: 'Before a gig: will a club\'s decks play your USB?\nIt only looks, never changes anything' },
      { target: () => q('#backup'), open: () => q('#moreUsb'), title: 'Backup & repair', text: 'Your USB is backed up each time you plug it in.\nIts DJ libraries, and any song only it has, go to iCloud\nLost USB? Plug in a new one, press {New USB}\nDamaged songs? {Update DJ apps & USB} checks and fixes them' },
      { target: () => q('#other'), open: () => q('#moreUsb'), title: 'Copy from another USB', text: 'Plug in a friend\'s USB to copy songs from it.\nTick playlists, folders or single songs\nSearch; {Select all} ticks the songs shown\nTheir USB is only read, never changed' },
      { target: section('#pills'), title: 'Genres', text: 'Each genre is a playlist in your DJ apps.\nTap one to see its songs\nChange a song\'s genre: your pick always wins' },
      { target: () => { const e = q('#doAiff'); return e && e.closest('.doit'); }, title: 'Fix up songs',
        text: 'Tick songs, then pick a fix. Each one\'s {Undo} is in the song\'s {⋯}.\n{Convert to AIFF}: plays on older club decks\n{Add cover & details}: fills in missing artwork and tags\n{Put on USB}: copies them now' },
      { target: () => q('#q'), title: 'Find a song', text: 'Search by song, artist, genre, key or file type.\nPress {▶} on a song to hear it' },
      { target: () => q('#tabCues'), title: 'Cue Editor', text: 'Fix any cue, smart or your own.\n{^Add before} / {^Add after}: adds a cue; the rest shift one pad\nOne save updates rekordbox, Engine DJ, Serato and your USB' },
      { tab: 'cues', target: () => q('#ceDecks'), title: 'Two decks', text: 'Load a song on each deck: search, or pick a playlist.\n{@Space}: play / stop\nEmpty pad: set a cue\nFull pad: play from it\n{^Quantize} on: cues snap to the beat' },
      { tab: 'cues', target: () => q('#ceTools'), title: 'Edit a cue', text: 'Pick a pad, then change it.\n{^Rename} (or double-click), or pick a colour\nDrag it on the waveform to move it\nDrag pads or {^Move to}: new order. {^Delete} closes the gap\nAll 8 pads full? Delete one first' },
      { tab: 'cues', target: () => q('#ceTools .ceGridBtn'), title: 'Beat grid', text: 'Grid a little off? Fix it as in rekordbox.\nPress {^Grid}, then {^1.1 here} on the first beat of a bar\nArrows move it; {^Narrow} / {^Widen} change the tempo\nrekordbox, Engine DJ and Serato all get it. {^Reset}: the grid it came with' },
      { tab: 'cues', target: () => q('#ceSmart'), title: 'Smart cues here', text: 'The Crate guesses cues for you.\nSmart cues: {^Off} / {^New songs} / {^All songs}\nWrong spot? Drag the cue or rename it\nChange cue names and colours in {Options}' },
      { target: () => q('#run'), title: 'Update DJ apps & USB', app: 'Your USB updates by itself a minute after each change.\nUpdate DJ apps & USB does it at once', text: 'Your USB updates by itself a minute after each change.\nUpdate DJ apps & USB does it at once\nMore than one USB? Pick your main one in {Options}' },
      { target: () => q('#optsOpen'), title: 'Options', text: 'Every setting in one place; each can be changed back.\nSmart cue names and colours, Soulseek, your USB and more' },
      { target: () => q('#faqLink'), title: 'Questions?', next: 'Done',
        text: 'The {FAQ}: search it for a short answer to anything.\n{Take the tour} plays this again any time' },
    ],
  };

  // ---- helpers ------------------------------------------------------------------------------------------------
  // A closed <details> keeps its box but paints nothing inside it, so what sits in one (below its summary) is not on screen.
  const folded = e => { const d = e.closest('details:not([open])'); return !!d && e !== d && !(e.closest('summary') && e.closest('summary').parentElement === d); };
  const shown = e => !!e && e.getClientRects().length > 0 && e.getBoundingClientRect().width > 0 && !folded(e);
  // A step with `open` names the <details> it sits in: it counts as on screen while that is shut, and opens when the step comes up.
  // The Library Manager has two tabs (dj.html's window.crateTab; `main.cues` is what shows the Cue Editor): a step
  // with `tab: 'cues'` is in the Cue Editor, every other one in the Library. A step on the other tab is measured with
  // only that class flipped for the moment (crateTab itself would stop the music and redraw); its tab is brought up
  // when the step comes up, and again whenever the page is found on the other one (layout()), so a highlight is never
  // drawn over the wrong tab.
  const tabs = () => !!window.crateTab && !!q('main');
  const tabOf = s => (s && s.tab) || 'lib';
  const painted = () => (q('main').classList.contains('cues') ? 'cues' : 'lib');
  const onTab = s => !tabs() || (window.crateTab() === tabOf(s) && painted() === tabOf(s));
  const inTab = (s, f) => {
    if (!tabs() || painted() === tabOf(s)) return f();
    const m = q('main'), was = m.classList.contains('cues');
    m.classList.toggle('cues', tabOf(s) === 'cues');
    try { return f(); } finally { m.classList.toggle('cues', was); }
  };
  // The other tab is filled only when it comes up (the Cue Editor's Smart cues choice is empty until then), so a step
  // there counts once its element is laid out, even with no width yet.
  const seen = (s, e) => { const off = tabs() && painted() !== tabOf(s); return inTab(s, () => {
    const ok = () => (off ? !!e && e.getClientRects().length > 0 && !folded(e) : shown(e));
    const d = s && s.open && s.open();
    if (!d || d.open) return ok();
    d.open = true; const r = ok(); d.open = false; return r;
  }); };
  const unfold = s => { if (!onTab(s)) window.crateTab(tabOf(s)); const d = s && s.open && s.open(); if (d) d.open = true; };
  const asList = v => (Array.isArray(v) ? v : [v]).filter(Boolean);
  const now = s => (s.target ? asList(s.target()).filter(shown) : []);  // what a step points at, as the page is now
  function union(els) {
    let t = Infinity, l = Infinity, b = -Infinity, r = -Infinity;
    for (const e of els) { const x = e.getBoundingClientRect(); t = Math.min(t, x.top); l = Math.min(l, x.left); b = Math.max(b, x.bottom); r = Math.max(r, x.right); }
    return { top: t, left: l, bottom: b, right: r, width: r - l, height: b - t };
  }
  // A step's words: the lead as a paragraph, each further line a point, each {…} a chip (see STEPS). Text nodes only, never HTML.
  const KIND = { '!': 'ui go', '^': 'ui tool', '#': 'ui tab', '@': 'ui key' };
  function chips(box, text) {
    let at = 0;
    for (const m of text.matchAll(/\{([!^#@]?)([^{}]+)\}/g)) {
      if (m.index > at) box.append(text.slice(at, m.index));
      const c = document.createElement(m[1] === '@' ? 'kbd' : 'span'); c.className = KIND[m[1]] || 'ui'; c.textContent = m[2];
      box.append(c); at = m.index + m[0].length;
    }
    if (at < text.length) box.append(text.slice(at));
    return box;
  }
  function words(box, text) {
    const [lead, ...points] = text.split('\n');
    const ul = document.createElement('ul');
    for (const t of points) ul.append(chips(document.createElement('li'), t));
    box.replaceChildren(chips(document.createElement('p'), lead), ...(points.length ? [ul] : []));
  }
  // The steps that can be shown right now, with what each one points at (re-read every time: the page fills in late).
  function list() {
    const out = [];
    const noDl = (typeof document !== 'undefined' && !!document.documentElement?.classList?.contains('no-dl'));  // a paid edition: no Soulseek (app.py no_dl)
    STEPS[PAGE].forEach((s, idx) => {
      if (noDl && s.dl) return;  // dl: a playlist, sign-in or download step, not in that app
      if (noDl) s = { ...s, text: s.app || s.text.replace('Soulseek, ', '') };  // (app: its words there)
      if (!s.target) return out.push({ s, idx, els: [], text: s.text });
      const els = asList(s.target()).filter(e => seen(s, e));
      if (els.length && (!s.ready || s.ready())) return out.push({ s, idx, els, text: s.text });
      if (s.note) out.push({ s, idx, els: [], text: s.note });
    });
    return out;
  }
  const tell = page => fetch('/api/tour', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ page }), keepalive: true })
    .then(r => { if (!r.ok) throw new Error('tour: ' + r.status); })
    .catch(e => console.error('The tour could not be remembered:', e));

  // ---- the look: the page's own colours, set on the card and the highlight only ---------------------------------
  const css = document.createElement('style');
  css.textContent = `
  .tour-shield { position: fixed; inset: 0; z-index: 2147483000; }
  .tour-spot { position: fixed; z-index: 2147483001; pointer-events: none; border-radius: 16px; border: 2px solid var(--hot, #c8102e);
    box-shadow: 0 0 0 100vmax rgba(4, 4, 9, .74); transition: top .4s cubic-bezier(.4, 0, .2, 1), left .4s cubic-bezier(.4, 0, .2, 1),
    width .4s cubic-bezier(.4, 0, .2, 1), height .4s cubic-bezier(.4, 0, .2, 1), border-color .25s; }
  .tour-spot.none { border-color: transparent; }
  .tour-card { position: fixed; z-index: 2147483002; background: var(--panel, #15151d); color: var(--text, #f0eef8);
    border: 1px solid var(--line, #282834); border-radius: 18px; padding: 16px 18px 14px; box-shadow: 0 18px 50px rgba(0, 0, 0, .55);
    font: 15px/1.45 -apple-system, "Helvetica Neue", sans-serif; transition: top .4s cubic-bezier(.4, 0, .2, 1), left .4s cubic-bezier(.4, 0, .2, 1); }
  .tour-card:focus { outline: none; }
  .tour-root.track .tour-spot, .tour-root.track .tour-card { transition: none; }
  .tour-meta { display: flex; justify-content: space-between; gap: 12px; color: var(--dim, #a4a2b6); font-size: 12.5px; letter-spacing: .02em; }
  .tour-count { font-variant-numeric: tabular-nums; }
  .tour-bar { height: 3px; border-radius: 3px; background: var(--line, #282834); margin: 8px 0 12px; overflow: hidden; }
  .tour-bar i { display: block; height: 100%; background: var(--hot, #c8102e); width: 0; transition: width .4s ease; }
  .tour-body { transition: opacity .18s; }
  .tour-body.swap { opacity: 0; }
  .tour-card h2 { display: block; font-size: 18px; line-height: 1.25; margin: 0 0 4px; letter-spacing: -.01em; }
  .tour-text p { margin: 0; color: var(--text, #f0eef8); }
  /* The pages style every ul and li as song rows: none of that here. */
  .tour-card .tour-text ul { display: block; list-style: disc; margin: 6px 0 0; padding: 0 0 0 1.1em; border: 0; background: none;
    color: var(--dim, #a4a2b6); font-size: 14.5px; }
  .tour-card .tour-text li { display: list-item; margin: 3px 0; padding: 0 0 0 2px; border: 0; background: none; gap: 0; }
  .tour-text li::marker { color: var(--hot, #c8102e); }
  .tour-btns { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-top: 14px; }
  .tour-btns > span { display: flex; gap: 8px; }
  .tour-card button { font: inherit; font-weight: 700; font-size: 14.5px; border-radius: 999px; cursor: pointer; padding: 9px 18px;
    border: 1px solid var(--line, #282834); background: transparent; color: var(--text, #f0eef8); transform: none; }
  .tour-card button.tour-next { background: var(--hot, #c8102e); border-color: var(--hot, #c8102e); color: #fff; }
  .tour-card button.tour-skip { border: 0; padding: 9px 4px; color: var(--dim, #a4a2b6); font-weight: 600; }
  .tour-card button:focus-visible { outline: 2px solid var(--hot, #c8102e); outline-offset: 2px; }
  .tour-card [hidden] { display: none; }
  .tour-offer { display: flex; align-items: center; gap: 8px 14px; flex-wrap: wrap; margin: 20px 0 0; padding: 12px 16px;
    border: 1px solid var(--line, #282834); border-left: 3px solid var(--hot, #c8102e); border-radius: 12px; background: var(--panel, #15151d);
    color: var(--text, #f0eef8); font-size: 15px; }
  .tour-offer span { flex: 1 1 240px; }
  .tour-offer button { font: inherit; font-size: 14px; font-weight: 700; border-radius: 999px; cursor: pointer; padding: 8px 16px; border: 1px solid var(--line, #282834);
    background: transparent; color: var(--text, #f0eef8); }
  .tour-offer button.go { background: var(--hot, #c8102e); border-color: var(--hot, #c8102e); color: #fff; }
  /* A button or tab named in the words looks like it (here, and in the Library Manager's "How it works"): .ui a pill
     button, .ui.go the red one, .ui.tool a Cue Editor or switch button, .ui.tab a tab. */
  .ui { display: inline-block; font: inherit; font-size: .86em; font-weight: 600; line-height: 1.4; padding: 0 .6em; margin: 1px 0;
    border: 1px solid #3a3a48; border-radius: 999px; background: #1d1d27; color: var(--text, #f0eef8); white-space: nowrap;
    vertical-align: 1px; letter-spacing: 0; }
  .ui.go { background: var(--hot, #c8102e); border-color: var(--hot, #c8102e); color: #fff; font-weight: 700; }
  .ui.tool { border-radius: 6px; background: #23232e; }
  .ui.key { font-family: inherit; border-radius: 5px; border-bottom-width: 2px; background: #23232e; padding: 0 .45em; }
  .ui.tab { border: 0; border-bottom: 2px solid var(--hot, #c8102e); border-radius: 0; background: none; padding: 0 .15em; font-weight: 700; }
  @media (max-width: 699px) { .tour-card { padding: 14px 16px 12px; } .tour-card h2 { font-size: 17px; } }
  @media (prefers-reduced-motion: reduce) { .tour-spot, .tour-card, .tour-bar i, .tour-body { transition: none !important; } }`;
  document.head.appendChild(css);

  // ---- the tour -----------------------------------------------------------------------------------------------
  let T = null;

  function start(from, cameFrom) {
    if (T) return;
    const el = (tag, cls, txt) => { const e = document.createElement(tag); if (cls) e.className = cls; if (txt) e.textContent = txt; return e; };
    const root = el('div', 'tour-root'), shield = el('div', 'tour-shield'), spot = el('div', 'tour-spot none');
    const card = el('div', 'tour-card');
    card.setAttribute('role', 'dialog'); card.setAttribute('aria-modal', 'true'); card.setAttribute('aria-label', 'Tour of ' + NAME[PAGE]);
    card.tabIndex = -1;
    const where = el('span', '', NAME[PAGE]), count = el('span', 'tour-count'), bar = el('div', 'tour-bar'), fill = el('i');
    bar.appendChild(fill);
    const body = el('div', 'tour-body'), h = el('h2'), p = el('div', 'tour-text');
    h.id = 'tourTitle'; p.id = 'tourText'; card.setAttribute('aria-labelledby', 'tourTitle'); card.setAttribute('aria-describedby', 'tourText');
    body.append(h, p);
    const meta = el('div', 'tour-meta'); meta.append(where, count);
    const skip = el('button', 'tour-skip', 'Skip tour'), back = el('button', 'tour-back', 'Back'), next = el('button', 'tour-next', 'Next');
    for (const b of [skip, back, next]) b.type = 'button';
    const nav = el('span'); nav.append(back, next);
    const btns = el('div', 'tour-btns'); btns.append(skip, nav);
    card.append(meta, bar, body, btns);
    root.append(shield, spot, card);
    document.body.appendChild(root);
    const main = q('main');
    if (main) main.inert = true;
    T = { root, spot, card, body, h, p, count, fill, back, next, main, opener: document.activeElement, cur: -1, token: 0,
          settling: false, pending: 0, item: null, cameFrom: !!cameFrom, leaving: false };
    skip.onclick = () => end(true);
    back.onclick = () => move(-1);
    next.onclick = () => move(1);
    document.addEventListener('keydown', onKey, true);
    addEventListener('resize', retrack);
    addEventListener('scroll', retrack, { passive: true });
    // The page can change under the tour (a tab switch, the Library's redraw): the highlight follows at once.
    T.watch = new MutationObserver(drift);
    if (main) T.watch.observe(main, { attributes: true, attributeFilter: ['class'] });
    T.sizes = window.ResizeObserver && main ? new ResizeObserver(drift) : null;
    if (T.sizes) T.sizes.observe(main);
    const L = list();
    show(from === 'last' ? L[L.length - 1] : L[0], false);
  }

  function end(markSeen) {
    if (!T || T.leaving) return;
    document.removeEventListener('keydown', onKey, true);
    removeEventListener('resize', retrack);
    removeEventListener('scroll', retrack);
    T.watch.disconnect();
    if (T.sizes) T.sizes.disconnect();
    if (markSeen) tell(PAGE);
    T.root.remove();
    if (T.main) T.main.inert = false;
    const o = T.opener;
    T = null;
    if (o && document.contains(o) && o.focus) o.focus({ preventScroll: true });
  }

  function leaveTo(url, page) {
    if (page) tell(page);
    T.leaving = true;
    location.href = url;
  }

  function move(dir) {
    if (!T || T.leaving) return;
    const L = list();
    const target = dir > 0 ? L.find(x => x.idx > T.cur) : [...L].reverse().find(x => x.idx < T.cur);
    if (target) return show(target, true);
    if (dir > 0) return PAGE === 'home' ? leaveTo('/dj#tour', 'home') : end(true);
    if (PAGE === 'dj' && T.cameFrom) leaveTo('/#tour=last');
  }

  function show(item, animate) {
    if (!item) return end(false);
    const L = list(), rank = Math.max(0, L.findIndex(x => x.idx === item.idx));
    T.cur = item.idx; T.item = item;
    unfold(item.s);
    T.at = box(now(item.s));  // (its tab coming up is not a move to follow: place() puts it there)
    const apply = () => {
      T.h.textContent = item.s.title;
      words(T.p, item.text);
      T.count.textContent = `${rank + 1} of ${L.length}`;
      T.fill.style.width = ((rank + 1) / L.length * 100) + '%';
      const last = rank === L.length - 1;
      T.next.textContent = item.s.next || (last ? (PAGE === 'home' ? 'Library Manager' : 'Done') : 'Next');
      T.back.hidden = rank === 0 && !(PAGE === 'dj' && T.cameFrom);
      T.card.setAttribute('aria-label', `Tour of ${NAME[PAGE]}, step ${rank + 1} of ${L.length}`);
    };
    if (animate && !reduced()) {
      T.body.classList.add('swap');
      setTimeout(() => { if (!T) return; apply(); T.body.classList.remove('swap'); if (!T.settling && T.item === item) layout(true); }, 150);  // the card grew or shrank with the new words
    } else apply();
    place(item, animate);
    T.card.focus({ preventScroll: true });
  }

  async function place(item, animate) {
    const my = ++T.token;
    if (item.els.length) {
      await bringIntoView(item);
      if (!T || my !== T.token) return;
    }
    layout(animate);
  }

  function cardHeight() { return T.card.offsetHeight || 190; }

  function bringIntoView(item) {
    const r = union(item.els);
    const vh = innerHeight, ch = cardHeight();
    const room = phone() ? vh - ch - 30 : vh * 0.7;
    if (r.top >= 56 && r.bottom <= room) return Promise.resolve();
    const want = phone() ? 64 : (r.height < vh * 0.5 ? vh * 0.2 : 72);
    const max = document.documentElement.scrollHeight - vh;
    const to = Math.max(0, Math.min(scrollY + r.top - want, max));
    if (Math.abs(to - scrollY) < 2) return Promise.resolve();
    T.settling = true;
    scrollTo({ top: to, behavior: reduced() ? 'auto' : 'smooth' });
    return new Promise(done => {
      let last = -1, still = 0; const t0 = performance.now();
      const tick = () => {
        still = Math.abs(scrollY - last) < 0.5 ? still + 1 : 0; last = scrollY;
        if (still >= 5 || performance.now() - t0 > 1000) { if (T) T.settling = false; done(); } else requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  }

  // The highlight goes to the element (clamped to the screen); the card goes below, above or beside it.
  function layout(animate) {
    if (!T) return;
    if (T.item && !onTab(T.item.s)) {  // the page went to its other tab under the step: bring the step's back, then place it
      unfold(T.item.s);
      if (onTab(T.item.s)) return void place(T.item, false);
    }
    const vw = innerWidth, vh = innerHeight, ph = phone();
    T.root.classList.toggle('track', !animate);
    const cw = ph ? vw - 24 : Math.min(360, vw - 32);
    T.card.style.width = cw + 'px';
    const ch = cardHeight();
    // re-read the element: the page may have redrawn it since
    const els = T.item ? now(T.item.s) : [];  // unfold() has opened its fold
    const show = T.item.els.length > 0 && els.length > 0;
    let sp;
    if (show) {
      const r = union(els), pad = ph ? 5 : 8;
      const top = Math.max(8, r.top - pad), left = Math.max(8, r.left - pad);
      // A tall section is cut short, unless the card fits above it, so the card always has room.
      const roomAbove = top - 16 - ch >= 12 && !ph;
      const maxH = roomAbove ? vh - top - 8 : Math.max(80, vh - top - ch - (ph ? 24 : 44));
      sp = { top, left, width: Math.min(vw - 8, r.right + pad) - left, height: Math.min(r.bottom + pad - top, maxH, vh - top - 8) };
    } else sp = { top: vh / 2, left: vw / 2, width: 0, height: 0 };
    T.at = box(els);
    T.spot.classList.toggle('none', !show);
    Object.assign(T.spot.style, { top: sp.top + 'px', left: sp.left + 'px', width: sp.width + 'px', height: sp.height + 'px' });
    let top, left;
    if (!show) { top = (vh - ch) / 2; left = (vw - cw) / 2; }
    else if (ph) { top = vh - ch - 12; left = 12; }
    else {
      const gap = 16, clampX = x => Math.max(16, Math.min(x, vw - cw - 16));
      if (sp.top + sp.height + gap + ch <= vh - 12) { top = sp.top + sp.height + gap; left = clampX(sp.left); }
      else if (sp.top - gap - ch >= 12) { top = sp.top - gap - ch; left = clampX(sp.left); }
      else if (sp.left + sp.width + gap + cw <= vw - 12) { left = sp.left + sp.width + gap; top = Math.max(12, Math.min(sp.top, vh - ch - 12)); }
      else if (sp.left - gap - cw >= 12) { left = sp.left - gap - cw; top = Math.max(12, Math.min(sp.top, vh - ch - 12)); }
      else { top = vh - ch - 16; left = clampX(sp.left); }
    }
    T.card.style.top = Math.max(8, top) + 'px';
    T.card.style.left = left + 'px';
  }

  function retrack() {
    if (!T || T.settling || T.pending) return;
    T.pending = requestAnimationFrame(() => { if (T) { T.pending = 0; layout(false); } });
  }
  // Where the step's element is now ('' when it isn't on screen).
  function box(els) {
    if (!els.length) return '';
    const r = union(els);
    return [r.top, r.left, r.width, r.height].map(Math.round).join();
  }
  // The page changed (its tab, or its size): follow only when the step is off its tab or its element moved, so a glide
  // already under way isn't cut short.
  function drift() {
    if (!T || !T.item) return;
    if (!onTab(T.item.s)) return retrack();
    if (box(now(T.item.s)) !== T.at) retrack();
  }

  function onKey(e) {
    if (!T || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); end(true); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); move(1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); move(-1); }
    else if (e.key === 'Tab') {  // the page behind is inert; keep Tab on the card's buttons
      const f = [...T.card.querySelectorAll('button')].filter(b => !b.hidden);
      const i = f.indexOf(document.activeElement);
      e.preventDefault();
      f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length].focus();
    }
  }

  // ---- when it starts -----------------------------------------------------------------------------------------
  function offer() {
    const header = q('main > header');
    if (!header || q('.tour-offer')) return;
    const box = document.createElement('div'); box.className = 'tour-offer'; box.setAttribute('role', 'status');
    const s = document.createElement('span'); s.textContent = 'New: take a one-minute tour of the ' + NAME[PAGE] + '.';
    const go = document.createElement('button'); go.className = 'go'; go.type = 'button'; go.textContent = 'Take the tour';
    const no = document.createElement('button'); no.type = 'button'; no.textContent = 'No thanks';
    go.onclick = () => { box.remove(); tell(PAGE); start(0); };
    no.onclick = () => { box.remove(); tell(PAGE); };
    box.append(s, go, no);
    header.after(box);
  }

  // After the page has drawn its data, and only while someone is looking at it.
  function whenReady(fn) {
    // Wait until the page has stopped filling in (no change for 400 ms, 5 s at most), so the step count doesn't change under the reader.
    const calm = done => {
      let t, cap; const mo = new MutationObserver(() => { clearTimeout(t); t = setTimeout(fin, 400); });
      const fin = () => { mo.disconnect(); clearTimeout(t); clearTimeout(cap); done(); };
      mo.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true });
      t = setTimeout(fin, 700); cap = setTimeout(fin, 5000);
    };
    const go = () => calm(() => { if (document.hidden) document.addEventListener('visibilitychange', () => { if (!document.hidden) fn(); }, { once: true }); else fn(); });
    if (document.readyState === 'complete') go(); else addEventListener('load', go, { once: true });
  }

  const btn = document.getElementById('tourOpen');
  if (btn) btn.onclick = () => start(0);

  const m = /^#tour(?:=(last))?$/.exec(location.hash);
  if (m) {
    history.replaceState(null, '', location.pathname + location.search);  // a refresh must not restart it
    whenReady(() => start(m[1] === 'last' ? 'last' : 0, true));
  } else {
    fetch('/api/tour').then(r => r.json()).then(st => {
      if (st[PAGE] === 'auto') whenReady(() => { if (!T && !document.querySelector('dialog[open]')) start(0); });
      else if (st[PAGE] === 'offer') offer();
    }).catch(e => console.error('The tour could not check if you have seen it:', e));
  }
  window.CrateTour = { start: from => start(from || 0) };
})();
