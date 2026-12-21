// The phone's "keep this open" line (m.html keepOpen): on both screens while songs are saved for offline or edits are
// on their way, with how far the saving is; gone once all is saved. Saving songs wins over edits; one line, never two.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('../../m.html', import.meta.url), 'utf8');
const cut = (from, to) => { const i = html.indexOf(from), j = html.indexOf(to, i); assert.ok(i >= 0 && j > i, from); return html.slice(i, j); };

function phone(edits = []) {
  const line = () => ({hidden: true, lastElementChild: {textContent: ''}});
  const keeps = [line(), line()], net = {className: '', textContent: ''};
  const doc = {querySelectorAll: sel => sel === '.keep' ? keeps : []};
  const code = 'let isOn = true, flushing = null;\n' + cut('async function refreshNet()', "document.addEventListener('click'") +
    cut('const many = n =>', '\n') + '\nreturn {refreshNet, keepOpen, setFlushing: v => { flushing = v; }};';
  const f = new Function('$', 'all', 'document', code)(() => net, async () => edits, doc);
  return {f, keeps};
}
const shown = keeps => keeps.map(k => k.hidden ? null : k.lastElementChild.textContent);

test('saving songs: the line on both screens, with how far; gone once saved', () => {
  const {f, keeps} = phone();
  f.keepOpen('songs', [34, 2240]);
  assert.deepEqual(shown(keeps), Array(2).fill('Saving songs · 34 of 2,240 · keep this open'));
  f.keepOpen('songs', null);
  assert.deepEqual(shown(keeps), [null, null]);
});

test('edits on their way: shown while the send runs, gone once the Mac has them', async () => {
  const p = phone([{k: 2}]);
  p.f.setFlushing(Promise.resolve());
  await p.f.refreshNet();
  assert.deepEqual(shown(p.keeps), Array(2).fill('Saving your edits · keep this open'));
  p.f.keepOpen('songs', [1, 3]);  // (songs being saved too: one line, the saving's)
  assert.deepEqual(shown(p.keeps), Array(2).fill('Saving songs · 1 of 3 · keep this open'));
  p.f.keepOpen('songs', null);
  p.f.setFlushing(null);
  await p.f.refreshNet();  // (sent, or not reached: the edits wait with Sync now, nothing to keep open for)
  assert.deepEqual(shown(p.keeps), [null, null]);
});

test('nothing waiting: no line, even while a send runs', async () => {
  const p = phone([]);
  p.f.setFlushing(Promise.resolve());
  await p.f.refreshNet();
  assert.deepEqual(shown(p.keeps), [null, null]);
});

test('the saving tells the line from its own count, and the footer leaves it there', () => {
  assert.match(html, /coming = wait; macLine\(\); keepOpen\('songs', filling && on === true \? \[n, total\] : null\);/);
  assert.doesNotMatch(html, /saving more/);
  assert.equal(html.match(/<div class="keep" role="status" hidden>/g).length, 2);  // (the list and the song)
  assert.doesNotMatch(cut('.keep {', '\n'), /orange|green|--ok|--warn/);
});
