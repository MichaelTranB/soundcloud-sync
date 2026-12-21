// The phone's "keep this open" line (m.html keepOpen) while songs are saved for offline or edits are on their way, with
// how far the saving is: the list's footer (#store, red dot) and the song screen's .keep line; gone once all is saved.
// Saving songs wins over edits; one line, never two (no "N edits waiting" beside it, no second count above the footer).
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');
const cut = (from, to) => { const i = html.indexOf(from), j = html.indexOf(to, i); assert.ok(i >= 0 && j > i, from); return html.slice(i, j); };

function phone(edits = []) {
  const keeps = [{hidden: true, lastElementChild: {textContent: ''}}], net = {className: '', textContent: ''};
  const btn = {disabled: false, textContent: ''};
  const waits = [{hidden: true, firstElementChild: {textContent: ''}, querySelector: () => btn}];
  const cls = new Set(), store = {textContent: '12 of 40 songs on this phone', classList: {toggle: (c, on) => on ? cls.add(c) : cls.delete(c)}};
  const doc = {querySelectorAll: sel => sel === '.keep' ? keeps : sel === '.wait' ? waits : []};
  const storeLine = () => { store.textContent = keepSay() || '12 of 40 songs on this phone'; };
  const code = 'let isOn = true, flushing = null, keeping = false;\n' + cut('async function refreshNet()', "document.addEventListener('click'") +
    cut('const many = n =>', '\n') + '\nreturn {refreshNet, keepOpen, say: () => keepSay, setFlushing: v => { flushing = v; }};';
  let f;
  const keepSay = () => f.say();
  f = new Function('$', 'all', 'document', 'storeLine', code)(s => s === '#store' ? store : net, async () => edits, doc, storeLine);
  const shown = () => ({song: keeps[0].hidden ? null : keeps[0].lastElementChild.textContent,
    footer: store.textContent, dot: cls.has('saving'), wait: waits[0].hidden ? null : waits[0].firstElementChild.textContent});
  return {f, shown};
}

test('saving songs: in the footer with its dot and on the song screen, with how far; gone once saved', () => {
  const {f, shown} = phone();
  f.keepOpen('songs', [34, 2240]);
  const say = 'Saving songs · 34 of 2,240 · keep this open';
  assert.deepEqual(shown(), {song: say, footer: say, dot: true, wait: null});
  f.keepOpen('songs', null);  // (storeLine, the caller, writes the footer's count right after)
  assert.equal(shown().song, null);
  assert.equal(shown().dot, false);
});

test('edits on their way: shown while the send runs, gone once the Mac has them', async () => {
  const p = phone([{k: 2}]);
  p.f.setFlushing(Promise.resolve());
  await p.f.refreshNet();
  const edits = 'Saving your edits · keep this open';
  assert.deepEqual(p.shown(), {song: edits, footer: edits, dot: true, wait: null});  // (one line: "2 edits waiting" hidden)
  p.f.keepOpen('songs', [1, 3]);  // (songs being saved too: one line, the saving's)
  assert.equal(p.shown().footer, 'Saving songs · 1 of 3 · keep this open');
  p.f.keepOpen('songs', null);
  p.f.setFlushing(null);
  await p.f.refreshNet();  // (not reached: the edits wait with Sync now, the footer back to its count)
  assert.deepEqual(p.shown(), {song: null, footer: '12 of 40 songs on this phone', dot: false, wait: '2 edits waiting to sync'});
});

test('nothing waiting: no line, even while a send runs', async () => {
  const p = phone([]);
  p.f.setFlushing(Promise.resolve());
  await p.f.refreshNet();
  assert.deepEqual(p.shown(), {song: null, footer: '12 of 40 songs on this phone', dot: false, wait: null});
});

test('the saving tells the line from its own count, and the footer leaves it there', () => {
  assert.match(html, /coming = wait; macLine\(\); keepOpen\('songs', filling && on === true \? \[n, total\] : null\);/);
  assert.doesNotMatch(html, /saving more/);
  assert.equal(html.match(/<div class="keep" role="status" hidden>/g).length, 1);  // (the song screen: the list has its footer)
  assert.doesNotMatch(cut('<div id="rows"></div>', '<footer'), /class="keep"/);
  assert.match(html, /textContent = keepSay \|\| \(!songs\.length/);  // (the footer's count gives way while saving)
  assert.doesNotMatch(cut('.keep {', '@keyframes') + cut('#store.saving', '}'), /orange|green|--ok|--warn/);
});
