#!/bin/zsh
# The Crate's update: the newest version from GitHub (MichaelTranB's main, even in a copy cloned from a fork), then
# the page restarts on it. Run by Update on the page, and once a day at the end of a sync (sync.sh). A copy with its
# own commits keeps them: the new version is merged in when it goes in cleanly. A copy with changes not yet committed,
# or whose own changes clash, is left exactly as it was (never reset, discarded or forced), and says so in one line.
# When the installer's parts changed (the helper, the analyser, the downloaders), the install runs again too, as
# pasting the install line would; a sync or a copy that's running finishes first.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
DIR="${0:A:h}"
LOG="$DIR/update.log"
say() { echo "$(date '+%F %R')  $1" >>"$LOG"; }
# The Mac app updates itself through the app (Check for Updates), never through git.
[ -e "$DIR/edition.json" ] && { touch "$DIR/.app-updated"; say "Updates come through The Crate app: Check for Updates in its menu."; exit 0; }
# install.sh makes the scripts runnable: that isn't a change of ours, so git doesn't count it as one
git -C "$DIR" config core.fileMode false
if [ "$(git -C "$DIR" symbolic-ref -q --short HEAD 2>/dev/null)" != main ]; then
  say "Couldn't update: this copy isn't on main."; exit 1
fi
UP="${CRATE_UPSTREAM:-https://github.com/MichaelTranB/soundcloud-sync.git}"  # (the tests: a made-up GitHub)
CLASH="Couldn't update: your copy has its own changes that clash. Ask for help to update."
OLD="$(git -C "$DIR" rev-parse HEAD)"
if ! git -C "$DIR" fetch -q "$UP" +main:refs/crate/upstream >>"$LOG" 2>&1; then
  say "Couldn't update: no internet."; exit 1
fi
if ! git -C "$DIR" merge-base --is-ancestor refs/crate/upstream HEAD; then  # something new to take
  # changes not committed yet: a merge could mix them in, so the copy is left as it is
  [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ] && { say "$CLASH"; exit 1; }
  if git -C "$DIR" merge-base --is-ancestor HEAD refs/crate/upstream; then
    git -C "$DIR" merge -q --ff-only refs/crate/upstream >>"$LOG" 2>&1 || { say "$CLASH"; exit 1; }
  else  # the copy's own commits: merged with the new version, kept
    who=(); git -C "$DIR" config user.email >/dev/null || who=(-c user.name="The Crate" -c user.email="update@thecrate.local")
    if ! git -C "$DIR" "${who[@]}" merge -q --no-edit -m "The Crate's new version, merged in" refs/crate/upstream >>"$LOG" 2>&1; then
      git -C "$DIR" merge --abort 2>/dev/null  # (a merge refused before it began has nothing to abort)
      say "$CLASH"; exit 1
    fi
  fi
fi
touch "$DIR/.app-updated"
NEW="$(git -C "$DIR" rev-parse HEAD)"
[ "$NEW" = "$OLD" ] && exit 0
say "The Crate updated itself to $(git -C "$DIR" log -1 --format='%h, %cd' --date=short)"
if git -C "$DIR" diff --name-only "$OLD" "$NEW" | grep -qE '^(install\.sh|crate-helper\.c|dj-setup\.sh|dj-.*requirements\.txt|sockseek\.sh|clamav\.sh)$'; then
  zsh "$DIR/install.sh" >>"$LOG" 2>&1  # reloads the page itself
else
  launchctl kickstart -k "gui/$(id -u)/com.thecrate.app" 2>/dev/null
fi
