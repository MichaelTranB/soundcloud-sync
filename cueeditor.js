/* The Library Manager's Cue Editor tab (dj.html): two decks with hot cue pads A-H, as on rekordbox.
 *
 * Each deck plays a song of your music folder (/play), draws its waveform close up with the beat grid (/wave?fine=1)
 * and whole underneath, and shows its pads (/api/dj/padcues). Every change is saved at once as the pads were and as
 * you left them (POST /api/dj/padcues): the next run takes it to rekordbox, the USB, Engine DJ and Serato (cues.py).
 * Times here are on the player's clock; the server turns them into rekordbox's. Quantize (on) puts a cue you set or
 * move on the nearest beat, here and again on the server.
 */
(() => {
  const $ = id => document.getElementById(id);
  const mk = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); kids.forEach(k => k != null && e.append(k)); return e; };
  const LET = 'ABCDEFGH';
  // rekordbox's 16 hot cue colours (cues.py's MENU), in its menu's order
  const MENU = [[49, '#de44cf'], [56, '#b432ff'], [60, '#aa72ff'], [62, '#6473ff'], [1, '#305aff'], [5, '#50b4ff'],
    [9, '#00e0ff'], [14, '#1fa392'], [18, '#10b176'], [22, '#28e214'], [26, '#a5e116'], [30, '#b4be04'],
    [32, '#c3af04'], [38, '#e0641b'], [42, '#e62828'], [45, '#ff127b']];
  const HEX = Object.fromEntries(MENU);
  const NEW_CODE = 22;  // a new cue: rekordbox's green
  const JUMPS = [1, 2, 4, 8, 16, 32, 64, 128];  // beat jump, in beats: shown as beats under a bar, else bars (8 bars: 32)
  const jumpName = n => n < 4 ? n + (n > 1 ? ' beats' : ' beat') : n / 4 + (n > 4 ? ' bars' : ' bar');
  const ZOOM = [16, 32, 64];  // beats across the close-up

  let quant = true, tab = 'lib', active = 0, raf = 0, idle = 0;
  const decks = [0, 1].map(n => ({ n, song: null, audio: null, wave: null, grid: null, shift: 0, pads: Array(8).fill(null),
    mem: [], base: Array(8).fill(null), baseMem: [], saved: Array(8).fill(null), savedMem: [], sel: -1, undo: [], notes: [], jump: 4, zoom: 1, dirty: true,
    naming: -1, saving: 0 }));

  // ---- the player ------------------------------------------------------------------------------------------------
  // As a DJ app plays: the whole song decoded once and played through Web Audio, so a jump, a cue or letting go of
  // the waveform plays from there at once, the sound before fading out over 5 ms (an <audio> element stops to
  // buffer again on every jump: the stutter). Until the song is decoded (about a second), and for a song over 20
  // minutes (a mix: too big to hold) or one the browser can't decode, the <audio> element plays it; it hands over at
  // the next jump, pause or play. It answers as an <audio> element does: currentTime, paused, duration, play(), pause().
  let AC = null;
  const FADE = 0.005, STOP = 0.003, LONGEST = 20 * 60;
  const context = () => AC || (AC = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: 'interactive' }));
  function deckAudio(src) {
    const el = new Audio(src); el.preload = 'auto';
    const me = { onplay: null, onpause: null, onended: null, onloadedmetadata: null, onerror: null };
    let buf = null, next = null, on = false, pos = 0, t0 = 0, node = null, gone = false, rate = 1, loopA = 0, loopB = null;
    let rev = false, lock = false, ke = null, kOn = false;  // reverse; key lock (master tempo): an <audio> element keeps the pitch
    const fire = k => { if (!gone && me[k]) me[k](); }, quit = new AbortController();
    el.onplay = () => { if (!buf) fire('onplay'); }; el.onpause = () => { if (!buf) fire('onpause'); };
    el.onended = () => { if (!buf) fire('onended'); }; el.onerror = () => { if (!buf) fire('onerror'); };
    el.onloadedmetadata = () => { fire('onloadedmetadata'); if (!gone && !(el.duration > LONGEST)) decode(); };
    const lag = () => (AC.outputLatency || 0) + (AC.baseLatency || 0);  // (the time shown is the time heard)
    const clock = () => { if (!on) return pos;  // (the tempo moves it faster or slower; a loop wraps it back)
      if (kOn) { let t = ke.currentTime || 0;  // (key lock: the element's own time, the loop wrapped as it goes round)
        if (loopB != null && pos < loopB && t >= loopB) { t = loopA + (t - loopA) % (loopB - loopA); ke.currentTime = t; }
        return Math.min(buf.duration, t); }
      if (rev) return Math.max(0, pos - Math.max(0, AC.currentTime - t0 - lag()) * rate);
      let t = pos + Math.max(0, AC.currentTime - t0 - lag()) * rate;
      if (loopB != null && pos < loopB && t >= loopB) t = loopA + (t - loopA) % (loopB - loopA);
      return Math.min(buf.duration, t); };
    function fade(len = FADE) {  // the sound playing now fades out (5 ms; 3 ms on pause)
      if (!node) return; const { s, g } = node, t = AC.currentTime; node = null; s.onended = () => { s.disconnect(); g.disconnect(); };
      g.gain.cancelScheduledValues(t); g.gain.setValueAtTime(g.gain.value, t); g.gain.linearRampToValueAtTime(0, t + len); s.stop(t + len + 0.002);
    }
    // key lock with the tempo moved: Web Audio would change the pitch, so the <audio> element plays (it keeps it)
    const viaKe = () => lock && !rev && Math.abs(rate - 1) > 1e-4;
    function kStop() { if (kOn) { kOn = false; ke.pause(); } }
    function kPlay(at) {
      if (!ke) { ke = new Audio(src); ke.preload = 'auto';
        ke.onended = () => { if (kOn) { kOn = false; on = false; pos = buf.duration; fire('onpause'); fire('onended'); } }; }
      ke.preservesPitch = true; ke.playbackRate = rate; ke.currentTime = at; kOn = true; pos = at; ke.play().catch(() => {});
    }
    function start(at) {  // play from `at`, fading in over 5 ms as the sound before fades out
      at = Math.max(0, Math.min(buf.duration, at));
      if (viaKe()) { fade(); kPlay(at); return; }
      kStop();
      const c = context(), s = c.createBufferSource(), g = c.createGain(), t = c.currentTime;
      if (rev) return back(at, c, s, g, t);
      s.buffer = buf; s.connect(g); g.connect(c.destination);
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(1, t + FADE);
      if (s.playbackRate) s.playbackRate.value = rate;
      if (loopB != null && at < loopB) { s.loop = true; s.loopStart = loopA; s.loopEnd = loopB; }
      fade(); s.start(t, at); node = { s, g }; pos = at; t0 = t;
      s.onended = () => { if (node && node.s === s) { node = null; s.disconnect(); g.disconnect(); on = false; pos = buf.duration; fire('onpause'); fire('onended'); } };
    }
    // reverse: the 20 s before `at`, turned round, then the 20 s before that (at the start: paused there)
    function back(at, c, s, g, t) {
      const from = Math.max(0, at - 20), sr = buf.sampleRate, a = Math.floor(from * sr), n = Math.floor(at * sr) - a;
      if (n < 2) { fade(); on = false; pos = 0; fire('onpause'); return; }
      const r = c.createBuffer(buf.numberOfChannels, n, sr);
      for (let ch = 0; ch < buf.numberOfChannels; ch++) { const d = buf.getChannelData(ch), out = r.getChannelData(ch);
        for (let i = 0; i < n; i++) out[i] = d[a + n - 1 - i]; }
      s.buffer = r; s.connect(g); g.connect(c.destination);
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(1, t + FADE);
      if (s.playbackRate) s.playbackRate.value = rate;
      fade(); s.start(t, 0); node = { s, g }; pos = at; t0 = t;
      s.onended = () => { if (node && node.s === s) { node = null; s.disconnect(); g.disconnect();
        if (on && rev && from > 0) start(from); else { on = false; pos = 0; fire('onpause'); } } };
    }
    function take() {  // the decoded song takes over from the <audio> element
      if (!next || buf) return; buf = next; next = null; pos = Math.min(el.currentTime || 0, buf.duration); el.pause();
      el.removeAttribute('src'); el.load();  // (its own copy of the song is let go)
    }
    function decode() {
      fetch(src, { signal: quit.signal }).then(r => r.ok ? r.arrayBuffer() : null).then(b => b && !gone ? context().decodeAudioData(b) : null)
        .then(d => { if (!d || gone) return; next = d; if (el.paused) take(); fire('ondecoded'); }).catch(() => {});  // (else the <audio> element plays on)
    }
    const rebase = () => { if (on && buf) { pos = clock(); t0 = AC.currentTime - lag(); } };  // (the time so far kept, before a change)
    const own = () => { if (!buf && next) { const was = !el.paused; take(); if (was) { on = true; start(pos); } } return !!buf; };  // (the decoded song takes over now)
    Object.defineProperties(me, {
      playbackRate: { get: () => rate, set: v => { v = Math.max(0.25, Math.min(4, +v || 1)); if (v === rate) return; rebase(); const was = kOn; rate = v;
        el.preservesPitch = lock; el.playbackRate = v;
        if (on && buf && viaKe() !== was) return start(pos);  // (key lock: on or off the element as the tempo leaves or reaches ±0)
        if (kOn) ke.playbackRate = v; else if (node && node.s.playbackRate) node.s.playbackRate.value = v; } },
      paused: { get: () => buf ? !on : el.paused },
      duration: { get: () => buf ? buf.duration : el.duration },
      currentTime: {
        get: () => buf ? clock() : el.currentTime,
        set: v => {
          v = Math.max(0, +v || 0);
          if (!buf && next) { const was = !el.paused; take(); if (was) { on = true; start(v); wake().catch(() => {}); return; } }
          if (!buf) { el.currentTime = v; return; }
          v = Math.min(v, buf.duration); if (on) start(v); else pos = v;
        } },
    });
    me.play = () => {
      if (!buf && next && el.paused) take();
      if (!buf) return el.play();
      if (on) return Promise.resolve();
      if (pos >= buf.duration - 0.01) pos = 0;  // (as an <audio> element: played at the end, from the start)
      on = true; start(pos); fire('onplay'); return wake();
    };
    // the browser keeps sound off until a press on the page; if it still refuses, the deck shows paused, not silent
    const wake = () => AC.state !== 'suspended' ? Promise.resolve()
      : AC.resume().catch(e => { if (on) { pos = clock(); on = false; fade(); fire('onpause'); } throw e; });
    me.pause = () => {
      if (!buf && next) { const was = !el.paused; take(); if (was) fire('onpause'); return; }
      if (!buf) return el.pause();
      if (!on) return; pos = clock(); on = false; fade(STOP); kStop(); fire('onpause');
    };
    me.close = () => { gone = true; on = false; quit.abort(); if (AC) fade(); kStop(); buf = next = null; el.pause(); el.removeAttribute('src'); el.load();
      if (ke) { ke.removeAttribute('src'); ke.load(); } };
    me.decoded = () => !!buf;
    // reverse (on the decoded song only: false until it is) and key lock (the pitch kept as the tempo moves)
    me.setReverse = v => { if (!own()) return !v; if (!!v === rev) return true; rebase(); if (kOn) pos = clock(); rev = !!v; if (on) start(pos); return true; };
    me.setLock = v => { lock = !!v; el.preservesPitch = lock; if (on && buf && viaKe() !== kOn) { pos = clock(); start(pos); } };
    // a loop from a to b (b null: none), as a deck's: seamless, on the decoded song only (false until it is)
    me.setLoop = (a, b) => {
      if (!own()) return b == null;
      rebase(); if (kOn) pos = clock(); loopA = a; loopB = b;
      if (node) { node.s.loop = b != null; if (b != null) { node.s.loopStart = a; node.s.loopEnd = b; } }
      return true;
    };
    return me;
  }

  // ---- time and the beat grid ------------------------------------------------------------------------------------
  const per = g => 60 / g.bpm;
  // Bar 1 starts on the song's first downbeat (the grid carried back to the start), as smartedit.bar() counts it
  const firstDown = g => { const bar = 4 * per(g); let f = g.t0 + (((1 - g.b0) % 4 + 4) % 4) * per(g);
    if (f - bar >= -0.02) f -= Math.floor((f + 0.02) / bar) * bar; return f; };
  const snap = (s, g) => { if (!g) return Math.round(Math.max(0, s) * 1000) / 1000;
    const p = per(g); return Math.round((g.t0 + Math.max(0, Math.round((s - g.t0) / p)) * p) * 10000) / 10000; };
  const barAt = (n, g) => g ? firstDown(g) + (n - 1) * 4 * per(g) : null;
  function barBeat(s, g) {
    if (!g || s < firstDown(g) - 0.02) return '';
    const rel = Math.max(0, Math.floor((s - firstDown(g)) / per(g) + 0.02));
    return (Math.floor(rel / 4) + 1) + '.' + (((rel % 4) + 4) % 4 + 1);
  }
  // "Bar number in cue names" (Settings, on unless switched off): a cue's name ends in the bar it starts on, "Drop (17.1)"
  const barsOn = () => ((typeof S !== 'undefined' && S && S.options) || {}).smartBars !== false;
  // ...in the style picked there, {bar} where the bar.beat goes (bartag.py's, the same). (25.1), / 25.1 and - 25.1 are
  // always read back as a bar (a new style never adds a second one); 25.1 alone and your own only while picked
  const BAR_STYLES = { paren: '({bar})', slash: '/ {bar}', dash: '- {bar}', space: '{bar}' };
  const BAR_STRICT = [BAR_STYLES.paren, BAR_STYLES.slash, BAR_STYLES.dash];
  const barCustom = v => { if (typeof v !== 'string') return null; v = v.split(' ').filter(Boolean).join(' ');
    return v.split('{bar}').length === 2 && [...v].length <= 16 && !/[{}\x00-\x1f\x7f-\x9f\u2028\u2029]/.test(v.replace('{bar}', '')) ? v : null; };
  const barTpl = (o = (typeof S !== 'undefined' && S && S.options) || {}) =>
    o.barStyle === 'custom' ? barCustom(o.barCustom) || BAR_STYLES.paren : BAR_STYLES[o.barStyle] || BAR_STYLES.paren;
  const reEsc = t => t.replace(/[.*+?^${}()|[\]\\\/-]/g, '\\$&');
  const barRe = t => { const [pre, post] = t.split('{bar}').map(x => x.trim());
    return new RegExp('^' + (pre ? '(?:(.*?)\\s*)?' + reEsc(pre) + '\\s*' : '(?:(.*?)\\s+)?') + '([0-9]+\\.[0-9]+)' + (post ? '\\s*' + reEsc(post) : '') + '$', 's'); };
  // [the name without its bar, the bar.beat, the style it's in] of a name ending in one of styles ts; else [name, '', null]
  const barHit = (name, ts) => { name = name || '';
    for (const x of new Set(ts)) { const m = barRe(x).exec(name); if (m) return [(m[1] || '').trimEnd(), m[2], x]; }
    return [name, '', null]; };
  // [the name without its bar, the bar.beat] of a name ending in one; else [name, '']
  const splitBar = (name, t = barTpl()) => barHit(name, [...BAR_STRICT, t]).slice(0, 2);
  const barOn = (base, at, t) => { const tag = t.replace('{bar}', at); return base ? base + ' ' + tag : tag; };
  // the name with bar.beat at on its end in the picked style, any bar it ended in replaced
  const addBar = (name, at, t = barTpl()) => barOn(splitBar(name, t)[0], at, t);
  const withBar = (name, s, g) => { const at = barBeat(s, g); return at ? addBar(name, at) : name; };
  // a cue that moved: the bar at the end of its name moves with it, in the style it's in (only a name that ends in
  // (17.1), / 17.1, - 17.1 or the picked style; yours stay); moved before bar 1, the bar comes off its name (as a new cue there has none)
  const renumber = (c, g) => { const [base, was, t] = barHit(c.name, [...BAR_STRICT, barTpl()]); if (!was || !g) return c;
    const at = barBeat(c.s, g); return at !== was ? { ...c, name: at ? barOn(base, at, t) : base } : c; };
  // the bar a time is in (bar 1: the first downbeat, or a hair before it), counted as barBeat counts it
  const barOf = (s, g) => { const d = s - firstDown(g); return Math.floor(Math.floor((Math.abs(d) <= 0.02 ? 0 : d) / per(g) + 0.02) / 4) + 1; };
  // n bars on: the first beat of that bar (a new cue), or the same beat of the bar (the playhead's bar jumps)
  const downbeat = (s, n, g) => barAt(barOf(s, g) + n, g);
  // (the grid's own beats, also before its first marker: bar 1 may start before it)
  // n beats along the grid (on: landing on the grid's nearest beat, so 37.1 and 8 bars on is 45.1, at any tempo and
  // wherever the grid's first beat is); every jump (◀ ▶, −16 −8 +8 +16) goes through here, so they all agree
  const beatsOn = (s, n, g, on) => { const p = per(g), t = s + n * p;
    return Math.max(0, on ? Math.round((g.t0 + Math.round((t - g.t0) / p) * p) * 1000) / 1000 : t); };
  const barsAway = (s, n, g) => beatsOn(s, n * 4, g, true);
  // the letter a new cue at s takes: before the first cue later than it (pads in time order), else the first empty one
  const slot = (pads, s) => { const i = pads.findIndex(c => c && c.s > s + 0.01); return i >= 0 ? i : pads.indexOf(null); };
  // c in at letter `at`, the ones from there down a letter into the first empty pad (null: all 8 full)
  const slide = (pads, at, c) => { const gap = at >= 0 && at <= 7 ? pads.indexOf(null, at) : -1; if (gap < 0) return null;
    const p = pads.slice(); for (let j = gap; j > at; j--) p[j] = p[j - 1]; p[at] = c; return p; };
  const clock = (s, tenths) => { s = Math.max(0, s); const m = Math.floor(s / 60), r = s - m * 60;
    return m + ':' + (tenths ? r.toFixed(1).padStart(4, '0') : String(Math.floor(r)).padStart(2, '0')); };
  // ---- move to bar: the same block in cueeditor.js and m.html (test_cue_type.py keeps them alike) -------------------
  // A bar.beat typed as the labels count it ("19" is 19.1), on the song's own grid: { s, at } or { why }
  const BAR_BEATS = 4;
  function parseBar(text, g, L) {
    if (!g) return { why: 'This song has no beat grid yet.' };
    const t = String(text == null ? '' : text).trim().replace(',', '.');  // (19,1 is 19.1)
    if (!t) return { why: 'Type a bar, like 19.1.' };
    if (/^[-−]/.test(t)) return { why: 'Bars start at 1.' };
    const m = /^(\d{1,5})(?:\.(\d{1,2}))?$/.exec(t);
    if (!m) return { why: 'A bar and a beat, like 19.1 or 20.4.' };
    const bar = +m[1], beat = m[2] == null ? 1 : +m[2];
    if (bar < 1) return { why: 'Bars start at 1.' };
    if (beat < 1 || beat > BAR_BEATS) return { why: 'The beat is 1 to ' + BAR_BEATS + '.' };
    let s = Math.round((barAt(bar, g) + (beat - 1) * per(g)) * 10000) / 10000;
    if (s < 0 && s > -0.03) s = 0;  // bar 1 a hair before the file starts: its first beat is the start
    if (s < 0) return { why: 'That’s before the song starts.' };
    if (!L) return { why: 'Still loading this song: try again in a moment.' };
    if (s >= L) return { why: 'The song ends at ' + (barBeat(L, g) || clock(L)) + '.' };
    return { s, at: bar + '.' + beat };
  }
  // ---- end of move to bar
  // ---- part names: the same block in cueeditor.js and m.html (test_cue_type.py keeps them alike) ----------------------
  // A cue named Build-up, Drop, Breakdown or Outro, with a number or not and its bar on the end or not, is that part.
  // After each edit, every part it touched is numbered again in time order (Build-up 1, Build-up 2...): the bar on
  // each name and every cue's time stay. A lone one has no number unless it had one or the song's other parts do.
  const PARTS = { 'Build-up': '#c3af04', Drop: '#e62828', Breakdown: '#305aff', Outro: '#b432ff' };
  const PART_OF = { 'build-up': 'Build-up', buildup: 'Build-up', 'build up': 'Build-up', drop: 'Drop', breakdown: 'Breakdown', outro: 'Outro' };
  // { kind, word (Build-up as written here; your own name as you wrote it), n, hit, tail: its bar as written, or ''},
  // or null for any other name.
  // split(name): [the name without its bar, the bar]; alias: { 'your name for a part' (lower case): its kind }
  function partOf(name, split, alias) {
    const [base, tail] = split(name || ''), m = /^(.*?)(?:\s+(\d+))?(\s+hit)?$/is.exec(base.trim());
    const w = m[1], kind = (alias && alias[w.toLowerCase()]) || PART_OF[w.toLowerCase()];
    if (!kind || (m[3] && kind !== 'Drop')) return null;
    return { kind, word: PART_OF[w.toLowerCase()] ? kind : w, n: m[2] ? +m[2] : null, hit: !!m[3], tail };
  }
  // the kinds an edit touched: of each cue there before and not after it, or after and not before (same time and name,
  // its bar aside: a bar added on its end renames nothing)
  function partsTouched(before, after, split, alias) {
    const key = c => (+c.s || 0).toFixed(3) + '|' + split(c.name || '')[0], kinds = new Set();
    const look = (xs, ys) => { const there = new Set(ys.filter(Boolean).map(key));
      xs.filter(Boolean).forEach(c => { const p = !there.has(key(c)) && partOf(c.name, split, alias); if (p) kinds.add(p.kind); }); };
    look(before, after); look(after, before);
    return [...kinds];
  }
  // Map(cue => its new name) for each cue of those kinds whose name changes (a Drop's Hit follows its Drop's name; a
  // memory cue at a pad's time is that pad's part, the same number)
  function partNames(cues, kinds, split, alias) {
    const all = cues.filter(Boolean).map(c => ({ c, p: partOf(c.name, split, alias) })).filter(x => x.p).sort((a, b) => a.c.s - b.c.s);
    const out = new Map(), base = new Map(), put = (x, b) => { const n = b + (x.p.tail ? ' ' + x.p.tail : ''); if (n !== x.c.name) out.set(x.c, n); };
    for (const kind of new Set(kinds)) {
      const of = all.filter(x => x.p.kind === kind && !x.p.hit), others = all.some(x => x.p.kind !== kind && x.p.n != null);
      const at = [], slot = x => { if (!at.length || x.c.s - at[at.length - 1] > 0.05) at.push(x.c.s); return at.length; };
      const k = new Map(of.map(x => [x, slot(x)])), many = at.length > 1 || of.some(x => x.p.n != null);
      of.forEach(x => { const b = many || (others && kind !== 'Outro') ? x.p.word + ' ' + k.get(x) : x.p.word;
        base.set(x, b); put(x, b); });
      if (kind === 'Drop') all.filter(x => x.p.hit).forEach(x => { const d = of.filter(y => y.c.s <= x.c.s + 0.01).pop();
        if (d) put(x, base.get(d) + ' Hit'); });
    }
    return out;
  }
  // ---- end of part names
  // the part names as the Cue Editor reads bars (any style it ever wrote, and the one picked now) and your own names for
  // the parts (Options, Customize); a part's name and colour as you set them there
  const partSplit = name => { const [base, at] = barHit(name, [...BAR_STRICT, barTpl()]); return at ? [base, name.slice(base.length).trim()] : [name, '']; };
  const partLooks = () => ((typeof S !== 'undefined' && S && S.options) || {}).smartLook || {};
  const partAlias = () => Object.fromEntries(Object.keys(PARTS).filter(k => (partLooks()[k] || {}).name).map(k => [partLooks()[k].name.toLowerCase(), k]));
  const partLook = k => { const l = partLooks()[k] || {}; return { word: l.name || k, color: l.color || PARTS[k] }; };
  const now = D => D.scrub != null ? D.scrub : D.audio ? D.audio.currentTime || 0 : 0;  // (scrub: moving by hand)
  const length = D => (D.audio && isFinite(D.audio.duration) && D.audio.duration) || (D.wave && D.wave.secs) || 0;
  const tint = c => c.color || '#28e214';  // a cue saved with no colour shows rekordbox's default green
  const light = hex => { const v = parseInt((hex || '#28e214').slice(1), 16); return (0.299 * (v >> 16) + 0.587 * ((v >> 8) & 255) + 0.114 * (v & 255)) > 150; };

  // ---- the page --------------------------------------------------------------------------------------------------
  function build() {
    const root = $('cueEditor');
    const qb = mk('button', { id: 'ceQuant', className: 'ceTog', textContent: 'Quantize' });
    qb.setAttribute('aria-pressed', 'true');
    qb.onclick = () => { quant = !quant; qb.setAttribute('aria-pressed', quant); decks.forEach(D => { D.dirty = true; }); };  // (Move here's beat follows)
    const top = mk('div', { className: 'ceTop' }, qb, mk('div', { id: 'ceSmart' }), mk('span', { id: 'ceBusy', className: 'ceBusy' }), mk('span', { id: 'ceSaid', className: 'ceSaid', role: 'status' }),
      mk('button', { className: 'ceMini ceKeysBtn', textContent: 'Shortcuts', title: 'rekordbox\'s keyboard shortcuts (?)', onclick: () => openKeys() }));
    const waves = mk('div', { className: 'ceWaves' });
    const row = mk('div', { className: 'ceDecks', id: 'ceDecks' });
    for (const D of decks) {
      const w = mk('div', { className: 'ceWave' }, mk('b', { className: 'ceNo', textContent: D.n + 1 }),
        D.cv = mk('canvas', { className: 'ceClose' }), D.ov = mk('canvas', { className: 'ceOver' }),
        D.busy = mk('span', { className: 'ceWait', hidden: true }, mk('span', { className: 'spin' }), 'Loading…'),
        D.zb = mk('span', { className: 'ceZoom' }, zoomBtn(D, -1), zoomBtn(D, 1)));
      D.cv.setAttribute('aria-label', 'Deck ' + (D.n + 1) + ' waveform: drag to move through the song, drag a cue to move it');
      D.ov.setAttribute('aria-label', 'Deck ' + (D.n + 1) + ' whole song: tap to jump');
      waves.append(w); D.wv = w; dropOn(w, D);
      wavePointer(D); overPointer(D);
      row.append(deckPanel(D)); cueMenuOn(D);
    }
    root.append(top, waves, row);
    root.addEventListener('pointerdown', e => { const d = e.target.closest('[data-deck]'); if (d) active = +d.dataset.deck; used = Date.now();
      if (AC && AC.state === 'suspended') AC.resume().catch(() => {}); }, true);  // (a press lets the sound on: ready for later plays)
    addEventListener('resize', () => decks.forEach(D => D.dirty = true));
    document.addEventListener('keydown', keys);
  }
  const zoomBtn = (D, dir) => { const b = mk('button', { className: 'ceMini', textContent: dir < 0 ? '−' : '+' });
    b.setAttribute('aria-label', dir < 0 ? 'Zoom out' : 'Zoom in');
    b.onclick = () => { D.zoom = Math.max(0, Math.min(ZOOM.length - 1, D.zoom - dir)); D.dirty = true; }; return b; };

  function deckPanel(D) {
    const p = D.panel = mk('section', { className: 'ceDeck' }); p.dataset.deck = D.n; dropOn(p, D);
    p.setAttribute('aria-label', 'Deck ' + (D.n + 1));
    // the song: search, or a playlist
    D.find = mk('input', { type: 'search', placeholder: 'Load a song', autocomplete: 'off' });
    D.find.setAttribute('aria-label', 'Deck ' + (D.n + 1) + ': find a song');
    D.list = mk('select'); D.list.setAttribute('aria-label', 'Deck ' + (D.n + 1) + ': playlist');
    D.hits = mk('ul', { className: 'ceHits', hidden: true }); D.hits.setAttribute('role', 'listbox');
    D.find.oninput = () => hits(D); D.find.onfocus = () => hits(D);
    D.find.onkeydown = e => {
      const li = [...D.hits.children]; let i = li.findIndex(x => x.classList.contains('on'));
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); i = Math.max(0, Math.min(li.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)));
        li.forEach((x, j) => x.classList.toggle('on', j === i)); }
      if (e.key === 'Enter' && li.length) { e.preventDefault(); (li[i] || li[0]).onclick(); }
      if (e.key === 'Escape') { D.hits.hidden = true; D.find.blur(); }
    };
    D.find.onblur = () => setTimeout(() => { D.hits.hidden = true; }, 150);
    D.list.onchange = () => { D.find.focus(); hits(D); };
    D.title = mk('div', { className: 'ceTitle' });
    D.meta = mk('div', { className: 'ceMeta' });
    D.note = mk('div', { className: 'ceNote' });
    D.learnRow = mk('div', { className: 'ceLearnRow' });
    D.mix = mk('div', { className: 'ceMix', hidden: true });  // What mixes next (drawMix), opened from the song's ⋯
    const head = mk('div', { className: 'ceHead' }, mk('div', { className: 'ceLoad' }, D.find, D.list, D.hits), D.title, D.meta, D.learnRow, D.note, D.mix);
    // the transport: play / pause, stop, the time, beat jump, a bar to go to
    D.play = mk('button', { className: 'ceBig', textContent: '▶' }); D.play.setAttribute('aria-label', 'Play');
    press(D.play, () => toggle(D));
    D.stopB = mk('button', { className: 'ceBig', textContent: '■', title: 'Back to the cue you touched (again: the start)' }); D.stopB.setAttribute('aria-label', 'Stop: back to the cue');
    press(D.stopB, () => stop(D));
    D.time = mk('span', { className: 'ceTime' });
    const back = mk('button', { className: 'ceMini', textContent: '◀' }), fwd = mk('button', { className: 'ceMini', textContent: '▶' });
    back.setAttribute('aria-label', 'Beat jump back'); fwd.setAttribute('aria-label', 'Beat jump forward');
    press(back, () => jump(D, -1)); press(fwd, () => jump(D, 1));
    D.jumpSel = mk('select', { className: 'ceSmall' }); D.jumpSel.setAttribute('aria-label', 'How far to jump');
    JUMPS.forEach(n => D.jumpSel.append(mk('option', { value: n, textContent: jumpName(n), selected: n === D.jump })));
    D.jumpSel.onchange = () => { D.jump = +D.jumpSel.value; D.jumpSel.blur(); };  // (picked: the deck's keys work again)
    D.bar = mk('input', { type: 'number', min: 1, step: 1, className: 'ceBar', placeholder: '9' });
    D.bar.setAttribute('aria-label', 'Go to bar (its first beat)');
    D.bar.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); goBar(D); } };
    const goB = mk('button', { className: 'ceMini', textContent: 'Go' }); goB.onclick = () => goBar(D);
    const hops = mk('span', { className: 'ceSeg' }); hops.setAttribute('role', 'group'); hops.setAttribute('aria-label', 'Jump bars');
    [-16, -8, 8, 16].forEach(n => { const b = mk('button', { className: 'ceMini', textContent: (n < 0 ? '−' : '+') + Math.abs(n), title: 'Jump ' + Math.abs(n) + ' bars ' + (n < 0 ? 'back' : 'on') + ', on the beat' });
      b.setAttribute('aria-label', b.title); press(b, () => hop(D, n)); hops.append(b); });
    const trans = mk('div', { className: 'ceTrans' }, D.play, D.stopB, D.time, syncRow(D),
      mk('span', { className: 'ceGroup' }, back, D.jumpSel, fwd), mk('span', { className: 'ceGroup' }, mk('span', { className: 'ceDim', textContent: 'Bars' }), hops),
      mk('span', { className: 'ceGroup' }, mk('label', { textContent: 'Bar', htmlFor: '' }), D.bar, mk('span', { className: 'ceDim', textContent: '.1' }), goB));
    // the pads, and what can be done to the one picked
    D.padBox = mk('div', { className: 'cePads' }); new ResizeObserver(() => D.padBox.querySelectorAll('.ceN').forEach(fitName)).observe(D.padBox); D.padBox.setAttribute('role', 'group'); D.padBox.setAttribute('aria-label', 'Hot cues');
    D.tools = mk('div', { className: 'ceTools' }); if (D.n === 0) D.tools.id = 'ceTools';
    p.append(head, trans, D.padBox, D.tools);
    drawPads(D); drawTools(D);
    return p;
  }

  // ---- loading a song --------------------------------------------------------------------------------------------
  function songs() { return (typeof S !== 'undefined' && S && S.songs) || []; }
  // The USB's other songs (put there by rekordbox, Engine DJ, Serato or by hand: usbedit.py): searched with The
  // Crate's, and as their own lists; their cues and grid save straight into every library on the stick.
  const USB = { songs: [], at: 0, busy: false }, isUsb = f => typeof f === 'string' && f.startsWith('usb:');
  const SRC = { '\u0001crate': 'The Crate\'s songs', '\u0001usb': 'Other songs on the USB', '\u0001mac': 'On the USB and in rekordbox here' };
  async function usbSongs(D) {
    if (USB.busy || Date.now() - USB.at < 20000) return;
    USB.busy = true;
    try {
      const j = await fetch('/api/dj/usbsongs').then(r => r.ok ? r.json() : null);
      if (j) { USB.songs = (j.songs || []).map(x => ({ file: x.f, title: x.title, artist: x.artist, bpm: x.bpm, name: x.file, usb: true, mac: x.mac }));
        USB.at = j.busy ? Date.now() - 17000 : Date.now(); }  // (still being read: asked again in a few seconds)
    } catch (e) { /* no USB answer: The Crate's songs only */ } finally { USB.busy = false; }
    if (D && document.activeElement === D.find) hits(D);
  }
  function fillLists(D) {
    const names = new Set(); songs().forEach(s => (s.lists || []).forEach(n => names.add(n)));
    const src = USB.songs.length ? Object.keys(SRC).filter(k => k !== '\u0001mac' || USB.songs.some(s => s.mac)) : [];
    const want = ['', ...src, ...[...names].sort((a, b) => a.localeCompare(b))];
    if (D.list.options.length === want.length) return;
    const was = D.list.value; D.list.textContent = '';
    want.forEach(n => D.list.append(mk('option', { value: n, textContent: SRC[n] || n || 'All songs' })));
    D.list.value = want.includes(was) ? was : '';
  }
  function pool(l) {
    if (!l) return songs().concat(USB.songs);
    if (l === '\u0001crate') return songs();
    if (l === '\u0001usb') return USB.songs;
    if (l === '\u0001mac') return USB.songs.filter(s => s.mac);
    return songs().filter(s => (s.lists || []).includes(l));
  }
  function hits(D) {
    usbSongs(D); fillLists(D);
    const q = D.find.value.trim().toLowerCase(), l = D.list.value;
    if (!q && !l) { D.hits.hidden = true; return; }
    const got = pool(l).filter(s => !q || (s.title + ' ' + (s.artist || '') + ' ' + (s.name || s.file.split('/').pop())).toLowerCase().includes(q)).slice(0, 40);
    D.hits.textContent = '';
    for (const s of got) {
      const li = mk('li', {}, mk('b', { textContent: s.title }), mk('small', { textContent: [s.usb ? 'USB' : '', s.artist, s.bpm ? Math.round(s.bpm * 10) / 10 + ' BPM' : '', s.tone].filter(Boolean).join(' · ') }));
      li.setAttribute('role', 'option');
      li.onmousedown = e => e.preventDefault();
      li.onclick = () => { D.hits.hidden = true; D.find.value = ''; D.find.blur(); load(D, s); };
      D.hits.append(li);
    }
    if (!got.length) D.hits.append(mk('li', { className: 'none', textContent: 'No song matches.' }));
    D.hits.hidden = false;
  }
  const rest = ms => new Promise(go => setTimeout(go, ms));
  // its sound, waveform and cues each show as they come; until all three are in, the deck says Loading…
  function waiting(D) {
    if (D.busy) D.busy.hidden = !D.song || !!((D.ready || D.lost) && (D.wave || D.noWave) && (D.cant || D.audio && D.audio.duration > 0));
  }
  async function waveOf(D, s) {  // (no answer: asked again until it comes or another song is on)
    for (let n = 0; D.song === s; n++) {
      const r = await fetch('/wave?fine=1&f=' + encodeURIComponent(s.file), { signal: AbortSignal.timeout(90000) }).catch(() => null);
      const w = r && r.ok ? await r.json().catch(() => null) : null;
      if (D.song !== s) return;
      if (w || (r && r.status < 500 && !r.ok)) { D.wave = w && bandWave(w); D.noWave = !D.wave; D.dirty = true; return waiting(D); }
      await rest(Math.min(8000, 500 * 2 ** n));
    }
  }
  function soundOf(D, s, from) {  // from: where it was, when its sound broke off and is fetched again
    const src = '/play?f=' + encodeURIComponent(s.file), a = D.audio = deckAudio(src);
    if (D.keylock) a.setLock(true);
    a.onplay = a.onended = () => { drawTrans(D); loop(); }; a.onpause = () => { D.ride = false; drawTrans(D); loop(); };
    a.onloadedmetadata = () => { if (from) { a.currentTime = from; from = 0; } if (D.tempo) retime(D); D.dirty = true; waiting(D); drawTrans(D); };
    a.onerror = async () => {  // (a kind it can't play, or only no answer from a busy app: asked which)
      const at = a.currentTime || from || 0, known = a.duration > 0;
      const r = known ? null : await fetch(src, { headers: { Range: 'bytes=0-0' }, signal: AbortSignal.timeout(20000) }).catch(() => null);
      if (D.audio !== a) return;
      if (r && r.status < 500) { D.cant = 'This kind of file doesn\'t play here.'; return drawHead(D); }
      await rest(3000); if (D.audio === a) { a.close(); soundOf(D, s, at); drawTrans(D); }
    };
  }
  async function load(D, s, sure) {  // sure: not asked (a file that changed under it)
    if (!sure && !await leave(D, s)) return;
    if (!undoing && (!D.song || D.song.file !== s.file)) lastLoad = { n: D.n, s: D.song, t: Date.now() };  // (⌘Z: Undo track load)
    D.gone = null;
    if (D.audio) D.audio.close();
    clearTimeout(D.letGo);
    if (D.gridT) sendGrid(D);  // (a grid change still waiting goes out for the song it was made on)
    Object.assign(D, { song: s, wave: null, noWave: false, lost: false, cant: '', ovKey: '', scrub: null, glide: null, resume: false, vt: null, grid: null, pads: Array(8).fill(null), base: Array(8).fill(null), mem: [], baseMem: [], saved: Array(8).fill(null), savedMem: [],
      sel: -1, undo: [], notes: [], naming: -1, dirty: true, ready: false, gridEdited: false, gridUndo: false, taps: null,  // ready: its cues have come (no edits before)
      cue: null, cueHeld: false, ride: false, loopIn: null, loopOut: null, looping: false, tempo: 0, bend: 0, reverse: false, slip: null, metroAt: null });  // (sync and key lock stay with the deck)
    const turn = D.turn = (D.turn || 0) + 1, mine = () => D.song === s && D.turn === turn;  // (loaded once more meanwhile: that load goes on)
    handOver(D);
    soundOf(D, s);
    drawHead(D); drawPads(D); drawTools(D); drawTrans(D); busy();  // (a Fill on the song before isn't going now)
    document.dispatchEvent(new CustomEvent('crate:deckload', { detail: { n: D.n, file: s.file } }));  // (the playlist box marks it)
    waveOf(D, s);
    while (mine() && pending(s.file).length) await rest(100);  // (its own save still going in: its cues are read after it)
    const came = await refresh(D, mine);
    if (!mine()) return;
    if (came) giveUndo(D);
    resend();
    for (const k of ['stale', 'gridStale']) if (D[k] && D[k].s !== s && D[k].s.file === s.file) D[k].s = s;  // (yours, kept: Reload)
    if (D.stale && D.stale.s === s || D.gridStale && D.gridStale.s === s) stale(D);
    follow(); drawSync(D);
  }
  async function refresh(D, still) {  // still(): checked when the answer comes; false leaves the deck as it is
    const s = D.song; if (!s) return false;
    let r, c = null;
    for (let n = 0; !c; n++) {  // (no answer: asked again until it comes or another song is on)
      if (n) await new Promise(go => setTimeout(go, Math.min(8000, 250 * 2 ** n)));
      if (D.song !== s || (still && !still())) return false;
      r = await fetch('/api/dj/padcues?f=' + encodeURIComponent(s.file), { signal: AbortSignal.timeout(30000) }).catch(() => null);
      c = r && r.ok ? await r.json().catch(() => null) : null;
      if (D.song === s && r && !r.ok && r.status < 500) { D.lost = true; drawHead(D); return say(D, 'This song isn\'t on your Mac any more.', true); }
    }
    if (D.song !== s || (still && !still())) return false;
    D.lastOk = D.mark = null;  // (the next save is built on this copy)
    try {
      D.pads = c.pads; D.base = c.pads.map(x => x && { ...x }); D.mem = c.mem; D.baseMem = c.mem.map(x => ({ ...x }));
      D.saved = D.base.map(x => x && { ...x }); D.savedMem = D.baseMem.map(x => ({ ...x }));
      D.loaded = c.loaded || 0;  // (a USB song: when it was read, so a cue set on a deck since then is kept)
      seen(D, 'cue', s.file, c.v);
      if (!D.gridT && !D.gridBusy) { D.grid = c.grid; gridWas(D, s.file, c.grid); D.gridEdited = !!c.gridEdited; D.gridUndo = !!c.gridUndo; seen(D, 'grid', s.file, c.gv); }
      D.shift = c.shift; D.notes = c.notes || [];
      D.ready = true; D.dirty = true; drawHead(D); drawPads(D); drawTools(D);
      return true;
    } catch (e) { say(D, 'This song\'s cues didn\'t load. Load it again in a moment.', true); }
  }
  const WHEEL = { C: '8B', G: '9B', D: '10B', A: '11B', E: '12B', B: '1B', 'F#': '2B', 'C#': '3B', Ab: '4B', Eb: '5B', Bb: '6B', F: '7B',
    Am: '8A', Em: '9A', Bm: '10A', 'F#m': '11A', 'C#m': '12A', Abm: '1A', Ebm: '2A', Bbm: '3A', Fm: '4A', Cm: '5A', Gm: '6A', Dm: '7A' };
  function drawHead(D) {
    const s = D.song;
    D.title.textContent = ''; D.meta.textContent = ''; drawMix(D); waiting(D);
    if (!s) { D.title.append(mk('span', { className: 'ceDim', textContent: 'Deck ' + (D.n + 1) + ' is empty' })); D.note.textContent = ''; drawLearn(D); return; }
    D.title.append(mk('div', { className: 'ceSong' }, mk('b', { textContent: s.title, title: s.title }), songBtn(D)), mk('span', { textContent: s.artist || '' }));
    const bpm = D.grid ? D.grid.bpm : s.bpm;
    D.meta.append(mk('span', {}, mk('b', { textContent: bpm ? (Math.round(bpm * 100) / 100).toFixed(bpm % 1 ? 2 : 1) : '—' }), ' BPM'),
      mk('span', {}, mk('b', { textContent: s.tone ? (WHEEL[s.tone] || '') + ' ' + s.tone : '—' })));
    const lib = onMac(s.file) || s;  // its energy (energy.py), a red edge when it's yours
    if (lib.energy) D.meta.append(mk('span', { className: lib.energyMine ? 'ceMine' : '', title: 'Energy ' + lib.energy + ' of 10' + (lib.energyMine ? ' (yours)' : '') },
      mk('b', { textContent: lib.energy }), ' Energy'));
    D.note.textContent = [...D.notes, D.cant].filter(Boolean).join(' ');
    drawLearn(D);
  }
  // ---- the song's ⋯: the Library's own menu (songmenu.js) with its items and confirm lines (dj.html deckItems) --
  const onMac = f => songs().find(x => x.file === f && x.only !== 'usb');
  // the same song under a new file name (FLAC made AIFF, a USB-safe rename): found by its SoundCloud key
  const moved = s => s.key && !s.key.startsWith('file:') && songs().find(x => x.key === s.key && x.only !== 'usb');
  function songBtn(D) {
    if (typeof songMenu !== 'function' || typeof deckItems !== 'function' || isUsb(D.song.file)) return null;
    const s = D.song, b = songMenu('deck' + D.n + ':' + s.file, s.title,
      () => [mixItem(D), ...deckItems(onMac(s.file) || s)].map(it => it && it.run ? { ...it, run: async () => { const n = $('note'); if (n) n.textContent = ''; const r = await it.run(); said(); return r; } } : it));
    b.classList.add('ceDots'); return b;
  }
  // ---- What mixes next (mixnext.js): the songs that fit this deck's song; each one Load on the other deck or + Playlist
  const mixItem = D => globalThis.crateMix && { label: 'What mixes next', hint: 'Songs that fit its key, tempo and energy', run: () => { D.mixOn = true; drawMix(D); } };
  function drawMix(D) {
    const s = D.song && !isUsb(D.song.file) && (onMac(D.song.file) || D.song);
    D.mix.hidden = !D.mixOn || !s || !globalThis.crateMix;
    if (D.mix.hidden) { D.mix.textContent = ''; return; }
    const to = decks[1 - D.n], x = mk('button', { className: 'ceX', textContent: '×', title: 'Close' });
    x.setAttribute('aria-label', 'Close What mixes next');
    x.onclick = () => { D.mixOn = false; drawMix(D); };
    const fits = crateMix.next(s, songs().filter(o => o.only !== 'usb'));
    D.mix.replaceChildren(mk('div', { className: 'ceMixHead' }, mk('span', { textContent: 'What mixes next' }), x));
    if (!fits.length) D.mix.append(mk('div', { className: 'ceDim', textContent: s.tone || s.bpm ? 'Nothing fits it yet.' : 'No key or tempo yet.' }));
    for (const f of fits) {
      const go = mk('button', { textContent: 'Load on deck ' + (to.n + 1) });
      go.onclick = () => { active = to.n; to.gone = null; load(to, f); };
      const add = mk('button', { className: 'ceAdd', textContent: '+ Playlist', title: 'Add to playlist' });
      add.onclick = async () => {
        try { const items = await myLists.pick([f.file], t => { const n = $('note'); if (n) { n.textContent = t; n.className = 'note'; } said(); });
          songMenuOpen('mix' + D.n + ':' + f.file, f.title, () => items, add); }
        catch (e) { say(D, (e && e.message) || "Your playlists didn't load. Try again.", true); }
      };
      D.mix.append(mk('div', { className: 'ceMixRow' },
        mk('b', { title: f.title + (f.artist ? ' · ' + f.artist : ''), textContent: f.title }),
        mk('span', { textContent: (f.bpm ? Math.round(f.bpm) : '—') + ' · ' + (WHEEL[f.tone] || f.tone || '—') + (f.energy ? ' · E' + f.energy : '') }),
        go, globalThis.myLists && typeof songMenuOpen === 'function' ? add : ''));
    }
  }
  // what the Library said about it (done, and its Undo) is said here, where you are looking
  function said() { const n = $('note'), e = $('ceSaid'); if (!n || !e || !n.textContent) return;
    clearTimeout(say.t); e.classList.toggle('bad', n.classList.contains('bad')); e.replaceChildren(...n.childNodes); n.className = 'note'; }
  // A song taken off the Mac (Remove from Mac, Delete everywhere, thrown back) leaves its deck; its Undo puts it back.
  function gone(D) {
    if (typeof S === 'undefined' || !S || !S.songs || !S.songs.length) return;
    if (D.song && String(D.song.file).startsWith('usb:')) return;  // (a USB song: not one of The Crate's)
    if (D.song && !onMac(D.song.file)) { const s = D.song, m = moved(s);
      if (m) { load(D, m, true); say(D, 'Its file changed (' + m.file.split('.').pop().toUpperCase() + '): loaded again on deck ' + (D.n + 1) + '.'); } else { unload(D); D.gone = s; } }
    else if (!D.song && D.gone) { const s = onMac(D.gone.file); if (s) { D.gone = null; load(D, s); say(D, 'Back on deck ' + (D.n + 1) + '.'); } }
  }
  // a new song (or none) on the deck that leads the sync: the other deck leads now, as rekordbox does
  function handOver(D) { if (!D.master) return; D.master = false; const O = other(D); if (O.song) O.master = true; follow(); decks.forEach(drawSync); }
  function unload(D) {
    if (D.gridT) sendGrid(D);
    if (D.audio) D.audio.close();
    clearTimeout(D.letGo);
    Object.assign(D, { song: null, audio: null, wave: null, ovKey: '', grid: null, scrub: null, glide: null, resume: false, vt: null, pads: Array(8).fill(null),
      mem: [], sel: -1, undo: [], notes: [], cant: '', naming: -1, fill: null, dirty: true, ready: false, reverse: false, slip: null, bend: 0, bendKey: null, cueKey: null, cueHeld: false });
    handOver(D);
    drawHead(D); drawPads(D); drawTools(D); drawTrans(D); busy();
  }
  function drawTrans(D) {
    const on = D.audio && !D.audio.paused;
    D.play.textContent = on ? '❚❚' : D.reverse ? '◀' : '▶'; D.play.setAttribute('aria-label', on ? 'Pause' : D.reverse ? 'Play in reverse' : 'Play');
    D.play.disabled = D.stopB.disabled = !D.song;
    const t = now(D), bb = barBeat(t, D.grid);
    D.time.textContent = D.song ? clock(t, true) + (bb ? '  ' + bb : '') + '   −' + clock(length(D) - t, true) : '';
  }

  // ---- playing ---------------------------------------------------------------------------------------------------
  // the transport acts the moment the button goes down, as a deck's does (a click waits for the button to come up);
  // from the keyboard (Enter, Space on the button: a click with no pointer) as before
  const press = (b, go) => { b.onpointerdown = e => { if (e.button === 0) go(); }; b.onclick = e => { if (!e.detail) go(); }; };
  function toggle(D) { if (!D.audio) return;
    if (D.scrub != null) { clearTimeout(D.letGo); D.resume = !D.resume; return release(D); }  // mid-swipe: plays from there, or stays
    D.audio.paused ? D.audio.play().catch(() => {}) : D.audio.pause(); drawTrans(D); }
  // Stop: back to the cue you last touched, paused; pressed there, back to the start
  function stop(D) { if (!D.audio) return; D.resume = false; D.audio.pause(); const c = D.sel >= 0 && D.pads[D.sel];
    seek(D, c && Math.abs(now(D) - c.s) > 0.05 ? c.s : 0); }
  function seek(D, s) { if (!D.audio) return; D.ride = false; if (D.scrub != null) { clearTimeout(D.letGo); release(D); }
    D.audio.currentTime = Math.max(0, Math.min(length(D) || s, s)); retime(D); D.dirty = true; drawTrans(D); }
  // ◀ ▶: the length picked, along the beat grid from the playhead. Playing, it moves exactly that many beats, so the
  // music stays in time (as a deck's beat jump); stopped, it lands on the beat (Quantize on)
  function jump(D, dir) { if (!D.audio) return; seek(D, D.grid ? beatsOn(now(D), dir * D.jump, D.grid, quant && D.audio.paused) : now(D) + dir * D.jump * 0.5); }
  // −16 −8 +8 +16: that many bars from the playhead (a pad just touched: from its cue); stopped, on the beat
  function hop(D, n) {
    if (!D.audio) return;
    if (!D.grid) return say(D, 'This song has no beat grid yet.', true);
    seek(D, D.audio.paused ? barsAway(now(D), n, D.grid) : beatsOn(now(D), n * 4, D.grid, false));
  }
  function goBar(D) {
    const n = parseInt(D.bar.value, 10); if (!D.song || !(n >= 1)) return;
    const at = barAt(n, D.grid);
    if (at == null) return say(D, 'This song has no beat grid yet.', true);
    seek(D, at);
  }

  // ---- the pads --------------------------------------------------------------------------------------------------
  function drawPads(D) {
    const typing = D.padBox.querySelector('.ceName');
    if (typing && D.naming >= 0 && typing === document.activeElement) return;  // a rename is being typed
    D.padBox.textContent = ''; D.padBox.inert = D.tools.inert = !!D.song && !D.ready;
    D.pads.forEach((c, i) => {
      const b = mk('button', { className: 'cePad' + (c ? '' : ' empty') + (i === D.sel ? ' sel' : '') });
      b.dataset.i = i;
      if (c) { b.style.setProperty('--c', tint(c)); b.classList.toggle('dark', light(tint(c))); }
      b.append(mk('span', { className: 'ceL', textContent: LET[i] }));
      if (c && c.smart) b.append(mk('span', { className: 'ceStar', textContent: '✦', title: 'A smart cue: The Crate set it' }));
      if (D.naming === i) {
        const inp = mk('input', { className: 'ceName', value: c ? c.name || '' : '', maxLength: 40 });
        inp.setAttribute('aria-label', 'Name of cue ' + LET[i]);
        let done = false;
        const end = ok => { if (done) return; done = true; D.naming = -1; if (ok && c && inp.value.trim() !== (c.name || '')) change(D, () => { D.pads[i] = { ...c, name: inp.value.trim() }; delete D.pads[i].smart; }); else drawPads(D); };
        inp.onkeydown = e => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); end(true); } if (e.key === 'Escape') { e.preventDefault(); end(false); } };
        // the box sits inside the pad's button, and Chromium turns a space or Enter let go there into a click on the pad
        // (a jump to its cue: the music stutters); the space is already typed by then, so stop the button's part
        inp.onkeyup = e => { e.stopPropagation(); if (e.key === ' ' || e.key === 'Enter') e.preventDefault(); };
        inp.onblur = () => end(true);
        inp.onclick = e => e.stopPropagation();
        b.append(inp);
        setTimeout(() => { inp.focus(); inp.select(); }, 0);
      } else { const n = mk('span', { className: 'ceN' }), nm = c ? c.name || '' : '', [t, at] = splitBar(nm);
        n.dataset.t = at ? t : nm; n.dataset.b = at ? nm.slice(t.length).trim() : ''; b.append(n); }
      b.setAttribute('aria-label', 'Cue ' + LET[i] + (c ? ' ' + (c.name || '') + ' at ' + clock(c.s) : ', empty: set a cue here'));
      b.onclick = e => {
        if (D.naming === i) return;  // never while its name is being typed (see onkeyup)
        if (e.detail < 2) D.woke = !!D.audio && D.audio.paused && !D.resume;  // (a double-click's first press
        // started it; a playing deck is paused while a swipe glides)
        pad(D, i);
      };
      if (c) { b.draggable = true; b.ondragstart = e => { e.dataTransfer.setData('text/plain', 'pad' + i); e.dataTransfer.effectAllowed = 'move'; D.dragging = i; }; }
      b.ondragend = () => { D.dragging = -1; D.padBox.querySelectorAll('.over').forEach(x => x.classList.remove('over')); };
      b.ondragover = e => { if (D.dragging >= 0 && D.dragging !== i) { e.preventDefault(); b.classList.add('over'); } };
      b.ondragleave = () => b.classList.remove('over');
      b.ondrop = e => { e.preventDefault(); b.classList.remove('over'); const from = D.dragging; D.dragging = -1; if (from >= 0) moveTo(D, from, i); };
      b.ondblclick = () => {  // a rename: a paused deck stays paused
        if (!D.pads[i]) return;
        if (D.woke && D.audio) { D.audio.pause(); seek(D, D.pads[i].s); }
        D.sel = i; D.naming = i; drawPads(D); drawTools(D);
      };
      D.padBox.append(b);
    });
    D.padBox.querySelectorAll('.ceN').forEach(fitName);
  }
  // a cue's name in two lines at most, as rekordbox shows it: a longer one is cut with "…", never its bar ("(53.1)")
  function fitName(n) {
    const t = n.dataset.t, b = n.dataset.b, put = s => { n.textContent = s; if (b) n.append(mk('span', { className: 'ceAt', textContent: b })); };
    const fits = () => n.scrollHeight <= n.clientHeight + 1;
    put(t + (t && b ? ' ' : ''));
    if (!n.clientHeight || fits()) return;  // (not on screen yet: fitted when it is)
    const ch = Array.from(t), cut = k => ch.slice(0, k).join('').trimEnd() + '… ';  // (by code point, so a plain emoji is never cut in half)
    let lo = 0, hi = ch.length;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; put(cut(m)); if (fits()) lo = m; else hi = m - 1; }
    put(lo ? cut(lo) : '');
  }
  // a press on a pad (mouse, touch or its key): its cue plays from there, paused or not, as in rekordbox; an empty
  // one is set at the playhead. D.ride: the press started the deck, so for a few seconds Add before / after still count
  // from its cue ({ s: that cue, at: the playhead then }), till a pause, a jump or a loop
  function pad(D, i) {
    if (!D.song) return;
    const c = D.pads[i];
    if (c) {
      const ride = D.audio && D.audio.paused && !D.resume || riding(D) || D.cueHeld;
      if (D.cueHeld) D.keepPlay = true;  // (as Play does: CUE let go, it plays on)
      D.sel = i; seek(D, c.s); D.ride = ride && { s: c.s, at: c.s };
      if (D.audio && D.audio.paused) { D.audio.play().catch(() => {}); drawTrans(D); }
      drawPads(D); drawTools(D); return;
    }
    const s = quant ? snap(now(D), D.grid) : Math.round(now(D) * 1000) / 1000;
    const at = D.pads.indexOf(null);  // no gaps: an empty pad's cue goes on the first empty letter
    D.sel = at;
    change(D, () => { D.pads[at] = fresh(s, D); });
  }
  const riding = D => D.ride && !D.looping && Math.abs(now(D) - D.ride.at) < 6;
  const fresh = (s, D) => ({ s, name: barsOn() ? withBar('', s, D.grid) : '', code: NEW_CODE, color: HEX[NEW_CODE] });
  // Adding is one press: the cue goes on the beat, named as usual, and the pads after it move down a letter, to the
  // first empty pad (all eight full: nothing is pushed off H). Rename, Move to and Undo are there afterwards.
  const FULL = 'All 8 pads are full: delete or move one first.';
  const here = D => quant ? snap(now(D), D.grid) : Math.round(now(D) * 1000) / 1000;
  const where = (s, D) => barBeat(s, D.grid) || clock(s, true);
  function put(D, s, at) {  // (at: the letter; none: in time order). The pad it ends on, or -1
    if (!D.song || !D.ready) return -1;
    const twin = D.pads.findIndex(c => c && Math.abs(c.s - s) < 0.05);
    if (twin >= 0) { D.sel = twin; drawPads(D); drawTools(D); say(D, LET[twin] + ' is already on ' + where(s, D) + '.'); return twin; }
    const i = at == null ? slot(D.pads, s) : at, p = slide(D.pads, i, fresh(s, D));
    if (!p) { say(D, FULL, true); return -1; }
    change(D, () => { D.pads = p; D.sel = i; });
    say(D, '✓ Added ' + LET[i] + ' on ' + where(s, D) + '.');
    return i;
  }
  // Add before / after the pad you touched, at the playhead's beat; with the playhead still on that cue, 8 bars
  // before / after it (or just pressed, and playing since). Nothing touched: at the playhead, in time order.
  function add(D, before) {
    const c = D.sel >= 0 ? D.pads[D.sel] : null;
    const ride = c && riding(D) && D.ride.s === c.s;
    if (c && D.grid && (ride || Math.abs(now(D) - c.s) < 0.1)) {  // the playhead follows (paused), so pressing again goes 8 bars on
      const i = quick(D, before ? -8 : 8);
      if (i >= 0 && D.audio && D.audio.paused) seek(D, D.pads[i].s);
      else if (i >= 0 && ride) D.ride = { s: D.pads[i].s, at: now(D) };
      return;
    }
    put(D, here(D), c ? (before ? D.sel : D.sel + 1) : null);
  }
  // −16 −8 +8 +16: a cue that many bars from the pad you touched (else the playhead), on the bar's first beat
  function quick(D, n) {
    if (!D.song) return -1;
    if (!D.grid) { say(D, 'This song has no beat grid yet.', true); return -1; }
    const c = D.sel >= 0 ? D.pads[D.sel] : null;
    let s = Math.round(downbeat(c ? c.s : now(D), n, D.grid) * 10000) / 10000;
    if (s < 0 && s > -0.03) s = 0;  // bar 1 a hair before the file starts: its first beat is the start
    if (s < 0 || (length(D) && s > length(D))) { say(D, n < 0 ? 'That’s before the song starts.' : 'That’s past the end of the song.', true); return -1; }
    return put(D, s, null);
  }
  // Delete: the cues after it move up a letter, so there's never a gap
  async function del(D) {
    const i = D.sel, c = i >= 0 && D.pads[i]; if (!c) return;
    const after = D.pads.slice(i + 1).some(Boolean);
    if (!await ask({ title: 'Delete cue ' + cueName(D, i) + '?', text: 'It comes off this song' + (after ? '; the cues after it move up a letter.' : '.'),
      note: 'Undo (↶) brings it back.', yes: 'Delete' })) return;
    if (D.pads[i] !== c) return;  // (the pads changed meanwhile: nothing is deleted)
    change(D, () => {
      const p = D.pads.slice(); p[i] = null; let j = i;
      while (j < 7 && p[j + 1]) { p[j] = p[j + 1]; p[j + 1] = null; j++; }
      D.pads = p; D.sel = p[i] ? i : Math.max(-1, i - 1);
    });
    did(D, '✓ Deleted ' + LET[i] + (c.name ? ' "' + c.name + '"' : '') + '.');
  }
  // Move a cue to another letter: the ones between move over one (dragged onto a pad, or Move to)
  const ask = o => typeof askFirst === 'function' ? askFirst(o) : Promise.resolve(window.confirm(o.title)).then(y => y && o.go ? o.go().then(() => true) : y);
  const cueName = (D, i) => LET[i] + (D.pads[i] && D.pads[i].name ? ' "' + D.pads[i].name + '"' : '');
  function moveTo(D, i, j) {
    const last = D.pads.reduce((n, c, k) => c ? k : n, -1);
    j = Math.min(j, last);
    if (i === j || !D.pads[i]) return;
    change(D, () => { const p = D.pads.slice(); const [c] = p.splice(i, 1); p.splice(j, 0, c); D.pads = p; D.sel = j; });
  }
  // Change to: the cue becomes that part, in its colour, named and numbered as the parts are (change() numbers them)
  const partNow = c => { const p = partOf(c && c.name, partSplit, partAlias()); return p && !p.hit ? p.kind : null; };
  // rekordbox's menu colour nearest a colour (as the server picks one, cues.code)
  const rgb = h => [1, 3, 5].map(k => parseInt(String(h).slice(k, k + 2), 16) || 0);
  const menuCode = h => { const [r, g, b] = rgb(h); let best = NEW_CODE, d = Infinity;
    for (const [k, x] of MENU) { const [R, G, B] = rgb(x), e = (r - R) ** 2 + (g - G) ** 2 + (b - B) ** 2; if (e < d) { d = e; best = k; } }
    return best; };
  function retype(D, i, kind) {
    const c = D.pads[i]; if (!c || partNow(c) === kind) return;
    const { word, color } = partLook(kind), code = menuCode(color);
    const tail = partSplit(c.name || '')[1], name = barsOn() && D.grid ? withBar(word, c.s, D.grid) : tail ? word + ' ' + tail : word;
    change(D, () => { const n = { ...c, name, code, color: HEX[code] || color }; delete n.smart; D.pads[i] = n; D.sel = i; });
    did(D, '✓ ' + LET[i] + ' is now "' + (D.pads[i] ? D.pads[i].name : name) + '".');
  }
  function recolor(D, code) {
    const i = D.sel; if (i < 0 || !D.pads[i]) return;
    change(D, () => { D.pads[i] = { ...D.pads[i], code, color: HEX[code] }; });
  }
  // ---- right-click (or hold) a cue, on its pad or its flag: Move to bar, Rename, Change to, Colour, Delete ------
  // the ✓ of a menu action, with Undo beside it; said again once the save is through (it would say "Saved" over it)
  const did = (D, text) => { D.did = { text, rev: D.rev }; tick(D); };
  function tick(D, more) {
    const d = D.did; if (!d) return false; say(D, d.text + (more ? ' ' + more : '')); const e = $('ceSaid');
    if (e && D.undo.length && D.rev === d.rev) { const u = mk('button', { className: 'ceUndo', textContent: 'Undo' });
      u.onclick = () => { if (D.did !== d || D.rev !== d.rev) { u.remove(); return; }  // (another edit came since: ↶ is for that one)
        D.did = null; undo(D); say(D, 'Undone.'); }; e.append(' ', u); }
    return true;
  }
  async function moveToBar(D, i, r) {  // r: parseBar's answer. True once it's done (or nothing to do)
    const c = D.pads[i]; if (!c) return false;
    if (Math.abs(c.s - r.s) < 0.0005) { say(D, LET[i] + ' is already on ' + r.at + '.'); return true; }
    const other = D.pads.findIndex((x, k) => k !== i && x && Math.abs(x.s - r.s) < 0.05);
    if (other >= 0 && !await ask({ title: 'Move ' + cueName(D, i) + ' onto ' + r.at + '?', text: cueName(D, other) + ' is already there. Both stay, on the same beat.',
      note: 'Undo (↶) puts ' + LET[i] + ' back.', yes: 'Move' })) return false;
    if (D.pads[i] !== c) return false;  // (the pads changed meanwhile: nothing moves)
    change(D, () => { const n = renumber({ ...c, s: r.s }, D.grid); delete n.ms; delete n.smart;  // a loop's end moves with it
      if (c.end != null) n.end = c.end + Math.round((r.s - c.s) * 1000); D.pads[i] = n; D.sel = i; });
    did(D, '✓ Moved ' + LET[i] + ' to ' + r.at + '.');
    return true;
  }
  // Move here: the cue to the playhead, on the beat as a new cue lands; its letter, name and colour stay and the bar
  // in its name follows (Move to bar's own move). The cue menu's first item, the edit row's Move, ⌃M. Each label
  // shows the playhead's bar as it plays or is dragged (live()), off while the playhead is on that cue.
  const hereAt = D => { const s = here(D); return { s, at: where(s, D) }; };
  const onIt = (D, c) => !c || Math.abs(c.s - here(D)) < 0.05;
  const hereText = D => 'Move here (' + hereAt(D).at + ')';
  function moveHere(D, i = D.sel) {
    if (!D.song || !D.ready) return;
    if (!D.pads[i]) return say(D, 'Pick a pad first.', true);
    return moveToBar(D, i, hereAt(D));
  }
  function paint(D, b, i) {  // (only what changed is touched: this runs every frame while it plays)
    if (!b.dataset.here) return; const c = D.pads[i], t = c ? hereText(D) : 'Move here', off = onIt(D, c);
    if (b.textContent !== t) b.textContent = t; if (b.disabled !== off) b.disabled = off;
  }
  const live = D => (D.here || []).forEach(([b, i]) => { if (b.isConnected) paint(D, b, i); });
  // Add bar (25.1): the cue's own bar on the end of its name, in the style picked in Settings; a name already ending
  // in a bar gets the right one instead, in the style it has (Update bar). Saved as your own rename. Null when there's
  // nothing to do.
  const barItem = (D, c) => { const at = D.grid ? barBeat(c.s, D.grid) : '', had = splitBar(c.name)[1];
    return at && had !== at ? (had ? 'Update bar (' : 'Add bar (') + at + ')' : null; };
  function tagBar(D, i) {
    const c = D.pads[i], at = c && D.grid ? barBeat(c.s, D.grid) : ''; if (!at) return;
    const [base, had, t] = barHit(c.name, [...BAR_STRICT, barTpl()]), name = had ? barOn(base, at, t) : addBar(c.name || '', at);
    if (name === (c.name || '')) return;
    change(D, () => { D.pads[i] = { ...c, name }; delete D.pads[i].smart; D.sel = i; });
    did(D, '✓ ' + LET[i] + ' is now "' + name + '".');
  }
  let menu = null;  // the open cue menu: { box, out, back }
  function closeMenu(focus) {
    if (!menu) return; const m = menu; menu = null; m.box.remove();
    document.removeEventListener('pointerdown', m.out, true); window.removeEventListener('resize', m.out);
    if (!focus) return; const p = m.D.padBox.querySelector('.cePad[data-i="' + m.i + '"]');
    const b = m.back && m.back.classList && m.back.classList.contains('cePad') ? p : m.back; if (b && b.isConnected) b.focus();
  }
  function cueMenu(D, i, x, y, back) {
    closeMenu(); const c = D.pads[i]; if (!c || !D.ready) return;
    D.sel = i; drawPads(D); drawTools(D);
    const box = mk('div', { className: 'songmenu ceCueMenu' }); box.setAttribute('role', 'menu'); box.setAttribute('aria-label', 'Cue ' + LET[i]);
    const still = () => D.pads[i] === c || (closeMenu(), say(D, 'That cue changed meanwhile: open its menu again.', true), false);
    const item = (text, go, cls) => { const b = mk('button', { textContent: text, className: cls || '' }); b.setAttribute('role', 'menuitem'); b.onclick = () => { if (still()) go(); }; return b; };
    const head = () => mk('div', { className: 'say', textContent: cueName(D, i) + (D.grid && !splitBar(c.name)[1] ? ' · ' + where(c.s, D) : '') });
    const colours = mk('div', { className: 'ceMenuColors' }); colours.setAttribute('role', 'group'); colours.setAttribute('aria-label', 'Colour');
    MENU.forEach(([code, hex]) => { const b = mk('button', { className: c.code === code ? 'on' : '' }); b.style.background = hex; b.setAttribute('aria-label', 'Colour ' + code);
      b.onclick = () => { if (!still()) return; closeMenu(true); if (c.code === code) return; D.sel = i; recolor(D, code); did(D, '✓ ' + LET[i] + ' has a new colour.'); }; colours.append(b); });
    // Change to: the other parts, each a chip in its colour
    const types = mk('div', { className: 'ceMenuParts' }, mk('span', { className: 'say', textContent: 'Change to' }));
    types.setAttribute('role', 'group'); types.setAttribute('aria-label', 'Change to');
    Object.keys(PARTS).filter(k => k !== partNow(c)).forEach(k => { const { word, color } = partLook(k);
      const b = item(word, () => { closeMenu(true); retype(D, i, k); }); b.style.setProperty('--c', color); types.append(b); });
    // Move to bar: the cue's bar in a box; a new one typed (19 is 19.1), Enter or ✓; what's wrong in one red line
    const barRow = () => {
      const inp = mk('input', { className: 'ceBarIn', value: D.grid ? barBeat(c.s, D.grid) : '', maxLength: 9, inputMode: 'decimal', autocomplete: 'off', spellcheck: false, placeholder: '19.1' });
      inp.setAttribute('aria-label', 'Move to bar (bar.beat)');
      const go = mk('button', { textContent: '✓', className: 'ceBarGo' }); go.setAttribute('aria-label', 'Move to this bar');
      const why = mk('div', { className: 'ceBarWhy', role: 'alert', hidden: true });
      const move = async () => { if (!still()) return; const r = parseBar(inp.value, D.grid, length(D));
        why.textContent = r.why || ''; why.hidden = !r.why; if (r.why) { place(); inp.focus(); return; }
        closeMenu(true); await moveToBar(D, i, r); };
      go.onclick = move; inp.oninput = () => { if (!why.hidden) { why.hidden = true; place(); } };
      inp.onkeydown = e => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); move(); } if (e.key === 'Escape') { e.preventDefault(); closeMenu(true); } };
      const row = mk('div', { className: 'ceMenuBar' }, mk('span', { textContent: 'Move to bar' }), inp, go);
      row.setAttribute('role', 'group'); row.setAttribute('aria-label', 'Move to bar');
      return [row, why];
    };
    const hereBtn = item(hereText(D), () => { closeMenu(true); moveHere(D, i); });
    hereBtn.dataset.here = '1'; hereBtn.title = 'Move ' + LET[i] + ' to the playhead: its name and colour stay' + (hereKey() ? ' (' + hereKey() + ')' : '');
    D.here = [...(D.here || []).filter(([b]) => b.isConnected), [hereBtn, i]]; hereBtn.disabled = onIt(D, c);
    const tagIt = barItem(D, c);
    box.append(head(), hereBtn, ...barRow(),
      ...(tagIt ? [item(tagIt, () => { closeMenu(true); tagBar(D, i); })] : []),
      item('Rename', () => { closeMenu(); D.sel = D.naming = i; drawPads(D); drawTools(D); }), types, colours, mk('hr'),
      item('Delete', () => { closeMenu(); D.sel = i; del(D); }, 'risky'));
    box.onkeydown = e => {  // ↑ ↓ through it, Esc closes (back on the cue)
      e.stopPropagation(); if (e.key === 'Escape') { e.preventDefault(); closeMenu(true); return; }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' || e.target.tagName === 'INPUT') return;
      const all = [...box.querySelectorAll('button:not(:disabled)')], k = all.indexOf(document.activeElement); e.preventDefault();
      all[(k + (e.key === 'ArrowDown' ? 1 : all.length - 1)) % all.length].focus();
    };
    const place = () => { const w = box.offsetWidth, h = box.offsetHeight, W = document.documentElement.clientWidth, H = window.innerHeight;
      box.style.left = Math.max(8, Math.min(x, W - w - 8)) + 'px'; box.style.top = Math.max(8, y + h > H - 8 ? y - h : y) + 'px'; };
    const out = e => { if (e.type === 'resize' || !box.contains(e.target)) closeMenu(); };
    menu = { box, out, back, D, i }; document.body.append(box); place();
    box.addEventListener('focusout', e => { if (e.relatedTarget && !box.contains(e.relatedTarget)) closeMenu(); });  // (Tab out of it)
    document.addEventListener('pointerdown', out, true); window.addEventListener('resize', out);
    const first = box.querySelector('button:not(:disabled)'); if (first) first.focus({ preventScroll: true });
  }
  // the cue under the pointer: a pad, or its flag on the close-up (as wavePointer finds it)
  function cueAt(D, e) {
    const b = e.target.closest && e.target.closest('.cePad'); if (b && D.padBox.contains(b)) return +b.dataset.i;
    if (!D.song) return -1;
    let hit = -1;
    if (e.target === D.cv) { const r = D.cv.getBoundingClientRect(), pps = r.width / span(D), mid = r.width / 2, t = at(D), ex = e.clientX - r.left;
      let best = 10; if (r.width && e.clientY - r.top < 18) D.pads.forEach((c, i) => { const d = c && Math.abs(mid + (c.s - t) * pps + 7 - ex); if (c && d < best) { best = d; hit = i; } }); }
    return hit;
  }
  function cueMenuOn(D) {
    const open = (e, i, back) => { active = D.n; cueMenu(D, i, e.clientX, e.clientY, back); };
    [D.padBox, D.cv].forEach(el => {
      el.addEventListener('contextmenu', e => {
        if (e.target.closest && e.target.closest('.ceName')) return;  // (a name being typed keeps the Mac's own menu)
        const i = cueAt(D, e); if (i < 0 || !D.pads[i]) return;
        e.preventDefault(); if (Date.now() - (D.held || 0) > 800) open(e, i, e.target.closest('.cePad') || el);
      });
      // a finger held still on a cue for a moment: the same menu (iPhone and iPad never send a right-click)
      let t = 0, x0 = 0, y0 = 0;
      el.addEventListener('pointerdown', e => { clearTimeout(t); t = 0; if (e.pointerType !== 'touch') return;
        const i = cueAt(D, e); if (i < 0 || !D.pads[i] || (e.target.closest && e.target.closest('.ceName'))) return;
        x0 = e.clientX; y0 = e.clientY; const back = e.target.closest('.cePad') || el;
        t = setTimeout(() => { t = 0; D.held = Date.now(); D.eat = true; cueMenu(D, i, x0, y0, back); }, 350); });  // (before iOS lifts a drag)
      el.addEventListener('pointermove', e => { if (t && Math.hypot(e.clientX - x0, e.clientY - y0) > 8) { clearTimeout(t); t = 0; } });
      ['pointerup', 'pointercancel'].forEach(k => el.addEventListener(k, () => { clearTimeout(t); t = 0; }));
    });
    // the finger let go after the menu opened: that's no press on the pad (it would jump to the cue)
    D.padBox.addEventListener('pointerdown', () => { D.eat = false; }, true);  // (a new press: its click counts)
    D.padBox.addEventListener('click', e => { if (D.eat) { D.eat = false; e.stopPropagation(); e.preventDefault(); } }, true);
    D.padBox.addEventListener('dragstart', e => { if (menu && Date.now() - (D.held || 0) < 3000) e.preventDefault(); }, true);  // (the held finger opened the menu: no drag)
  }
  function drawTools(D) {
    const t = D.tools; t.textContent = '';
    const c = D.sel >= 0 ? D.pads[D.sel] : null;
    const sw = mk('button', { className: 'ceSw', disabled: !c }); sw.setAttribute('aria-label', 'Colour'); sw.setAttribute('aria-haspopup', 'true');
    if (c) sw.style.background = tint(c);
    const grid = mk('div', { className: 'ceColors', hidden: true }); grid.setAttribute('role', 'group'); grid.setAttribute('aria-label', 'Colour');
    MENU.forEach(([code, hex]) => { const b = mk('button'); b.style.background = hex; b.setAttribute('aria-label', 'Colour ' + code);
      if (c && c.code === code) b.className = 'on';
      b.onclick = () => { grid.hidden = true; recolor(D, code); }; grid.append(b); });
    sw.onclick = () => { grid.hidden = !grid.hidden; };
    const btn = (text, go, off, label, tip) => { const b = mk('button', { className: 'ceTool', textContent: text, disabled: !!off }); if (label) b.setAttribute('aria-label', label); if (tip) b.title = tip; b.onclick = go; return b; };
    const from = c ? LET[D.sel] : 'the playhead', none = !D.song;
    const adds = mk('span', { className: 'ceSeg' }); adds.setAttribute('role', 'group'); adds.setAttribute('aria-label', 'Add a cue');
    adds.append(btn('Add before', () => add(D, true), none, null, c ? 'A cue before ' + from + ', at the playhead (on ' + from + ' itself: 8 bars before)' : 'A cue at the playhead'),
      btn('Add after', () => add(D, false), none, null, c ? 'A cue after ' + from + ', at the playhead (on ' + from + ' itself: 8 bars after)' : 'A cue at the playhead'));
    const bars = mk('span', { className: 'ceSeg' }); bars.setAttribute('role', 'group'); bars.setAttribute('aria-label', 'Add a cue bars away');
    [-16, -8, 8, 16].forEach(n => bars.append(btn((n < 0 ? '−' : '+') + Math.abs(n), () => quick(D, n), none,
      'Add a cue ' + Math.abs(n) + ' bars ' + (n < 0 ? 'before ' : 'after ') + from, 'A new cue ' + Math.abs(n) + ' bars ' + (n < 0 ? 'before ' : 'after ') + from + ', on the bar’s first beat')));
    t.append(mk('span', { className: 'ceSwBox' }, sw, grid), adds, bars,
      btn('Rename', () => { D.naming = D.sel; drawPads(D); }, !c),
      ...moveSel(D, c, btn),
      btn('Delete', () => del(D), !c),
      btn('↶', () => undo(D), !D.undo.length, 'Undo'),
      gridBtn(D),
      ...(D.gridOn && D.song ? [gridRow(D)] : []),
      smartRow(D));
  }
  // ---- GRID: the beat grid edited as in rekordbox's GRID EDIT ------------------------------------------------------
  // 1.1 at the playhead, the grid moved a millisecond at a time, widened or narrowed (its tempo, from bar 1.1), x2,
  // /2, TAP, onto a cue, Reset and Undo. Each change shows at once and goes to the app after a quiet moment (a few
  // nudges in a row are one change, one Undo); the next update writes it into rekordbox, Engine DJ and Serato
  // (gridedit.py). The pads don't move: a cue keeps its time.
  function gridBtn(D) {
    const b = mk('button', { className: 'ceTool ceGridBtn' + (D.gridOn ? ' on' : ''), textContent: 'Grid', disabled: !D.song,
      title: 'Edit the beat grid (as in rekordbox: GRID)' });
    b.setAttribute('aria-pressed', !!D.gridOn); b.onclick = () => { D.gridOn = !D.gridOn; D.dirty = true; drawTools(D); };
    return b;
  }
  // ---- grid math: the same block in cueeditor.js and m.html (test_cue_type.py keeps them alike) -------------------
  // a grid as the page keeps it: t0 the first beat at or after 0, b0 its beat in the bar (1-4)
  function gnorm(g) {
    const P = 60 / g.bpm; let t = g.t0, b = g.b0;
    while (t - P >= 0) { t -= P; b = (b + 2) % 4 + 1; }
    while (t < 0) { t += P; b = b % 4 + 1; }
    return { bpm: Math.round(g.bpm * 100) / 100, t0: Math.round(t * 10000) / 10000, b0: b };
  }
  const BPM2 = n => Math.round(n * 100) / 100;
  // the grid with a new tempo, bar 1.1 where it was (rekordbox's widen/narrow, x2, /2, a tempo typed or tapped)
  const retempo = (g, bpm) => gnorm({ bpm: BPM2(bpm), t0: firstDown(g), b0: 1 });
  // ---- end of grid math
  function setGrid(D, g, why) {
    if (!D.song || !g || !(g.bpm >= 20 && g.bpm <= 400)) return say(D, 'A tempo between 20 and 400 BPM.', true);
    D.grid = gnorm(g); D.gridEdited = true; D.gridRev = (D.gridRev || 0) + 1; D.dirty = true;
    // (a cue named for its bar, "Drop (17.1)", takes its bar on the new grid; its time never moves)
    const fix = c => c && barBeat(c.s, D.grid) ? renumber(c, D.grid) : c;  // (before bar 1: the name stays)  // (an auto cue stays auto: its own name follows the grid too)
    if (D.ready && [...D.pads, ...D.mem].some(c => c && fix(c) !== c)) change(D, () => { D.pads = D.pads.map(fix); D.mem = D.mem.map(fix); });
    drawHead(D); drawGridRow(D);
    clearTimeout(D.gridT); D.gridT = setTimeout(() => sendGrid(D), 700);
    if (why) say(D, why);
  }
  function sendGrid(D) {  // (also when Undo needs what's waiting sent first); one at a time, in order
    const waiting = D.gridT; clearTimeout(D.gridT); D.gridT = 0;
    const s = D.song, g = D.grid, rev = D.gridRev; if (!waiting || !s || !g) return D.gridP || Promise.resolve();
    const body = { file: s.file, bpm: g.bpm, t0: g.t0, b0: g.b0, slim: 1, was: (D.gridOf || {})[s.file] };
    D.gridBusy = (D.gridBusy || 0) + 1;
    return D.gridP = (D.gridP || Promise.resolve()).then(() => postGrid(D, s, body, rev)).finally(() => { D.gridBusy--; });
  }
  async function postGrid(D, s, body, rev) {
    if (D.gridStale && D.gridStale.s === s) { D.gridStale.g = { ...body, was: D.gridStale.g.was }; return keep(D.gridStale, 'grid', D.gridStale.g, true); }  // (held until Reload)
    const job = { s, id: newId(), at: Date.now() / 1000 }; body = { ...body, was: D.gridOf && s.file in D.gridOf ? D.gridOf[s.file] : body.was, at: job.at };
    keep(job, 'grid', withV(D, 'grid', s.file, body));
    D.gridJob = job;
    let [r, j] = await post(D, job, '/api/dj/grid', () => withV(D, 'grid', s.file, body));
    for (let n = 0; n < 3 && r && r.status === 409 && j.stale; n++) {  // (changed meanwhile, or this very one went in and its answer got lost)
      const c = await fetch('/api/dj/grid?f=' + encodeURIComponent(s.file), { signal: AbortSignal.timeout(20000) }).then(x => x.ok ? x.json() : null).catch(() => null);
      if (c && sameGrid(c.grid, body)) { r = { ok: true }; j = { v: c.gv }; break; }
      if (!c || !oneGrid(c.grid, body.was)) break;  // (another grid was set since: asked, never written over)
      seen(D, 'grid', s.file, c.gv); [r, j] = await post(D, job, '/api/dj/grid', () => withV(D, 'grid', s.file, body));
    }
    D.gridJob = null;
    if (!r) return;  // (kept: resend() takes it)
    if (r.ok) { seen(D, 'grid', s.file, j.v); forget(job.id); gridWas(D, s.file, body); }
    if (r.status === 409 || r.status >= 500) { D.gridStale = { s, g: body, id: job.id, at: job.at, no: r.status !== 409 }; keep(D.gridStale, 'grid', body, true); if (D.song === s) stale(D); else away(D, s); return; }
    if (!r.ok) forget(job.id);  // (a tempo it doesn't take: said below, nothing to send again)
    if (D.song !== s) return;
    if (!r.ok) return say(D, j.error || 'Not saved.', true);
    if (D.gridRev === rev) { D.gridUndo = true; drawGridRow(D); }
    say(D, isUsb(s.file) ? 'Grid saved on the USB.' : 'Grid kept: the next update puts it on your decks.');
  }
  const sameGrid = (a, b) => !!a && Math.abs(a.bpm - b.bpm) < 0.006 && Math.abs(a.t0 - b.t0) < 0.0006 && a.b0 === b.b0;
  const oneGrid = (a, b) => a && b ? sameGrid(a, b) : a === null && b === null;  // (undefined: nobody noted which)
  async function gridAsk(D, what) {  // Undo or Reset, then the grid as it stands
    const s = D.song; if (!s) return;
    await sendGrid(D);  // (what's waiting, and any save still on its way, first)
    const r = await fetch('/api/dj/grid', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file: s.file, [what]: true }) }).catch(() => null);
    if (D.song !== s) return;
    if (!r || !r.ok) { const j = r ? await r.json().catch(() => ({})) : {}; return say(D, j.error || 'The app didn\'t answer. Try again in a moment.', true); }
    await gridLoad(D);
    say(D, what === 'reset' ? 'Back to the grid it came with.' : 'Grid change undone.');
  }
  async function gridLoad(D) {
    const s = D.song, rev = D.gridRev;
    const c = await fetch('/api/dj/grid?f=' + encodeURIComponent(s.file), { signal: AbortSignal.timeout(20000) }).then(r => r.ok ? r.json() : null).catch(() => null);
    if (!c || D.song !== s || D.gridRev !== rev) return;
    seen(D, 'grid', s.file, c.gv); gridWas(D, s.file, c.grid);
    D.grid = c.grid; D.gridEdited = c.gridEdited; D.gridUndo = c.gridUndo; D.dirty = true; drawHead(D); drawGridRow(D);
    return true;
  }
  const nudge = (D, ms) => D.grid && setGrid(D, { ...D.grid, t0: D.grid.t0 + ms / 1000 });
  const widen = (D, by) => D.grid && setGrid(D, retempo(D.grid, D.grid.bpm + by));
  function downHere(D) {  // 1.1 at the playhead (the tempo kept; a song with no grid yet takes its analysed tempo)
    const bpm = (D.grid && D.grid.bpm) || D.song.bpm; if (!bpm) return say(D, 'Type its tempo first (BPM).', true);
    setGrid(D, { bpm, t0: at(D), b0: 1 }, 'Bar 1.1 is at the playhead.');
  }
  function toCue(D) {  // the grid's nearest beat onto the picked cue (none picked: the cue nearest the playhead)
    const g = D.grid; if (!g) return;
    const all = [...D.pads.filter(Boolean), ...D.mem], t = at(D);
    const c = D.sel >= 0 && D.pads[D.sel] ? D.pads[D.sel] : all.sort((a, b) => Math.abs(a.s - t) - Math.abs(b.s - t))[0];
    if (!c) return say(D, 'Set a cue on the beat first.', true);
    const P = per(g), off = c.s - (g.t0 + Math.round((c.s - g.t0) / P) * P);
    setGrid(D, { ...g, t0: g.t0 + off }, 'The grid is on ' + (c.name || 'the cue') + '.');
  }
  function tap(D) {  // TAP: the tempo of your last taps (4 or more; a pause of 2 s starts again)
    const t = performance.now() / 1000, T = D.taps = (D.taps && t - D.taps[D.taps.length - 1] < 2) ? D.taps : [];
    T.push(t); if (T.length > 9) T.shift();
    if (T.length < 4) return say(D, 'Keep tapping: ' + (4 - T.length) + ' more.');
    const bpm = 60 * (T.length - 1) / (T[T.length - 1] - T[0]);
    if (D.grid) setGrid(D, retempo(D.grid, bpm)); else setGrid(D, { bpm: BPM2(bpm), t0: at(D), b0: 1 });
  }
  addEventListener('pagehide', () => decks.forEach(D => { if (D.gridT) sendGrid(D); }));  // (a change made just before leaving)
  // closing the page with changes that couldn't go in, or a save still waiting that isn't kept in this browser: asked first (leave())
  addEventListener('beforeunload', e => { if (decks.some(D => D.stale || D.gridStale || [...(D.q || []), D.flight].some(j => j && !j.kept))) { e.preventDefault(); e.returnValue = ''; } });
  function drawGridRow(D) { const r = D.tools && D.tools.querySelector('.ceGridRow'); if (r) r.replaceWith(gridRow(D)); }
  function gridRow(D) {
    const g = mk('div', { className: 'ceGridRow' }); g.setAttribute('role', 'group'); g.setAttribute('aria-label', 'Beat grid');
    const none = !D.grid;
    const b = (text, go, off, label, tip) => { const x = mk('button', { className: 'ceTool', textContent: text, disabled: !!off, title: tip || '' });
      if (label) x.setAttribute('aria-label', label); x.onclick = go; return x; };
    const seg = (label, ...xs) => { const s = mk('span', { className: 'ceSeg' }, ...xs); s.setAttribute('role', 'group'); s.setAttribute('aria-label', label); return s; };
    const bpm = mk('input', { type: 'number', min: 20, max: 400, step: 0.01, className: 'ceBpm', value: D.grid ? D.grid.bpm : (D.song.bpm || '') });
    bpm.setAttribute('aria-label', 'Tempo (BPM)');
    const typed = () => { const v = parseFloat(bpm.value); if (!(v >= 20 && v <= 400)) return say(D, 'A tempo between 20 and 400 BPM.', true);
      if (D.grid && Math.abs(v - D.grid.bpm) < 0.001) return; D.grid ? setGrid(D, retempo(D.grid, v)) : setGrid(D, { bpm: BPM2(v), t0: at(D), b0: 1 }); };
    bpm.onkeydown = e => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); typed(); } };
    bpm.onchange = typed;
    const help = mk('div', { className: 'help ceGridHelp', hidden: !D.gridHelp },
      mk('p', { textContent: 'Set 1.1 on the first beat of a bar, then Widen or Narrow until the lines sit on the beats near the end. ◀ ▶ move it 1 ms (with Shift, 10 ms); ⌥ keys as in rekordbox.' }),
      mk('p', { textContent: 'The next update writes it into rekordbox (once it is closed), Engine DJ and Serato on the USB, so they all play on the same beat. Your cues keep their times.' }),
      mk('p', { textContent: 'Never: a grid you changed on a deck since; that one wins and shows here. Undo goes back a step, Reset to the grid it came with.' }));
    const q = mk('button', { className: 'q', textContent: '?' }); q.setAttribute('aria-label', 'How grid edit works'); q.setAttribute('aria-expanded', !!D.gridHelp);
    q.onclick = () => { D.gridHelp = !D.gridHelp; drawGridRow(D); };
    const step = e => e && e.shiftKey ? 10 : 1;
    g.append(mk('b', { textContent: 'Grid' }),
      ...(D.gridEdited ? [mk('span', { className: 'ceGridMine', textContent: 'yours' })] : []),
      b('1.1 here', () => downHere(D), false, 'Set bar 1.1 at the playhead', 'Bar 1.1 at the playhead (rekordbox: set the first beat)'),
      seg('Move the grid', b('◀', e => nudge(D, -step(e)), none, 'Move the grid 1 millisecond earlier', 'Earlier by 1 ms (Shift: 10 ms) ⌥2'),
        b('▶', e => nudge(D, step(e)), none, 'Move the grid 1 millisecond later', 'Later by 1 ms (Shift: 10 ms) ⌥4')),
      seg('Grid spacing', b('Narrow', e => widen(D, 0.01 * step(e)), none, null, 'Beats closer: tempo up 0.01 (Shift: 0.1) ⌥W'),
        b('Widen', e => widen(D, -0.01 * step(e)), none, null, 'Beats further apart: tempo down 0.01 (Shift: 0.1) ⌥E')),
      seg('Double or halve', b('×2', () => D.grid && setGrid(D, retempo(D.grid, D.grid.bpm * 2)), none, 'Double the tempo', 'Twice the beats ⌥↑'),
        b('÷2', () => D.grid && setGrid(D, retempo(D.grid, D.grid.bpm / 2)), none, 'Halve the tempo', 'Half the beats ⌥↓')),
      mk('label', { className: 'ceBpmBox' }, bpm, mk('span', { className: 'ceDim', textContent: 'BPM' })),
      b('TAP', () => tap(D), false, 'Tap the tempo', 'Tap along: the tempo of your last taps'),
      b('To cue', () => toCue(D), none || !(D.pads.some(Boolean) || D.mem.length), 'Grid onto the cue', 'The nearest beat onto the picked cue (none picked: the cue nearest the playhead)'),
      ...(D.song && isUsb(D.song.file) ? [] : [b('Reset', () => gridAsk(D, 'reset'), !D.gridEdited, null, 'Back to the grid it came with'),
        b('↶', () => gridAsk(D, 'undo'), !D.gridUndo && !D.gridT, 'Undo grid change', 'Undo the last grid change')]),
      q, help);
    return g;
  }
  // Smart cues on this song: their own row and label under the cue edits, two plain buttons (nothing starts from a
  // pick). Fill only adds into empty pads, so it just goes (✓ and Undo); Replace takes the song's cues, so it asks.
  function smartRow(D) {
    const g = mk('div', { className: 'ceSmartRow' }); g.setAttribute('role', 'group'); g.setAttribute('aria-label', 'Smart cues on this song');
    if (D.song && isUsb(D.song.file)) return g;  // (smart cues are for The Crate's songs)
    const b = (text, go, off, tip) => { const x = mk('button', { className: 'ceTool', textContent: text, disabled: !!off, title: tip }); x.onclick = go; return x; };
    const f = b('Fill empty pads', () => fill(D), !D.song || filling(D) || !D.pads.includes(null),
      D.song && !D.pads.includes(null) ? FULL : 'Smart cues go in its empty pads at the next update. Yours stay.');
    if (filling(D)) f.prepend(mk('span', { className: 'spin' }));
    g.append(mk('b', { textContent: 'Smart cues' }), f,
      b('Replace all cues…', () => askReplace(D), !D.song || filling(D), 'Smart cues in place of every cue it has. Asks first; Undo brings yours back.'));
    return g;
  }
  // Learn: this song is cued your way, so the smart cues learn from it, straight away (a few quick presses on several
  // songs make one Learn), and the update after puts it on songs not cued yet. Pressed again: learns again (taking a
  // song off is the × in Options › Smart cues). Up with the song, apart from the cue tools: it's another thing.
  // No confirm: a Learn keeps new settings only when they get more of your cues right, and touches no cue.
  function drawLearn(D) {
    const r = D.learnRow; if (!r) return; r.textContent = '';
    if (!D.song || isUsb(D.song.file)) return;
    const l = (typeof S !== 'undefined' && S && S.learn) || {}, done = learning(D) && l.learnt && (l.from || []).includes(D.song.file);
    r.append(learnBtn(D));
    if (done) r.append(mk('span', { textContent: 'Smart cues learnt from it.' }));
  }
  function learnBtn(D) {
    const l = (typeof S !== 'undefined' && S && S.learn) || {}, on = learning(D);
    const done = on && l.learnt && (l.from || []).includes(D.song.file);  // (learnt from THIS song)
    const wait = D.taught === 1 || (on && l.busy);  // (pressed: spins before the page has even answered)
    const b = mk('button', { className: 'ceTool ceLearn' + (done && !wait ? ' done' : ''), disabled: !D.song || wait });
    b.textContent = done && !wait ? 'Learnt ✓' : 'Learn from my cues';
    if (wait) b.prepend(mk('span', { className: 'spin' }));
    b.title = done ? 'Smart cues learnt from this song. Press to learn again.' : 'Cued this song your way? Smart cues learn from it, for songs with no cues.';
    b.onclick = () => learnMark(D);
    return b;
  }
  function learning(D) {
    const l = (typeof S !== 'undefined' && S && S.learn) || {};
    return !!(D.song && (l.songs || []).includes(D.song.file));
  }
  async function learnMark(D) {
    const file = D.song && D.song.file; if (!file) return;
    D.taught = 1; D.taughtAt = Date.now(); busy();  // (the spinner at once, before the page answers; its line once done)
    const r = await fetch('/api/dj/learn', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ op: 'teach', f: file }) }).catch(() => null);
    const j = r && await r.json().catch(() => null);
    if (!(r && r.ok && j)) { D.taught = 0; busy(); return say(D, 'That didn\'t work. Try again.', true); }
    if (typeof S !== 'undefined') S = j;
    busy();
  }
  async function fill(D) {
    if (!D.song) return;
    if (!D.pads.includes(null)) return say(D, FULL, true);
    const s = D.song; D.filling = true; busy();
    const r = await fetch('/api/dj/smart', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ op: 'add', files: [s.file] }) }).catch(() => null);
    const j = r && await r.json().catch(() => null);
    D.filling = false;
    if (r && r.ok) { D.fill = { s, at: typeof S !== 'undefined' && S ? S.lastRun || '' : '' }; say(D, '✓ Asked: smart cues go in its empty pads at the next update. Yours stay.'); }
    else say(D, (j && j.error) || (r ? 'That didn\'t work. Try again.' : 'The app didn\'t answer. Try again in a moment.'), true);
    busy();
  }
  // After a Fill, once the update that did it has finished: the song's pads come in again, with the smart cues.
  // Your own edits meanwhile were saved and come back with them; a save still going or a name being typed waits.
  async function filled(D) {
    const f = D.fill; if (!f) return;
    if (f.s !== D.song) { D.fill = null; return; }
    if (typeof S === 'undefined' || !S || S.running || (S.lastRun || '') === f.at) return;
    if (D.sending || (D.q && D.q.length) || D.naming >= 0) return;
    // an edit while the answer is on its way wins: the answer is dropped and the next update asks again
    const rev = D.rev, idle = () => D.rev === rev && !D.sending && !(D.q && D.q.length) && D.naming < 0;
    D.fill = null;
    if (!await refresh(D, idle)) { if (D.song === f.s && !D.fill) D.fill = f; busy(); return; }
    busy();
    D.undo = [];  // (an undo from before would take the smart cues off with it)
    say(D, '✓ Smart cues are in its empty pads. Undo (↶) takes them off.');
  }
  function askReplace(D) {
    if (!D.song) return;
    const had = D.pads.map((c, i) => c && [LET[i], c.name || '', barBeat(c.s, D.grid)]).filter(Boolean);
    const list = mk('ul', { className: 'ceAskList' });
    had.forEach(([l, n, b]) => list.append(mk('li', {}, mk('b', { textContent: l }), ' ' + (n || 'No name'), b && splitBar(n)[1] !== b ? mk('span', { textContent: '  bar ' + b }) : null)));
    return ask({ title: 'Replace all ' + (had.length ? had.length + ' cues' : 'cues') + ' on this song?',
      text: had.length ? 'These go, and The Crate\'s smart cues take their pads:' : 'It has no cues yet: The Crate\'s smart cues go on pads A to H.',
      list: had.length ? list : null, note: 'Memory cues stay. Undo (↶) brings your cues back.', yes: 'Replace', working: 'Working out its parts…', go: () => replace(D) });
  }
  async function replace(D) {
    const file = D.song && D.song.file;
    const got = await fetch('/api/dj/smartfor?f=' + encodeURIComponent(file)).then(r => r.json()).catch(() => ({}));
    if (!D.song || D.song.file !== file) return;  // another song was loaded meanwhile
    if (!got.cues || !got.cues.length) return say(D, got.error || 'The Crate couldn\'t find this song\'s parts.', true);
    change(D, () => {
      D.pads = Array.from({ length: 8 }, (_, i) => { const c = got.cues[i]; return c ? { s: c.s, name: c.name, code: c.code, color: c.color } : null; });
      D.sel = 0; D.naming = -1;
    });
    say(D, '✓ Replaced with ' + got.cues.length + ' smart cues. Undo (↶) brings yours back.');
  }
  function moveSel(D, c, btn) {
    const m = mk('select', { className: 'ceSmall', disabled: !c }); m.setAttribute('aria-label', 'Move to letter');
    m.append(mk('option', { value: '', textContent: 'Move to' }));
    const last = D.pads.reduce((n, x, k) => x ? k : n, -1);
    for (let k = 0; k <= last; k++) if (k !== D.sel) m.append(mk('option', { value: k, textContent: LET[k] }));
    // the button: Move here (17.1) until a letter is picked, then Move (to that letter)
    const go = btn('Move', async () => {
      if (m.value === '') return moveHere(D);
      const i = D.sel, j = +m.value, was = D.pads[i]; if (!was) return;
      if (D.pads[j] && !await ask({ title: 'Move ' + cueName(D, i) + ' to ' + LET[j] + '?', text: LET[j] + (D.pads[j].name ? ' "' + D.pads[j].name + '"' : '') +
        ' and the cues between move along one letter. Nothing is deleted.', note: 'Undo (↶) puts them back.', yes: 'Move' })) return;
      if (D.pads[i] === was) { moveTo(D, i, j); say(D, '✓ Moved to ' + LET[j] + '.'); }
    }, true);
    go.classList.add('ceHere');
    const mode = () => {  // (picking only chooses)
      if (m.value !== '') { delete go.dataset.here; go.textContent = 'Move'; go.disabled = false; go.title = 'Move the picked cue to that letter'; return; }
      go.dataset.here = '1'; go.title = c ? 'Move ' + LET[D.sel] + ' to the playhead: its name and colour stay' + (hereKey() ? ' (' + hereKey() + ')' : '') : 'Pick a pad, then move it to the playhead';
      D.here = [...(D.here || []).filter(([b]) => b.isConnected && b !== go), [go, D.sel]]; paint(D, go, D.sel);
    };
    m.onchange = mode; mode();
    return [m, go];
  }
  function say(D, text, bad, spin) {  // (spin: still going, with a spinner, until the next word)
    const e = $('ceSaid'); if (!e) return; e.textContent = text || ''; e.classList.toggle('bad', !!bad); clearTimeout(say.t);
    if (spin) e.prepend(mk('span', { className: 'spin' })); else if (text && !bad) say.t = setTimeout(() => { e.textContent = ''; }, 6000);
  }
  // What's still going while you work here, with a spinner: a Learn (how far it has got; when done, what changed) or
  // a Fill waiting for the update that puts the smart cues in
  const filling = D => !!(D.filling || (D.fill && D.fill.s === D.song));  // (Fill pressed, or waiting for its update)
  // a Learn runs in The Crate's own background service, not in this page: closing the page or the Mac sleeping
  // doesn't stop it; a shutdown, restart or log-out does (that run is lost, nothing else: press Learn again)
  const ON_ITS_OWN = '· In the background: use The Crate or close this page, just keep the Mac on.';
  function busyText() {
    const l = (typeof S !== 'undefined' && S && S.learn) || {}, p = l.progress || {};
    if (l.busy) return 'Learning from your cues' + (p.total ? ': ' + p.done + ' of ' + p.total : '…') + ' ' + ON_ITS_OWN;
    if (decks.some(D => D.fill && D.fill.s === D.song)) return 'Filling empty pads…';
    return '';
  }
  function busy() {
    const l = (typeof S !== 'undefined' && S && S.learn) || {};
    decks.forEach(D => {
      if (D.taught && l.busy) D.taught = 2;
      else if (D.taught === 2 || (D.taught === 1 && Date.now() - D.taughtAt > 20000)) { D.taught = 0; say(D, l.line); }
    });
    const k = [!!l.busy, !!l.learnt, l.songs || [], l.from || [], decks.map(D => [D.taught || 0, filling(D)])].join('/');
    if (busy.k !== k) { busy.k = k; decks.forEach(D => { drawLearn(D); const r = D.tools && D.tools.querySelector('.ceSmartRow'); if (r) r.replaceWith(smartRow(D)); }); }  // (only those: a pick open there stays)
    const e = $('ceBusy'); if (!e) return;
    let t = busyText(); const was = busy.on; busy.on = !!l.busy;
    if (was && !l.busy) busy.done = Date.now();  // just finished: a ✓ with what it learnt, for a little while
    const tick = !t && busy.done && Date.now() - busy.done < 10000;
    const failed = tick && /^Couldn/.test(l.line || '');  // (app.py's "Couldn't learn this time. Try again.")
    if (tick) t = failed ? l.line : '✓ ' + (l.line || 'Learnt from your cues.');
    if (e.dataset.t === t) return;
    e.dataset.t = t; e.textContent = t; e.classList.toggle('bad', failed); if (t && !tick) e.prepend(mk('span', { className: 'spin' }));
  }

  // ---- saving ----------------------------------------------------------------------------------------------------
  const snapshot = D => ({ pads: D.pads.map(x => x && { ...x }), mem: D.mem.map(x => ({ ...x })), sel: D.sel });
  function change(D, f, q) {  // (q: Quantize as it was for this edit, when it isn't the button's now)
    if (!D.ready) return;  // its cues haven't come yet: an edit now would be on empty pads
    const was = snapshot(D); D.undo.push(was); if (D.undo.length > 50) D.undo.shift(); D.rev = (D.rev || 0) + 1;
    f(); parts(D, was); D.dirty = true; drawPads(D); drawTools(D); save(D, q);
  }
  // the parts an edit touched numbered again in time order (in the same change, so one Undo puts it all back)
  function parts(D, was) {
    const alias = partAlias(), kinds = partsTouched([...was.pads, ...was.mem], [...D.pads, ...D.mem], partSplit, alias);
    const names = kinds.length ? partNames([...D.pads, ...D.mem], kinds, partSplit, alias) : new Map(); if (!names.size) return;
    const fix = c => { if (!c || !names.has(c)) return c; const x = { ...c, name: names.get(c) }; delete x.smart; return x; };
    D.pads = D.pads.map(fix); D.mem = D.mem.map(fix);
  }
  // A cue let go after a drag: put back as it was (its own time, rekordbox's ms too) for the undo copy, then moved
  // as a change; so Undo brings it back exactly, never snapped to a beat on the save
  function dropped(D, hit, was, wasMs) {
    const c = D.pads[hit], to = c.s; c.s = was; if (wasMs != null) c.ms = wasMs;
    if (Math.abs(to - was) < 0.0005) { D.dirty = true; return; }
    change(D, () => { const n = renumber({ ...c, s: to }, D.grid); delete n.ms; delete n.smart;  // a loop's end moves with it
      if (c.end != null) n.end = c.end + Math.round((to - was) * 1000); D.pads[hit] = n; D.sel = hit; });
  }
  function undo(D) {
    const u = D.undo.pop(); if (!u) return; D.rev = (D.rev || 0) + 1;
    Object.assign(D, { pads: u.pads, mem: u.mem, sel: u.sel, naming: -1 }); D.dirty = true;
    drawPads(D); drawTools(D); save(D, false);  // (each cue back exactly where it was, never onto a beat)
  }
  // One save at a time per deck, in order. Each keeps the song and pads it was made for (loading another song
  // meanwhile doesn't lose it); a newer save of the same song waiting its turn takes the place of an older one.
  function save(D, q = quant) {
    if (!D.song) return;
    if (D.stale && D.stale.s === D.song) {  // (kept until Reload puts it on)
      D.stale.sent = snapshot(D); D.stale.quantize = D.stale.quantize && q; keep(D.stale, 'cue', cueBody(D, D.stale), true); return stale(D); }
    const before = D.flight && D.flight.s === D.song ? D.flight.sent : { pads: D.saved, mem: D.savedMem };  // (built on the one going out now)
    let job = { s: D.song, sent: snapshot(D), base: before.pads, baseMem: before.mem, loaded: D.loaded || 0, id: newId(), at: Date.now() / 1000, quantize: q };
    job.ats = whenEdited(D, job);
    D.q = D.q || [];
    const last = D.q[D.q.length - 1], over = last && last.s === job.s;
    if (over) D.q[D.q.length - 1] = job = { ...job, base: last.base, baseMem: last.baseMem, loaded: Math.min(last.loaded, job.loaded),
      quantize: last.quantize && q }; else D.q.push(job);
    keep(job, 'cue', cueBody(D, job)); if (over) forget(last.id);
    if (!D.sending) run(D);
  }
  // When each pad and each memory cue (by its place in the song) was last changed here. A save carries pads changed at other times (one
  // still not in, a few edits in one save), and the app lets the newest change of each pad win, rekordbox's too.
  function whenEdited(D, job) {
    const m = D.mark && D.mark.s === D.song ? D.mark : { pads: D.saved, mem: D.savedMem, ats: {} }, ats = { ...m.ats }, now = job.sent;
    now.pads.forEach((c, i) => { if (cueKey(c) !== cueKey(m.pads[i])) ats['hot:' + 'ABCDEFGH'[i]] = job.at; });
    const had = new Set(m.mem.map(cueKey)), has = new Set(now.mem.map(cueKey));
    for (const c of [...now.mem.filter(c => !had.has(cueKey(c))), ...m.mem.filter(c => !has.has(cueKey(c)))]) ats['mem:' + Math.round(c.s * 1000)] = job.at;
    D.mark = { s: D.song, pads: now.pads, mem: now.mem, ats }; return ats;
  }
  async function run(D) {
    D.sending = true;
    try { while (D.q.length && !(D.stale && D.stale.s === D.q[0].s)) await send(D, D.flight = D.q.shift()); } finally { D.sending = false; D.flight = null; }
  }
  // Two screens, one song (another tab, the phone): each save says the version it was made on (oneflight.py); one
  // made on an older version is turned away, never written over the newer edit. What you did here stays on the page;
  // Reload takes the newer copy and puts your own changes back on top of it (one Undo takes them off again).
  function seen(D, kind, file, v) {
    if (typeof v !== 'number') return;
    const m = D.vers = D.vers || {}, k = kind + ':' + file; m[k] = Math.max(m[k] == null ? -1 : m[k], v);
  }
  // The grid a song had before what you do here (a save's "was"): what reload() goes by to tell your change from another's
  function gridWas(D, file, g) { (D.gridOf = D.gridOf || {})[file] = g ? { bpm: g.bpm, t0: g.t0, b0: g.b0 } : null; }
  function withV(D, kind, file, body) {
    const v = D.vers && D.vers[kind + ':' + file]; return typeof v === 'number' ? { ...body, v } : body;
  }
  function stale(D) {
    if ((D.stale && D.stale.no) || (D.gridStale && D.gridStale.no)) return away(D, D.song);
    say(D, 'Changed on another screen.', true);
    const e = $('ceSaid'); if (e) e.append(' ', mk('button', { type: 'button', className: 'ceMini', textContent: 'Reload', onclick: () => reload(D) }));
  }
  function away(D, s) {  // turned away after you moved on to another song: one button brings it back with yours on
    const why = ((D.stale && D.stale.s === s && D.stale) || {}).why;
    say(D, (why ? why + ' ' : '') + 'Your changes to ' + (s.title || 'a song') + ' weren\'t saved.', true);
    const e = $('ceSaid'); if (e) e.append(' ', mk('button', { type: 'button', className: 'ceMini', textContent: 'Put them back',
      onclick: async () => { say(D, 'Putting them back…', false, true); if (!D.song || D.song.file !== s.file) await load(D, s);
        if (D.song && D.song.file === s.file) reload(D); else if (D.stale || D.gridStale) away(D, s); } }),
      mk('button', { type: 'button', className: 'ceX', textContent: '×', title: 'Drop these changes', onclick: () => dropKept(D, s) }));
  }
  function dropKept(D, s) {  // (its deck shows the song as it is again)
    const cut = D.stale && D.stale.s === s, grid = D.gridStale && D.gridStale.s === s;
    if (cut) { forget(D.stale.id); D.stale = null; } if (grid) { forget(D.gridStale.id); D.gridStale = null; }
    say(D, ''); if (D.song !== s) return;
    if (cut) { D.ready = false; D.undo = []; refresh(D); } if (grid) gridLoad(D);
  }
  // pads merged slot by slot (got) that drop or double a cue nobody took out (both screens moved cues along to other
  // pads): app.py pads_clash is the same check
  function padsClash(base, mine, theirs, got) {
    const id = c => c && Math.round(c.s * 1000), [b, m, t, g] = [base, mine, theirs, got].map(p => p.filter(Boolean).map(id));
    const count = (a, x) => a.filter(y => y === x).length;
    return [...g, ...t].some(x => count(g, x) > Math.max(count(m, x), count(t, x)) || (m.includes(x) && t.includes(x) && !g.includes(x))) ||
      theirs.some((c, i) => c && !b.includes(id(c)) && !g.includes(id(c)) && got[i] && b.includes(id(got[i])));
  }
  const cueKey = c => c ? JSON.stringify(Object.keys(c).sort().map(k => [k, c[k]])) : '';
  // One cue, whoever wrote it down: its name, colour and place (as it is, or on the beat the app put it on: a cue set
  // here comes back from the app with its ms, on the nearest beat). q: the save itself was made with Quantize on; with
  // it off, or not known, a cue moved less than half a beat has moved
  const onSpot = (D, a, b, q) => Math.abs(a.s - b.s) < 0.003 || !!q && [[a, b], [b, a]].some(([x, y]) => x.ms == null && y.ms != null && Math.abs(snap(x.s, D.grid) - y.s) < 0.003);
  const oneCue = (D, a, b, q) => a && b ? onSpot(D, a, b, q) && (a.name || '') === (b.name || '') && (a.end == null) === (b.end == null)
    && String(a.color || '').toLowerCase() === String(b.color || '').toLowerCase() : !a && !b;
  // Memory cues have no letter: each one's place in the song is its slot. [as it was, yours, theirs], one per place
  function memSlots(D, base, mine, theirs, q) {
    const m = [...mine], t = [...theirs], take = (l, c, q) => { const i = l.findIndex(x => cueKey(x) === cueKey(c)), j = i < 0 ? l.findIndex(x => onSpot(D, x, c, q)) : i; return j < 0 ? null : l.splice(j, 1)[0]; };
    const out = base.map(b => [b, take(m, b), take(t, b)]);
    for (const c of m) out.push([null, c, take(t, c, q)]);
    return [...out, ...t.map(c => [null, null, c])];
  }
  // One slot of the two copies: yours where only you changed it, theirs where you didn't; 'ask' when both did, each its own way
  const whose = (D, b, m, t, q) => cueKey(m) === cueKey(b) || oneCue(D, m, t, q) ? 'theirs' : oneCue(D, b, t) ? 'mine' : 'ask';
  const listed = a => a.length > 1 ? a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1] : a[0];
  const padNames = l => l.length ? [(l.length > 1 ? 'pads ' : 'pad ') + listed(l.map(i => 'ABCDEFGH'[i]))] : [];
  const memNames = l => { const at = [...new Set(l.map(c => clock(c.s)))];  // (a cue moved a little is gone from one place and new at the next)
    return at.length ? [(at.length > 1 ? 'memory cues' : 'memory cue') + ' at ' + listed(at)] : []; };
  async function reload(D) {
    const st = D.stale && D.stale.s === D.song ? D.stale : null, gs = D.gridStale && D.gridStale.s === D.song ? D.gridStale : null;
    if (!st && !gs) return;
    D.putting = [st, gs].filter(Boolean).map(x => x.id);  // (resend() leaves them alone while you're asked)
    try { return await putBack(D, st, gs); } finally { D.putting = null; }
  }
  async function putBack(D, st, gs) {
    const mine = (st && st.sent) || snapshot(D), q = !!st && st.quantize, s = D.song, no = [st, gs].some(x => x && x.no);
    if (st) D.stale = null; if (gs) D.gridStale = null; D.lastOk = null; D.q = (D.q || []).filter(j => j.s !== s);
    say(D, no ? 'Putting them back…' : 'Reloading…', false, true);
    if (st) { D.ready = false; if (D.busy) D.busy.hidden = false; }  // (Loading…: no edits on the copy about to go)
    const back = () => { if (st && !D.stale) D.stale = st; if (gs && !D.gridStale) D.gridStale = gs;  // (still not in: asked again)
      if (D.song === s) { D.ready = true; stale(D); } else away(D, s); return false; };
    if (gs && !await gridLoad(D)) return back();
    if (st && !await refresh(D)) return back();
    // your changes onto the newer copy, the rest as it is there; what both changed is asked, by name, and only that
    const pads = st ? D.pads.map((t, i) => whose(D, st.base[i], mine.pads[i], t, q)) : [], mem = st ? memSlots(D, st.baseMem || [], mine.mem, D.mem, q) : [];
    const memBy = mem.map(x => whose(D, ...x, q)), g = gs && { bpm: gs.g.bpm, t0: gs.g.t0, b0: gs.g.b0 };
    const gridBy = !g || sameGrid(D.grid, g) ? 'theirs' : oneGrid(D.grid || null, gs.g.was) ? 'mine' : 'ask';
    let put = y => pads.map((w, i) => (w === 'ask' ? y : w) === 'mine' ? mine.pads[i] : D.pads[i]);
    let both = pads.map((w, i) => w === 'ask' ? i : -1).filter(i => i >= 0);
    if (st && ['mine', 'theirs'].some(y => padsClash(st.base, mine.pads, D.pads, put(y)))) {  // (cues moved to other pads on both: slot by slot would lose one)
      both = D.pads.map((t, i) => oneCue(D, mine.pads[i], t, q) ? -1 : i).filter(i => i >= 0);
      put = y => { let got = y === 'mine' ? mine.pads : D.pads;  // (one side's pads, and the other's own changes that fit in)
        pads.forEach((w, i) => { const x = got.slice(); x[i] = w === 'mine' ? mine.pads[i] : D.pads[i];
          if (w !== 'ask' && !padsClash(st.base, mine.pads, D.pads, x)) got = x; }); return got; };
    }
    const names = [...padNames(both), ...memNames(mem.filter((x, i) => memBy[i] === 'ask').map(x => x[0] || x[1])), ...(gridBy === 'ask' ? ['beat grid'] : [])];
    let y = 'mine';
    if (names.length) {
      const a = await ask({ title: 'Which ' + listed(names) + ' for ' + (s.title || 'this song') + '?', text: 'Changed here, and somewhere else too.', yes: 'Keep mine', other: 'Keep theirs' });
      if (!a || D.song !== s) {
        if (D.song === s) { if (st) Object.assign(D, { pads: mine.pads, mem: mine.mem }); if (g) D.grid = g; D.dirty = true; drawPads(D); drawTools(D); drawHead(D); }
        back(); return null;
      }
      y = a === 'other' ? 'theirs' : 'mine';
    }
    if (st) {
      const p = put(y), m = mem.map((x, i) => (memBy[i] === 'ask' ? y : memBy[i]) === 'mine' ? x[1] : x[2]).filter(Boolean).sort((a, b) => a.s - b.s);
      if (p.some((c, i) => cueKey(c) !== cueKey(D.pads[i])) || cueKey(m) !== cueKey(D.mem)) change(D, () => { D.pads = p; D.mem = m; }, q);
    }
    if (g && (gridBy === 'ask' ? y : gridBy) === 'mine') setGrid(D, g);  // (on top: Undo brings back theirs)
    for (const x of [st, gs]) if (x) forget(x.id);  // (they are in a save of their own now)
    say(D, no ? '✓ Your changes are back.' : '✓ Reloaded, with your changes on top.');
    return true;
  }
  // Another song on a deck whose changes were turned away (or the page closed): asked first, and Keep mine puts them
  // on the newer copy before it goes, so nothing you did is lost on the way
  async function leave(D, s) {
    if (!(D.stale && D.stale.s === D.song || D.gridStale && D.gridStale.s === D.song) || (D.song && s && D.song.file === s.file)) return true;
    const no = [D.stale, D.gridStale].find(x => x && x.s === D.song && x.no);  // (turned down, or it changed meanwhile)
    return ask({ title: 'Keep your changes to ' + (D.song.title || 'this song') + '?', text: no ? no.why || 'They weren\'t saved.' : 'It changed on another screen.', yes: 'Keep mine',
      working: 'Saving…', go: async () => { const r = await reload(D); if (!r) throw new Error(r === null ? 'Not saved yet.' : 'Not saved: the app didn\'t answer.'); } });
  }
  // A save made on an older copy that the app merged (the other screen changed other slots): their slots come onto
  // this page, its Undo steps and a save of the song still waiting its turn, wherever you haven't changed them here
  // since, so nothing you do next (a save, an Undo) takes the other screen's cues out
  function takeMerged(D, s, sent, m) {
    const at = m.pads.map((c, i) => cueKey(c) !== cueKey(sent.pads[i]) ? i : -1).filter(i => i >= 0);
    const had = new Set(sent.mem.map(cueKey)), now = new Set(m.mem.map(cueKey));
    const add = m.mem.filter(c => !had.has(cueKey(c))), gone = new Set(sent.mem.map(cueKey).filter(k => !now.has(k)));
    if (!at.length && !add.length && !gone.size) return;
    const fold = t => {
      const have = new Set(t.mem.map(cueKey));
      return { pads: t.pads.map((c, i) => at.includes(i) && cueKey(c) === cueKey(sent.pads[i]) ? m.pads[i] && { ...m.pads[i] } : c),
        mem: [...t.mem.filter(c => !gone.has(cueKey(c))), ...add.filter(c => !have.has(cueKey(c))).map(c => ({ ...c }))].sort((a, b) => a.s - b.s) };
    };
    for (const q of D.q || []) if (q.s === s) q.sent = { ...q.sent, ...fold(q.sent) };
    if (D.mark && D.mark.s === s) D.mark = { ...D.mark, ...fold(D.mark) };  // (whenEdited: that slot changed again is new)
    if (D.song !== s) return;
    D.undo = D.undo.map(u => ({ ...u, ...fold(u) }));
    Object.assign(D, fold(D)); D.dirty = true; drawPads(D); drawTools(D);
  }
  // The slots of a save that the app left as somebody changed them later (yours was older): never gone quietly. Yours is
  // one Undo (↶) away, at once, or when the song is next on a deck (kept as an edit of its own kind, "undo", till then).
  function gaveWay(D, b, sent, now, q) {
    const lost = (x, m, t) => cueKey(m) !== cueKey(x) && !oneCue(D, m, t, q);
    return { pads: sent.pads.map((c, i) => lost(b.pads[i], c, now.pads[i]) ? i : -1).filter(i => i >= 0),
      mem: memSlots(D, b.mem || [], sent.mem, now.mem, q).filter(([x, m, t]) => lost(x, m, t)) };
  }
  function undoLost(D, b, sent, now, q) {
    const l = gaveWay(D, b, sent, now, q), same = i => cueKey(D.pads[i]) === cueKey(now.pads[i]);  // (changed again here since: that one stays)
    const pads = l.pads.filter(same), keys = new Set(D.mem.map(cueKey)), mem = l.mem.filter(([, , t]) => !t || keys.has(cueKey(t)));
    if (!pads.length && !mem.length) return;
    const u = snapshot(D), off = new Set(mem.map(([, , t]) => t && cueKey(t)));
    for (const i of pads) u.pads[i] = sent.pads[i] && { ...sent.pads[i] };
    u.mem = [...u.mem.filter(c => !off.has(cueKey(c))), ...mem.map(([, m]) => m).filter(Boolean).map(c => ({ ...c }))].sort((x, y) => x.s - y.s);
    D.undo.push(u); D.rev = (D.rev || 0) + 1; drawTools(D);  // (rev: a "Moved… Undo" still showing is for the step before)
    const names = listed([...padNames(pads), ...memNames(mem.map(([x, m]) => m || x))]);
    say(D, names[0].toUpperCase() + names.slice(1) + ' changed later somewhere else. ↶ puts yours back.', true); return true;
  }
  function giveUndo(D) {  // (its cues just came in fresh)
    for (const e of keptEdits()) if (e.kind === 'undo' && D.song && e.file === D.song.file) {
      undoLost(D, { pads: e.body.base, mem: e.body.baseMem }, e.body, D, e.body.quantize); forget(e.id); }
  }
  // What you did is kept in this browser until the app says it has it: after a refresh, a crash or the app being away it
  // goes in by itself (resend). One entry a save, "crate.edit.<when>.<which>"; a browser that keeps nothing only loses that.
  const EDIT = 'crate.edit.', newId = () => Date.now() + '.' + Math.random().toString(36).slice(2, 9);
  function keep(job, kind, body, no) {  // no: it was turned down; only Put them back sends it again
    if (!job.id) return;
    try { localStorage.setItem(EDIT + job.id, JSON.stringify({ id: job.id, at: job.at, kind, file: job.s.file, title: job.s.title, no, body })); job.kept = true; } catch (e) { job.kept = false; }
  }
  function forget(id) { try { if (id) localStorage.removeItem(EDIT + id); } catch (e) { /* nothing kept */ } }
  function keptEdits() {
    const out = [];
    try { for (const k of Object.keys(localStorage)) if (k.startsWith(EDIT)) {
      let e = null; try { e = JSON.parse(localStorage.getItem(k)); } catch (x) { /* not ours to read */ }
      if (e && e.body && e.id && Date.now() / 1000 - e.at < 30 * 86400) out.push(e); else localStorage.removeItem(k); } } catch (e) { /* nothing kept */ }
    return out.sort((a, b) => a.at - b.at || (a.id < b.id ? -1 : 1));
  }
  // a save sent until the app answers it (no answer isn't a no: the same one again, which the app takes in only once),
  // never before an earlier one of the same song that isn't in yet
  async function post(D, job, path, body) {
    const kind = path === '/api/dj/grid' ? 'grid' : 'cue';
    for (let n = 0, bad = 0; ; n++) {
      let e; while ((e = keptEdits().find(e => e.kind === kind && e.file === job.s.file && !e.no && e.at < job.at && e.id !== job.id))
        && !onWay(e.id) && await sendKept(e)) /* the next one */;
      const b = JSON.stringify(body());  // (keepalive: it still goes when the page closes; a browser takes 64 KB of those)
      const r = e ? null : await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: b, keepalive: b.length < 30000, signal: AbortSignal.timeout(20000) }).catch(() => null);
      const j = r ? await r.json().catch(() => null) : null;
      if (j && !(r.status >= 500)) return [r, j];
      if (r && r.status >= 500 && ++bad >= TRIES) return [r, j || {}];
      // (another song's save waits behind it: resend() takes this one, and any later one of its song, in order)
      if (n > 3 && job.kept && (D.q || []).some(x => x.s !== job.s) && D.q.every(x => x.s.file !== job.s.file || x.kept)) return [null, null];
      if (n > 1) say(D, 'Not saved yet. Trying again…', false, true);
      await new Promise(go => setTimeout(go, Math.min(8000, 500 * 2 ** n)));
    }
  }
  const pending = file => decks.flatMap(D => [...(D.q || []), D.flight]).filter(j => j && j.s.file === file);  // (its saves on their way)
  // base: what the last save of this song left (the queue keeps the first base while an edit waits; once the
  // decks took it, an undo back to the song as it loaded is still a change)
  function cueBody(D, job) {
    const ok = D.lastOk && D.lastOk.s === job.s ? D.lastOk : null;
    return withV(D, 'cue', job.s.file, { file: job.s.file, base: ok ? ok.pads : job.base, baseMem: ok ? ok.mem : job.baseMem,
      pads: job.sent.pads, mem: job.sent.mem, quantize: job.quantize, loaded: job.loaded || 0, slim: 1, id: job.id, at: job.at, ats: job.ats });
  }
  const onWay = id => decks.some(D => [...(D.q || []), D.flight, D.gridJob].some(j => j && j.id === id)), TRIES = 5;  // (on its way from a deck)
  // One kept edit sent again: true once it's in, 'no' when turned down (kept, only its button sends it again), false when
  // the app didn't answer. An error it gives every time is a no too, never tried for ever.
  async function sendKept(e) {
    const mark = m => { Object.assign(e, m); try { if (localStorage.getItem(EDIT + e.id)) localStorage.setItem(EDIT + e.id, JSON.stringify(e)); } catch (x) { /* nothing kept */ } };
    if ((isUsb(e.file) || e.kind === 'grid') && Date.now() / 1000 - e.at > 600) { mark({ no: true }); return 'no'; }
    const r = await fetch(e.kind === 'grid' ? '/api/dj/grid' : '/api/dj/padcues', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...e.body, at: e.at, again: 1 }), signal: AbortSignal.timeout(20000) }).catch(() => null);
    if (!r) return false;
    if (r.ok) {
      const j = e.kind === 'cue' ? await r.json().catch(() => null) : null, m = j && j.merged, D = decks.find(d => d.song && d.song.file === e.file) || {};
      const l = m && gaveWay(D, { pads: e.body.base, mem: e.body.baseMem }, e.body, m, e.body.quantize);
      if (l && l.pads.length + l.mem.length) mark({ kind: 'undo' }); else forget(e.id); return true;
    }
    if (r.status >= 500 && (e.tries || 0) + 1 < TRIES) { mark({ tries: (e.tries || 0) + 1 }); return false; }
    mark({ no: true }); return 'no';
  }
  // The edits still kept here, oldest first: sent again until they are in. One the app turns down, or an older one of a
  // grid or a USB (what's there may be newer), is said once, with its button.
  async function resend() {
    if (resend.on) return; resend.on = true;
    try {
      const held = new Set();  // (a song with an earlier one still not in: its later ones wait for it)
      for (const e of keptEdits()) {
        if (e.kind === 'undo' || decks.some(D => [D.stale, D.gridStale].some(j => j && j.id === e.id) || (D.putting || []).includes(e.id))) continue;
        const usb = isUsb(e.file), song = e.kind + ':' + e.file, s = (typeof S !== 'undefined' && S && S.songs && onMac(e.file)) || (usb ? { file: e.file, title: e.title } : null);
        if (!s) continue;  // (not on the Mac now: kept, it may come back)
        if (!e.no) {
          const r = !held.has(song) && !onWay(e.id) && await sendKept(e);
          if (!r) { held.add(song); continue; }  // (the next round)
          if (r === true) {
            for (const D of decks) if (D.song && D.song.file === e.file && D.ready) {  // (shown on its deck, unless you are at it)
              const rev = D.rev, idle = () => D.rev === rev && !pending(e.file).length && D.naming < 0 && D.scrub == null; if (idle()) refresh(D, idle).then(ok => ok && giveUndo(D)); }
            continue;
          }
        }
        const D = decks.find(d => d.song && d.song.file === e.file) || decks.find(d => !d.stale && !d.gridStale);
        if (!D || D.stale || D.gridStale) continue;
        const at = D.song && D.song.file === e.file ? D.song : s;
        if (e.kind === 'grid') D.gridStale = { s: at, g: e.body, id: e.id, at: e.at, no: true };
        else D.stale = { s: at, base: e.body.base, baseMem: e.body.baseMem, sent: { pads: e.body.pads, mem: e.body.mem }, quantize: e.body.quantize,
          id: e.id, at: e.at, kept: true, no: true };
        away(D, at);
      }
    } finally { resend.on = false; }
  }
  async function send(D, job) {
    const s = job.s, sent = job.sent, body = cueBody(D, job);
    D.saving++; say(D, 'Saving…', false, true);
    try {
      const [r, j] = await post(D, job, '/api/dj/padcues', () => body);
      if (!r) { D.saving--; D.q = (D.q || []).filter(x => x.s.file !== s.file); return; }  // (kept: resend() takes them, in order)
      if (!r.ok) {  // (what you did is kept with it: the newest of yours, here or still waiting)
        const later = (D.q || []).filter(x => x.s === s).pop(); D.q = (D.q || []).filter(x => x.s !== s);
        D.saving--; D.stale = { s, base: body.base, baseMem: body.baseMem, sent: D.song === s ? snapshot(D) : later ? later.sent : sent,
          quantize: job.quantize && (!later || later.quantize), id: job.id, at: job.at, no: r.status !== 409, why: isUsb(s.file) ? j.error : '' };
        keep(D.stale, 'cue', cueBody(D, D.stale), true); if (later) forget(later.id);
        if (D.song === s) stale(D); else away(D, s); return;
      }
      forget(job.id);
      seen(D, 'cue', s.file, j.v);
      if (j.songs && typeof S !== 'undefined') { S = j; if (typeof draw === 'function') draw(); }
      D.saving--;
      const m = j.merged && Array.isArray(j.merged.pads) && j.merged.pads.length === 8 && Array.isArray(j.merged.mem) ? j.merged : null;
      if (m) takeMerged(D, s, sent, m);  // (saved on an older copy and merged: the next save is built on the merged one)
      D.lastOk = { s, pads: m ? m.pads : sent.pads, mem: m ? m.mem : sent.mem };
      if (D.song === s) { D.saved = D.lastOk.pads; D.savedMem = D.lastOk.mem; }
      const b = { pads: body.base, mem: body.baseMem }, l = m && gaveWay(D, b, sent, m, job.quantize);  // (yours was older there)
      if (l && l.pads.length + l.mem.length) { if (D.song !== s) keep(job, 'undo', body); else if (undoLost(D, b, sent, m, job.quantize)) return; }
      if (!decks.some(x => x.saving)) { const d = D.did && D.did.rev === D.rev && D.song === s;  // a menu's ✓ (and Undo) stays
        const when = isUsb(s.file) ? 'Saved on the USB.' : 'Your decks get it at the next update.';
        if (!(d && tick(D, when))) say(D, D.song === s ? '✓ ' + (isUsb(s.file) ? when : 'Saved. ' + when) : ''); }  // (no spinner left on)
    } catch (e) { D.saving--; say(D, e.message || 'Not saved: the app didn\'t answer.', true); }
  }

  // ---- the waveforms ---------------------------------------------------------------------------------------------
  // Drawn as rekordbox's "3Band": the lows blue, the mids amber, the highs white, each a smooth filled shape laid over
  // the one before, the part already played dimmed. /wave?fine=1 gives each band's level 150 times a second
  // (waveform.bands); halving it again and again (each slice the louder of two) gives the zoomed-out views, so every
  // slice stays put in the song's time and only slides as the song moves (no shimmer, no stepping).
  const BANDS = [['low', '#2b6cff'], ['mid', '#f2a23a'], ['high', '#f7f3ea']];
  function bandWave(w) {
    if (!w || !w.bands) return null;
    const raw = Uint8Array.from(atob(w.bands), c => c.charCodeAt(0)), n = Math.floor(raw.length / 4);
    const lv0 = {}; BANDS.forEach(([b], j) => { const a = lv0[b] = new Float32Array(n);
      for (let i = 0; i < n; i++) { const v = raw[i * 4 + j] / 255; a[i] = v * v; } });  // back from the square-root scale
    const top = new Float32Array(n); for (let i = 0; i < n; i++) top[i] = Math.max(lv0.low[i], lv0.mid[i], lv0.high[i]);
    // a gain per band, as rekordbox's 3Band: the bass's loud parts (its 99th loudest slice in 100) reach 0.95 of the
    // height, the mids 0.5, the highs 0.3, so the three sit inside each other; a band far quieter than the song's
    // loudest stays small (a song with no bass shows none)
    const p99 = a => { const some = []; for (let i = 0; i < a.length; i += 4) some.push(a[i]); some.sort((x, y) => x - y);
      return some[Math.floor(some.length * 0.99)] || 0; };
    const all = p99(top) || 1, gain = {};
    for (const [b, to] of [['low', 0.95], ['mid', 0.5], ['high', 0.3]]) gain[b] = to / Math.max(p99(lv0[b]), all / 4);
    const lv = [lv0];
    while (lv[lv.length - 1].low.length > 64) {
      const p = lv[lv.length - 1], m = Math.ceil(p.low.length / 2), q = {};
      for (const [b] of BANDS) { const a = q[b] = new Float32Array(m), f = p[b];
        for (let i = 0; i < m; i++) a[i] = Math.max(f[2 * i], f[2 * i + 1] || 0); }
      lv.push(q);
    }
    return { secs: w.secs, rate: w.rate, n, lv, gain };
  }
  // The bands between song times a and b, at x = X0 + (time) * pps, centred on cy, at most half-height hh each way
  function drawBands(x, W, a, b, X0, pps, cy, hh) {
    let L = 0; while (L < W.lv.length - 1 && (1 << L) / W.rate * pps < 1) L++;  // the closest view with a slice ≥ 1 px
    const per = (1 << L) / W.rate, lv = W.lv[L], n = lv.low.length;
    const i0 = Math.max(0, Math.floor(a / per) - 1), i1 = Math.min(n - 1, Math.ceil(b / per) + 1);
    if (i1 < i0) return;
    for (const [band, color] of BANDS) {
      const f = lv[band], g = W.gain[band]; x.fillStyle = color; x.beginPath();
      x.moveTo(X0 + i0 * per * pps, cy);
      for (let i = i0; i <= i1; i++) x.lineTo(X0 + (i + 0.5) * per * pps, cy - Math.min(1, f[i] * g) * hh);
      x.lineTo(X0 + (i1 + 1) * per * pps, cy);
      for (let i = i1; i >= i0; i--) x.lineTo(X0 + (i + 0.5) * per * pps, cy + Math.min(1, f[i] * g) * hh);
      x.closePath(); x.fill();
    }
  }
  function size(cv) {
    const k = devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
    if (cv.width !== Math.round(w * k) || cv.height !== Math.round(h * k)) { cv.width = Math.round(w * k); cv.height = Math.round(h * k); }
    const x = cv.getContext('2d'); x.setTransform(k, 0, 0, k, 0, 0); x.clearRect(0, 0, w, h); return [x, w, h, k];
  }
  const span = D => D.grid ? ZOOM[D.zoom] * per(D.grid) : [6, 12, 24][D.zoom];
  // The time drawn. Playing, the player's clock runs on smoothly between its own updates (it moves in steps), and is
  // eased toward it, only ever forward: after play or a jump it waits on the spot until the player's own time moves
  // on (the sound starts a little after the press; running ahead and being pulled back was the waveform's stutter),
  // and when the player falls behind (stalled) it waits for it. Moving through the song by hand, it is where your
  // drag or swipe has got to.
  function at(D) { return D.scrub != null ? D.scrub : D.audio && !D.audio.paused && D.vt != null ? D.vt : now(D); }
  function advance(D, ms) {
    if (D.reverse || D.slip) { D.vt = null; return; }  // (backwards: drawn from the player's own time)
    const on = D.audio && !D.audio.paused && D.scrub == null, a = now(D);
    if (!on || D.vt == null) { D.vt = on ? a : null; D.wait = a; D.vms = ms; return; }  // (just started or moved: wait)
    if (D.wait != null) { if (a <= D.wait + 1e-4) { D.vms = ms; return; } D.wait = null; }  // (then eased on from there)
    const est = D.vt + (ms - D.vms) / 1000 * (D.audio.playbackRate || 1), err = a - est; D.vms = ms;
    if (err > 0.12) D.vt = a;  // (far behind the player: catch up at once)
    else if (err > -0.12) D.vt = Math.max(D.vt, est + err * 0.08);
  }
  const retime = D => { D.vt = null; D.metroAt = null; };  // a jump: the time drawn starts again from the player's
  // The beat grid as rekordbox draws it: a line on every beat, the bar's first beat stronger (every 16th bar the
  // strongest), each beat named bar.beat (5.1, 5.2...) on the waveform (at `ly`), the way the pads count bars.
  // Further out only the bars' first beats are named, then every 4th, 8th or 16th bar, so names never run together.
  function drawGrid(x, g, t, mid, pps, top, wh, k, ly = top + wh - 12, look = {}) {
    const line = look.mine ? '120,180,255' : '255,255,255';  // (a grid you set: blue, as rekordbox shows an edited grid)
    const p = per(g), f = firstDown(g), a = t - mid / pps, b = t + mid / pps, bw = p * pps;
    const px = v => Math.round(v * k) / k, every = bw >= 36 ? 0 : [1, 4, 8, 16].find(n => n * 4 * bw > 44) || 32;
    x.font = '10px ui-monospace, Menlo, monospace'; x.textBaseline = 'top';
    for (let i = Math.ceil((Math.max(a - Math.max(2 * p, 40 / pps), g.t0) - g.t0) / p - 1e-6); ; i++) {  // (back far enough that a name half on screen still shows)
      const s = g.t0 + i * p; if (s > b + p) break;
      const rel = Math.round((s - f) / p), beat = ((rel % 4) + 4) % 4, down = beat === 0, bar = Math.floor(rel / 4) + 1;
      const phrase = down && (bar - 1) % 16 === 0, lw = down ? 1.5 : 1, X = px(mid + (s - t) * pps - lw / 2);
      if (down || bw >= 4) {  // beat lines only where they don't blur together
        x.fillStyle = 'rgba(' + line + (phrase ? ',.75)' : down ? ',.5)' : look.edit ? ',.28)' : ',.14)');
        x.fillRect(X, top, lw, wh);
        if (look.edit && down) { x.fillStyle = '#e62828'; x.fillRect(X - 2, top, lw + 4, 6); }  // (grid edit: each bar's mark, red on top)
      }
      if (bar < 1 || (every ? !down || (bar - 1) % every : false)) continue;
      const name = bar + '.' + (beat + 1), tw = x.measureText(name).width;
      x.fillStyle = 'rgba(7,7,11,.62)'; x.fillRect(X + lw, ly - 1, tw + 5, 12);
      x.fillStyle = phrase ? '#fff' : down ? 'rgba(255,255,255,.85)' : 'rgba(255,255,255,.5)'; x.fillText(name, X + lw + 2, ly);
    }
  }
  function drawClose(D) {
    const [x, w, h, k] = size(D.cv); if (!w) return;
    x.fillStyle = '#07070b'; x.fillRect(0, 0, w, h);
    if (!D.song) return;
    const t = at(D), pps = w / span(D), mid = w / 2, W = D.wave, top = 16, wh = h - top - 6, cy = top + wh / 2;
    const px = v => Math.round(v * k) / k;  // a line on a whole screen pixel: crisp, and it still moves smoothly
    if (W) {
      drawBands(x, W, t - mid / pps, t + mid / pps, mid - t * pps, pps, cy, wh / 2);
      x.fillStyle = 'rgba(7,7,11,.5)'; x.fillRect(0, top, mid, wh);  // what has played, dimmed
    }
    if (D.grid) drawGrid(x, D.grid, t, mid, pps, top, wh, k, undefined, { mine: D.gridEdited, edit: D.gridOn });
    if (D.loopIn != null) {  // the loop (set: orange; out of it: dim), as a deck shows it
      const X1 = mid + (D.loopIn - t) * pps, X2 = D.loopOut != null ? mid + (D.loopOut - t) * pps : X1 + 2;
      x.fillStyle = D.looping ? 'rgba(255,160,0,.22)' : 'rgba(255,160,0,.08)'; x.fillRect(X1, top, Math.max(2, X2 - X1), wh);
      x.fillStyle = '#ffa000'; x.fillRect(px(X1), top, 1.5, wh); if (D.loopOut != null) x.fillRect(px(X2), top, 1.5, wh);
    }
    if (D.cue != null) { const X = mid + (D.cue - t) * pps;  // the cue point (CUE): an orange mark on top
      x.fillStyle = '#ff8c00'; x.beginPath(); x.moveTo(X - 5, top); x.lineTo(X + 5, top); x.lineTo(X, top + 7); x.fill(); }
    for (const m of D.mem) { const X = mid + (m.s - t) * pps; if (X < -8 || X > w + 8) continue;
      x.fillStyle = '#e62828'; x.beginPath(); x.moveTo(X - 5, h); x.lineTo(X + 5, h); x.lineTo(X, h - 7); x.fill(); }
    D.pads.forEach((c, i) => {  // the hot cues: a line, and a flag with the letter
      if (!c) return; const X = px(mid + (c.s - t) * pps); if (X < -20 || X > w + 20) return;
      x.fillStyle = tint(c); x.fillRect(X, top, 2, wh);
      x.fillRect(X, 0, 15, 14); x.fillStyle = light(tint(c)) ? '#000' : '#fff'; x.font = 'bold 10px -apple-system, sans-serif';
      x.fillText(LET[i], X + 4, 2);
      if (c.name) { x.fillStyle = 'rgba(255,255,255,.85)'; x.font = '10px -apple-system, sans-serif'; x.fillText(c.name, X + 18, 2); }
      if (i === D.sel) { x.strokeStyle = '#fff'; x.lineWidth = 1; x.strokeRect(X - 0.5, -0.5, 16, 15); }
    });
    x.fillStyle = '#ffffff'; x.fillRect(Math.round(mid) - 1, 0, 2, h);  // the playhead
  }
  function drawOver(D) {
    const [x, w, h, k] = size(D.ov); if (!w) return;
    x.fillStyle = '#0b0b11'; x.fillRect(0, 0, w, h);
    const W = D.wave, L = length(D); if (!D.song || !L) return;
    const pos = at(D) / L;
    if (W) {  // the whole song's shape only changes with the song or the size: drawn once, then copied
      const key = [W.n, w, h, k].join();
      if (D.ovKey !== key) {
        const c = D.ovImg = D.ovImg || document.createElement('canvas'); c.width = Math.round(w * k); c.height = Math.round(h * k);
        const y = c.getContext('2d'); y.setTransform(k, 0, 0, k, 0, 0); drawBands(y, W, 0, W.secs, 0, w / L, (h + 6) / 2, (h - 8) / 2);
        D.ovKey = key;
      }
      x.drawImage(D.ovImg, 0, 0, w, h);
      x.fillStyle = 'rgba(11,11,17,.6)'; x.fillRect(0, 0, pos * w, h);  // what has played, dimmed
    }
    if (D.grid) {  // a faint line every 16 bars (where phrases usually turn)
      const g = D.grid, step = 64 * per(g); x.fillStyle = 'rgba(255,255,255,.14)';
      for (let s = firstDown(g); s < L; s += step) x.fillRect(Math.round(s / L * w), 0, 1, h);
    }
    D.pads.forEach(c => { if (!c) return; const X = c.s / L * w; x.fillStyle = tint(c);
      x.beginPath(); x.moveTo(X - 4, 0); x.lineTo(X + 4, 0); x.lineTo(X, 6); x.fill(); });
    x.fillStyle = '#fff'; x.fillRect(Math.round(pos * w * k) / k - 1, 0, 2, h);
  }
  // Moving through the song by hand (drag or swipe), as with a jog wheel: the waveform follows at once, the player
  // catches up when you let go. Let go while it is still moving and it glides on, slowing as a jog wheel does; touch
  // it again to stop it. A song that was playing plays on from where it stops.
  const FRICTION = 0.32;  // seconds for a glide to lose about two thirds of its speed
  function hold(D) {  // start moving by hand: where it is now, the player paused for now
    if (D.scrub == null) { D.scrub = D.from = at(D); D.resume = D.audio && !D.audio.paused; if (D.resume) D.audio.pause(); }
    D.glide = null; clearTimeout(D.letGo);
  }
  function scrubTo(D, s) { D.scrub = Math.max(0, Math.min(length(D) || s, s)); D.dirty = true; drawTrans(D); loop(); }
  // the player takes the place the hand left it at (still: a tap that moved nothing, so the song just carries on); at
  // the very end it stays paused just before it (playing from the end would start the song again, and it would end)
  function release(D, still) {
    if (D.scrub == null) return;
    const L = length(D), go = D.resume && D.scrub < L - 0.05, s = go || !L ? D.scrub : Math.min(D.scrub, L - 0.05);
    still = still && D.scrub === D.from; D.scrub = null; D.glide = null; D.resume = false; clearTimeout(D.letGo);
    if (D.audio) { if (!still) { D.audio.currentTime = s; retime(D); } if (go) D.audio.play().catch(() => {}); }
    D.dirty = true; drawTrans(D);
  }
  function glide(D, ms) {  // one frame of a glide; true while it still moves
    const G = D.glide; if (!G) return false;
    // (worked out exactly for the time since the last frame, so slow or missed frames never slow the glide down)
    const dt = Math.max(0, (ms - G.ms) / 1000), k = Math.exp(-dt / FRICTION); G.ms = Math.max(G.ms, ms);
    const was = D.scrub; scrubTo(D, D.scrub + G.v * FRICTION * (1 - k)); G.v *= k;
    if (Math.abs(G.v) * G.pps < 12 || (dt > 0 && D.scrub === was)) { release(D); return false; }
    return true;
  }
  // On the close-up: drag a cue's flag to move it (on the beat with Quantize); drag anywhere else to move through
  // the song.
  function wavePointer(D) {
    const cv = D.cv;
    cv.onpointerdown = e => {
      if (!D.song) return; active = D.n;
      const r = cv.getBoundingClientRect(), pps = r.width / span(D), mid = r.width / 2, t = at(D), x0 = e.clientX;
      const ex = e.clientX - r.left, ey = e.clientY - r.top;
      let hit = -1;
      if (ey < 18) D.pads.forEach((c, i) => { if (c && Math.abs(mid + (c.s - t) * pps + 7 - ex) < 10) hit = i; });
      cv.setPointerCapture(e.pointerId);
      let moved = false, s = hit >= 0 ? D.pads[hit].s : t;
      const was = hit >= 0 ? D.pads[hit].s : 0, wasMs = hit >= 0 ? D.pads[hit].ms : undefined, trail = [[e.timeStamp, t]];
      if (hit < 0) hold(D); else if (D.scrub != null) { clearTimeout(D.letGo); release(D); }
      cv.onpointermove = e2 => {
        const dx = e2.clientX - x0; if (Math.abs(dx) > 2) moved = true; if (!moved) return;
        if (hit >= 0) { s = Math.max(0, Math.min(length(D), was + dx / pps)); D.pads[hit].s = quant ? snap(s, D.grid) : Math.round(s * 1000) / 1000; delete D.pads[hit].ms; }
        else { scrubTo(D, t - dx / pps); trail.push([e2.timeStamp, D.scrub]); if (trail.length > 8) trail.shift(); }
        D.dirty = true;
      };
      cv.onpointerup = cv.onpointercancel = e2 => {
        cv.onpointermove = cv.onpointerup = cv.onpointercancel = null;
        if (hit >= 0) {
          if (!moved) { D.sel = hit; drawPads(D); drawTools(D); return; }
          dropped(D, hit, was, wasMs);
          return;
        }
        // still moving as it was let go (the last ~80 ms of the drag): it glides on
        const recent = trail.filter(p => e2.timeStamp - p[0] < 80), f = recent[0], l = trail[trail.length - 1];
        // (measured over a frame at least, and no faster than a hard flick: 6000 screen px a second)
        const v0 = e2.type === 'pointerup' && moved && f && l[0] > f[0] ? (l[1] - f[1]) / (Math.max(16, l[0] - f[0]) / 1000) : 0;
        const v = Math.max(-6000 / pps, Math.min(6000 / pps, v0));
        if (Math.abs(v) * pps > 120) { D.glide = { v, ms: performance.now(), pps }; loop(); } else release(D, !moved);
      };
    };
    // a two-finger swipe (the Mac's own swipe glides on by itself): the same, the player catching up once it stops
    cv.onwheel = e => { if (!D.song || Math.abs(e.deltaX) < Math.abs(e.deltaY)) return; e.preventDefault();
      hold(D); scrubTo(D, D.scrub + e.deltaX / (cv.clientWidth / span(D))); D.letGo = setTimeout(() => release(D), 140); };
  }
  function overPointer(D) {
    const cv = D.ov;
    cv.onpointerdown = e => {
      if (!D.song) return; active = D.n; cv.setPointerCapture(e.pointerId);
      const go = ev => { const r = cv.getBoundingClientRect(); seek(D, (ev.clientX - r.left) / r.width * length(D)); };
      go(e); cv.onpointermove = go; cv.onpointerup = cv.onpointercancel = () => { cv.onpointermove = cv.onpointerup = cv.onpointercancel = null; };
    };
  }
  function loop() {
    if (raf) return;
    const tick = ms => {
      raf = 0; if (tab !== 'cues') return;
      raf = requestAnimationFrame(tick);  // the next frame is booked first: a glide's loop() inside this one starts no second chain
      let more = false;
      for (const D of decks) {
        const moving = glide(D, ms);
        if (D.looping && D.vt != null && now(D) < D.vt - 0.1) retime(D);  // (a loop went round: drawn from its start)
        advance(D, ms);
        const on = D.audio && !D.audio.paused;
        if (on || moving || D.dirty) { drawClose(D); drawOver(D); drawTrans(D); live(D); D.dirty = false; }
        more = more || on || moving;
      }
      if (!more && !decks.some(D => D.dirty)) { cancelAnimationFrame(raf); raf = 0; clearTimeout(idle); idle = setTimeout(loop, 250); }  // one idle poll, however often loop() was called
    };
    raf = requestAnimationFrame(tick);
  }

  // ---- keys: rekordbox's own (keys.js: Performance 1 or 2, deck 1 under the left hand, deck 2 under the right), and
  // Space plays the deck you last touched; ← → beat jump; Enter renames the picked pad; Delete; ⌘Z; ? the Shortcuts
  function keys(e) {
    if (tab !== 'cues') return;
    const D = decks[active], field = e.target.closest('input, select, textarea, [contenteditable], dialog, .songmenu');
    // Space plays / pauses from a menu or the bar box too (it would only open the menu); a name being typed keeps it
    if (field && !(e.key === ' ' && !e.metaKey && (field.tagName === 'SELECT' || field.type === 'number'))) return;
    if (e.key === ' ' && !e.metaKey && !e.altKey && !e.ctrlKey) { e.preventDefault(); if (!e.repeat) toggle(D); }
    else if (rb(e)) return;
    else if (e.key === '?' && !e.metaKey && !e.ctrlKey) { e.preventDefault(); openKeys(); }
    else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !e.metaKey && !e.shiftKey && !e.altKey) { e.preventDefault(); jump(D, e.key === 'ArrowLeft' ? -1 : 1); }
    else if (e.key === 'Enter' && !e.metaKey && D.sel >= 0 && D.pads[D.sel] && !e.target.closest('button')) { e.preventDefault(); D.naming = D.sel; drawPads(D); }
    else if ((e.key === 'Backspace' || e.key === 'Delete') && D.sel >= 0 && D.pads[D.sel]) { e.preventDefault(); del(D); }
    else if (e.key === 'z' && e.ctrlKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); undo(D); }
    else if (e.altKey && D.gridOn && D.grid && (e.code === 'ArrowUp' || e.code === 'ArrowDown')) { e.preventDefault(); setGrid(D, retempo(D.grid, D.grid.bpm * (e.code === 'ArrowUp' ? 2 : 0.5))); }
  }
  const openKeys = () => window.open('/keys', 'crateKeys');
  // a key pressed → [what it does, the deck (−1: the one you last touched)], from the set picked on the Shortcuts
  // page (Performance 1 unless Performance 2 was picked; picked there while this page is open: used at once)
  const RB = window.crateKeys;
  let SET = RB ? RB.using() : 'P1', BIND = RB ? RB.binds(SET) : new Map();
  addEventListener('storage', e => { if (!RB || e.key !== RB.PICK) return; SET = RB.using(); BIND = RB.binds(SET); decks.forEach(titles); });
  const AGAIN = new Set(['jump', 'tempo', 'gshift', 'gwide', 'zoom', 'mcall', 'track']);  // held down: again and again
  function rb(e) {
    if (!RB) return false;
    let hit = BIND.get(RB.pressed(e)), big = false;
    if (!hit && e.altKey && e.shiftKey) { hit = BIND.get(RB.pressed({ code: e.code, altKey: true, metaKey: e.metaKey, ctrlKey: e.ctrlKey }));  // ⌥⇧: the grid ten times as far
      big = !!hit && /^g(shift|wide)/.test(hit[0]); if (!big) hit = null; }
    if (!hit) return false;
    e.preventDefault();
    const [a, d] = hit, [act, arg] = a.split(':'), D = decks[d < 0 ? active : d];
    if (e.repeat && !AGAIN.has(act)) return true;
    if (d >= 0) active = d;
    const go = ACT[act]; if (go) go(D, arg == null ? null : +arg, e, big ? 10 : 1);
    return true;
  }
  // the Move here key, as the Shortcuts page writes it (⌃M on a Mac)
  const hereKey = () => { const r = RB && (RB[SET] || []).find(x => x.a === 'here'); return r ? RB.label([].concat(r.k)[0]) : ''; };
  const other = D => decks[1 - D.n];
  const noGrid = D => { say(D, 'This song has no beat grid yet.', true); };
  const ACT = {
    load: D => { const s = window.cratePlaylist && window.cratePlaylist.cursor();
      if (!s) return say(D, 'Pick a song in the playlist first.', true);
      if (!D.song || D.song.file !== s.file) { D.gone = null; load(D, s); } },
    // INSTANT DOUBLES: the other deck's song, at its place, tempo, key lock and loop, playing if it plays
    double: D => { const O = other(D); if (!O.song) return say(D, 'Deck ' + (O.n + 1) + ' has no song.', true);
      const t = now(O), play = O.audio && !O.audio.paused; D.gone = null; D.keylock = !!O.keylock; load(D, O.song);
      Object.assign(D, { tempo: O.tempo || 0, cue: O.cue, loopIn: O.loopIn, loopOut: O.loopOut, loopBeats: O.loopBeats });
      const a = D.audio; if (!a) return; rate(D); drawSync(D);
      if (O.looping) a.ondecoded = () => { if (D.audio === a && D.loopIn != null && D.loopOut != null) { D.looping = true; setLoop(D); } };
      a.currentTime = t; if (play) a.play().then(() => { if (D.audio === a) a.currentTime = now(O); }).catch(() => {}); },
    unload: D => { if (D.undo.length) return undo(D);
      const u = lastLoad; if (!u || Date.now() - u.t > 10 * 60000) return; const E = decks[u.n]; lastLoad = null; active = u.n;
      if (u.s) { undoing = true; E.gone = null; load(E, u.s); undoing = false; } else unload(E); },
    locate: D => { if (D.song && window.cratePlaylist) window.cratePlaylist.locate(D.song.file); },
    play: D => { if (D.cueHeld) { D.keepPlay = true; return; } toggle(D); if (D.sync && D.audio && !D.audio.paused) inPhase(D); drawSync(D); },
    cue: cueDown,
    start: D => seek(D, 0),
    jump: (D, dir) => jump(D, dir),
    track: (D, dir) => { const P = window.cratePlaylist; if (!P) return;
      const s = P.near(D.song && D.song.file, dir); if (s && (!D.song || s.file !== D.song.file)) { D.gone = null; load(D, s); } },
    sync: D => { D.sync = !D.sync; const O = other(D);
      if (D.sync && !D.master && !O.master) O.master = true;  // (the other deck leads, as rekordbox's first deck does)
      follow(); if (D.sync) inPhase(D); decks.forEach(drawSync); },
    master: D => { D.master = !D.master; if (D.master) other(D).master = false; follow(); decks.forEach(drawSync); },
    bend: (D, dir, e) => { D.bend = dir; D.bendKey = e.code; rate(D); },
    tempo: (D, dir) => { const T = D.sync && leader(D) || D;
      T.tempo = Math.max(-0.16, Math.min(0.16, Math.round(((T.tempo || 0) + dir * 0.005) * 1000) / 1000)); rate(T); follow(); decks.forEach(drawSync); },
    hot: (D, i) => pad(D, i),
    clear: (D, i) => { if (!D.pads[i]) return; D.sel = i; drawPads(D); drawTools(D); del(D); },
    here: D => moveHere(D),
    mset: D => { if (!D.song || !D.ready) return; const s = here(D);
      if (D.mem.some(m => Math.abs(m.s - s) < 0.05)) return say(D, 'A memory cue is already on ' + where(s, D) + '.');
      change(D, () => { D.mem = [...D.mem, { s, name: '', code: 42, color: HEX[42] }].sort((a, b) => a.s - b.s); });
      did(D, '✓ Memory cue on ' + where(s, D) + '.'); },
    mdel: D => { const t = now(D); let i = -1;
      D.mem.forEach((m, j) => { if (Math.abs(m.s - t) < 0.25 && (i < 0 || Math.abs(m.s - t) < Math.abs(D.mem[i].s - t))) i = j; });
      if (i < 0) return say(D, 'No memory cue here.');
      const s = D.mem[i].s; change(D, () => { D.mem = D.mem.filter((_, j) => j !== i); }); did(D, '✓ Deleted the memory cue on ' + where(s, D) + '.'); },
    mcall: (D, dir) => { if (!D.audio) return; const t = now(D), all = D.mem.map(m => m.s).sort((a, b) => a - b);
      const s = dir > 0 ? all.find(x => x > t + 0.05) : all.reverse().find(x => x < t - 0.05);
      if (s == null) return say(D, dir > 0 ? 'No memory cue after this.' : 'No memory cue before this.');
      D.audio.pause(); D.cue = s; seek(D, s); },
    in: D => { if (!D.audio) return; D.loopIn = here(D); D.loopOut = null; if (D.looping) { D.looping = false; setLoop(D); } D.dirty = true; },
    out: D => { if (!D.audio || D.loopIn == null) return; const b = here(D); if (b <= D.loopIn + 0.05) return;
      D.loopOut = b; D.looping = true; if (setLoop(D) && now(D) >= b) seek(D, D.loopIn); },
    reloop: D => { if (D.looping) { D.looping = false; setLoop(D); return; }
      if (D.loopIn == null || D.loopOut == null) return; D.looping = true; if (setLoop(D)) seek(D, D.loopIn); },
    auto: D => { if (D.looping) { D.looping = false; setLoop(D); return; } beatLoop(D, D.loopBeats || 4); },
    half: D => resize(D, 0.5), twice: D => resize(D, 2),
    beats: (D, n) => beatLoop(D, n),
    grid: D => { if (!D.song) return; D.gridOn = !D.gridOn; D.dirty = true; drawTools(D); },
    gdown: D => gridFirst(D) && downHere(D),
    gshift: (D, dir, e, n) => gridFirst(D) && nudge(D, dir * n),
    gwide: (D, dir, e, n) => gridFirst(D) && widen(D, dir * 0.01 * n),
    zoom: (D, dir) => decks.forEach(E => { E.zoom = dir ? Math.max(0, Math.min(ZOOM.length - 1, E.zoom - dir)) : 1; E.dirty = true; }),
    find: D => { D.find.focus(); D.find.select(); },
    bpm: (D, dir) => gridFirst(D) && setGrid(D, retempo(D.grid, D.grid.bpm * (dir > 0 ? 2 : 0.5))),
    rev: D => { if (!D.audio) return; if (!D.audio.setReverse(!D.reverse)) return say(D, 'Still loading this song: try again in a moment.');
      D.reverse = !D.reverse; retime(D); drawTrans(D); },
    slip: (D, arg, e) => slipDown(D, e),
    keylock: D => { D.keylock = !D.keylock; if (D.audio) D.audio.setLock(D.keylock); drawSync(D); },
    metro: D => { D.metro = ((D.metro || 0) + 1) % 4; D.metroAt = null; metronome();
      say(D, 'Metronome on deck ' + (D.n + 1) + ': ' + ['off', 'quiet', 'medium', 'loud'][D.metro] + '.'); },
    bold: () => { const P = window.cratePlaylist; if (P && P.bold) P.bold(); },
    reveal: D => { const P = window.cratePlaylist, s = P && P.cursor() || D.song; if (!s || isUsb(s.file)) return;
      fetch('/api/dj/show', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ file: s.file }) }).catch(() => {}); },
  };
  const gridFirst = D => { if (!D.grid) { noGrid(D); return false; } if (!D.gridOn) { say(D, 'Open Grid first (' + keyOf(['grid'], D.n) + ').'); return false; } return true; };
  // SLIP REVERSE, held: the song plays backwards while its place runs on underneath; let go, it plays from there
  function slipDown(D, e) {
    if (!D.audio || D.audio.paused || D.slip) return;
    if (!D.audio.setReverse(!D.reverse)) return say(D, 'Still loading this song: try again in a moment.');
    D.slip = { t: now(D), ms: performance.now(), key: e && e.code, rate: D.audio.playbackRate * (D.reverse ? -1 : 1) }; retime(D); drawTrans(D);
  }
  function slipUp(D) {
    const p = D.slip; D.slip = null; if (!p || !D.audio) return;
    D.audio.setReverse(D.reverse);
    seek(D, Math.max(0, p.t + (performance.now() - p.ms) / 1000 * p.rate)); drawTrans(D);
  }
  // a held key let go: pitch bend ends, CUE goes back, slip reverse plays on from where the song would be
  const letGo = (D, code) => {
    if (D.bendKey && (code == null || D.bendKey === code)) { D.bend = 0; D.bendKey = null; rate(D); }
    if (D.cueKey && (code == null || D.cueKey === code)) cueUp(D);
    if (D.slip && (code == null || D.slip.key === code)) slipUp(D);
  };
  document.addEventListener('keyup', e => decks.forEach(D => letGo(D, e.code)));
  // the window left with a key still down (⌘Tab, a click in another app): its key-up never comes here, so let go now
  addEventListener('blur', () => decks.forEach(D => letGo(D)));
  document.addEventListener('visibilitychange', () => { if (document.hidden) decks.forEach(D => letGo(D)); });
  // the METRONOME: a click on every beat of the grid while the deck plays (the bar's first beat higher), at the
  // loudness picked (rekordbox's off, then three levels)
  let metroT = 0;
  function metronome() {
    const on = decks.some(D => D.metro);
    if (!on) { clearInterval(metroT); metroT = 0; return; }
    if (!metroT) metroT = setInterval(metronome, 100);
    const c = AC; if (!c || c.state !== 'running') return;
    for (const D of decks) {
      if (!D.metro || !D.grid || !D.audio || D.audio.paused || D.reverse || D.slip || D.scrub != null) { D.metroAt = null; continue; }
      const g = D.grid, p = per(g), t = now(D), r = D.audio.playbackRate || 1, f = firstDown(g);
      let k = Math.ceil((t - g.t0) / p - 1e-6);
      if (D.metroAt != null && D.metroAt >= k && D.metroAt <= k + 4) k = D.metroAt;  // (the ones booked already aren't booked twice)
      for (; ; k++) {
        const b = g.t0 + k * p, when = c.currentTime + (b - t) / r - ((c.outputLatency || 0) + (c.baseLatency || 0));
        if (b - t > 0.25 * r) break;
        if (when > c.currentTime) click(c, when, Math.round((b - f) / p) % 4 === 0, [0, 0.15, 0.3, 0.6][D.metro]);
      }
      D.metroAt = k;
    }
  }
  function click(c, when, down, vol) {
    const o = c.createOscillator(), g = c.createGain();
    o.frequency.value = down ? 1760 : 1320; o.connect(g); g.connect(c.destination);
    g.gain.setValueAtTime(vol, when); g.gain.exponentialRampToValueAtTime(0.0001, when + 0.03);
    o.start(when); o.stop(when + 0.04);
  }
  let lastLoad = null, undoing = false;  // the song a deck had before (⌘Z puts it back, as rekordbox's Undo track load)

  // CUE, as a CDJ's: playing, back to the cue point and paused; paused, the cue point set there (on the beat);
  // paused on it, it plays while held and goes back when let go (Play meanwhile: it plays on)
  const cuePoint = D => D.cue != null ? D.cue : D.mem.length ? Math.min(...D.mem.map(m => m.s)) : 0;
  function cueDown(D, arg, e) {
    if (!D.audio) return;
    const c = cuePoint(D);
    if (!D.audio.paused) { D.audio.pause(); seek(D, c); drawTrans(D); return; }
    if (Math.abs(now(D) - c) > 0.03) { D.cue = here(D); seek(D, D.cue); return; }
    D.cueHeld = true; D.keepPlay = false; D.cueKey = e && e.code; D.audio.play().catch(() => {}); drawTrans(D);
  }
  function cueUp(D) {
    D.cueKey = null; if (!D.cueHeld) return; D.cueHeld = false;
    if (D.keepPlay) { D.keepPlay = false; return; }
    if (D.audio) { D.audio.pause(); seek(D, cuePoint(D)); drawTrans(D); }
  }

  // ---- loops: in and out, exit and reloop, a beat loop from the beat you are on, halved or doubled -------------
  function setLoop(D) {
    D.ride = false;
    const ok = D.audio && D.audio.setLoop ? D.audio.setLoop(D.looping ? D.loopIn : 0, D.looping ? D.loopOut : null) : !D.looping;
    if (!ok) { D.looping = false; say(D, 'Still loading this song: try again in a moment.'); }
    D.dirty = true; retime(D); return ok;
  }
  function beatLoop(D, n) {
    if (!D.audio) return; if (!D.grid) return noGrid(D);
    const g = D.grid, p = per(g), a = g.t0 + Math.floor((now(D) - g.t0) / p + 1e-3) * p;
    Object.assign(D, { loopIn: Math.max(0, a), loopOut: Math.max(0, a) + n * p, loopBeats: n, looping: true });
    if (setLoop(D) && now(D) >= D.loopOut) seek(D, D.loopIn);
  }
  function resize(D, by) {
    if (D.loopIn == null || D.loopOut == null) return;
    const len = (D.loopOut - D.loopIn) * by; if (len < 0.02 || len > 600) return;
    D.loopOut = D.loopIn + len; D.loopBeats = (D.loopBeats || 4) * by;
    if (D.looping && setLoop(D) && now(D) >= D.loopOut) seek(D, D.loopIn);
    D.dirty = true;
  }

  // ---- tempo and BEAT SYNC: a deck's tempo (±16%, in 0.5% steps), pitch bend (±4% while held), and sync: the
  // tempo of the deck that leads (MASTER), at its own BPM or twice or half it, the beats lined up when it starts ---
  const bpmOf = D => D.grid ? D.grid.bpm * (1 + (D.tempo || 0)) : 0;
  const leader = D => { const O = other(D); return !D.master && O.master && O.grid && D.grid ? O : null; };
  function rate(D) {
    if (!D.audio) return;
    D.audio.playbackRate = Math.max(0.5, Math.min(2, (1 + (D.tempo || 0)) * (1 + 0.04 * (D.bend || 0))));
    D.dirty = true; drawSync(D);
  }
  function follow() {
    for (const D of decks) {
      const M = D.sync && leader(D); if (!M) continue;
      const want = bpmOf(M), x = [1, 2, 0.5].map(k => want * k / D.grid.bpm - 1).sort((a, b) => Math.abs(a) - Math.abs(b))[0];
      D.tempo = Math.max(-0.5, Math.min(1, x)); rate(D);
    }
  }
  function inPhase(D) {  // the beats on the leading deck's beats (while it plays)
    const M = leader(D); if (!M || !D.audio || !M.audio || M.audio.paused) return;
    const pm = per(M.grid), pd = per(D.grid), k = Math.round(D.grid.bpm * (1 + D.tempo) / bpmOf(M) * 2) / 2 || 1;
    const want = (((now(M) - M.grid.t0) / pm * k) % 1 + 1) % 1, have = (((now(D) - D.grid.t0) / pd) % 1 + 1) % 1;
    let d = want - have; if (d > 0.5) d -= 1; if (d < -0.5) d += 1;
    if (Math.abs(d) > 0.01) seek(D, now(D) + d * pd);
  }
  function drawSync(D) {
    if (!D.syncB) return;
    D.syncB.setAttribute('aria-pressed', !!D.sync); D.masterB.setAttribute('aria-pressed', !!D.master);
    const t = Math.round((D.tempo || 0) * 1000) / 10;
    D.tempoB.textContent = (t > 0 ? '+' : t < 0 ? '−' : '±') + Math.abs(t).toFixed(1) + '%';
    D.tempoB.classList.toggle('on', !!t || !!D.bend);
    D.lockB.setAttribute('aria-pressed', !!D.keylock);
  }
  function syncRow(D) {
    D.syncB = mk('button', { className: 'ceTog ceMini', textContent: 'Sync' });
    D.masterB = mk('button', { className: 'ceTog ceMini', textContent: 'Master' });
    D.tempoB = mk('button', { className: 'ceMini ceTempo' });
    D.lockB = mk('button', { className: 'ceTog ceMini', textContent: 'Key' }); D.lockB.setAttribute('aria-label', 'Master tempo: keep the key');
    D.syncB.onclick = () => ACT.sync(D); D.masterB.onclick = () => ACT.master(D); D.lockB.onclick = () => ACT.keylock(D);
    D.tempoB.onclick = () => { const T = D.sync && leader(D) || D; T.tempo = 0; rate(T); follow(); decks.forEach(drawSync); };
    titles(D); drawSync(D);
    return mk('span', { className: 'ceSync' }, D.syncB, D.masterB, D.tempoB, D.lockB);
  }
  // the keys named on the buttons follow the set in use
  function titles(D) {
    if (!D.syncB) return;
    const k = (a, n) => { const x = keyOf(a, n); return x ? ' (' + x + ')' : ''; };
    D.syncB.title = 'Beat sync' + k(['sync'], D.n); D.masterB.title = 'Beat sync master' + k(['master'], D.n);
    D.lockB.title = 'Master tempo: the key stays as the tempo moves' + k(['keylock'], D.n);
    const up = keyOf(['tempo:1', 'tempo:0.2'], D.n), down = keyOf(['tempo:-1', 'tempo:-0.2'], D.n);
    D.tempoB.title = 'Tempo' + (up ? ' (' + up + ' ' + down + ')' : '') + ': click for ±0';
  }
  // the key for the first of these actions the set in use has, on deck n (a key that does something else here: none)
  const keyOf = (acts, n) => { if (!RB) return '';
    for (const a of acts) for (const r of RB[SET]) { const keys = [].concat(r.k), k = keys[Array.isArray(r.k) ? n : 0];
      const one = k && k.split('|').find(x => RB.act(SET, r, x) === a); if (one) return RB.label(one); }
    return ''; };

  // ---- a song dragged from the playlist box onto a deck: loaded there ----------------------------------------
  const SONG = 'application/x-crate-song';
  function dropOn(el, D) {
    const has = e => e.dataTransfer && [...e.dataTransfer.types].includes(SONG);
    el.addEventListener('dragover', e => { if (!has(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; drop(D, true); });
    el.addEventListener('dragleave', e => { if (!el.contains(e.relatedTarget)) drop(D, false); });
    el.addEventListener('drop', e => { if (!has(e)) return; e.preventDefault(); drop(D, false);
      const s = window.crateDragSong, f = e.dataTransfer.getData(SONG), song = s && s.file === f ? s : songs().find(x => x.file === f);
      if (song) { active = D.n; D.gone = null; load(D, song); } });
  }
  const drop = (D, on) => { D.panel.classList.toggle('ceDrop', on); D.wv.classList.toggle('ceDrop', on); };

  // ---- the tabs --------------------------------------------------------------------------------------------------
  function top() {  // which songs get smart cues (dj.html's smartSeg, the same as in Options)
    const box = $('ceSmart'); if (!box || typeof smartSeg !== 'function' || typeof S === 'undefined' || !S) return;
    box.textContent = '';
    box.append(mk('span', { className: 'ceDim', textContent: 'Smart cues on ' }), smartSeg((S.options || {}).smartCues || 'new', true));
  }
  function show(name) {
    tab = name === 'cues' ? 'cues' : 'lib';
    document.querySelector('main').classList.toggle('cues', tab === 'cues');
    $('tabLib').setAttribute('aria-selected', tab === 'lib'); $('tabCues').setAttribute('aria-selected', tab === 'cues');
    $('tabLib').tabIndex = tab === 'lib' ? 0 : -1; $('tabCues').tabIndex = tab === 'cues' ? 0 : -1;
    if (tab === 'cues') {
      if (window.crateStopScrub) window.crateStopScrub();  // a Library swipe or glide under way stops where it is
      const pa = $('pAudio'); if (pa && !pa.paused) pa.pause();  // one song at a time: the Library's player stops
      decks.forEach(D => { D.dirty = true; fillLists(D); }); top(); loop();
    } else decks.forEach(D => { if (D.scrub != null) { D.resume = false; release(D); } if (D.audio) D.audio.pause(); });  // a swipe left mid-way stops there
    const want = tab === 'cues' ? '#cues' : '';
    if (location.hash !== want && !(tab === 'lib' && location.hash && location.hash !== '#cues')) history.replaceState(null, '', location.pathname + location.search + want);
  }
  window.crateTab = name => { if (name) show(name); return tab; };
  // the Library's ⋯ "Open in Cue Editor": on the free deck (deck 1 when both hold a song), ready to play
  window.crateCueOpen = s => { show('cues'); const on = decks.find(d => d.song && d.song.file === s.file);  // already on a deck: that deck
    const D = on || decks.find(d => !d.song) || decks[0]; active = D.n; if (!on) { D.gone = null; load(D, s); } return D.n; };
  // the main page's ⋯ "Open in Cue Editor" comes here as /dj?cue=<file>#cues: loaded once the Library's songs are in
  let asked = new URLSearchParams(location.search).get('cue');
  function opened() {
    if (!asked || !songs().length) return;
    const f = asked, s = songs().find(x => x.file === f); asked = null;
    const q = new URLSearchParams(location.search); q.delete('cue');
    history.replaceState(null, '', location.pathname + (q.toString() ? '?' + q : '') + location.hash);
    if (s) window.crateCueOpen(s); else { show('cues'); say(decks[0], 'That song isn\'t in the library yet.', true); }
  }
  window.crateWave = { bandWave, drawBands, drawGrid, size, per, firstDown };  // the Library's player draws its moving waveform the same way
  window.crateBar = { tpl: barTpl, add: addBar, split: splitBar, custom: barCustom };  // (Settings' example, dj.html)
  window.crateDeckAudio = deckAudio;  // (tests)
  // the playlist box (cueplaylist.js): which deck a song goes to, and putting it there
  window.crateCue = { load: (n, s) => { const D = decks[n]; active = n; D.gone = null; load(D, s); }, song: n => decks[n].song,
    playing: n => !!(decks[n].audio && !decks[n].audio.paused),
    get active() { return active; }, set active(n) { active = n; } };
  build();
  setTimeout(resend, 3000); setInterval(resend, 15000);  // (what was still kept here when the page closed goes in)
  // the songs in use here, told once a minute: nothing automatic changes one while it is (cueedit.is_open)
  let used = 0;
  setInterval(() => {
    const on = Date.now() - used < 60000 || decks.some(D => D.audio && !D.audio.paused), f = decks.filter(D => D.song && !isUsb(D.song.file)).map(D => 'f=' + encodeURIComponent(D.song.file));
    if (on && f.length) fetch('/api/dj/open?' + f.join('&'), { signal: AbortSignal.timeout(20000) }).catch(() => {});
  }, 60000);
  $('tabLib').onclick = () => show('lib'); $('tabCues').onclick = () => show('cues');
  document.querySelector('.ceTabs').onkeydown = e => { if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); show(tab === 'lib' ? 'cues' : 'lib'); (tab === 'lib' ? $('tabLib') : $('tabCues')).focus(); } };
  // the Library's state comes in later and changes: the smart cue choice and the playlists follow it
  if (typeof draw === 'function') { const was = draw; window.draw = function () { const r = was.apply(this, arguments); if (tab === 'cues') top(); decks.forEach(gone); opened(); decks.forEach(filled); busy(); return r; }; }
  if (location.hash === '#cues') show('cues');
})();
