#!/bin/zsh
# Sets up the three background jobs on this Mac: the page (always on), the nightly sync, and the
# copy-to-USB that fires whenever a drive is plugged in. Safe to run again.
# Friends start with get.sh, piped from main (the cloud's /get page copies this line; the same line again updates):
#   curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh
# get.sh has no comments, so its notes are here. Its text pasted into Terminal must work too, and a bracketed paste
# reads every line before any setopt runs, so a # there is a command; nor !, apostrophes, exit or a password. It is one
# function called on its last line, so a download cut off part way runs nothing. It waits for Apple's command line
# tools by itself, a check every 10 s: up to 3 hours while Apple's install window is up (a slow download), 45 minutes
# when none shows, and stops once that window closes without them (Not Now, Cancel). Then it runs this, CRATE_OPEN=1.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
DIR="${0:A:h}"
AGENTS="$HOME/Library/LaunchAgents"
# yt-dlp (the SoundCloud downloader): the copy already on this Mac, else the official Mac build, checksum checked
# (ytdlp.sh). No Homebrew needed. sync.sh keeps it current every week.
zsh "$DIR/ytdlp.sh"
# sockseek, the Soulseek downloader (sockseek.sh: pinned release, checksum checked; sync.sh retries it if missing).
zsh "$DIR/sockseek.sh"
# slskd, what shares your music folder on Soulseek while The Crate is open (soulseek-share.sh: pinned, checksum checked).
zsh "$DIR/soulseek-share.sh"
# ClamAV, the free virus scanner the safety check (safety.py) uses: Homebrew's copy when this Mac has one, else
# Cisco's own signed package, unpacked into the home folder (clamav.sh; no Homebrew or password needed).
# Without it the check still blocks anything that isn't real audio; the app's Get started list offers it again.
if command -v brew >/dev/null && brew list clamav >/dev/null 2>&1; then
  CONF="$(brew --prefix)/etc/clamav"
  if [ -f "$CONF/freshclam.conf.sample" ] && [ ! -f "$CONF/freshclam.conf" ]; then
    sed 's/^Example/#Example/' "$CONF/freshclam.conf.sample" > "$CONF/freshclam.conf"
  fi
fi
zsh "$DIR/clamav.sh"
# The DJ library's analyser (dj-setup.sh: its own Python with tempo, key and rekordbox support, pinned and checked).
# Without it songs still reach the decks, which analyse them on load; every sync tries it again.
zsh "$DIR/dj-setup.sh"
# The MP3 switch's tools (mp3tools.py: ffmpeg and LAME, pinned and checked), when it is on; a no-op once they're here.
grep -q '"on": true' "$DIR/mp3.json" 2>/dev/null && python3 "$DIR/mp3tools.py" setup "$DIR"
chmod +x "$DIR"/*.sh
mkdir -p "$AGENTS" "$HOME/Music/SoundCloud Sync"

# Crate Helper (crate-helper.c): the three jobs start through it, so one Full Disk Access switch for it
# (System Settings > Privacy & Security > Full Disk Access) lets yt-dlp read the SoundCloud sign-in already in
# Chrome or Safari, which macOS otherwise blocks. Rebuilt only when its source changes: to macOS a rebuilt
# helper is a new program, and the switch would have to be turned on again.
APPDIR="$DIR/Crate Helper.app"
HELPER="$APPDIR/Contents/MacOS/crate-helper"
SRC_SHA="$(shasum -a 256 "$DIR/crate-helper.c" | cut -d' ' -f1)"
if [ ! -x "$HELPER" ] || [ "$(cat "$DIR/.crate-helper.sha" 2>/dev/null)" != "$SRC_SHA" ]; then
  mkdir -p "$APPDIR/Contents/MacOS"
  cat > "$APPDIR/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>com.thecrate.helper</string>
<key>CFBundleName</key><string>Crate Helper</string>
<key>CFBundleExecutable</key><string>crate-helper</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0</string>
<key>LSBackgroundOnly</key><true/>
</dict></plist>
EOF
  NEW_HELPER=1
  if clang -O2 -Wall -o "$HELPER" "$DIR/crate-helper.c" &&
     codesign --force --sign - --identifier com.thecrate.helper "$APPDIR"; then
    echo "$SRC_SHA" > "$DIR/.crate-helper.sha"
    echo "Crate Helper built."  # (its one switch, Full Disk Access, the page guides: One switch left)
  else
    echo "Crate Helper build FAILED (needs the Xcode command line tools); the jobs start without it"
    rm -f "$HELPER"
  fi
fi
# The program a job runs: through the helper when it's there, else directly.
run() { if [ -x "$HELPER" ]; then echo "<string>$HELPER</string><string>$1</string>"; else echo "$2"; fi; }

# Jobs from before the rename: stop and remove them so nothing runs twice.
for old in com.michael.soundcloud-sync.app com.michael.soundcloud-sync com.michael.soundcloud-sync.usb; do
  launchctl bootout "gui/$(id -u)/$old" 2>/dev/null; rm -f "$AGENTS/$old.plist"
done
PY="$(for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do [ -x "$p" ] && echo "$p" && break; done)"

# Re-running the install (an update) never stops work halfway. Reloading a job stops what it's running, so a job
# busy right now (a nightly sync, a copy to the USB) keeps going with everything it has done so far; its new settings
# are saved and the page loads them once it's finished (.reload-<job>). A sync started from the page runs on its own
# and isn't touched at all. Every track already got stays got: the sync picks up where it was.
sync_busy() { kill -0 "$(cat "$DIR/.running" 2>/dev/null)" 2>/dev/null; }
usb_busy() { kill -0 "$(cut -d' ' -f1 "$DIR/.usb-copy" 2>/dev/null)" 2>/dev/null; }
job() { # label, body, busy check
  local p="$AGENTS/$1.plist"
  cat > "$p.tmp" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>$1</string>
$2
<key>StandardOutPath</key><string>$DIR/launchd.log</string>
<key>StandardErrorPath</key><string>$DIR/launchd.log</string>
</dict></plist>
EOF
  mv -f "$p.tmp" "$p"
  if [ -n "$3" ] && $3; then
    touch "$DIR/.reload-$1"
    echo "$4"
    return
  fi
  rm -f "$DIR/.reload-$1"
  launchctl bootout "gui/$(id -u)/$1" 2>/dev/null
  launchctl bootstrap "gui/$(id -u)" "$p"
}

job com.thecrate.app "<key>ProgramArguments</key><array>$(run app "<string>$PY</string><string>$DIR/app.py</string>")</array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>"
# The daily auto sync, at the time picked on the page (sync-time.txt, 24-hour), else 3:10am.
T="$(cat "$DIR/sync-time.txt" 2>/dev/null)"
case "$T" in [01][0-9]:[0-5][0-9]|2[0-3]:[0-5][0-9]) ;; *) T=03:10 ;; esac
job com.thecrate.sync "<key>ProgramArguments</key><array>$(run sync "<string>$DIR/sync.sh</string>")</array>
<key>StartCalendarInterval</key><dict><key>Hour</key><integer>$((10#${T%%:*}))</integer><key>Minute</key><integer>$((10#${T##*:}))</integer></dict>" sync_busy \
  "A sync is running: it keeps going, with everything it got so far kept. The update finishes by itself when it's done."
job com.thecrate.usb "<key>ProgramArguments</key><array>$(run usb "<string>$DIR/usb.sh</string>")</array>
<key>StartOnMount</key><true/>" usb_busy "A copy to the USB is running: it finishes first."

# "The Crate" in Applications (and Launchpad): opens the page. A friend's first install (the line pasted, CRATE_OPEN)
# also puts it in the Dock, once: never twice, never on a background update (no Dock restart with no one there, maybe
# mid-gig), and never back after it was taken out. .in-dock, written by every run, marks it decided.
APP="$HOME/Applications/The Crate.app"
if [ ! -d "$APP" ] && mkdir -p "$HOME/Applications" && osacompile -o "$APP" -e 'open location "http://localhost:4780"'; then
  IS="$(mktemp -d)/crate.iconset"; mkdir -p "$IS"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$DIR/icon.png" --out "$IS/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$DIR/icon.png" --out "$IS/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$IS" -o "$APP/Contents/Resources/applet.icns" && touch "$APP"
  rm -rf "${IS:h}"
  if [ -n "$CRATE_OPEN" ] && [ ! -e "$DIR/.in-dock" ] && ! defaults read com.apple.dock persistent-apps 2>/dev/null | grep -q "/The%20Crate.app/"; then
    TILE="<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>file://${APP// /%20}/</string>"
    defaults write com.apple.dock persistent-apps -array-add "$TILE<key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>" &&
      killall Dock 2>/dev/null  # (the Dock shows it once it restarts)
  fi
fi
touch "$DIR/.in-dock"  # (an install from before it, app there or not, counts as decided too)

echo "Done. The Crate is at http://localhost:4780 (or open The Crate from Applications)."
# Run from get.sh (the line pasted into Terminal): the page, once it answers, in front of Terminal. Its one macOS
# switch (Full Disk Access, only for SoundCloud sign-ins) the page itself asks for when it's needed: One switch left.
if [ -n "$CRATE_OPEN" ]; then
  for i in {1..30}; do curl -s -o /dev/null --max-time 2 "http://localhost:4780" && break; sleep 1; done
  open "http://localhost:4780"
  B="$(osascript -l JavaScript -e 'ObjC.import("AppKit"); $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.URLWithString("http://localhost:4780")).path.js' 2>/dev/null)"
  if [ -d "$B" ]; then open -a "$B"; fi  # (the browser it opened in, brought to the front)
fi
