// Whether a release has the friends' disk image yet (GitHub's latest release, mac/release.sh's TheCrate.dmg): /get's
// Download for Mac and every link to it wait for one, so the cloud can go live before the first release.
export const DMG = 'https://github.com/MichaelTranB/soundcloud-sync/releases/latest/download/TheCrate.dmg';
const SEEN = 600e3, RETRY = 60e3;  // (ms: the answer kept; after GitHub didn't answer, asked again sooner)
let seen = null;  // ({at, ok, ttl}: the answer itself, never a promise, which can't be shared between requests)

/** True once the latest GitHub release has the disk image: asked with HEAD (3 seconds at most), the answer kept for
 * 10 minutes, so a page costs nothing. GitHub's latest/download link redirects to that release's own link (on
 * github.com) even when the file isn't on it, and that one is a 404 then; the file itself is on another host (its
 * file store): a redirect there is the file. */
export async function released(env) {
  const at = Date.now();
  if (seen && at - seen.at < seen.ttl) return seen.ok;
  let ok = false, ttl = SEEN;
  try {
    const signal = AbortSignal.timeout(3000);
    for (let url = new URL(env.MAC_DMG || DMG), i = 0; i < 3; i++) {
      const r = await fetch(url.href, {method: 'HEAD', redirect: 'manual', signal}), to = r.headers.get('Location');
      const next = r.status >= 300 && r.status < 400 && to ? new URL(to, url) : null;
      if (!next || next.host !== url.host) { ok = !!next || (r.status >= 200 && r.status < 300); break; }
      url = next;
    }
  } catch { ttl = RETRY; }
  seen = {at, ok, ttl};
  return ok;
}

/** The words for a link to /get (the front page, Join, Connect a Mac, the "You're in" email): Download for Mac once
 * released, else as before it. */
export const getIt = (rel, before = 'Get it') => rel ? 'Download for Mac' : before;
