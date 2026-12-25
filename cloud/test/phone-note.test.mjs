// The phone's note at the account's limit (m.html costNote and toast): plain words and always one button, Ask for
// more, that closes it; no address to email beside it. Asked already, the button is still there and the note still
// closes: never a note with no button that stays.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');
const cut = (from, to) => { const i = html.indexOf(from), j = html.indexOf(to, i); assert.ok(i >= 0 && j > i, from); return html.slice(i, j); };

function phone(me) {
  const els = {}, el = id => (els[id] ??= {hidden: false, textContent: '', innerHTML: '', onclick: null,
    classList: {on: false, add() { this.on = true; }, remove() { this.on = false; }, toggle() {}}});
  const timers = [], asked = [];
  const api = async path => { if (path === '/api/ask') { asked.push(path); return {text: 'Sent. Michael will get back to you.'}; } return me; };
  const code = cut("const money = v =>", "$('#asks').onclick") + cut('let toastTimer = 0;', '// ---- waveforms');
  const run = new Function('$', 'api', 'esc', 'setTimeout', 'clearTimeout', 'bell',
    code + "\nreturn {costNote};");
  const f = run(sel => el(sel.slice(1)), api, s => String(s), fn => { timers.push(fn); return timers.length; }, () => {}, () => {});
  return {f, el, timers, asked};
}

for (const asked of [false, true]) {
  test(`at the limit${asked ? ', asked already' : ''}: the words, one button, Ask for more; it closes`, async () => {
    const text = "You've reached this month's limit. The app's administrator is covering your costs for now.";
    const p = phone({cost: {limited: true, asked, usd: 5, cap: 5, text}});
    await p.f.costNote();
    assert.equal(p.el('toast').classList.on, true);
    assert.equal(p.el('toastText').textContent, text);
    assert.doesNotMatch(p.el('toastText').textContent, /email|@/);
    assert.equal(p.el('toastBtn').hidden, false);
    assert.equal(p.el('toastBtn').textContent, 'Ask for more');
    p.el('toastBtn').onclick();
    await new Promise(r => setTimeout(r, 0));
    assert.equal(p.asked.length, 1);
    assert.equal(p.el('toastText').textContent, 'Sent. Michael will get back to you.');
    for (const fn of p.timers) fn();  // (the answer closes by itself)
    assert.equal(p.el('toast').classList.on, false);
  });
}

test('a note kept until its button is never one with no button', () => {
  const p = phone({});
  const t = new Function('$', 'setTimeout', 'clearTimeout', cut('let toastTimer = 0;', '// ---- waveforms') + '\nreturn toast;')(
    sel => p.el(sel.slice(1)), fn => { p.timers.push(fn); return 1; }, () => {});
  t('Words with nothing to press', '', null, true);
  assert.equal(p.timers.length, 1);
  p.timers[0]();
  assert.equal(p.el('toast').classList.on, false);
});
