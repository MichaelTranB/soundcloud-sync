// GET /get: setting The Crate up, once Michael has let someone in. Signed out (a stranger with the link, too): Sign in,
// which comes back here, or Create account; never a step or the install line. Signed in, on a Mac: once a release has
// the disk image (released: asked of GitHub at most every 10 minutes), one Download for Mac button (GET /get/mac, the
// friends' disk image from the latest GitHub release) and four short steps with a picture each, worded as macOS and The
// Crate word their buttons, the Terminal line (get.sh, piped from main) under Other ways; before any release, the
// Terminal line, its Copy button and three steps (so Download for Mac never leads to a missing file). Signed in, on a
// phone: Add to Home Screen in three steps, Open The Crate, and Share link to open this page on their Mac.
// The disk image isn't signed with an Apple Developer ID yet, so macOS stops its first open ("The Crate" Not Opened)
// until Open Anyway in Privacy & Security; with Developer ID and notarization (mac/sign.sh) step 2 and 3 go away.
import {page} from './auth.js';
import {DMG} from './release.js';

export {DMG, released} from './release.js';

export const LINE = 'curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh';
const PRIVACY = 'x-apple.systempreferences:com.apple.preference.security';  // (System Settings, Privacy & Security)

const svg = inner => `<svg viewBox="0 0 96 60" aria-hidden="true"><rect x="1" y="1" width="94" height="58" rx="8" fill="#15151d" stroke="#282834"/>${inner}</svg>`;
const T = 'font-family="-apple-system,sans-serif"';
const DOTS = '<circle cx="15" cy="14" r="2" fill="#3a3a48"/><circle cx="21" cy="14" r="2" fill="#3a3a48"/><circle cx="27" cy="14" r="2" fill="#3a3a48"/>';  // (a window's three dots, grey)
const ICON = (x, y) => `<rect x="${x}" y="${y}" width="16" height="16" rx="4" fill="#c8102e"/><path d="M${x + 4.5} ${y + 11.5}v-6.5l3.5-2 3.5 2v6.5l-3.5 2z" fill="none" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/>`;
// (the disk image's window: The Crate dragged onto Applications; macOS's dialog, Done; Privacy & Security, Open
// Anyway; The Crate's sign-in, Sign in with your browser)
const PICS = [
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/>
    ${DOTS}
    ${ICON(18, 24)}<path d="M40 32h14m-4-4 4 4-4 4" fill="none" stroke="#f0eef8" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M60 26h6l2 2.5h10v13.5h-18z" fill="none" stroke="#a4a2b6" stroke-width="1.6" stroke-linejoin="round"/>`),
  svg(`<rect x="14" y="8" width="68" height="44" rx="6" fill="#0c0c12" stroke="#3a3a48"/>
    <text x="48" y="22" fill="#f0eef8" font-size="7" font-weight="600" text-anchor="middle" ${T}>Not Opened</text>
    <rect x="22" y="28" width="52" height="3" rx="1.5" fill="#3a3a48"/>
    <rect x="18" y="37" width="29" height="10" rx="3" fill="#282834"/><text x="32.5" y="43.6" fill="#a4a2b6" font-size="4.5" text-anchor="middle" textLength="24" lengthAdjust="spacingAndGlyphs" ${T}>Move to Trash</text>
    <rect x="49" y="37" width="29" height="10" rx="3" fill="#c8102e"/><text x="63.5" y="44" fill="#fff" font-size="6" text-anchor="middle" ${T}>Done</text>`),
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/>
    <text x="14" y="19" fill="#f0eef8" font-size="6.5" font-weight="600" ${T}>Privacy &amp; Security</text>
    <rect x="14" y="25" width="68" height="3" rx="1.5" fill="#3a3a48"/>
    <rect x="14" y="38" width="28" height="3" rx="1.5" fill="#a4a2b6"/>
    <rect x="49" y="34" width="34" height="11" rx="3" fill="#c8102e"/><text x="66" y="41.4" fill="#fff" font-size="5" text-anchor="middle" textLength="28" lengthAdjust="spacingAndGlyphs" ${T}>Open Anyway</text>`),
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/>
    ${ICON(40, 12)}
    <rect x="18" y="32" width="60" height="7" rx="2.5" fill="#282834"/><text x="48" y="37.2" fill="#a4a2b6" font-size="4.5" text-anchor="middle" ${T}>Sign in</text>
    <rect x="18" y="41.5" width="60" height="7" rx="2.5" fill="none" stroke="#c8102e" stroke-width="1.2"/><text x="48" y="46.7" fill="#f0eef8" font-size="4.5" text-anchor="middle" textLength="52" lengthAdjust="spacingAndGlyphs" ${T}>Sign in with your browser</text>`),
];
const STEPS = [
  ['Open TheCrate.dmg', 'In Downloads. Drag The Crate onto Applications.'],
  ['Open The Crate', 'In Applications. When it says “The Crate” Not Opened, click Done.'],
  ['Click Open Anyway', `In System Settings, <a href="${PRIVACY}">Privacy &amp; Security</a>, near the bottom. Type your Mac password. If it asks once more, click Open.`],
  ['Sign in', 'In The Crate, click Sign in with your browser, then Connect this Mac.'],
];

// (before any release: Spotlight with "Terminal" typed; Terminal with the line pasted; The Crate open in the browser)
const PICS_LINE = [
  svg(`<rect x="10" y="20" width="76" height="20" rx="6" fill="#0c0c12" stroke="#3a3a48"/>
    <circle cx="20" cy="30" r="4" fill="none" stroke="#a4a2b6" stroke-width="1.6"/><path d="M23 33l3 3" stroke="#a4a2b6" stroke-width="1.6"/>
    <text x="31" y="33.5" fill="#f0eef8" font-size="9" ${T}>Terminal</text>`),
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/>
    ${DOTS}
    <text x="14" y="32" fill="#f0eef8" font-size="8" font-family="ui-monospace,Menlo,monospace">% curl … | zsh</text>
    <rect x="58" y="38" width="24" height="10" rx="3" fill="#c8102e"/><text x="70" y="45.5" fill="#fff" font-size="7" text-anchor="middle" ${T}>⌘ V</text>`),
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/><path d="M8 18h80" stroke="#3a3a48"/>
    <rect x="16" y="24" width="20" height="20" rx="5" fill="#c8102e"/><path d="M21.5 38.5v-8l4.5-2.6 4.5 2.6v8l-4.5 2.6z" fill="none" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/>
    <rect x="42" y="27" width="34" height="4" rx="2" fill="#f0eef8"/><rect x="42" y="36" width="24" height="4" rx="2" fill="#a4a2b6"/>`),
];
const STEPS_LINE = [
  ['Open Terminal', 'Press ⌘ Space, type Terminal, press Return.'],
  ['Paste it', 'Press ⌘ V, then Return.'],
  ['Wait for The Crate to open', '5 to 15 minutes, longer if Apple’s tools need to download. If a window asks, click Install, then Agree.'],
];

// (a phone: the Share button; the list's Add to Home Screen; The Crate among the Home Screen's icons)
const GLYPH = (x, y) => `<rect x="${x}" y="${y}" width="14" height="14" rx="4" fill="#282834"/>`;
const PICS_PHONE = [
  svg('<path d="M40 27h-4v20h24v-20h-4M48 38v-25m-6 6 6-6 6 6" fill="none" stroke="#f0eef8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'),
  svg(`<rect x="8" y="20" width="80" height="20" rx="6" fill="#0c0c12" stroke="#3a3a48"/>
    <text x="13" y="32" fill="#f0eef8" font-size="5.5" textLength="56" lengthAdjust="spacingAndGlyphs" ${T}>Add to Home Screen</text>
    <rect x="74" y="25" width="10" height="10" rx="2.5" fill="none" stroke="#f0eef8" stroke-width="1.2"/><path d="M79 27.5v5m-2.5-2.5h5" stroke="#f0eef8" stroke-width="1.2" stroke-linecap="round"/>`),
  svg(`${GLYPH(18, 13)}${GLYPH(41, 13)}${GLYPH(64, 13)}${GLYPH(18, 33)}${ICON(40, 32)}${GLYPH(64, 33)}`),
];
const PIC_DOTS = svg('<circle cx="48" cy="18" r="3" fill="#f0eef8"/><circle cx="48" cy="30" r="3" fill="#f0eef8"/><circle cx="48" cy="42" r="3" fill="#f0eef8"/>');
const STEPS_IOS = [  // (Safari's words; in the small toolbar its Share sits under ≡ on iOS 27, ••• on iOS 26)
  ['Tap Share', 'In Safari. Can’t see it? Tap ≡ or ••• by the address first.'],
  ['Tap Add to Home Screen', 'Not there? Tap View More, or scroll down. Then tap Add.'],
  ['Open The Crate', 'From your Home Screen. Sign in there once.'],
];
const STEPS_ANDROID = [
  ['Tap ⋮', 'In Chrome, at the top right.'],
  ['Tap Add to Home screen', 'Then tap Install.'],
  ['Open The Crate', 'From your Home screen.'],
];
const steps = (st, pics, id = '') => `<ol class="st"${id}>${st.map(([b, s], i) => `<li>${pics[i]}<div><b>${b}</b><span>${s}</span></div></li>`).join('')}</ol>`;

const OTHER = `<details class="more"><summary>Other ways</summary>
<code class="cmd" id="line">${LINE}</code>
<button id="copy" class="q" type="button">Copy</button>
<p class="small">Paste it in Terminal (⌘ Space, type Terminal), then press Return.</p></details>`;

// (what Add to Home Screen takes: The Crate itself, opening at /m/, never this page)
const HOME_APP = `<link rel="manifest" href="/m/manifest.webmanifest"><link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="The Crate"><meta name="theme-color" content="#0c0c12">`;

/** The page: user is auth.who's answer (signed in, so let in: the setup steps); rel: released's. */
export function getPage(user, rel) {
  if (!user) return page('Get The Crate', `<a class="btn go" href="/signin?next=/get">Sign in</a>
<a class="btn" href="/">Create account</a>`);
  return page('Set up The Crate', `<style>
.cmd{display:block;font:.8125rem/1.5 ui-monospace,Menlo,monospace;background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:.7rem .8rem;white-space:nowrap;overflow-x:auto;user-select:all;-webkit-user-select:all;color:var(--mut)}
.btn.go{display:block;text-align:center;font-size:1.125rem;font-weight:700;padding:.9rem}
#copy:not(.q){font-size:1.125rem;font-weight:700;padding:.9rem}
ol.st{list-style:none;padding:0;margin:1.25rem 0 0;counter-reset:s}
ol.st li{display:flex;gap:.9rem;align-items:center;padding:.75rem 0;border-top:1px solid var(--line);counter-increment:s}
ol.st svg{width:7rem;height:auto;flex:none}ol.st b{display:block}ol.st b::before{content:counter(s) ". ";color:var(--acc)}
ol.st span{color:var(--mut);font-size:.875rem}#phone ol.st{margin:.5rem 0 1rem}#phone ol.st svg{width:5.5rem}#phone h2:first-child{margin-top:0}</style>
<div id="phone" hidden><div id="add"><h2>On this phone</h2>
${steps(STEPS_IOS, PICS_PHONE, ' id="ios"')}${steps(STEPS_ANDROID, [PIC_DOTS, ...PICS_PHONE.slice(1)], ' id="android" hidden')}</div>
<a class="btn go" href="/m/">Open The Crate</a>
<h2>On your Mac</h2><p class="small">Your songs come from your Mac. Open this page there.</p><button id="share" class="q" type="button">Share link</button></div>
<div id="mac">${!rel ? `<code class="cmd" id="line">${LINE}</code>
<button id="copy" type="button">Copy</button>
${steps(STEPS_LINE, PICS_LINE)}` : `<a class="btn go" id="dl" href="/get/mac">Download for Mac</a>
${steps(STEPS, PICS)}
${OTHER}`}
<p class="small">On your phone too: <a href="/link">Sign in your phone</a></p></div>
<script>{const b=document.getElementById('copy'),c=document.getElementById('line'),t=c.textContent,u=navigator.userAgent;
b.onclick=async()=>{let ok=false;try{await navigator.clipboard.writeText(t);ok=true}catch(e){}
if(!ok){const r=document.createRange();r.selectNodeContents(c);const s=getSelection();s.removeAllRanges();s.addRange(r);
try{ok=document.execCommand('copy')}catch(e){}}
b.textContent=ok?'Copied ✓':'Press ⌘C';clearTimeout(b.t);if(ok)b.t=setTimeout(()=>b.textContent='Copy',3000)};
if(!/Macintosh/.test(u)||navigator.maxTouchPoints>1){const g=i=>document.getElementById(i),s=g('share'),l=location.origin+'/get';
g('phone').hidden=false;g('mac').hidden=true;if(/Android/.test(u)){g('ios').hidden=true;g('android').hidden=false}
if(navigator.standalone||!/iPhone|iPad|iPod|Android|Macintosh/.test(u))g('add').hidden=true;
s.onclick=async()=>{if(navigator.share)try{await navigator.share({url:l});return}catch(e){if(e.name==='AbortError')return}
let ok=false;try{await navigator.clipboard.writeText(l);ok=true}catch(e){}s.textContent=ok?'Copied ✓':l}}}</script>`, 200, {}, HOME_APP);
}

/** GET /get/mac: signed in, on to the disk image (MAC_DMG overrides the release's); else Sign in, then back to /get;
 * before any release (rel false), back to /get (its Terminal line), never to a missing file. */
export function getMac(user, env, rel) {
  const to = !rel ? '/get' : user ? (env.MAC_DMG || DMG) : '/signin?next=/get';
  return new Response(null, {status: 302, headers: {Location: to, 'Cache-Control': 'no-store'}});
}
