#!/bin/zsh
# Last fallback, run by sync.sh after the artist downloads: every track still to get is searched on Soulseek
# with sockseek; only lossless or 320 kbps MP3 is taken, and it lands in the music folder with everything else.
# sockseek only downloads; your music is shared by The Crate itself while it's open (slskshare.py), which pauses
# for this run: Soulseek allows one sign-in per name. When the artist's own file arrives later, the Soulseek copy
# on the Mac is removed (usb.sh never deletes, so the USB keeps what it already has).
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# A paid edition of the Mac app (later) never downloads from SoundCloud or Soulseek (edition.json, see edition.py).
[ -e "${0:A:h}/edition.json" ] && ! grep -Eq '"downloads"[[:space:]]*:[[:space:]]*true' "${0:A:h}/edition.json" && exit 0
# A background job on a Mac may only have 256 files open at once (launchctl limit maxfiles): sockseek's searches
# and downloads go past that, and it stopped with "Too many open files" before every song was looked for.
ulimit -n 8192 2>/dev/null || ulimit -n 4096 2>/dev/null
DIR="${0:A:h}"
SLSK="${SLSK:-$HOME/Music/SoundCloud Sync}"   # the music folder itself; overridable for tests
SOCKSEEK="${SOCKSEEK:-$HOME/.local/bin/sockseek}"
SERVICE=soundcloud-sync-soulseek   # Keychain item made by soulseek-login.sh
LOG="$DIR/soulseek.log"
say() { echo "$(date '+%F %R')  $1" | tee -a "$LOG"; }
# The page's note that a file was thrown back and its track wants looking for (soulseek-now.sh): this run does that.
# One thrown back while this run is going leaves the note again, and the page starts another run after this one.
# A "Search now" run (SLSK_ONLY, soulseek-now.sh) is for one song: the note stays for the run after it.
[ -z "$SLSK_ONLY" ] && rm -f "$DIR/.soulseek-again"

[ -x "$SOCKSEEK" ] || { say "Soulseek skipped: sockseek isn't installed (run install.sh)"; exit 0; }
# One sign-in per name: sharing (slskd, run by The Crate while it's open) stops while this run is signed in, and
# starts again once it ends. Taken before the sign-in is read, so a sign-in being changed meanwhile is read whole.
# (.soulseek-busy: taken once a sign-in check signed in as the same name has ended, removed only if this run took it)
python3 "$DIR/slskshare.py" claim "$DIR" $$ 180 || { say "Soulseek skipped: a Soulseek sign-in check is running; the next sync tries again"; exit 0; }
trap 'python3 "$DIR/slskshare.py" unclaim "$DIR" $$ 2>/dev/null' EXIT
SUSER="$(security find-generic-password -s "$SERVICE" 2>/dev/null | sed -n 's/^ *"acct"<blob>="\(.*\)"$/\1/p')"
SPASS="$(security find-generic-password -s "$SERVICE" -w 2>/dev/null)"
[ -z "$SUSER" ] || [ -z "$SPASS" ] && { say "Soulseek skipped: not set up yet (run soulseek-login.sh)"; exit 0; }
case "$SUSER$SPASS" in *'"'*|*'\'*|*$'\n'*|*$'\r'*|*$'\t'*)  # (its settings file holds the sign-in on one line)
  say "Soulseek skipped: the saved sign-in has a quote or line break (run soulseek-login.sh again)"; exit 0;; esac

mkdir -p "$SLSK"
# The counts sharing last had are told to the server meanwhile (--shared-files), so people who only serve those who
# share still serve you.
SHARED=(${=$(python3 "$DIR/slskshare.py" counts "$DIR" 2>/dev/null)})
SHARE_ARGS=(); [ ${#SHARED} -eq 2 ] && SHARE_ARGS=(--shared-files "${SHARED[1]}" --shared-folders "${SHARED[2]}")
# Waits until slskd has ended (up to 30 s, then ends it): see slskshare.pause.
python3 "$DIR/slskshare.py" pause "$DIR" $$ 2>/dev/null
# The safety check first: a file a stopped run left behind is checked before soulseek.py counts it as got.
prep() { python3 "$DIR/safety.py" check "$DIR" "$SLSK" 2>>"$DIR/safety.log"; python3 "$DIR/soulseek.py" prepare "$DIR" "$SLSK" >>"$LOG" 2>&1 || { say "Soulseek FAILED: could not read the to-get list"; exit 1; }; }
# Each track is also searched in looser ways (--desperate: the artist or the title alone, then filtered;
# --artist-maybe-wrong: once without the artist, as a SoundCloud uploader isn't always the artist). The quality, title and length checks
# below still decide what is taken, so a looser search only finds more, never a worse or wrong file. sockseek's own
# limit on searches per minute still holds (more searches per track just take longer).
# Highest quality only. Pass 1: lossless only. Pass 2, for what pass 1 didn't find: MP3 at a confirmed 320 kbps
# (--strict-conditions drops files whose bitrate the peer doesn't report). Nothing lower is ever taken.
# Same version only: the file must be within 5 seconds of the SoundCloud track's length (an extended mix is not
# the radio edit), unless the SoundCloud upload is itself a clip or edit (soulseek.py leaves its length out).
# That is asked of sockseek here and checked on the file itself afterwards (soulseek.py record).
# Only these settings count: a private one-run config file holds the sign-in (a password on the command line
# would show in the list of running programs). --no-skip-existing: soulseek.py's list (soulseek.tsv: got once,
# never again) alone decides what to search.
CONF="$(mktemp "$DIR/.sockseek-XXXXXX")" || { say "Soulseek FAILED: could not write its settings"; exit 1; }
trap 'rm -f "$CONF" "$DIR/.soulseek-pass"; python3 "$DIR/slskshare.py" unclaim "$DIR" $$ 2>/dev/null' EXIT
printf 'username = %s\npassword = %s\n' "$SUSER" "$SPASS" >"$CONF"
# A sync's Soulseek turn ends after SLSK_HOURS (3 to start): a long list (a Liked Songs batch) otherwise held the
# rekordbox update, the USB copy and the next sync back for a day. What it didn't reach waits for the next sync;
# playlist songs are first on the list, so only Liked Songs ever wait. The lossless pass has the first two thirds
# of it and the 320 MP3 pass always gets the rest, so a song only out there as MP3 is never stuck behind a long
# lossless search. A track both passes searched and found nothing for waits its days (soulseek.py missed), so the
# next sync goes on further down the list instead of searching the same first songs again.
START=$(date +%s); HOURS=${SLSK_HOURS:-3}
END=$(( START + HOURS * 3600 ))
TIMEUP="$DIR/.soulseek-timeup"
# Never faster than sockseek's own limit, 34 searches every 220 seconds (its guidance: Soulseek's server bars a name
# that searches faster, for about 30 minutes). Each sockseek counts only its own searches, so the next pass or run
# waits until the last one's searches are 220 seconds old. (SLSK_WINDOW: tests.)
WINDOW=${SLSK_WINDOW:-220}
SEARCHED="$DIR/.soulseek-searched"
# How long a download may stand still before the next person is tried. sockseek's own 30 seconds is less than the
# line at many people's computers, so a song only one person has was given up on while it stood in that line. A
# search asked for by name (SLSK_ONLY: a few songs, someone is waiting for them) stands in line for half an hour under
# the song's own name (5 minutes weren't enough on Dec 24, and leaving can cost the place in the line) and 5 minutes
# under its other spellings, mostly the same people's files; a sync, with hundreds of songs, keeps the 30 seconds.
stale() { [ -z "$SLSK_ONLY" ] || echo --max-stale-time $(( $1 == 2 ? 300000 : 1800000 )); }
# One song at a time (--concurrent-jobs 1), so nobody is ever asked for more than one file at once. With several
# songs going together, two people who had six of them between them were asked for all six, each under up to seven
# spellings, in the same moment: they turned them down ("Too many files") and none came (Dec 23).
# One turn's searches; returns sockseek's own exit status.
search() {
  local before=$(grep -c 'SongJob: searching:' "$DIR/soulseek-pass.log" 2>/dev/null)
  # Never the same wrong file twice: the people whose file you threw back aren't asked again, and the ones whose
  # file the check threw back come last (soulseek-wrong.tsv, kept by soulseek.py).
  local BAN=(${(f)"$(python3 "$DIR/soulseek.py" banned "$DIR" "$SLSK" 2>>"$LOG")"})
  local STALE=($(stale $turn))  # (get's turn)
  "$SOCKSEEK" "$DIR/soulseek-turn.csv" --input-type csv --config "$CONF" \
    -o "$SLSK" --index-path "$SLSK/.index.sldl" --name-format '{sartist( - )stitle|slsk-filename}' \
    --strict-title --length-tol 5 "${LOOSE[@]}" --no-skip-existing --no-progress "${BAN[@]}" \
    --searches-per-time 34 --searches-renew-time "$WINDOW" --concurrent-searches 2 --concurrent-jobs 1 "${SHARE_ARGS[@]}" "${STALE[@]}" \
    "$@" >>"$DIR/soulseek-pass.log" 2>&1 &
  local pid=$!
  # Searches are noted as they happen (a run stopped or killed midway still made them), not only when it ends.
  ( n=$before
    while kill -0 $pid 2>/dev/null; do
      (( $(date +%s) >= TURN_END )) && { touch "$TIMEUP"; kill -TERM $pid; break; }
      m=$(grep -c 'SongJob: searching:' "$DIR/soulseek-pass.log" 2>/dev/null)
      (( ${m:-0} > n )) && { n=$m; date +%s >"$SEARCHED"; }
      sleep ${SLSK_TICK:-5}  # (SLSK_TICK: tests)
    done ) >/dev/null 2>&1 &
  local watch=$!
  wait $pid
  local rc=$?
  kill $watch 2>/dev/null
  echo "(this turn is over)" >>"$DIR/soulseek-pass.log"  # (what it was still on, it left: soulseek.py progress)
  (( $(grep -c 'SongJob: searching:' "$DIR/soulseek-pass.log") > before )) && date +%s >"$SEARCHED"
  return $rc
}
# Each pass goes in turns (soulseek.py turn): every song under its own name; then one other way to write it, only for
# songs still missing, again and again until no way is left, so a song already got is never fetched again under its
# next spelling; then, with any time left, the songs the first turn didn't come to (or was stopped in the middle of).
# When there are other ways still to try (soulseek.py ways: not ones an earlier sync searched), the first turn stops at
# two thirds of the pass's time (TURN_END), not counting the wait before the second one's searches (WINDOW): a long
# list otherwise used it all, the first songs never had their other ways tried, so none was ever done with and every
# sync began with the same songs.
get() {
  rm -f "$TIMEUP"
  # Its searches first, and whose each is: a pass run again after a crash may give a name to another song, and
  # soulseek-run.log keeps both tries (soulseek.py lines_of).
  sed 's/^/(searched) /' "$DIR/soulseek-searched.tsv" >"$DIR/soulseek-pass.log" 2>/dev/null
  local rc=0 back=0 turn=0 rows=0 ways said from bad="" cut="" crashed=""
  local made=34  # searches since the last wait, at most (before this pass: not known, so as many as can be)
  while (( turn < 3 )); do
    (( turn == 2 && rows > 0 )) || turn=$(( turn + 1 ))
    rows="$(python3 "$DIR/soulseek.py" turn "$DIR" "$SLSK" $turn 2>>"$LOG")" || { bad=", see soulseek-run.log"; break; }
    (( ${rows:-0} > 0 )) || continue
    local left=$(( $(cat "$SEARCHED" 2>/dev/null || echo 0) + WINDOW - $(date +%s) ))
    (( left > 0 && left <= WINDOW )) || made=0
    # (one song is at most five searches, its looser ones counted: a few songs' next spelling needn't wait)
    if (( made > 0 && made + rows * 5 > 34 )); then
      (( turn > 1 && $(date +%s) + left >= UNTIL )) && { touch "$TIMEUP"; break; }
      # (the page shows the wait: "Waiting to search… (Soulseek limit)", searchname.status)
      echo $(( $(date +%s) + left )) >"$DIR/.soulseek-waiting"; sleep $left; rm -f "$DIR/.soulseek-waiting"
      # (a song that came in some other way during the wait, a download picked up, isn't searched for any more)
      rows="$(python3 "$DIR/soulseek.py" turn "$DIR" "$SLSK" $turn 2>>"$LOG")" || { bad=", see soulseek-run.log"; break; }
      (( ${rows:-0} > 0 )) || continue
      made=0
    fi
    made=$(( made + rows * 5 ))
    TURN_END=$UNTIL
    local room=$(( UNTIL - $(date +%s) - WINDOW ))
    (( turn == 1 && room > 0 )) && ways="$(python3 "$DIR/soulseek.py" ways "$DIR" "$SLSK" 2>>"$LOG")" &&
      (( ${ways:-0} > 0 )) && TURN_END=$(( $(date +%s) + room * 2 / 3 ))
    from=$(wc -l <"$DIR/soulseek-pass.log")
    # What is searched is written down first: a file counts only for a search that was made (soulseek.py record).
    tail -n +2 "$DIR/soulseek-turn.csv" >>"$DIR/soulseek-started.csv" || { bad=" (couldn't note its searches)"; break; }
    search "$@"
    rc=$?
    # Before anything counts as got: a file that isn't real audio (or that the virus scan flags) goes to Quarantine.
    python3 "$DIR/safety.py" check "$DIR" "$SLSK" 2>>"$DIR/safety.log"
    # Then each file is looked at itself (its real length, the song named inside it): sockseek's own title and
    # length checks only see what the other person's computer says about a file. One that isn't the playlist's song
    # is thrown back (to the Trash) and its track stays on the list.
    said="$(python3 "$DIR/soulseek.py" record "$DIR" "$SLSK" turn 2>&1)" || bad=" (couldn't check what came in, see soulseek.log)"
    [ -n "$said" ] && print -r -- "$said" >>"$LOG"
    back=$(( back + $(print -r -- "$said" | grep -c '^thrown back') ))
    [ -n "$bad" ] && break
    if [ -e "$TIMEUP" ]; then
      (( $(date +%s) < UNTIL )) || break
      rm -f "$TIMEUP"; cut=1  # only the first turn's share is used up
    elif (( rc > 128 )) || tail -n +$(( from + 1 )) "$DIR/soulseek-pass.log" | grep -q -i -E "$CRASHED"; then
      crashed=1; break
    elif ! tail -n +$(( from + 1 )) "$DIR/soulseek-pass.log" | grep -q 'Job List: '; then
      bad=", see soulseek-run.log"; break  # (it never began: whatever the other turn did, this pass isn't whole)
    fi
  done
  cat "$DIR/soulseek-pass.log" >>"$DIR/soulseek-run.log"
  # Songs, not searches: one song's other ways to write it are no more songs, found or not (soulseek.py tally).
  local songs=($(python3 "$DIR/soulseek.py" tally "$DIR" "$SLSK" 2>>"$LOG"))
  local got=${songs[1]:-0} n=${songs[2]:-0}
  local late="stopped at its time limit after getting $got of $n; the rest are looked for next sync"
  if [ -n "$bad" ]; then
    echo "FAILED$bad"
  elif [ -e "$TIMEUP" ]; then
    echo "$late"
  elif [ -n "$crashed" ]; then
    echo "FAILED (sockseek crashed after getting $got of $n), see soulseek-run.log"
  elif [ -n "$cut" ]; then
    echo "$late"
  else
    echo "got $got of $n$( [ "$back" -gt 0 ] && echo " ($back thrown back: not the playlist's song)")"
  fi
}
rows() { echo $(( $(wc -l < "$DIR/soulseek.csv") - 1 )); }
LOOSE=(--desperate --artist-maybe-wrong)
# How a sockseek that stopped by itself says so. Out of memory (or no room for one more thread) is one bare line
# with no "Unhandled exception"; a crash that says nothing is seen by its exit status (over 128: killed by a signal).
CRASHED='unhandled exception|unhandled cli error|^out of memory'
pass() {
  # A pass that crashed is run once more with only the exact searches: a one-word title searched alone ("Sugar")
  # can bring back more results than sockseek can hold, and it then stops with nothing after that track searched.
  local r="$(get "$@")"
  case "$r" in "FAILED (sockseek crashed"*)
    prep
    [ "$(rows)" -gt 0 ] || { echo "$r"; return; }
    LOOSE=()
    local again="$(get "$@")"
    case "$again" in FAILED*) echo "$r; again with exact searches only: $again" ;; *) echo "$again (exact searches only: the looser ones crashed sockseek)" ;; esac ;;
  *) echo "$r" ;;
  esac
}
: >"$DIR/soulseek-run.log"
prep
# Downloads (Options on the Library Manager page, dj-settings.json "fast"): Best, the start, looks for lossless
# first (made into a true 320 here when 320 MP3s are on); Fast takes 320 MP3s only, with the whole time for them.
FAST=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("fast") is True)' "$DIR/dj-settings.json" 2>/dev/null)
[ "$SLSK_FAST" ] && FAST=$SLSK_FAST  # (tests)
if [ "$(rows)" -gt 0 ]; then
  LOGS=(); RESULT=""
  if [ "$FAST" != True ]; then
    UNTIL=$(( START + HOURS * 2400 ))
    echo lossless >"$DIR/.soulseek-pass"  # the pass going now, for the page (searchname.status)
    RESULT="lossless pass: $(pass --format flac,wav,aiff,aif,alac --pref-format flac,wav,aiff,aif)"
    cp "$DIR/soulseek-run.log" "$DIR/soulseek-lossless.log"
    cp "$DIR/soulseek-searched.tsv" "$DIR/soulseek-lossless.tsv"  # what it searched: the MP3 pass writes its own
    LOGS=(soulseek-lossless.log)
    prep
  fi
  if [ "$(rows)" -gt 0 ]; then
    UNTIL=$END
    echo mp3 >"$DIR/.soulseek-pass"
    RESULT="${RESULT:+$RESULT; }320 MP3 pass: $(pass --format mp3 --min-bitrate 320 --strict-conditions)"
  fi
  # Tracks no pass found at all are searched again after a wait (soulseek.py: 1, 2, 4, then 7 days). Only tracks
  # every pass searched count (a pass stopped by the time limit didn't reach them all), and none after a crash.
  case "$RESULT" in *FAILED*) ;; *) python3 "$DIR/soulseek.py" missed "$DIR" "$SLSK" "${LOGS[@]}" "soulseek-pass.log" >>"$LOG" 2>&1 ;; esac
  # How Soulseek treated this account: people who turned the downloads away, a sign-in refused or not answered
  # (slskshare.py keeps it in soulseek-account.json; the page shows it). A first sign-in that timed out but got in
  # on its own retry is no problem.
  python3 "$DIR/slskshare.py" record "$DIR" soulseek-run.log >>"$LOG" 2>/dev/null
  say "Soulseek: ${RESULT}"
  # Only a crash that the second try didn't get past is a problem here; a peer that doesn't answer is normal (the
  # next one is tried).
  case "$RESULT" in *FAILED*) grep -q -i -E "$CRASHED" "$DIR/soulseek-run.log" &&
    say "Soulseek PROBLEM, see soulseek-run.log: $(grep -i -E "$CRASHED" "$DIR/soulseek-run.log" | tail -1)" ;; esac
else
  say "Soulseek: nothing new to look for"
fi
