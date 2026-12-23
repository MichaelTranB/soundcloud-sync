#!/bin/zsh
# Syncs a SoundCloud playlist to the Mac: downloads the ORIGINAL file (WAV/FLAC/AIFF/MP3 as uploaded)
# for every track whose artist switched downloads on, and lists the rest in "To Buy.txt". A Spotify or Apple Music
# playlist goes straight to the Soulseek and shop-link steps (those services only stream).
# It never records the stream: Go+ covers streaming, not keeping files.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
[ -n "${CRATE_PY:-}" ] && export PATH="${CRATE_PY:h}:$PATH"  # the Mac app: its own Python first, never Homebrew's
DIR="${0:A:h}"
OUT="$HOME/Music/SoundCloud Sync"
# A paid edition of the Mac app (later) (edition.json, see edition.py) never downloads from SoundCloud or Soulseek: songs come from the
# user's own files and purchases (the Downloads pickup), and the rest (safety check, decks, USB) runs as ever.
DL=1; [ -e "$DIR/edition.json" ] && ! grep -Eq '"downloads"[[:space:]]*:[[:space:]]*true' "$DIR/edition.json" && DL=""
URL="${1:-$(cat "$DIR/playlist.txt" 2>/dev/null)}"
[ -z "$URL" ] && [ -n "$DL" ] && { echo "No playlist link yet. Add it in the app."; exit 1; }
# .running holds the sync's process number; one left by a sync that was killed (no clean exit) is ignored.
kill -0 "$(cat "$DIR/.running" 2>/dev/null)" 2>/dev/null && { echo "A sync is already running."; exit 0; }
echo $$ >"$DIR/.running"; touch "$DIR/archive.txt"; trap 'rm -f "$DIR/.running"' EXIT
mkdir -p "$OUT"

# The SoundCloud downloader, if this Mac has none yet (a fresh Mac with the app: no installer ran).
[ -n "$DL" ] && zsh "$DIR/ytdlp.sh" >>"$DIR/update.log" 2>&1
# Keep the downloader current by itself (SoundCloud changes often): at most once a week.
if [ -n "$DL" ] && [ -z "$(find "$DIR/.updated" -mtime -7 2>/dev/null)" ]; then
  { if command -v uv >/dev/null && uv tool list 2>/dev/null | grep -q '^yt-dlp '; then uv tool upgrade yt-dlp
    elif command -v brew >/dev/null && brew list yt-dlp >/dev/null 2>&1; then brew upgrade yt-dlp
    else yt-dlp -U; fi; } >>"$DIR/update.log" 2>&1  # however it was installed (install.sh's own copy: -U)
  touch "$DIR/.updated"
fi
# The virus scanner's list of known viruses: fresh every day (ClamAV's servers limit how often).
zsh "$DIR/clamav.sh" >>"$DIR/update.log" 2>&1  # installs it if missing; refreshes the list at most daily
[ -n "$DL" ] && zsh "$DIR/sockseek.sh" >>"$DIR/update.log" 2>&1  # the Soulseek downloader, if missing or out of date
[ -n "$DL" ] && zsh "$DIR/soulseek-share.sh" >>"$DIR/update.log" 2>&1  # ...and slskd, which shares while The Crate is open

# A Spotify or Apple Music playlist: those services only stream, so nothing downloads from them. playlists.py reads
# the track list from the playlist's public page and writes the to-get list; Soulseek, Downloads and the shop links
# then work the same as for SoundCloud tracks that aren't free.
case "$URL" in https://open.spotify.com/*|https://music.apple.com/*|https://embed.music.apple.com/*) STREAM=1 ;; esac
if [ -n "$STREAM" ]; then
  if ! python3 "$DIR/playlists.py" tobuy "$URL" "$DIR" >"$DIR/last-run.log" 2>&1; then
    # Nothing from an earlier playlist is searched or shown; the page says the playlist page couldn't be read.
    echo "Couldn't read the playlist page" >>"$DIR/last-run.log"
    : >"$DIR/to-buy.tsv"; rm -f "$DIR/.service"
  fi
  echo 0 >"$DIR/unread.txt"
  HAVE=$(python3 -c 'import json,sys; s=json.load(open(sys.argv[1])); print(s["count"])' "$DIR/.service" 2>/dev/null || echo 0)
  HAVE=$(( HAVE - $(cat "$DIR/to-buy.tsv" 2>/dev/null | wc -l) ))
elif [ -n "$DL" ]; then
# Original files only download for a signed-in account: the SoundCloud sign-in already in his browser
# (Chrome unless he picked another in the app; an empty browser.txt means none). macOS lets yt-dlp read it
# only when this runs through Crate Helper with Full Disk Access on.
BROWSER="$(cat "$DIR/browser.txt" 2>/dev/null || echo chrome)"
AUTH=()
case "$BROWSER" in
  chrome) STORE="$HOME/Library/Application Support/Google/Chrome" ;;
  safari) STORE="$HOME/Library/Cookies"  # where yt-dlp looks first; newer Macs keep it in Safari's container
          [ -e "$STORE/Cookies.binarycookies" ] || STORE="$HOME/Library/Containers/com.apple.Safari/Data/Library/Cookies" ;;
  brave) STORE="$HOME/Library/Application Support/BraveSoftware/Brave-Browser" ;;
  edge) STORE="$HOME/Library/Application Support/Microsoft Edge" ;;
  firefox) STORE="$HOME/Library/Application Support/Firefox" ;;
  *) STORE="" ;;
esac
# A sign-in macOS won't let us read would stop yt-dlp altogether; then the sync runs without it (no originals,
# the rest still works) and the page says how to turn it on.
: >"$DIR/signin.log"
# profile.txt: the browser profile signed in to SoundCloud, when the app found it isn't the most recently used one.
# It reads "browser:folder"; one saved for another browser, or a folder since removed, is ignored.
PROFILE="$(cat "$DIR/profile.txt" 2>/dev/null)"
case "$BROWSER:$PROFILE" in chrome:chrome:*|brave:brave:*|edge:edge:*) PROFILE="${PROFILE#*:}" ;; *) PROFILE="" ;; esac
[ -n "$PROFILE" ] && { [ -e "$STORE/$PROFILE/Cookies" ] || [ -e "$STORE/$PROFILE/Network/Cookies" ]; } || PROFILE=""
if [ -n "$STORE" ] && ls "$STORE" >/dev/null 2>&1; then AUTH=(--cookies-from-browser "$BROWSER${PROFILE:+:$PROFILE}")
elif [ -n "$STORE" ] && [ -d "$STORE" ]; then echo "sign-in blocked: operation not permitted ($BROWSER)" >"$DIR/signin.log"; fi

# ONE pass over the playlist does both jobs: each track's details are saved for the to-get list (.listing), and
# its original is downloaded when the artist allows it. New tracks only: archive.txt remembers what is already here.
# SoundCloud refuses (HTTP 403) a Mac that asks too fast, so this asks for as little as it can: one request per
# track (formats=none skips SoundCloud's stream links, which we never use; the original is asked for separately),
# one at a time, about a second apart.
# Songs he said "Don't get this song" to (ignore.py) are skipped: never downloaded, and tobuy.py leaves them off.
SKIP=(); F="$(python3 "$DIR/ignore.py" ytfilter "$DIR" 2>/dev/null)"; [ -n "$F" ] && SKIP=(--match-filters "$F")
get() { # seconds between requests, then the links
  yt-dlp "${AUTH[@]}" "${SKIP[@]}" --newline --progress-delta 1 \
    --progress-template 'download:CRATE_PROGRESS %(info.id)s %(progress.downloaded_bytes)s %(progress.total_bytes)s' \
    -f download --download-archive "$DIR/archive.txt" --ignore-errors --ignore-no-formats-error \
    --no-overwrites --extractor-args "soundcloud:formats=none" --sleep-requests "$1" \
    --print-to-file pre_process:"%()j" "$DIR/.listing.part" \
    --print-to-file after_move:"%(extractor_key)s %(id)s	%(filepath)s" "$DIR/.originals" \
    --embed-metadata -o "$OUT/%(uploader)s - %(title)s.%(ext)s" "${@:2}"
}
: >"$DIR/.originals"; : >"$DIR/.listing.part"  # (.listing itself is swapped only once the pass is over: tobuy.py --keep)
# The playlist's own track list (one request) first: what the pass below should see, and the page's list of the
# playlist's songs while it runs (download_status.py).
: >"$DIR/last-run.log"; : >"$DIR/.dl-progress"; : >"$DIR/.tracks.part"
yt-dlp "${AUTH[@]}" --flat-playlist --print "%(id)s %(url)s" --print-to-file '%()j' "$DIR/.tracks.part" \
  "$URL" >"$DIR/.playlist" 2>>"$DIR/last-run.log"
python3 "$DIR/download_status.py" "$DIR" "$URL" <"$DIR/.tracks.part" 2>>"$DIR/last-run.log"; rm -f "$DIR/.tracks.part"
# The song being downloaded and how far it has got go to .dl-progress (two lines, rewritten each second), never
# into last-run.log, which the page reads whole.
get 1 "$URL" 2>&1 | awk -v p="$DIR/.dl-progress" '
  /^CRATE_PROGRESS / { print item "\n" $0 > p; close(p); next }
  /^\[download\] Downloading item / { item = $0; print item > p; close(p) }
  /^ERROR:/ { print item > p; close(p) }
  { print; fflush() }' >>"$DIR/last-run.log"
: >"$DIR/.dl-progress"
# Every track's own name (scnames.py): the ones this pass didn't list (an original already here, a track that left
# the playlist but whose song is here) are asked once, then kept in sc-names.json.
python3 "$DIR/scnames.py" "$DIR" >"$DIR/.sc-ask" 2>>"$DIR/last-run.log"
: >"$DIR/.sc-more"
[ -s "$DIR/.sc-ask" ] && yt-dlp "${AUTH[@]}" --skip-download --ignore-errors --ignore-no-formats-error \
  --extractor-args "soundcloud:formats=none" --sleep-requests 1 --print-to-file pre_process:"%()j" "$DIR/.sc-more" \
  -a "$DIR/.sc-ask" >>"$DIR/last-run.log" 2>&1 && python3 "$DIR/scnames.py" "$DIR" >/dev/null 2>>"$DIR/last-run.log"
# The safety check right away: an original it blocks (moved to Quarantine) counts as not got, so the free
# download, Downloads pickup and Soulseek still look for it (blocked-originals.txt; never downloaded again).
python3 "$DIR/safety.py" check "$DIR" "$OUT" 2>>"$DIR/safety.log"
while IFS=$'\t' read -r key p; do
  [ -n "$p" ] && [ ! -e "$p" ] && echo "${key:l}" >>"$DIR/blocked-originals.txt"
  # (fetched by The Crate itself: one that stops playing through is replaced without asking, health.fetched)
  [ -n "$p" ] && [ -e "$p" ] && print -r -- "${${p:t:r}:l}" >>"$DIR/fetched.tsv"
done <"$DIR/.originals"
touch "$DIR/blocked-originals.txt"
grep -vxFf "$DIR/blocked-originals.txt" "$DIR/archive.txt" >"$DIR/.archive-have" || :  # (exit 1: none left)

# Tracks SoundCloud refused (or whose original was blocked) are asked again after a pause, slower. What it still
# won't show is counted on the page and asked again at the next sync.
unread() { python3 "$DIR/tobuy.py" --unread "$DIR/.playlist" "$DIR/.archive-have" "$DIR/.listing.part" >"$DIR/.unread"; }
for pause in 120 600; do
  unread; [ -s "$DIR/.unread" ] || break
  echo "SoundCloud refused $(wc -l < "$DIR/.unread" | tr -d ' ') track(s); asking again in $pause s" >>"$DIR/last-run.log"
  sleep $pause
  get 3 -a "$DIR/.unread" >>"$DIR/last-run.log" 2>&1
  # A blocked original is in archive.txt, so the pass above skips it: its details only, no download.
  unread; [ -s "$DIR/.unread" ] && yt-dlp "${AUTH[@]}" --skip-download --ignore-errors --ignore-no-formats-error \
    --extractor-args "soundcloud:formats=none" --sleep-requests 3 --print-to-file pre_process:"%()j" "$DIR/.listing.part" \
    --download-archive "$DIR/.archive-have" -a "$DIR/.unread" >>"$DIR/last-run.log" 2>&1
done
unread; wc -l < "$DIR/.unread" | tr -d ' ' >"$DIR/unread.txt"
# The pass is over: its details replace the last ones in one step (a refused track keeps its last row).
python3 "$DIR/tobuy.py" --keep "$DIR/.playlist" "$DIR/.archive-have" "$DIR/.listing" "$DIR/.listing.part"
python3 "$DIR/tobuy.py" "$DIR/.archive-have" "$DIR/to-buy.tsv" <"$DIR/.listing"
HAVE=$(wc -l < "$DIR/.archive-have" | tr -d ' ')
else  # downloads off: SoundCloud isn't read at all
  echo "This version of The Crate doesn't download from SoundCloud." >"$DIR/last-run.log"
  touch "$DIR/to-buy.tsv"; HAVE=0
fi
if [ -n "$DL" ]; then
  # SoundCloud playlists brought onto the USB as their own (scimport.py): each one's track list, then the details of
  # its tracks this sync hasn't seen, then the ones not here by any record join the list to get. Their songs already
  # here (another copy, by freedl.have below) are never got twice.
  python3 "$DIR/scimport.py" urls "$DIR" >"$DIR/.import-urls" 2>>"$DIR/last-run.log"
  while IFS=$'\t' read -r iid iurl; do
    [ -n "$iid" ] && yt-dlp "${AUTH[@]}" --flat-playlist --dump-single-json "$iurl" </dev/null >"$DIR/.import-$iid.json" 2>>"$DIR/last-run.log"
  done <"$DIR/.import-urls"
  : >"$DIR/.import-more"
  python3 "$DIR/scimport.py" read "$DIR" 2>>"$DIR/last-run.log"
  # (yt-dlp ends with an error when SoundCloud won't show one of them: the others' details are read all the same)
  [ -s "$DIR/.import-ask" ] && { yt-dlp "${AUTH[@]}" --skip-download --ignore-errors --ignore-no-formats-error \
    --extractor-args "soundcloud:formats=none" --sleep-requests 1 --print-to-file pre_process:"%()j" "$DIR/.import-more" \
    -a "$DIR/.import-ask" >>"$DIR/last-run.log" 2>&1; python3 "$DIR/scimport.py" read "$DIR" 2>>"$DIR/last-run.log"; }
  python3 "$DIR/tobuy.py" "$DIR/.archive-have" "$DIR/.import-buy.tsv" <"$DIR/.import-listing" 2>>"$DIR/last-run.log" &&
    python3 "$DIR/scimport.py" tobuy "$DIR" 2>>"$DIR/last-run.log"
fi
# Songs on your own playlists (myplaylists.py: one brought in from Spotify or Apple Music) that you don't have yet.
python3 "$DIR/myplaylists.py" tobuy "$DIR" 2>>"$DIR/last-run.log"
# Songs he never wants (ignore.py) come off the to-get list, whichever list wrote them.
python3 "$DIR/ignore.py" prune "$DIR" >>"$DIR/last-run.log" 2>&1
python3 "$DIR/ignore.py" sweep "$DIR" "$OUT" >>"$DIR/last-run.log" 2>&1  # the same song under another link
# Songs already in the music folder as another copy (a Spotify Liked Song, one moved into a folder): got.
python3 "$DIR/freedl.py" have "$DIR" "$OUT" 2>&1 | sed "s/^/$(date '+%F %R')  /" >>"$DIR/free.log"
# The Free Download button under each track still to get (yt-dlp doesn't report it): its link joins the list.
[ -n "$DL" ] && python3 "$DIR/tobuy.py" --buttons "$DIR" 2>&1 | sed "s/^/$(date '+%F %R')  /" >>"$DIR/free.log"
# The artist's own free download, when the description links straight to a file (Dropbox, Drive...): top quality only.
[ -n "$DL" ] && python3 "$DIR/freedl.py" "$DIR" "$OUT" 2>&1 | sed "s/^/$(date '+%F %R')  /" >>"$DIR/free.log"
# Tracks bought or unlocked by hand (Beatport, Hypeddit, Laylo...) waiting in Downloads.
python3 "$DIR/freedl.py" inbox "$DIR" "$OUT" 2>&1 | sed "s/^/$(date '+%F %R')  /" >>"$DIR/free.log"

echo "$(date '+%F %R')  have: $HAVE  to buy: $(wc -l < "$DIR/to-buy.tsv" | tr -d ' ')" | tee -a "$DIR/history.log"
# Your Spotify Liked Songs join the list a batch at a time: EDM first, newest first, only what fits on the Mac.
[ -n "$DL" ] && { python3 "$DIR/liked.py" add "$DIR" "$OUT" >>"$DIR/liked.log" 2>&1 || echo "$(date '+%F %R')  Liked Songs FAILED: see the lines above" >>"$DIR/liked.log"; }
# Last fallback for whatever is still to get: Soulseek, through sockseek (sharing pauses meanwhile: one sign-in per name).
[ -n "$DL" ] && "$DIR/soulseek.sh"
python3 "$DIR/liked.py" file "$DIR" "$OUT" >>"$DIR/liked.log" 2>&1 || echo "$(date '+%F %R')  Liked Songs FAILED to file away: see the lines above" >>"$DIR/liked.log"
# The list for the USB, after every source had its turn (a track on the Mac is never on it).
awk -F'\t' '{ print $1 "  " ($3 != "" ? "FREE: " $3 : $2) }' "$DIR/to-buy.tsv" > "$OUT/To Buy.txt"
# Every new file must be real audio (and pass the virus scan) before it stays or reaches the USB.
python3 "$DIR/safety.py" check "$DIR" "$OUT" 2>>"$DIR/safety.log"
# The DJ library (dj.py): tempo and key for the new tracks, then rekordbox on this Mac. The USB's Engine DJ library
# follows in usb.sh, once the files are on it. dj-setup.sh brings the analyser if this Mac doesn't have it yet.
zsh "$DIR/dj-setup.sh" 2>&1 | sed "s/^/$(date '+%F %R')  /" >>"$DIR/dj.log"
# The MP3 switch's tools (mp3tools.py), when it is on and they're missing: it writes its own lines in dj.log.
grep -q '"on": true' "$DIR/mp3.json" 2>/dev/null && python3 "$DIR/mp3tools.py" setup "$DIR" >/dev/null 2>>"$DIR/dj.log"
# Songs tidied on Check new downloads take their playlist's file name now, while nothing else is at work (review.py).
PYD="$HOME/.local/share/crate-dj/python/bin/python3"
[ -x "$PYD" ] && "$PYD" "$DIR/review.py" renames "$DIR" "$OUT" 2>&1 | sed "s/^/$(date '+%F %R')  /" >>"$DIR/dj.log"
# Every SoundCloud song credits whoever made it in its artist, its title as the file has it (credit.py), before
# any deck library is written.
[ -x "$PYD" ] && "$PYD" "$DIR/credit.py" auto "$DIR" "$OUT" >/dev/null 2>>"$DIR/dj.log"
python3 "$DIR/dj.py" "$DIR" "$OUT" --wait 2>>"$DIR/dj.log"
CRATE_FINAL=1 "$DIR/usb.sh"  # the sync's last copy: the one that may eject
# The Crate keeps itself up to date: once a day it takes the newest version from GitHub (update.sh). The page
# restarts on it at once; the sync's own parts are new from the next sync.
if [ -z "$(find "$DIR/.app-updated" -mtime -1 2>/dev/null)" ]; then
  zsh "$DIR/update.sh"
fi
