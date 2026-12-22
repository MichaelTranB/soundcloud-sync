// GET /get: the page to send a friend instead of a command. One Copy button for the install line (get.sh, piped from
// main), then three short steps with a picture each. Everything after the paste runs by itself: Apple's command line
// tools (get.sh waits for them), the install, and The Crate's page opening in front of Terminal (install.sh).
import {page} from './auth.js';

export const LINE = 'curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh';

const svg = inner => `<svg viewBox="0 0 96 60" aria-hidden="true"><rect x="1" y="1" width="94" height="58" rx="8" fill="#15151d" stroke="#282834"/>${inner}</svg>`;
// (Spotlight with "Terminal" typed; Terminal with the line pasted; The Crate open in the browser)
const PICS = [
  svg(`<rect x="10" y="20" width="76" height="20" rx="6" fill="#0c0c12" stroke="#3a3a48"/>
    <circle cx="20" cy="30" r="4" fill="none" stroke="#a4a2b6" stroke-width="1.6"/><path d="M23 33l3 3" stroke="#a4a2b6" stroke-width="1.6"/>
    <text x="31" y="33.5" fill="#f0eef8" font-size="9" font-family="-apple-system,sans-serif">Terminal</text>`),
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/>
    <circle cx="15" cy="14" r="2" fill="#3a3a48"/><circle cx="21" cy="14" r="2" fill="#3a3a48"/><circle cx="27" cy="14" r="2" fill="#3a3a48"/>
    <text x="14" y="32" fill="#f0eef8" font-size="8" font-family="ui-monospace,Menlo,monospace">% curl … | zsh</text>
    <rect x="58" y="38" width="24" height="10" rx="3" fill="#c8102e"/><text x="70" y="45.5" fill="#fff" font-size="7" text-anchor="middle" font-family="-apple-system,sans-serif">⌘ V</text>`),
  svg(`<rect x="8" y="8" width="80" height="44" rx="5" fill="#0c0c12" stroke="#3a3a48"/><path d="M8 18h80" stroke="#3a3a48"/>
    <rect x="16" y="24" width="20" height="20" rx="5" fill="#c8102e"/><path d="M21.5 38.5v-8l4.5-2.6 4.5 2.6v8l-4.5 2.6z" fill="none" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/>
    <rect x="42" y="27" width="34" height="4" rx="2" fill="#f0eef8"/><rect x="42" y="36" width="24" height="4" rx="2" fill="#a4a2b6"/>`),
];
const STEPS = [
  ['Open Terminal', 'Press ⌘ Space, type Terminal, press Return.'],
  ['Paste it', 'Press ⌘ V, then Return.'],
  ['Wait for The Crate to open', '5 to 15 minutes, longer if Apple’s tools need to download. If a window asks, click Install, then Agree.'],
];

export function getPage() {
  return page('Get The Crate on your Mac', `<style>
.cmd{display:block;font:.8125rem/1.5 ui-monospace,Menlo,monospace;background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:.7rem .8rem;white-space:nowrap;overflow-x:auto;user-select:all;-webkit-user-select:all;color:var(--mut)}
#copy{font-size:1.125rem;font-weight:700;padding:.9rem}
ol.st{list-style:none;padding:0;margin:1.25rem 0 0;counter-reset:s}
ol.st li{display:flex;gap:.9rem;align-items:center;padding:.75rem 0;border-top:1px solid var(--line);counter-increment:s}
ol.st svg{width:7rem;height:auto;flex:none}ol.st b{display:block}ol.st b::before{content:counter(s) ". ";color:var(--acc)}
ol.st span{color:var(--mut);font-size:.875rem}</style>
<p class="warn" id="notMac" hidden>Open this page on your Mac.</p>
<code class="cmd" id="line">${LINE}</code>
<button id="copy" type="button">Copy</button>
<ol class="st">${STEPS.map(([b, s], i) => `<li>${PICS[i]}<div><b>${b}</b><span>${s}</span></div></li>`).join('')}</ol>
<p class="small">Have an account? <a href="/signin">Sign in</a></p>
<script>{const b=document.getElementById('copy'),c=document.getElementById('line'),t=c.textContent,u=navigator.userAgent;
b.onclick=async()=>{let ok=false;try{await navigator.clipboard.writeText(t);ok=true}catch(e){}
if(!ok){const r=document.createRange();r.selectNodeContents(c);const s=getSelection();s.removeAllRanges();s.addRange(r);
try{ok=document.execCommand('copy')}catch(e){}}
b.textContent=ok?'Copied ✓':'Press ⌘C';clearTimeout(b.t);if(ok)b.t=setTimeout(()=>b.textContent='Copy',3000)};
if(!/Macintosh/.test(u)||navigator.maxTouchPoints>1)document.getElementById('notMac').hidden=false}</script>`);
}
