// The page updating itself (m.html "a newer page"): the cloud's page carries its own fingerprint, version.json says the
// same one, and it is the Mac's too (app.py phone_page, test_phone_update.py), so neither ever looks newer than itself.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {cpSync, mkdtempSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

const top = new URL('../../', import.meta.url).pathname;

test('the built page and version.json carry one fingerprint; a change to the page or its worker makes a new one', () => {
  const dir = mkdtempSync(join(tmpdir(), 'crate-build-')), read = f => readFileSync(join(dir, f), 'utf8');
  mkdirSync(join(dir, 'cloud'));
  for (const f of ['m.html', 'sw.js', 'cloud/build.mjs']) cpSync(top + f, join(dir, f));
  const build = () => { execFileSync(process.execPath, [join(dir, 'cloud/build.mjs')]);
    const {v} = JSON.parse(read('cloud/public/m/version.json')), page = read('cloud/public/m/index.html');
    assert.equal(page.split(`<meta name="crate-page" content="${v}">`).length, 2);
    assert.ok(!page.includes('__PAGE__'));
    return v; };
  const first = build();
  assert.equal(first, createHash('sha256').update(read('m.html') + read('sw.js')).digest('hex').slice(0, 16));
  assert.equal(build(), first);
  writeFileSync(join(dir, 'm.html'), read('m.html') + '\n');
  const second = build();
  writeFileSync(join(dir, 'sw.js'), read('sw.js') + '\n');
  assert.equal(new Set([first, second, build()]).size, 3);
});
