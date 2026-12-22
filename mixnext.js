/* What mixes next (Lexicon's Ghost Curator): for one song, the songs in the library that mix well after it.
   A song fits when its key sits beside it on the mixing wheel (Camelot: the same key, one step round, or its
   relative major or minor) and its tempo is within 6% (half and double time count); among those, energy the same
   or one step up comes first. One copy for every page: dj.html and cueeditor.js load this file, m.html carries the
   same text inline (the phone page is one file; test_mixnext checks the two stay the same).
   crateMix.next(seed, songs, get) -> up to 10 songs, best first. get(song) -> {id, k, bpm, e} (has a default).
   crateMix.energyWord(w) -> for a search word e7, e7+ or e5-7, a test of a song's energy; else null. */
(function (root) {
  const WHEEL = { C: '8B', G: '9B', D: '10B', A: '11B', E: '12B', B: '1B', 'F#': '2B', Gb: '2B', 'C#': '3B', Db: '3B',
    Ab: '4B', 'G#': '4B', Eb: '5B', 'D#': '5B', Bb: '6B', 'A#': '6B', F: '7B',
    Am: '8A', Em: '9A', Bm: '10A', 'F#m': '11A', Gbm: '11A', 'C#m': '12A', Dbm: '12A', Abm: '1A', 'G#m': '1A',
    Ebm: '2A', 'D#m': '2A', Bbm: '3A', 'A#m': '3A', Fm: '4A', Cm: '5A', Gm: '6A', Dm: '7A' };
  const TEMPO = 0.06, MOST = 10, LEAST = 8;

  function wheel(k) {  // [number, letter] on the wheel, or null
    const w = WHEEL[k] || (/^(1[0-2]|[1-9])[AB]$/i.test(String(k || '').trim()) ? String(k).trim().toUpperCase() : '');
    return w ? [parseInt(w, 10), w.slice(-1)] : null;
  }
  function keyFit(a, b) {  // 3 the same key, 2 a step round or its relative, 0 a clash, -1 a key not known
    const x = wheel(a), y = wheel(b);
    if (!x || !y) return -1;
    if (x[0] === y[0]) return x[1] === y[1] ? 3 : 2;
    const d = Math.abs(x[0] - y[0]);
    return x[1] === y[1] && (d === 1 || d === 11) ? 2 : 0;
  }
  function tempoFit(a, b) {  // how far apart (0 = the same, half or double time too); -1 too far; null not known
    if (!(a > 0) || !(b > 0)) return null;
    const off = Math.min(...[1, 2, 0.5].map(m => Math.abs(b - a * m) / (a * m)));
    return off <= TEMPO + 1e-9 ? off : -1;
  }
  function energyFit(a, b) {  // 2 the same or one up, 1 one down or two up, 0 further; 1 when either isn't rated
    if (!(a > 0) || !(b > 0)) return 1;
    const d = b - a;
    return d === 0 || d === 1 ? 2 : d === -1 || d === 2 ? 1 : 0;
  }
  const plain = s => ({ id: s.file !== undefined ? s.file : s.f, k: s.tone !== undefined ? s.tone : s.k, bpm: +s.bpm || 0,
    e: Array.isArray(s.e) ? s.e[0] : +(s.energy !== undefined ? s.energy : s.e) || 0 });

  function next(seed, songs, get) {
    get = get || plain;
    const me = get(seed), out = [], spare = [];
    if (!wheel(me.k) && !(me.bpm > 0)) return [];
    for (const s of songs || []) {
      const o = get(s);
      if (o.id === me.id) continue;
      const k = keyFit(me.k, o.k), t = tempoFit(me.bpm, o.bpm), e = energyFit(me.e, o.e);
      if (t === -1 || (t === null && me.bpm > 0)) continue;  // (tempo is a must when the song has one)
      const score = (k > 0 ? k * 3 : 0) + e * 2 - (t || 0) * 10;
      if (k > 0) out.push({ song: s, score });
      else if (k === -1) spare.push({ song: s, score });  // (a key not known: only to fill a short list; a clash never)
    }
    const best = (a, b) => b.score - a.score;
    out.sort(best);
    if (out.length < LEAST) out.push(...spare.sort(best).slice(0, LEAST - out.length));
    return out.slice(0, MOST).map(r => r.song);
  }

  function energyWord(w) {  // e7 just 7, e7+ 7 and up, e5-7 5 to 7
    const m = /^e(10|[1-9])(\+|-(10|[1-9]))?$/i.exec(String(w || '').trim());
    if (!m) return null;
    const lo = +m[1], hi = m[2] === '+' ? 10 : m[3] ? +m[3] : lo;
    return n => +n >= Math.min(lo, hi) && +n <= Math.max(lo, hi);
  }

  const api = { next, wheel, keyFit, tempoFit, energyFit, energyWord, WHEEL, TEMPO };
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.crateMix = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
