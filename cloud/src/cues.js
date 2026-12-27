// A song's cues in the cloud: the same shapes and merge as the Mac (cues.clean, cueedit.keys_of, app.pad_keyed,
// app.pad_cues, phone.merge), so the phone page works the same against either.

export const LETTERS = 'ABCDEFGH';
// rekordbox's hot cue colour menu (cues.HOT for cues.MENU), in the Mac's order: a tie keeps the first, as min() does
const MENU = [[49, '#de44cf'], [56, '#b432ff'], [60, '#aa72ff'], [62, '#6473ff'], [1, '#305aff'], [5, '#50b4ff'],
  [9, '#00e0ff'], [14, '#1fa392'], [18, '#10b176'], [22, '#28e214'], [26, '#a5e116'], [30, '#b4be04'],
  [32, '#c3af04'], [38, '#e0641b'], [42, '#e62828'], [45, '#ff127b']];
const BY = new Map(MENU);

const rgb = c => [1, 3, 5].map(i => parseInt(c.slice(i, i + 2), 16));
const isHex = c => typeof c === 'string' && /^#[0-9a-fA-F]{6}$/.test(c);

/** rekordbox's menu code closest to a colour (null for none). */
export function code(hex) {
  if (!isHex(hex)) return null;
  const [r, g, b] = rgb(hex);
  let best = null, d = Infinity;
  for (const [k, c] of MENU) {
    const [x, y, z] = rgb(c), e = (r - x) ** 2 + (g - y) ** 2 + (b - z) ** 2;
    if (e < d) { d = e; best = k; }
  }
  return best;
}

/** The colour of a menu code, or null. */
export function color(c) {
  const n = typeof c === 'number' ? c : Number.parseInt(c, 10);
  return BY.get(n) || null;
}

/** A cue in its one shared form {ms, end?, name?, color?} (null for none). Throws on a cue that isn't one. */
export function clean(v) {
  if (!v) return null;
  if (typeof v !== 'object') throw new TypeError('bad cue');
  const ms = Math.trunc(Number(v.ms));
  if (!Number.isFinite(ms) || ms < 0 || ms > 24 * 3600 * 1000) throw new TypeError('bad cue');
  const out = {ms};
  if (v.end != null) {
    const end = Math.trunc(Number(v.end));
    if (Number.isFinite(end) && end > ms && end <= 24 * 3600 * 1000) out.end = end;
  }
  if (v.name) out.name = String(v.name).slice(0, 60);
  if (v.color) {
    if (!isHex(v.color)) throw new TypeError('bad colour');
    out.color = v.color.toLowerCase();
  }
  return out;
}

const json = v => JSON.stringify(v === undefined ? null : v);
export const same = (a, b) => json(clean(a)) === json(clean(b));

/** A song's cues as kept ({key: cue}): only hot:A-H and mem:<ms>, at most 64 memory cues. Throws when not. */
export function tidy(cues) {
  if (!cues || typeof cues !== 'object' || Array.isArray(cues)) throw new TypeError('bad cues');
  const out = {};
  let mem = 0;
  for (const [k, v] of Object.entries(cues)) {
    if (/^hot:[A-H]$/.test(k)) out[k] = clean(v);
    else if (/^mem:\d{1,8}$/.test(k) && ++mem <= 64) out[k] = clean(v);
    else throw new TypeError('bad cue key');
  }
  return out;
}

/** The phone's pads (8) and memory cues as {key: cue} on rekordbox's clock (app.pad_keyed), or null. */
export function keyed(pads, mem, shift = 0) {
  if (!Array.isArray(pads) || pads.length !== 8) return null;
  const cue = c => {
    if (!c || typeof c !== 'object') return null;
    const ms = Number.isInteger(c.ms) ? c.ms : Math.round((Number(c.s || 0) + shift) * 1000);
    if (!Number.isFinite(ms)) throw new TypeError('bad time');
    const out = {ms: Math.max(0, ms), name: String(c.name || '').slice(0, 60),
      color: color(c.code) || color(code(c.color)) || '#28e214'};
    if (Number.isInteger(c.end) && c.end > out.ms) out.end = c.end;
    return out;
  };
  try {
    const out = {};
    pads.forEach((c, i) => { out[`hot:${LETTERS[i]}`] = clean(cue(c)); });
    if (Array.isArray(mem) && mem.length > 64) return null;
    for (const c of Array.isArray(mem) ? mem : []) {
      const v = clean(cue(c));
      if (v) out[`mem:${v.ms}`] = v;
    }
    return out;
  } catch {
    return null;
  }
}

/** Kept cues in the phone's own form (8 pads with ms, memory cues), for an edit the cloud makes itself. */
export function unkeyed(cues) {
  const pads = [...LETTERS].map(x => cues[`hot:${x}`] ? {...cues[`hot:${x}`]} : null);
  const mem = Object.entries(cues).filter(([k, v]) => k.startsWith('mem:') && v).map(([, v]) => ({...v}))
    .sort((a, b) => a.ms - b.ms);
  return {pads, mem};
}

/** The page's view of a song's cues (app.pad_cues): pads and memory cues with seconds on the player's clock. */
export function view(cues, song = {}) {
  const shift = Number(song.shift) || 0, smart = Array.isArray(song.smart) ? song.smart : [];
  const show = c => {
    if (!c) return null;
    const k = code(c.color);
    const out = {...c, s: Math.round((c.ms / 1000 - shift) * 1e4) / 1e4, code: k, color: color(k) || c.color};
    if (smart.some(p => Array.isArray(p) && Math.abs(out.s - p[0]) < 0.01 && Array.isArray(p[1]) && p[1].includes(c.name)))
      out.smart = true;
    return out;
  };
  return {
    pads: [...LETTERS].map(x => show(clean(cues[`hot:${x}`]))),
    mem: Object.entries(cues).filter(([k, v]) => k.startsWith('mem:') && v).map(([, v]) => show(clean(v)))
      .sort((a, b) => a.ms - b.ms),
    grid: song.grid || null, shift, notes: [], waiting: false, known: true,
  };
}

/**
 * phone.merge: one song's cues as the phone started from (base), as it left them (mine) and as they are now (cur).
 * theirs(k): when that slot last changed here (0 unknown); mineT the same for the phone, or one time for all of it.
 * Returns {want, conflicts: [{key, kept, lost, mine}]}.
 */
export function merge(base, mine, cur, mineT, theirs) {
  const want = {}, conflicts = [];
  const keys = [...new Set([...Object.keys(base), ...Object.keys(mine), ...Object.keys(cur)])].sort();
  for (const k of keys) {
    const [b, m, c] = [base[k], mine[k], cur[k]].map(clean);
    const eq = (x, y) => json(x) === json(y);
    if (eq(m, b) || eq(m, c)) want[k] = c;
    else if (eq(c, b)) want[k] = m;
    else {
      const win = (typeof mineT === 'function' ? mineT(k) : mineT) >= (theirs(k) || 0);
      want[k] = win ? m : c;
      conflicts.push({key: k, kept: win ? m : c, lost: win ? c : m, mine: win});
    }
  }
  return {want, conflicts};
}

/** The slots whose values differ between two sets of cues. */
export function changed(a, b) {
  return [...new Set([...Object.keys(a), ...Object.keys(b)])].filter(k => !same(a[k], b[k])).sort();
}
