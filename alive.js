// The Crate restarting (an update, a merge): the loading screen shows, The Crate is asked quietly once a second
// whether it's ready (/api/ready), and the page reloads itself when it is. The same screen is the page served while
// The Crate starts (app.py's loading_page), and the one the service worker (crate-sw.js) shows when it isn't running.
(() => {
  const W = window, real = W.fetch.bind(W);
  const CSS = `
  #crateWait { position: fixed; inset: 0; z-index: 2147483647; display: grid; place-items: center; background: #0c0c12;
    color: #f0eef8; font: 16px/1.5 -apple-system, "Helvetica Neue", sans-serif; }
  #crateWait > div { text-align: center; animation: cwFade .5s ease-out both; }
  #crateWait svg { display: block; width: 64px; height: 64px; margin: 0 auto 18px; }
  #crateWait b { display: block; font-size: 28px; font-weight: 800; letter-spacing: -.03em; line-height: 1; text-align: center; }
  #crateWait i { display: block; width: 120px; height: 4px; margin: 16px auto 0; border-radius: 6px;
    background: linear-gradient(90deg, #282834 0 35%, #3a3a48 50%, #282834 65% 100%) 0 0 / 300% 100%;
    animation: cwSlide 1.3s ease-in-out infinite; }
  #crateWait p { height: 20px; margin: 14px 0 0; font-size: 13px; line-height: 20px; color: #9a98a8; transition: opacity .4s; }
  #crateWait p:empty { opacity: 0; }
  #crateWait.cwGone { opacity: 0; pointer-events: none; transition: opacity .25s; }
  @media (prefers-color-scheme: light) {
    #crateWait { background: #f6f5f9; color: #15151d; }
    #crateWait i { background-image: linear-gradient(90deg, #e2e0ea 0 35%, #c9c6d6 50%, #e2e0ea 65% 100%); }
    #crateWait p { color: #6b6878; }
  }
  @keyframes cwSlide { from { background-position: 100% 0; } to { background-position: 0 0; } }
  @keyframes cwFade { from { opacity: 0; } }
  @media (prefers-reduced-motion: reduce) { #crateWait i, #crateWait > div { animation: none; } #crateWait p, #crateWait.cwGone { transition: none; } }`;
  // The app's red icon (icon.svg), here whole: the screen also shows when The Crate is away and can't serve it.
  const LOGO = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" aria-hidden="true">'
    + '<rect width="512" height="512" rx="114" fill="#c8102e"/>'
    + '<circle cx="256" cy="232" r="150" fill="#101018"/>'
    + '<circle cx="256" cy="232" r="118" fill="none" stroke="#2b2b3a" stroke-width="5"/>'
    + '<circle cx="256" cy="232" r="92" fill="none" stroke="#2b2b3a" stroke-width="5"/>'
    + '<circle cx="256" cy="232" r="52" fill="#f3efff"/>'
    + '<circle cx="256" cy="232" r="10" fill="#101018"/>'
    + '<path d="M86 286h340a14 14 0 0 1 14 14v106a30 30 0 0 1-30 30H102a30 30 0 0 1-30-30V300a14 14 0 0 1 14-14z" fill="#f3efff"/>'
    + '<rect x="112" y="322" width="288" height="26" rx="13" fill="#8e0b20"/>'
    + '<rect x="112" y="374" width="288" height="26" rx="13" fill="#8e0b20"/>'
    + '</svg>';
  const SLOW = 3000, SLOWER = 15000;  // no words for a quick start; past SLOW what it's doing; past SLOWER, sorry
  let boot = W.crateBoot || null, waiting = false, probing = false;  // the run that served this page (app.booted)
  let since = 0, doing = '', reached = null, hint = null;  // the screen's line: from /api/ready, never made up

  function say() {  // the one line under the logo, only once the wait is long enough to need it
    if (!hint) return;
    const t = Date.now() - since;
    hint.textContent = t < SLOW ? '' : t >= SLOWER ? 'Taking a bit longer than usual. Please wait.'
      : doing || (reached === false ? 'Waiting for The Crate to start…' : 'Starting The Crate…');
  }

  function screen() {  // the loading screen, over whatever the page shows
    const old = document.getElementById('crateWait');
    if (old && !old.gone) return;
    if (old) old.remove();  // (one fading out: this one takes its place)
    if (!document.getElementById('crateWaitCss')) {
      const style = document.createElement('style'); style.id = 'crateWaitCss'; style.textContent = CSS;
      (document.head || document.documentElement).append(style);
    }
    const d = document.createElement('div'); d.id = 'crateWait'; d.setAttribute('role', 'status');
    d.setAttribute('aria-label', 'The Crate is loading');
    const logo = document.createElement('div'); logo.innerHTML = LOGO;
    const name = document.createElement('b'); name.textContent = 'The Crate';
    hint = document.createElement('p'); hint.setAttribute('aria-live', 'polite');
    const box = document.createElement('div'); box.append(logo.firstChild || logo, name, document.createElement('i'), hint);
    d.append(box);
    (document.body || document.documentElement).append(d);
    since = Date.now(); say();
  }

  async function ready() {  // true once The Crate answers that it's ready; false while it's away or still starting
    try {
      const r = await real('/api/ready', { cache: 'no-store' });
      const j = r.ok ? await r.json() : {};
      reached = r.ok; doing = typeof j.doing === 'string' ? j.doing : '';
      return j.ready === true;
    } catch (e) { reached = false; doing = ''; return false; }
    finally { say(); }
  }

  function wait() {  // the screen, then a reload as soon as The Crate is ready (no button, no error)
    if (waiting) return;
    waiting = true; screen();
    const again = async () => { if (await ready()) W.crateReload(); else setTimeout(again, 1000); };
    // A page that keeps coming back to this screen though The Crate says it's ready (it fails to load for another
    // reason) never reloads in a loop: after 3 reloads within 20 s the next waits 30 s.
    let n = [];
    try { n = JSON.parse(sessionStorage.getItem('crateWait') || '[]').filter(t => Date.now() - t < 20000); } catch (e) {}
    const reload = W.crateReload;
    W.crateReload = () => {
      try { sessionStorage.setItem('crateWait', JSON.stringify(n.concat(Date.now()))); } catch (e) {}
      reload();
    };
    setTimeout(again, n.length >= 3 ? 30000 : 400);
    setTimeout(say, SLOW); setTimeout(say, SLOWER);  // (the line also follows each answer above)
  }
  W.crateWait = wait;
  W.crateReload = () => location.reload();

  // Opening a page: the same screen covers it until its first data is in, so it never shows half drawn. A page asks
  // for this with <meta name="crate-loading"> before this script, then crateLoading.until(its first load). The screen
  // shows only once that takes longer than HOLD (a quick open never flashes it), then fades away.
  const HOLD = 300, MOST = 20000;  // MOST: a first load that never answers (a hung request) never hides the page for good
  let held = false, asked = false, holdTimer = 0;
  function hold() {
    held = true;
    const opened = Date.now(), s = document.createElement('style');
    s.textContent = 'html.crateHold body > :not(#crateWait) { visibility: hidden !important; }';
    document.head.append(s); document.documentElement.classList.add('crateHold');
    holdTimer = setTimeout(() => {
      if (!held) return;
      screen(); since = opened; say();  // (the line counts from the page opening)
      setTimeout(say, SLOW - HOLD); setTimeout(say, SLOWER - HOLD);
    }, HOLD);
    setTimeout(release, MOST);
    document.addEventListener('DOMContentLoaded', () => { if (!asked) release(); });  // (a page that never asked)
  }
  function release() {
    if (!held) return;
    held = false; clearTimeout(holdTimer);
    document.documentElement.classList.remove('crateHold');
    if (waiting) return;  // The Crate restarted meanwhile: its screen stays until the reload
    updated();
    doing = '';
    const d = document.getElementById('crateWait');
    if (!d) return;
    d.gone = true; d.classList.add('cwGone'); hint = null;
    setTimeout(() => { if (d.gone) d.remove(); }, 260);
  }
  W.crateLoading = {
    until(p, words) {  // the page's first load (a promise); words: what it's doing, said once that takes a while
      asked = true;
      if (held && words) { doing = words; say(); }
      return Promise.resolve(p).finally(release);
    },
  };
  if (typeof document.querySelector === 'function' && document.querySelector('meta[name="crate-loading"]')) hold();

  // After an update (by itself or the Update button), the first page open says so once: "The Crate updated", and
  // when the update brought new features, a "What's new" button with one line each (app.py /api/whatsnew, from
  // whatsnew.json). Seen is kept by The Crate, not the browser: closed, opened, or 4 s on screen.
  const NEW_CSS = `
  #crateNew { position: fixed; right: 1.25rem; bottom: 1.25rem; z-index: 2147483000; box-sizing: border-box;
    width: max-content; max-width: min(26rem, calc(100vw - 2rem)); padding: .625rem .625rem .625rem 1rem;
    background: #15151d; color: #f0eef8; border: 1px solid #282834; border-radius: .875rem;
    box-shadow: 0 .5rem 1.75rem rgba(0, 0, 0, .45); font: 600 .875rem/1.4 -apple-system, "Helvetica Neue", sans-serif;
    animation: cnUp .25s ease-out both; }
  #crateNew .cnBar { display: flex; align-items: center; gap: .75rem; }
  #crateNew .cnText { flex: 1; min-width: 0; white-space: nowrap; }
  #crateNew .cnText::before { content: "✓"; color: #9be36b; margin-right: .5rem; }
  #crateNew button { font: inherit; margin: 0; cursor: pointer; transform: none; transition: none; }
  #crateNew .cnMore { flex: none; padding: .3rem .75rem; border-radius: 999px; background: transparent; color: #ff8a9a;
    border: 1px solid #c8102e; font-weight: 700; font-size: .8125rem; }
  #crateNew .cnMore:hover, #crateNew .cnMore[aria-expanded="true"] { background: #c8102e; color: #fff; }
  #crateNew .cnX { flex: none; padding: 0 .375rem; background: none; border: 0; color: #a4a2b6; font-size: 1.125rem;
    font-weight: 400; line-height: 1; border-radius: .25rem; }
  #crateNew .cnX:hover { color: #f0eef8; }
  #crateNew ul { margin: .625rem 0 .25rem; padding: 0 .5rem 0 1.1rem; border: 0; list-style: disc; font-weight: 400; color: #d6d4e2; }
  #crateNew li { display: list-item; margin: 0; padding: 0; border: 0; }
  #crateNew li + li { margin-top: .375rem; }
  #crateNew ul[hidden] { display: none; }
  @media (max-width: 30rem) { #crateNew { left: 1rem; right: 1rem; bottom: 1rem; width: auto; max-width: none; } }
  @keyframes cnUp { from { opacity: 0; transform: translateY(.5rem); } }
  @media (prefers-reduced-motion: reduce) { #crateNew { animation: none; } }`;
  let told = false;
  function updated() {
    if (told || !document.body) return;
    told = true;
    real('/api/whatsnew', { cache: 'no-store' }).then(r => r.ok ? r.json() : {}).then(j => {
      if (!j || j.updated !== true || document.getElementById('crateNew')) return;
      const notes = Array.isArray(j.notes) ? j.notes.filter(t => typeof t === 'string' && t) : [];
      let marked = false, shown = 0;
      const mark = () => {
        if (marked) return;
        marked = true; clearInterval(timer);
        real('/api/whatsnew', { method: 'POST', cache: 'no-store', body: JSON.stringify({ version: j.version }),
          headers: { 'Content-Type': 'application/json' } }).catch(() => {});
      };
      // 4 s counts only once someone is at the page: a background tab, or a reload after the daily update with no one
      // at the Mac (the window still "visible" on an idle screen), never marks it seen unread.
      let here = false;
      const stir = () => { here = true; };
      for (const ev of ['pointermove', 'pointerdown', 'keydown', 'wheel', 'touchstart'])
        document.addEventListener(ev, stir, { passive: true, capture: true });
      const timer = setInterval(() => {
        const focused = typeof document.hasFocus !== 'function' || document.hasFocus();
        if (here && focused && document.visibilityState === 'visible' && ++shown >= 4) mark();
      }, 1000);
      if (!document.getElementById('crateNewCss')) {
        const style = document.createElement('style'); style.id = 'crateNewCss'; style.textContent = NEW_CSS;
        document.head.append(style);
      }
      const box = document.createElement('div'); box.id = 'crateNew'; box.setAttribute('role', 'status');
      const bar = document.createElement('div'); bar.className = 'cnBar';
      const text = document.createElement('span'); text.className = 'cnText'; text.textContent = 'The Crate updated';
      bar.append(text);
      if (notes.length) {
        const list = document.createElement('ul'); list.id = 'crateNewList'; list.hidden = true;
        for (const t of notes) { const li = document.createElement('li'); li.textContent = t; list.append(li); }
        const more = document.createElement('button'); more.type = 'button'; more.className = 'cnMore';
        more.textContent = "What's new"; more.setAttribute('aria-expanded', 'false');
        more.setAttribute('aria-controls', 'crateNewList');
        more.onclick = () => { list.hidden = !list.hidden; more.setAttribute('aria-expanded', String(!list.hidden)); mark(); };
        bar.append(more); box.append(bar, list);
      } else box.append(bar);
      const x = document.createElement('button'); x.type = 'button'; x.className = 'cnX'; x.textContent = '×';
      x.setAttribute('aria-label', 'Close'); x.title = 'Close';
      x.onclick = () => { mark(); box.remove(); };
      bar.append(x);
      document.body.append(box);
      // A bar fixed along the bottom (the Library Manager's player) keeps its controls: the notice sits above it.
      const dock = document.getElementById('player');
      const lift = () => {
        const h = dock && !dock.hidden ? dock.offsetHeight : 0;
        box.style.bottom = h ? `calc(${h}px + 1rem)` : '';
      };
      if (dock) { lift(); if (typeof ResizeObserver === 'function') new ResizeObserver(lift).observe(dock); }
    }).catch(() => { told = false; });
  }

  function seen(b) {  // every answer says which run of The Crate gave it: another run means it restarted
    if (!b) return;
    if (boot === null) boot = b;
    else if (b !== boot) wait();
  }

  function lost() {  // a request found nobody there: one quiet look before the screen shows (a single blip isn't a restart)
    if (waiting || probing) return;
    probing = true;
    real('/api/ready', { cache: 'no-store' })
      .then(r => { seen(r.headers.get('X-Crate-Boot')); return r.json(); })
      .then(j => { if (!j.ready) wait(); }, () => wait())
      .finally(() => { probing = false; });
  }

  const ours = input => {
    try { return new URL(input instanceof Request ? input.url : String(input), location.href).origin === location.origin; }
    catch (e) { return false; }
  };
  W.fetch = function (input, init) {
    return real(input, init).then(r => { if (ours(input)) seen(r.headers.get('X-Crate-Boot')); return r; },
      e => { if (ours(input) && !(e && e.name === 'AbortError')) lost(); throw e; });
  };

  // This page is open: said on opening, every minute and as it closes (app.py's /api/alive). Your music is shared on
  // Soulseek only while The Crate is open, and The Crate's server runs all the time, so the page says so itself.
  const page = Math.random().toString(36).slice(2) + Date.now().toString(36);
  const open = () => real('/api/alive', { method: 'POST', cache: 'no-store', body: JSON.stringify({ page }),
    headers: { 'Content-Type': 'application/json' } }).catch(() => {});
  if (typeof W.addEventListener === 'function') {  // (a browser's page)
    open(); setInterval(open, 60000);
    W.addEventListener('pagehide', () => {
      try { navigator.sendBeacon('/api/alive', new Blob([JSON.stringify({ page, gone: true })], { type: 'text/plain' })); }
      catch (e) {}
    });
    W.addEventListener('pageshow', e => { if (e.persisted) open(); });  // back from the browser's page cache
  }

  // When The Crate isn't running at all, the loading screen still shows instead of the browser's "can't connect".
  if ('serviceWorker' in navigator && /^(localhost|127\.0\.0\.1)$/.test(location.hostname))
    navigator.serviceWorker.register('/crate-sw.js', { scope: '/' }).catch(() => {});
})();
