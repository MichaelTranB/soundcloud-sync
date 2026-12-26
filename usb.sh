#!/bin/zsh
# Copies the music folder to the chosen USB when it is plugged in. Runs after every sync and whenever
# any drive is mounted, so tracks downloaded while the USB was away land on it the next time it appears.
# Only ever ADDS tracks: no track on the USB is deleted or overwritten. Only music goes on it: the to-buy list stays
# on the Mac (the page shows it), and the list older versions put on the USB is taken off. A USB that already has things
# on it is asked about on the page first (usb_ask.py). The one exception is a song
# you threw back on the page ("Wrong or bad file"): its copy here goes to the USB's own Trash, and on a USB that
# already held songs, another download of a library song is swapped for the library's file and a double of one is
# taken off, both to that Trash as well (usb_tidy.py). Songs that aren't from this library are left alone.
# Before any of that, what the decks saved on the USB is backed up to this Mac (backup.py: it only reads the USB).
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
[ -n "${CRATE_PY:-}" ] && export PATH="${CRATE_PY:h}:$PATH"  # the Mac app: its own Python first, never Homebrew's
DIR="${0:A:h}"
SRC="${SRC:-$HOME/Music/SoundCloud Sync}"   # both overridable for tests
# Your main USB first, known by the stick itself (usbroles.py: its volume id, never its name; usb.txt follows the
# name it's plugged in under now), then each USB you keep up to date that is plugged in, one after the other. Any
# other USB is never written. (CRATE_USB: the one this run is for; CRATE_USB_KEEP: a kept one.)
if [ -z "${CRATE_USB:-}" ]; then
  python3 "$DIR/usbroles.py" main "$DIR" >/dev/null 2>>"$DIR/dj.log"
  CRATE_USB="$(cat "$DIR/usb.txt" 2>/dev/null)"
  RC=0
  [ -n "$CRATE_USB" ] && { CRATE_USB="$CRATE_USB" CRATE_USB_MAIN=1 /bin/zsh "$0"; RC=$?; }
  python3 "$DIR/usbroles.py" kept "$DIR" 2>>"$DIR/dj.log" | while IFS= read -r K; do
    CRATE_USB="$K" CRATE_USB_KEEP=1 /bin/zsh "$0" </dev/null  # (never the list's pipe: the loop reads that)
  done
  exit $RC
fi
NAME="$CRATE_USB"; KEEP="${CRATE_USB_KEEP:-}"
DEST="${VOLUMES:-/Volumes}/$NAME"
[ -d "$DEST" ] || { [ -z "$KEEP" ] && rm -f "$DIR/.usb-in"; echo "$(date '+%F %R')  USB \"$NAME\" not plugged in; will copy when it is" >> "$DIR/usb.log"; exit 0; }
# While a rebuild erases this USB and puts everything back (rebuild.py), nothing else touches it: it runs this copy
# and the check itself once it is done.
kill -0 "$(cat "$DIR/.rebuilding" 2>/dev/null)" 2>/dev/null && exit 0
# While Eject all USBs ejects this USB (ejectall.py), nothing new starts on it: it is on its way out. Asked again
# once this copy has marked itself (below), the way the eject marks itself before it looks. Its "no" is exit 2: when
# it can't answer at all (an app update replacing it, a Python error), an eject that isn't done counts as ejecting
# while its mark is younger than the longest a run ever takes (ejectall._stale: 7 hours), never for good.
ejecting() {
  local M="$DIR/.eject-all.json" RC=1
  [ -f "$M" ] || return 1
  [ -f "$DIR/ejectall.py" ] && { python3 "$DIR/ejectall.py" ejecting "$DIR" "$NAME" 2>>"$DIR/usb.log"; RC=$?; }
  [ "$RC" = 2 ] && return 1
  if [ "$RC" != 0 ]; then
    [ $(( $(date +%s) - $(stat -f %m "$M" 2>/dev/null || echo 0) )) -lt 25620 ] || return 1
    grep -q '"phase": "done"' "$M" 2>/dev/null && return 1
  fi
  echo "$(date '+%F %R')  USB \"$NAME\": not copied, Eject all USBs is ejecting it" >> "$DIR/usb.log"
}
ejecting && exit 0
# Set it up (starter.py held): while its songs come in nothing is copied, and until Go on What will change only your
# press copies (exit 3: held; its line goes in usb.log). It can't tell (an update replacing it): it goes on.
[ -f "$DIR/starter.json" ] && [ -f "$DIR/starter.py" ] && SAID="$(python3 "$DIR/starter.py" held "$DIR" 2>>"$DIR/dj.log")"
[ $? = 3 ] && { echo "$(date '+%F %R')  USB \"$NAME\": ${SAID:-sync waits for Set it up}" >> "$DIR/usb.log"; exit 0; }
# Only your main USB or one you keep up to date, by its id: another stick that happens to have its name is left
# alone (said in dj.log, and the page asks what it is). Its id is kept here: before anything on it is changed (after
# the backup, which can wait minutes) it is checked again, so a stick swapped in under the same name meanwhile is left
# alone too (same(), below).
# A run for Main is for Main alone (a USB you keep up to date that is under Main's last name is not it: the kept
# run takes it), and the other way round. Every program this run starts checks that very stick again (CRATE_USB_ID).
unset CRATE_USB_ID CRATE_USB_ROLE  # (never one a program that started this one had)
ROLE=main; [ -n "$KEEP" ] && ROLE=keep
USBID="$(python3 "$DIR/usbroles.py" ok "$DIR" "$DEST" "The copy" "$ROLE")" || {
  echo "$(date '+%F %R')  USB \"$NAME\" plugged in isn't your $([ -n "$KEEP" ] && echo "USB you keep up to date" || echo "main USB"): left alone" >> "$DIR/usb.log"
  exit 0
}
export CRATE_USB_ID="$USBID" CRATE_USB_ROLE="$ROLE"
# Auto sync (your pick per USB, by its id): one whose "Syncs when plugged in" is off is left alone (not even backed
# up) unless this run is your press (CRATE_PRESS: Update DJ apps & USB, Copy Now). Every program after this checks it again.
python3 "$DIR/usbroles.py" auto "$DIR" "$DEST" || {
  tail -5 "$DIR/usb.log" 2>/dev/null | grep -qF "USB \"$NAME\": Syncs when plugged in is off" || \
    echo "$(date '+%F %R')  USB \"$NAME\": Syncs when plugged in is off, so nothing was copied: press Update DJ apps & USB" >> "$DIR/usb.log"
  # The Mac's own deck libraries still catch up (dj.py leaves this USB alone itself: usbroles.may_sync). Mid-sync
  # the sync does that at its end.
  if [ -z "$KEEP" ] && ! { [ -z "${CRATE_FINAL:-}" ] && kill -0 "$(cat "$DIR/.running" 2>/dev/null)" 2>/dev/null; }; then
    VOLUMES="${VOLUMES:-/Volumes}" CRATE_NO_HEALTH=1 python3 "$DIR/dj.py" "$DIR" "$SRC" --wait 2>>"$DIR/dj.log"
  fi
  exit 0
}
# CRATE_AGAIN: the sync's last copy that waited is this run (app.usb_follow), so it ejects even with nothing new. It
# counts only for that very stick and mount: "1" as app.py gives it (it checked both just before starting this run),
# "<id><tab><mount>" as a retry after the backup's wait carries it on (an hour later Main may be another stick).
again_here() {
  [ -z "$KEEP" ] || return 1
  case "${CRATE_AGAIN:-}" in
    "") return 1 ;;
    1) [ "${CRATE_USB_TRY:-0}" = 0 ] ;;
    *) [ "$CRATE_AGAIN" = "$(printf '%s\t%s' "$USBID" "$DEST")" ] ;;
  esac
}
same() {
  python3 "$DIR/usbroles.py" same "$DIR" "$DEST" "$USBID" "$ROLE" && return 0
  echo "$(date '+%F %R')  USB \"$NAME\" changed while it waited (another stick under its name): left alone" >> "$DIR/usb.log"
  exit 0
}
# A rebuild of it cut short once its erase was due (usb_ask.rebuilding): nothing is written to it until the page's
# rebuild puts everything back (or finds it was never erased). Only a clear "free" (exit 0) lets the copy go on.
if ! python3 "$DIR/usb_ask.py" free "$DIR" "$DEST"; then
  tail -1 "$DIR/usb.log" 2>/dev/null | grep -q "its rebuild was cut short" || \
    echo "$(date '+%F %R')  USB \"$NAME\": its rebuild was cut short, so nothing is copied to it: finish it on the page" >> "$DIR/usb.log"
  exit 0
fi
# This plug-in's mark: the check counts newly damaged songs per plug-in (selfcheck.py); the app clears it once the
# USB is gone. It is this mount of it (.usb-in: selfcheck.mount_id), so out and in again between two runs is a new one.
[ -z "$KEEP" ] && { python3 "$DIR/selfcheck.py" plug "$DIR" "$DEST" 2>>"$DIR/usb.log" || true; }
# First, before anything on it is changed: what your decks saved on it since last time (hot cues, playlists, history)
# is copied to this Mac (backup.py: it only reads the USB), so a USB that goes wrong can be put back as it was.
# (75: another run held the decks' libraries, or another backup, past its whole wait, said in dj.log. Nothing on the
# USB is changed before its backup, so this copy stops here and starts again by itself a minute later, one waiting
# start at a time (.usb-retry). The whole wait is an hour at most from the first try (CRATE_USB_UNTIL): every lock
# the backup waits for (its own, then the decks') shares that one deadline (CRATE_LOCK_UNTIL, decklock.py), the wait
# before a retry is cut to what is left of it, and once it is over no backup starts.)
NOW=$(date +%s); UNTIL=${CRATE_USB_UNTIL:-$((NOW + ${CRATE_USB_HOUR:-3600}))}
LEFT=$((UNTIL - NOW))
if [ "$LEFT" -lt 1 ]; then
  echo "$(date '+%F %R')  USB \"$NAME\": not backed up, so nothing on it was changed: another run held the decks' libraries the whole time. Press Copy Now, or plug it in again." >> "$DIR/usb.log"
  exit 75
fi
LOCKWAIT=${CRATE_LOCK_WAIT:-300}; [ "${LOCKWAIT%.*}" -gt "$LEFT" ] && LOCKWAIT=$LEFT
CRATE_LOCK_WAIT=$LOCKWAIT CRATE_LOCK_UNTIL=$UNTIL python3 "$DIR/backup.py" run "$DIR" "$DEST" "$SRC" 2>>"$DIR/dj.log"
case $? in
  0) ;;
  75)
    ejecting && exit 0  # (its backup left it alone for the eject: no waiting for it)
    TRIES=${CRATE_USB_TRY:-0} RETRY="${CRATE_USB_RETRY-60}"
    if [ "$(date +%s)" -ge "$UNTIL" ] || [ "$TRIES" -ge 60 ] || [ -z "$RETRY" ] || [ "$RETRY" = 0 ]; then
      echo "$(date '+%F %R')  USB \"$NAME\": not backed up, so nothing on it was changed: another run held the decks' libraries the whole time. Press Copy Now, or plug it in again." >> "$DIR/usb.log"
      exit 75
    fi
    LEFT=$((UNTIL - $(date +%s))); [ "${RETRY%.*}" -gt "$LEFT" ] && RETRY=$LEFT  # (never past the deadline)
    [ "$TRIES" = 0 ] && echo "$(date '+%F %R')  USB \"$NAME\": waiting for another run to finish before its backup; nothing on it was changed yet. It tries again every minute." >> "$DIR/usb.log"
    [ "$TRIES" = 0 ] && [ -z "$VOLUMES" ] && osascript -e "display notification \"Waiting for another run before backing up $NAME: keep it plugged in.\" with title \"The Crate\"" 2>/dev/null
    # (one start waiting already, not this run's own: no second. The start is the whole run, Main then each kept
    # stick (never this stick alone), so whichever stick queued it, every stick that waited gets its try.)
    OTHER="$(cat "$DIR/.usb-retry" 2>/dev/null)"
    { [ "$OTHER" != "$$" ] && [ "$OTHER" != "$PPID" ] && kill -0 "$OTHER" 2>/dev/null; } || \
      CRATE_AGAIN="$(again_here && printf '%s\t%s' "$USBID" "$DEST")" CRATE_USB_TRY=$((TRIES + 1)) CRATE_USB_UNTIL=$UNTIL python3 -c 'import os, subprocess, sys; env = {k: v for k, v in os.environ.items() if k not in ("CRATE_USB", "CRATE_USB_KEEP", "CRATE_USB_MAIN", "CRATE_USB_ID", "CRATE_USB_ROLE")}; print(subprocess.Popen(["/bin/zsh", "-c", "sleep \"$1\"; exec \"$2\"", "usb.sh", sys.argv[1], sys.argv[2]], env=env, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid)' "$RETRY" "$0" >"$DIR/.usb-retry"
    exit 75 ;;
  *) echo "$(date '+%F %R')  USB \"$NAME\": its backup stopped with a problem (said in dj.log); the copy goes on" >> "$DIR/usb.log" ;;
esac
# A USB that already has things on it is changed only after your OK on the page (usb_ask.py): until then nothing on
# it is touched. An empty one needs no asking, and neither does one The Crate was already copying to before it asked.
same
python3 "$DIR/usb_ask.py" check "$DIR" "$DEST" || {
  tail -1 "$DIR/usb.log" 2>/dev/null | grep -q "waiting for your OK" || \
    echo "$(date '+%F %R')  USB \"$NAME\" already has things on it: waiting for your OK on the page" >> "$DIR/usb.log"
  # (Set it up's send stops here too: its line asks for that OK, starter.py)
  [ -z "$KEEP" ] && [ -f "$DIR/starter.json" ] && [ -f "$DIR/starter.py" ] && python3 "$DIR/starter.py" ok "$DIR" 2>>"$DIR/dj.log"
  exit 0
}
# One copy at a time (a sync, a plugged-in drive and the Copy Now button can all start one). While it runs,
# .usb-copy says how far it is ("pid stage new-tracks", then "keep NAME" for a kept stick's) and .usb-progress lists each file copied: the page shows both.
STATE="$DIR/.usb-copy"
# (a lock held for the whole copy, so two started in the same moment never both copy: the Copy Now press and a
# plugged-in drive, two pages. It goes when this run ends, however it ends.)
BUSY=; : >>"$DIR/.usb-copy.lock" 2>/dev/null
[ -f "$DIR/.usb-copy.lock" ] && zmodload zsh/system 2>/dev/null && { zsystem flock -t 0 -f COPYLOCK "$DIR/.usb-copy.lock" 2>/dev/null || BUSY=1; }
if [ -n "$BUSY" ] || kill -0 "$(cut -d' ' -f1 "$STATE" 2>/dev/null)" 2>/dev/null; then
  # (the sync's last copy, asked while another copy or its full check still runs: kept for later, never lost. That
  # run doesn't eject while it waits, and app.usb_follow runs it as soon as that run is done: .usb-again)
  # (it names the very stick and mount it waits for: another plugged in meanwhile never takes its eject)
  [ -n "$CRATE_FINAL" ] && [ -z "$KEEP" ] && printf '%s\t%s\n' "$USBID" "$DEST" >"$DIR/.usb-again"
  exit 0
fi
# (a kept stick's copy marks itself "keep": the page's copy line, its result and .usb-done are Main's alone)
echo "$$ checking 0${KEEP:+ keep $NAME}" >"$STATE"; : >"$DIR/.usb-progress"
trap 'rm -f "$STATE" "$DIR/.usb-err"' EXIT
# (a rebuild that started between the look above and this copy's mark: it goes first; rebuild.py waits for a copy
# already marked here)
kill -0 "$(cat "$DIR/.rebuilding" 2>/dev/null)" 2>/dev/null && exit 0
ejecting && exit 0  # (an eject that marked itself before this copy did: it goes first)
# A copy while a sync is still getting tracks (not the sync's own last one) never ejects: more tracks are coming, and
# the page copies them over as they arrive. The sync's last copy ejects once, at the end.
MID=""; [ -z "$CRATE_FINAL" ] && kill -0 "$(cat "$DIR/.running" 2>/dev/null)" 2>/dev/null && MID=1
# (the sync's last copy that waited for another: this run is it, so it ejects even with no new tracks left to copy.
# CRATE_AGAIN: app.usb_follow ran it for that, for this stick and mount (again_here); a .usb-again still here: the
# copy it waited for just ended)
AGAIN=""; again_here && AGAIN=1
# (one left for another stick, or this one at another mount: moot, dropped, never this one's eject)
if [ -z "$KEEP" ] && [ -z "$MID" ] && [ -e "$DIR/.usb-again" ]; then
  [ "$(cat "$DIR/.usb-again" 2>/dev/null)" = "$(printf '%s\t%s' "$USBID" "$DEST")" ] && AGAIN=1
  rm -f "$DIR/.usb-again"
fi
[ -n "$KEEP" ] && AGAIN=""
fail() {
  if [ -n "$KEEP" ]; then echo "$(date '+%F %R')  USB \"$NAME\" (kept up to date): copy failed: $1" >> "$DIR/usb.log"
  else echo "$(date '+%F %R')  COPY FAILED to \"$NAME\": $1" >> "$DIR/usb.log"; fi
  [ -z "$VOLUMES" ] && osascript -e "display notification \"Copy to $NAME failed: $1\" with title \"The Crate\"" 2>/dev/null
  exit 1
}
same
[ -w "$DEST" ] || fail "the drive is read-only (locked, or formatted so a Mac can only read it, like NTFS). Use a drive formatted exFAT, FAT32 or Mac."
# The Crate's own folder on the USB: "SoundCloud Sync" at its top, or where you chose on the Library Manager page
# (place.py). A new choice moves that one folder first; the decks' lists follow in dj.py below.
SAID="$(python3 "$DIR/place.py" move "$DEST" 2>&1)"; [ -n "$SAID" ] && echo "$(date '+%F %R')  USB \"$NAME\": $SAID" >> "$DIR/usb.log"
CRATE="$(python3 "$DIR/place.py" where "$DEST" 2>/dev/null)"; [ -n "$CRATE" ] || CRATE="$DEST/SoundCloud Sync"
mkdir -p "$CRATE" 2>"$DIR/.usb-err" || fail "couldn't make The Crate's folder on it ($(tail -1 "$DIR/.usb-err"))."
# FLACs that arrived since the last time become AIFFs first (aiff.py: the same sound, in a file every deck plays), so
# the USB gets the AIFF and never both. Not while a sync is still getting songs: that sync does it at its end.
PY="$HOME/.local/share/crate-dj/python/bin/python3"; [ -x "$PY" ] || PY="$HOME/.local/share/crate-dj/venv/bin/python"
[ -z "$MID" ] && [ -x "$PY" ] && "$PY" "$DIR/aiff.py" auto "$DIR" "$SRC" 2>>"$DIR/dj.log"
# Your lossless songs become 320 MP3s when switched on (mp3.py: the original kept in iCloud Drive), so the USB gets
# the MP3 and never both.
[ -z "$MID" ] && [ -x "$PY" ] && "$PY" "$DIR/mp3.py" auto "$DIR" "$SRC" 2>>"$DIR/dj.log"
# Then a new song's missing cover and details are filled in (details.py: only empty fields, each one undoable), so
# the USB gets the finished file.
[ -z "$MID" ] && [ -x "$PY" ] && "$PY" "$DIR/details.py" auto "$DIR" "$SRC" 2>>"$DIR/dj.log"
# A song whose name has a sign a USB can't hold (: ? * and the like) gets its look-alike on the Mac (usbsafe.py); the
# copy on the USB and the decks' rows follow it (usb_tidy and dj.py below), so every device can open it.
[ -z "$MID" ] && python3 "$DIR/usbsafe.py" names "$DIR" "$SRC" 2>>"$DIR/usb.log"
# Only files that passed the safety check (safety.py) are copied or swapped in. During a sync the check runs at its end.
kill -0 "$(cat "$DIR/.running" 2>/dev/null)" 2>/dev/null || python3 "$DIR/safety.py" check "$DIR" "$SRC" 2>>"$DIR/safety.log"
# Then, inside that folder only: a song you threw back on the page goes to the USB's Trash, and Soulseek songs that
# sat in a folder of their own move in with the rest (so the copy below doesn't put them on it a second time).
same
python3 "$DIR/usb_tidy.py" "$DIR" "$SRC" "$CRATE" >>"$DIR/usb.log" 2>&1
LIST="$DIR/.usb-list"
# "./" first: rsync would read a name starting with # or ; as a comment
cut -f1 "$DIR/safety-ok.tsv" 2>/dev/null | while IFS= read -r p; do [ -f "$SRC/$p" ] && echo "./$p"; done >"$LIST"
# a song you took off the USB on the page (Remove from USB, removed.py) stays off it
python3 "$DIR/removed.py" filter "$DIR" "$SRC" <"$LIST" >"$LIST.new" && mv "$LIST.new" "$LIST"
TOTAL=$(wc -l <"$LIST" | tr -d ' ')
# Only the tracks not on the USB yet are copied, and counted for the notice below. On a USB laid out in folders
# (layout.py: by genre, picked on the Library Manager page) a song already in its folder counts as on it; a new one
# lands in the main folder and dj.py files it right after.
python3 "$DIR/layout.py" missing "$CRATE" <"$LIST" >"$LIST.new" && mv "$LIST.new" "$LIST"
# A song The Crate copied here before that is gone now was taken off by hand in Finder (or moved or renamed: then
# its record follows it): it is not copied back (usbcopy.py, usb-copied.json, per USB).
python3 "$DIR/usbcopy.py" keep "$DIR" "$SRC" "$CRATE" <"$LIST" >"$LIST.new" && mv "$LIST.new" "$LIST"
NEW=$(wc -l <"$LIST" | tr -d ' ')
echo "$$ copying $NEW${KEEP:+ keep $NAME}" >"$STATE"
same
rm -f "$CRATE/To Buy.txt"  # The Crate's own list, put there by older versions: not music
if rsync -a --ignore-existing --out-format='%n' --files-from="$LIST" "$SRC/" "$CRATE/" \
     >"$DIR/.usb-progress" 2>"$DIR/.usb-err"; then
  if [ -n "$KEEP" ]; then  # (Main's copy result and "new tracks wait for it" are Main's alone: app.usb_result)
    echo "$(date '+%F %R')  USB \"$NAME\" (kept up to date): $NEW new copied, $TOTAL on it" >> "$DIR/usb.log"
  else
    echo "$(date '+%F %R')  copied to \"$NAME\" ($NEW new, $TOTAL on it${MID:+, sync still running})" >> "$DIR/usb.log"
  fi
  python3 "$DIR/usbcopy.py" note "$DIR" "$SRC" "$CRATE" <"$DIR/.usb-progress" 2>>"$DIR/usb.log"  # what The Crate put there
  [ -z "$KEEP" ] && touch "$DIR/.usb-done"
  [ -z "$KEEP" ] && [ -n "$MID" ] && [ "$NEW" -gt 0 ] && touch "$DIR/.usb-mid"  # tracks went on mid-sync: the last copy ejects
  # The decks' libraries (dj.py): the tracks now on the USB join its Engine DJ library, and rekordbox on this Mac
  # catches up. Before any eject, and not back until it's written. A sync does the listening itself, at its end.
  # (75: another run held the libraries past its whole wait, said in dj.log: no eject under that run, and the deck
  # run starts by itself as that run lets go: decklock.hand_off. Any other stop is said here and the eject goes on.)
  HELD="" DJ=0
  [ -z "$MID" ] && { VOLUMES="${VOLUMES:-/Volumes}" CRATE_NO_HEALTH=1 python3 "$DIR/dj.py" "$DIR" "$SRC" --wait 2>>"$DIR/dj.log"; DJ=$?; }
  # (dj.py itself says the changes waiting for your main USB are on it, only once every writer got there:
  # autodecks.result; here a USB notes when it was last used)
  [ -z "$MID" ] && [ "$DJ" = 0 ] && python3 "$DIR/usbroles.py" touch "$DIR" "$DEST" 2>>"$DIR/dj.log"
  if [ "$DJ" = 75 ]; then
    HELD=1
    echo "$(date '+%F %R')  USB \"$NAME\": its decks' libraries update once another run lets go of them; not ejected" >> "$DIR/usb.log"
  elif [ "$DJ" != 0 ]; then
    echo "$(date '+%F %R')  USB \"$NAME\": its decks' libraries update stopped with a problem (exit $DJ, said in dj.log)" >> "$DIR/usb.log"
  fi
  # Then the full check, on every plug-in, with no one asking (health.py): every song plays through and matches
  # the Mac's copy, has its waveform, grid and cues, and the lists are right in rekordbox, Engine DJ and Serato. A
  # damaged USB copy of the very recording the Mac has is swapped for it by itself (selfcheck.py); the rest is
  # listed on the page, each with its one button. It waits for a check already going, within the hour (UNTIL).
  # --full: every file on the USB read afresh, never a kept result (flash goes bad under the same size and time).
  if [ -z "$MID" ] && [ -z "$HELD" ] && [ -z "$KEEP" ] && [ -x "$PY" ]; then
    echo "$$ checking-usb $TOTAL" >"$STATE"
    HW=$((UNTIL - $(date +%s))); [ "$HW" -lt 60 ] && HW=60
    VOLUMES="${VOLUMES:-/Volumes}" "$PY" "$DIR/health.py" "$DIR" "$SRC" --wait "$HW" --full >/dev/null 2>>"$DIR/dj.log"; HC=$?
    if [ "$HC" = 75 ]; then  # (another check held it past the whole wait: no eject under it)
      HELD=1
      echo "$(date '+%F %R')  USB \"$NAME\": its check waits for another one still going; not ejected" >> "$DIR/usb.log"
    elif [ "$HC" != 0 ]; then
      echo "$(date '+%F %R')  USB \"$NAME\": its check stopped with a problem (said in dj.log)" >> "$DIR/usb.log"
    fi
  fi
  # The USB's own lossless songs (outside The Crate's folder) become 320 MP3s too, in the background, with their
  # playlists, cues and analysis kept (usb_mp3.py: each original kept in iCloud Drive before it leaves the USB). Only
  # while "Keep MP3 copies" is on and the USB stays in after the copy.
  # (the deck update and check above can take long: that very stick still, checked again first, and by usb_mp3.py
  # itself after every wait)
  [ -z "$MID" ] && [ -z "$KEEP" ] && [ -z "$VOLUMES" ] && [ ! -e "$DIR/usb-eject.txt" ] && [ -x "$PY" ] && grep -q '"on": true' "$DIR/mp3.json" 2>/dev/null \
    && same && "$PY" "$DIR/usb_mp3.py" start "$DIR" "$DEST" 2>>"$DIR/dj.log"
  # The 4 KB "._" file macOS writes beside each file on a USB that isn't Mac-formatted: decks and phone apps show
  # them as broken tracks, so they're taken off The Crate's folder (usbsafe.py; only those files, nothing else).
  same
  python3 "$DIR/usbsafe.py" clean "$CRATE" 2>>"$DIR/usb.log"
else
  cat "$DIR/.usb-err" >> "$DIR/usb.log"
  [ -d "$DEST" ] || fail "it was unplugged before the copy finished. Plug it back in; it carries on."
  grep -q -i 'no space' "$DIR/.usb-err" && fail "the USB is full. Free up space on it, then Copy Now."
  grep -q -i 'read-only' "$DIR/.usb-err" && fail "the drive is read-only. Use a drive formatted exFAT, FAT32 or Mac."
  fail "$(grep -v '^rsync error' "$DIR/.usb-err" | tail -1 | sed 's/^rsync: //')"
fi
# New tracks landed: say so, and eject the USB only if "Eject" is ticked on the page (off unless chosen).
if [ -n "$MID" ]; then
  [ "$NEW" -gt 0 ] && [ -z "$VOLUMES" ] && osascript -e "display notification \"$NEW new on $NAME so far. Still syncing: keep it plugged in.\" with title \"The Crate\"" 2>/dev/null
elif { [ "$NEW" -gt 0 ] || [ -e "$DIR/.usb-mid" ] || [ -n "$HELD" ] || [ -n "$AGAIN" ]; } && [ -z "$VOLUMES" ]; then
  [ -z "$KEEP" ] && rm -f "$DIR/.usb-mid"
  [ "$NEW" = 0 ] && MSG="All $TOTAL tracks on $NAME." || { [ "$NEW" = 1 ] && MSG="1 new track on $NAME." || MSG="$NEW new tracks on $NAME."; }
  if [ -n "$HELD" ]; then  # (not done yet: no eject and not the done sound)
    osascript -e "display notification \"$MSG Its decks' libraries are still updating: keep it plugged in.\" with title \"The Crate\"" 2>/dev/null
    exit 0
  fi
  if [ -e "$DIR/usb-eject.txt" ] && { [ -n "$KEEP" ] || [ ! -e "$DIR/.usb-again" ]; }; then  # (a copy waits: .usb-again)
    sync; diskutil eject "$DEST" >/dev/null 2>&1 && { MSG="$MSG Safe to unplug."; echo "$(date '+%F %R')  $([ -n "$KEEP" ] && echo "USB \"$NAME\" (kept up to date): ejected" || echo "ejected \"$NAME\"")" >> "$DIR/usb.log"; }  # (a kept one's own line: app.usb_result reads Main's alone)
  fi
  osascript -e "display notification \"$MSG\" with title \"The Crate\" sound name \"Glass\"" 2>/dev/null
fi
exit 0
