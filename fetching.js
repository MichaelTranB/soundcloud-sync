// The top of "Left to find" (index.html, the Getting now box): every song being fetched right now, newest first, so
// nobody digs through the list for it. A Free Download click (s.fetch, app.fetching), Claude or Codex on it
// (s.helperRun), Soulseek downloading it (t.state). Once it's in, the row turns green "Done ✓" for DONE_MS after the
// page has been seen, then leaves; one that failed or timed out stays on top with its next step.
// crateFetch.plan(s, memo, now, seen) -> rows. memo is what was on top last time ({link: {name, at, kind, done}}),
// kept by the page in localStorage so a song taken in while the page was closed still shows Done once. plan() edits
// memo in place. seen: the page is in front (a Done row only starts its time once seen).
(function (root) {
  const DONE_MS = 30000, CLICK_MS = 15000;
  const ACTIVE = ['wait', 'work', 'live'];
  function plan(s, memo, now, seen) {
    const buy = new Map((s.buy || []).map(t => [t.link, t])), fetch = s.fetch || {}, rows = [];
    const run = s.helperRun && (!s.helperRun.bg || s.helperRun.live) ? s.helperRun.on : '';
    const have = s.have || [];
    const keep = (link, t, kind, at) => {
      const m = memo[link] = { ...(memo[link] || {}), name: t.name, kind, at: (memo[link] || {}).at || at };
      delete m.done;
      if (kind !== 'live' && at - m.at > 2000) m.at = at;  // a new try moves it up again (not the server's 1 s rounding)
      rows.push({ link, name: t.name, t, kind, at: m.at });
    };
    for (const [link, t] of buy) {
      const m = memo[link] || {};
      let f = fetch[link];
      // Stopped with the gray X: the server's "waiting" from before it (a reply already on its way) doesn't bring it back.
      if (m.cancelled && f && f.state === 'wait' && now - f.age * 1000 <= m.cancelled + 2000) f = null;
      const clicked = m.clicked && now - m.clicked < CLICK_MS;  // just clicked: on top before the server says so
      const live = t.state === 'downloading' || t.state === 'searching';
      const tried = f && now - f.age * 1000;                 // when the server's claim was made
      const fresh = clicked && (!f || m.clicked > tried + 2000);  // a new click beats an older failed try
      if (run === link) keep(link, t, 'work', f ? tried : now);
      else if (live && !fresh && (!f || f.state !== 'wait')) keep(link, t, 'live', now);  // Soulseek at it now
      else if (f && !fresh) keep(link, t, f.state, tried);
      else if (clicked) keep(link, t, 'wait', m.clicked);
      else if (live) keep(link, t, 'live', now);
      else if (memo[link] && !(m.cancelled && fetch[link])) delete memo[link];  // back in its own list (a Soulseek search that found nothing)
    }
    for (const link of Object.keys(memo)) {
      if (buy.has(link)) continue;
      const m = memo[link];
      if (m.cancelled) { delete memo[link]; continue; }  // stopped with the X, then taken in some other way
      const got = have.some(h => (h.link && h.link === link) || h.name === m.name || h.song === m.name);
      if (!got) { delete memo[link]; continue; }  // left the list another way (Don't get this song)
      if (!m.done && seen) m.done = now;
      if (m.done && now - m.done > DONE_MS) { delete memo[link]; continue; }
      rows.push({ link, name: m.name, kind: 'done', at: m.at });
    }
    return rows.sort((a, b) => b.at - a.at);
  }
  // A song he just clicked: on top at once, ahead of the server's next word.
  function clicked(memo, link, name, now) {
    memo[link] = { ...(memo[link] || {}), name, clicked: now, at: now, kind: 'wait' };
    delete memo[link].done;
    delete memo[link].cancelled;
  }
  // The gray X on a song waiting for its download: off the top at once (the server stops watching, /api/unwatch),
  // and kept off while a reply sent before the X still says it's waiting.
  function cancel(memo, link, now) { memo[link] = { cancelled: now }; }
  // A free link pasted in the one box: the song still to get behind that same gate (Hypeddit and the like), however
  // it was written (no https://, www., a query or a trailing slash, any case), else null.
  function gateKey(u) {
    const m = /^(?:https?:\/\/)?(?:www\.)?([^\/?#\s]+)(\/[^?#\s]*)?/i.exec(String(u || '').trim());
    const path = m && (m[2] || '').replace(/\/+$/, '');
    return m && path ? m[1].toLowerCase() + path.toLowerCase() : '';
  }
  const isHypeddit = u => /^hypeddit\.com?\//.test(gateKey(u));
  function gateFor(buy, url) {
    const k = gateKey(url);
    return (k && (buy || []).find(t => /^https?:\/\//.test(t.free || '') && gateKey(t.free) === k)) || null;
  }
  // While a sync re-reads SoundCloud the list can come back for a moment without a song's free link (and the file
  // is briefly being rewritten): a free link seen before is kept until the sync is over, so "Free links" never
  // drops to 0 and comes back. Once nothing runs, the server's word is final.
  function keepFree(buy, seen, running) {
    return (buy || []).map(t => {
      if (t.free) { seen[t.link] = { free: t.free, needs: t.needs }; return t; }
      const k = seen[t.link];
      if (!k) return t;
      if (!running) { delete seen[t.link]; return t; }
      return { ...t, free: k.free, ...(k.needs ? { needs: k.needs } : {}) };
    });
  }
  // The "new songs" notice: "Artist - Title" split for one song per line, the first 5 then "+N more"; its key is the
  // set of songs, so a dismissed notice stays away until a new one comes in.
  const SHOW = 5;
  function gotNote(names, hidden, open) {
    const list = [...new Set(names || [])];
    const key = list.slice().sort().join('\n');
    if (!list.length || key === hidden) return null;
    const rows = list.map(n => { const i = n.indexOf(' - ');
      return i > 0 ? { artist: n.slice(0, i), title: n.slice(i + 3) } : { artist: '', title: n }; });
    const shown = open || rows.length <= SHOW + 1 ? rows : rows.slice(0, SHOW);
    return { key, head: list.length > 1 ? list.length + ' new songs' : 'New song', rows: shown, more: rows.length - shown.length };
  }
  const api = { plan, clicked, cancel, gateFor, isHypeddit, keepFree, gotNote, ACTIVE, DONE_MS };
  if (typeof module !== 'undefined') module.exports = api; else root.crateFetch = api;
})(this);
