#!/bin/zsh
# A new version of the friends' app, for everyone who has it: they update by themselves within the hour.
#
#   mac/release.sh             builds it and writes everything into mac/release/<version>/; nothing leaves this Mac
#   mac/release.sh --publish   the same, then puts it on GitHub (a release on MichaelTranB/soundcloud-sync)
#
# 1. builds the friends' edition (build-app.sh) with the next version: 1.0.<commit count>, so every merge is newer,
# 2. zips it for Sparkle and writes appcast.xml, signed with the private EdDSA key (never in the repo),
# 3. makes "The Crate.dmg" for new friends (sign.sh --friends), saved as TheCrate.dmg,
# 4. with --publish only: a GitHub release v<version> holding the zip, the appcast and TheCrate.dmg. The app reads
#    releases/latest/download/appcast.xml, so the newest release is the one everyone gets.
#
# The private key, one of:
#   CRATE_SPARKLE_KEY="…"         the key itself (GitHub Actions: a repo secret), handed to Sparkle on stdin
#   CRATE_SPARKLE_KEY_FILE=…      a file holding it (a throwaway key for a local try)
#   neither                       the key generate_keys --account thecrate saved in this Mac's login Keychain
#                                 (CRATE_SPARKLE_ACCOUNT names another account)
#
# Also: CRATE_BUILD (the build number; default the commit count), CRATE_FEED_URL and CRATE_DOWNLOAD_URL (default
# GitHub's; a local try points both at http://127.0.0.1), CRATE_PUBLIC_KEY / CRATE_BUNDLE_ID / CRATE_ARCHS (as
# build-app.sh), CRATE_RELEASE_DIR (default mac/release).
set -euo pipefail
MAC="${0:A:h}"; ROOT="${MAC:h}"
REPO=MichaelTranB/soundcloud-sync
PUBLISH=""
for a in "$@"; do
  case "$a" in
    --publish) PUBLISH=1 ;;
    *) echo "usage: mac/release.sh [--publish]" >&2; exit 2 ;;
  esac
done

BUILD="${CRATE_BUILD:-$(git -C "$ROOT" rev-list --count HEAD)}"
[[ "$BUILD" == <-> ]] || { echo "CRATE_BUILD must be a number" >&2; exit 1; }
VERSION="1.0.$BUILD"; TAG="v$VERSION"
FEED="${CRATE_FEED_URL:-https://github.com/$REPO/releases/latest/download/appcast.xml}"
DL="${CRATE_DOWNLOAD_URL:-https://github.com/$REPO/releases/download/$TAG/}"
DIR="${CRATE_RELEASE_DIR:-$MAC/release}/$VERSION"
OUT="$DIR/build"

if [ -n "$PUBLISH" ]; then  # checked before the long build, not after it
  [[ "$FEED" == https://github.com/$REPO/* ]] || { echo "--publish is only for the GitHub feed" >&2; exit 1; }
  [ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ] || { echo "Commit first: --publish builds what's committed." >&2; exit 1; }
  [ "$(git -C "$ROOT" rev-parse HEAD)" = "$(git -C "$ROOT" rev-parse origin/main)" ] || { echo "--publish releases origin/main only: check it out first." >&2; exit 1; }
  ! gh release view "$TAG" --repo "$REPO" >/dev/null 2>&1 || { echo "$TAG is already released." >&2; exit 1; }
fi
[ ! -e "$DIR" ] || { echo "$DIR exists already: move it to the Trash first." >&2; exit 1; }
mkdir -p "$DIR/update"

# 1. The friends' edition, set to update from the feed.
CRATE_EDITION=friends CRATE_VERSION="$VERSION" CRATE_BUILD="$BUILD" CRATE_FEED_URL="$FEED" CRATE_OUT="$OUT" \
  zsh "$MAC/build-app.sh"
APP="$OUT/The Crate.app"
KEY="$(/usr/libexec/PlistBuddy -c 'Print :SUPublicEDKey' "$APP/Contents/Info.plist")"
[ -n "$KEY" ] || { echo "No public key in the build (mac/sparkle-public-key.txt): it could never update." >&2; exit 1; }

# 2. The zip Sparkle downloads (no spaces: GitHub renames them) and the appcast that lists it.
ditto -c -k --keepParent "$APP" "$DIR/update/TheCrate-$VERSION.zip"
GA=("$OUT/Sparkle/bin/generate_appcast" --download-url-prefix "$DL" --maximum-versions 1 -o "$DIR/appcast.xml")
if [ -n "${CRATE_SPARKLE_KEY:-}" ]; then
  print -r -- "$CRATE_SPARKLE_KEY" | $GA --ed-key-file - "$DIR/update"
elif [ -n "${CRATE_SPARKLE_KEY_FILE:-}" ]; then
  $GA --ed-key-file "$CRATE_SPARKLE_KEY_FILE" "$DIR/update"
else  # (the key generate_keys --account thecrate saved in this Mac's login Keychain)
  $GA --account "${CRATE_SPARKLE_ACCOUNT:-thecrate}" "$DIR/update"
fi
SIG="$(grep -o 'sparkle:edSignature="[^"]*"' "$DIR/appcast.xml" | head -1 | cut -d'"' -f2 || true)"
# (Sparkle leaves it unsigned when the key doesn't match the app's.)
[ -n "$SIG" ] || { echo "The appcast isn't signed: the update's signature doesn't match the key inside the app (mac/sparkle-public-key.txt), or there's no key." >&2; exit 1; }
# The signature must check out against the key inside the app, or every friend's update fails quietly (a secret and
# mac/sparkle-public-key.txt from two different keys). macOS's own openssl has no Ed25519: Homebrew's does.
SSL=""; for o in /opt/homebrew/opt/openssl@3/bin/openssl /opt/homebrew/bin/openssl /usr/local/opt/openssl@3/bin/openssl openssl; do
  command -v "$o" >/dev/null && "$o" list -public-key-algorithms 2>/dev/null | grep -qi ed25519 && { SSL="$o"; break; }; done
[ -n "$SSL" ] || { echo "Can't check the update's signature: needs OpenSSL 3 (brew install openssl@3)." >&2; exit 1; }
V="$(mktemp -d)"; trap 'rm -rf "$V"' EXIT
{ printf '302a300506032b6570032100' | xxd -r -p; print -rn -- "$KEY" | base64 -d; } > "$V/pub.der"
print -rn -- "$SIG" | base64 -d > "$V/sig"
"$SSL" pkey -pubin -inform DER -in "$V/pub.der" -out "$V/pub.pem" 2>/dev/null &&
  "$SSL" pkeyutl -verify -pubin -inkey "$V/pub.pem" -rawin -in "$DIR/update/TheCrate-$VERSION.zip" -sigfile "$V/sig" >/dev/null 2>&1 ||
  { echo "The update's signature doesn't match the key inside the app (mac/sparkle-public-key.txt): friends couldn't install it." >&2; exit 1; }

# 3. The disk image new friends download.
CRATE_OUT="$OUT" zsh "$MAC/sign.sh" --friends
mv "$OUT/The Crate.dmg" "$DIR/TheCrate.dmg"
echo "Ready: $DIR (version $VERSION): appcast.xml, update/TheCrate-$VERSION.zip, TheCrate.dmg"

# 4. Only when asked.
[ -n "$PUBLISH" ] || { echo "Not published (mac/release.sh --publish puts it on GitHub)."; exit 0; }
gh release create "$TAG" --repo "$REPO" --target "$(git -C "$ROOT" rev-parse HEAD)" --title "The Crate $VERSION" \
  --notes "The friends' app, version $VERSION. New here? Download TheCrate.dmg and follow How to open The Crate inside." \
  "$DIR/update/TheCrate-$VERSION.zip" "$DIR/appcast.xml" "$DIR/TheCrate.dmg"
echo "Published: https://github.com/$REPO/releases/tag/$TAG"
