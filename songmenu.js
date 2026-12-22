// The ⋯ beside each song (main page and Library Manager): every action for that song in one small menu.
// songMenu(key, name, items): items() gives [{label, run, ask, hint, note}], built when the menu opens.
//   ask: a line ("Move to Trash?") shown in the menu with Yes / Cancel before run, instead of the browser's confirm().
//   note: a line of text only.  run may return a promise; its error is shown in the menu (with a button for its
//   fix when the error has one: {label, run}).
//   form: [{name, label, value}] boxes shown in the menu with [yes] / Cancel; run gets {name: typed text}.
//   sub: () => items (or a promise of them): a list of its own in the same menu, with a ‹ back line on top.
// songMenuOpen(key, name, items, anchor, x): the same menu opened by hand (a right-click on a row), at x under `anchor`.
// Keyboard: Enter/Space opens, arrows move, Escape closes (focus back on the ⋯), Tab or a click outside closes.
(function () {
  const css = `
  button.dots { background: none; border: 1px solid transparent; border-radius: 8px; color: var(--dim); font-size: 18px;
    line-height: 1; padding: 3px 8px; cursor: pointer; flex: none; }
  button.dots:hover, button.dots[aria-expanded="true"] { color: var(--text); border-color: var(--line); background: var(--panel); }
  button.dots:focus-visible { outline: 2px solid var(--lib); outline-offset: 1px; }
  .songmenu { position: absolute; z-index: 50; min-width: 200px; max-width: min(300px, calc(100vw - 16px)); padding: 5px;
    background: var(--panel); border: 1px solid var(--line); border-radius: 10px; box-shadow: 0 8px 28px rgba(0,0,0,.45);
    display: flex; flex-direction: column; gap: 1px; }
  .songmenu button { background: none; border: 0; border-radius: 6px; color: var(--text); text-align: left; font: inherit;
    font-size: 14px; padding: 8px 10px; cursor: pointer; }
  .songmenu button:hover, .songmenu button:focus-visible { background: var(--line); outline: none; }
  .songmenu button.risky { color: #ff8a8a; }
  .songmenu button.fix { color: var(--bad, #ff8a8a); border: 1px solid var(--bad, #ff8a8a); text-align: center; margin: 0 4px 2px; }
  .songmenu .say { color: var(--dim); font-size: 13px; padding: 6px 10px; line-height: 1.35; }
  .songmenu .row { display: flex; gap: 6px; padding: 2px 4px 4px; }
  .songmenu .row button { flex: 1; text-align: center; border: 1px solid var(--line); }
  .songmenu .row button.risky { border-color: #ff8a8a; }
  .songmenu hr { border: 0; border-top: 1px solid var(--line); margin: 3px 2px; }
  .songmenu label { display: flex; flex-direction: column; gap: 3px; padding: 4px 6px; color: var(--dim); font-size: 12px; }
  .songmenu input { font: inherit; font-size: 14px; color: var(--text); background: transparent; border: 1px solid var(--line);
    border-radius: 6px; padding: 6px 8px; }
  .songmenu form { width: 250px; max-width: 100%; }
  .songmenu form .row button { white-space: nowrap; }
  .songmenu input:focus-visible { outline: 2px solid var(--lib); outline-offset: 0; }`;
  document.head.appendChild(Object.assign(document.createElement('style'), { textContent: css }));

  let open = null;  // { key, btn, box }
  const mk = (tag, props, ...kids) => { const n = Object.assign(document.createElement(tag), props || {}); n.append(...kids); return n; };
  const items = box => [...box.querySelectorAll('button')];

  function close(focus) {
    if (!open) return;
    const o = open; open = null;
    o.box.remove();
    o.btn.setAttribute('aria-expanded', 'false');
    if (focus && o.btn.isConnected) o.btn.focus();
  }
  function place() {
    if (!open) return;
    const r = open.btn.getBoundingClientRect(), b = open.box, w = b.offsetWidth;
    const left = Math.max(8, Math.min(open.x != null ? open.x : r.right - w, document.documentElement.clientWidth - w - 8));
    b.style.left = left + scrollX + 'px';
    const below = r.bottom + 4, h = b.offsetHeight;  // above the ⋯ when there's no room under it
    b.style.top = (below + h > innerHeight - 8 && r.top - h - 4 > 8 ? r.top - h - 4 : below) + scrollY + 'px';
  }
  function fill(box, list) {
    const kids = [];
    for (const it of list) {
      if (!it) continue;
      if (it === '-') { kids.push(mk('hr')); continue; }
      if (it.note) { kids.push(mk('div', { className: 'say', textContent: it.note })); continue; }
      kids.push(mk('button', { type: 'button', className: it.ask ? 'risky' : '', textContent: it.label, title: it.hint || '',
        onclick: () => it.back ? fill(box, it.back) : it.sub ? sub(box, it, list) : it.form ? form(box, it) : it.ask ? ask(box, it) : go(box, it) }));
      kids[kids.length - 1].setAttribute('role', 'menuitem');
    }
    box.replaceChildren(...kids);
    place();
    const first = items(box)[0]; if (first) first.focus();
  }
  async function sub(box, it, list) {  // a list inside the menu (Add to playlist ▸): ‹ goes back to the first one
    items(box).forEach(b => { b.disabled = true; });
    let more;
    try { more = await it.sub(); }
    catch (e) { more = [{ note: (e && e.message) || 'Something went wrong.' }]; }
    if (!open || open.box !== box) return;
    fill(box, [{ label: '‹ ' + it.label.replace(/\s*▸$/, ''), back: list }, '-', ...more]);
  }
  function ask(box, it) {  // the one-step check before something that can't be taken back from the page
    const yes = mk('button', { type: 'button', className: 'risky', textContent: it.yes || 'Yes', onclick: () => go(box, it) });
    const no = mk('button', { type: 'button', textContent: 'Cancel', onclick: () => close(true) });
    yes.setAttribute('role', 'menuitem'); no.setAttribute('role', 'menuitem');
    box.replaceChildren(mk('div', { className: 'say', textContent: it.ask }), mk('div', { className: 'row' }, yes, no));
    place();
    no.focus();
  }
  function form(box, it) {  // a few words to type, then one button
    const boxes = it.form.map(f => mk('input', { type: 'text', name: f.name, value: f.value || '', autocomplete: 'off', spellcheck: false }));
    const yes = mk('button', { type: 'submit', textContent: it.yes || 'OK' });
    const no = mk('button', { type: 'button', textContent: 'Cancel', onclick: () => close(true) });
    const f = mk('form', { onsubmit: e => {
      e.preventDefault();
      const v = {}; it.form.forEach((x, i) => { v[x.name] = boxes[i].value.trim(); });
      go(box, { run: () => it.run(v) });
    } }, ...it.form.map((x, i) => mk('label', {}, x.label, boxes[i])), mk('div', { className: 'row' }, yes, no));
    box.replaceChildren(f);
    place();
    boxes[0].focus(); boxes[0].select();
  }
  async function go(box, it) {
    items(box).forEach(b => { b.disabled = true; });
    try { await it.run(); close(true); }
    catch (e) {
      const fix = e && e.fix && mk('button', { type: 'button', className: 'fix', textContent: e.fix.label, onclick: () => { close(); e.fix.run(); } });
      box.replaceChildren(mk('div', { className: 'say', textContent: (e && e.message) || 'Something went wrong.' }),
        ...(fix ? [fix] : []), mk('button', { type: 'button', textContent: 'OK', onclick: () => close(true) }));
      place(); items(box)[0].focus();
    }
  }

  window.songMenu = function (key, name, list) {
    const btn = mk('button', { type: 'button', className: 'dots', textContent: '⋯', title: 'More for this song' });
    btn.setAttribute('aria-label', 'More for ' + name);
    btn.setAttribute('aria-haspopup', 'menu');
    btn.setAttribute('aria-expanded', 'false');
    btn.onclick = ev => {
      ev.stopPropagation();
      if (open && open.btn === btn) return close(true);
      close();
      const box = mk('div', { className: 'songmenu' });
      box.setAttribute('role', 'menu');
      box.setAttribute('aria-label', name);
      open = { key, btn, box };
      btn.setAttribute('aria-expanded', 'true');
      document.body.appendChild(box);
      fill(box, list());
    };
    // The page redraws now and then: an open menu moves to the new ⋯ of the same song, or closes if it's gone.
    if (open && open.key === key) { open.btn = btn; btn.setAttribute('aria-expanded', 'true'); }
    requestAnimationFrame(() => { if (open && !open.btn.isConnected) close(); else place(); });
    return btn;
  };

  window.songMenuOpen = function (key, name, list, anchor, x) {
    close();
    const box = mk('div', { className: 'songmenu' });
    box.setAttribute('role', 'menu');
    box.setAttribute('aria-label', name);
    open = { key, btn: anchor, box, x };
    document.body.appendChild(box);
    fill(box, list());
  };

  document.addEventListener('pointerdown', e => { if (open && !open.box.contains(e.target) && !open.btn.contains(e.target)) close(); });  // (pointerdown: a click inside swaps the menu's content, so its target is gone by the time a click event bubbles)
  document.addEventListener('keydown', e => {
    if (!open) return;
    if (e.key === 'Escape') { e.preventDefault(); close(true); return; }
    if (!open.box.contains(document.activeElement)) return;
    if (e.key === 'Tab') { if (!open.box.querySelector('form')) close(); return; }  // (a form: Tab moves between its boxes)
    if (document.activeElement.tagName === 'INPUT') return;  // arrows and Home/End move in the text
    const all = items(open.box).filter(b => !b.disabled), i = all.indexOf(document.activeElement);
    const to = e.key === 'ArrowDown' ? (i + 1) % all.length : e.key === 'ArrowUp' ? (i - 1 + all.length) % all.length
      : e.key === 'Home' ? 0 : e.key === 'End' ? all.length - 1 : -1;
    if (to >= 0 && all.length) { e.preventDefault(); all[to].focus(); }
  });
  addEventListener('resize', place);
})();
