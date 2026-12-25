#!/bin/zsh
# Started by the page when a Soulseek file is thrown back ("Wrong or bad file"): Soulseek is asked for another copy
# right away instead of at the next sync. Only the Soulseek step and what follows it in sync.sh; SoundCloud isn't
# read again. One at a time with a sync (.running): the page starts this once a running sync or search is done.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
# A paid edition of the Mac app (later) never downloads from SoundCloud or Soulseek (edition.json, see edition.py).
[ -e "${0:A:h}/edition.json" ] && ! grep -Eq '"downloads"[[:space:]]*:[[:space:]]*true' "${0:A:h}/edition.json" && exit 0
DIR="${0:A:h}"
OUT="$HOME/Music/SoundCloud Sync"
kill -0 "$(cat "$DIR/.running" 2>/dev/null)" 2>/dev/null && exit 0
# (a run that stops early still ends its songs' Search now: their rows say how it went)
echo $$ >"$DIR/.running"; trap 'python3 "$DIR/searchname.py" ended "$DIR" 2>/dev/null; rm -f "$DIR/.running" "$DIR/.soulseek-only.now" "$DIR/.soulseek-waiting"' EXIT
# "Search with a different name" (searchname.py): the songs asked for are searched alone, every way, first; a
# thrown-back file's search (.soulseek-again) runs after. An empty queue (its write failed: a full disk) is removed,
# and with no thrown-back file either nothing was asked: no search of every song.
if python3 "$DIR/searchname.py" take "$DIR" 2>/dev/null; then
  export SLSK_ONLY="$DIR/.soulseek-only.now"
elif [ ! -e "$DIR/.soulseek-again" ]; then
  exit 0
fi
# (what a run that stopped early had in it is kept for soulseek.py prepare: a song it got still counts)
cat "$DIR/soulseek-pass.log" >>"$DIR/soulseek-before.log" 2>/dev/null
: >"$DIR/soulseek-pass.log"  # from here the page shows it as looking on Soulseek
"$DIR/soulseek.sh"
python3 "$DIR/searchname.py" ended "$DIR" 2>/dev/null  # each song's result shows for an hour from now
rm -f "$DIR/.soulseek-only.now"  # its row shows the result now, not after the decks and USB below
awk -F'\t' '{ print $1 "  " ($3 != "" ? "FREE: " $3 : $2) }' "$DIR/to-buy.tsv" > "$OUT/To Buy.txt"
python3 "$DIR/safety.py" check "$DIR" "$OUT" 2>>"$DIR/safety.log"
python3 "$DIR/dj.py" "$DIR" "$OUT" --wait 2>>"$DIR/dj.log"
"$DIR/usb.sh"  # onto the USB if it's plugged in; never ejects (that is the sync's own last copy)
