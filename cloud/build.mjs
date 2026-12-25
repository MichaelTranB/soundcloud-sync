// public/: the phone page and its files, copied from the app's own (one page for the Mac and the cloud).
import {mkdirSync, copyFileSync, existsSync, readFileSync, writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
const top = new URL('../', import.meta.url).pathname, out = new URL('./public/', import.meta.url).pathname;
mkdirSync(out + 'm', {recursive: true});
for (const [from, to] of [['m.html', 'm/index.html'], ['sw.js', 'm/sw.js'], ['manifest.webmanifest', 'm/manifest.webmanifest'],
  ['icon.png', 'icon.png'], ['icon.svg', 'icon.svg'], ['apple-touch-icon.png', 'apple-touch-icon.png']])
  if (existsSync(top + from)) copyFileSync(top + from, out + to);
// the page's own fingerprint, in it and beside it: an open page asks for the second (app.py's phone_page makes the same)
const page = readFileSync(top + 'm.html'), v = createHash('sha256').update(page).update(readFileSync(top + 'sw.js')).digest('hex').slice(0, 16);
writeFileSync(out + 'm/index.html', page.toString().replace('__PAGE__', v));
writeFileSync(out + 'm/version.json', JSON.stringify({v}));
console.log('public/ ready');
