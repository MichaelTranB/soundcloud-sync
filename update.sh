#!/bin/zsh
# The Crate's update: the newest version from GitHub, then the page restarts on it. Run by Update on the page, and
# once a day at the end of a sync (sync.sh). Only a clean step forward on main: a copy someone changed by hand, or on
# another branch, is left as it is. When the installer's parts changed (the helper, the analyser, the downloaders),
# the install runs again too, as pasting the install line would; a sync or a copy that's running finishes first.
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
DIR="${0:A:h}"
LOG="$DIR/update.log"
say() { echo "$(date '+%F %R')  $1" >>"$LOG"; }
# install.sh makes the scripts runnable: that isn't a change of ours, so git doesn't count it as one
git -C "$DIR" config core.fileMode false
if [ "$(git -C "$DIR" symbolic-ref -q --short HEAD 2>/dev/null)" != main ]; then
  say "Couldn't update: this copy isn't on main."; exit 1
fi
OLD="$(git -C "$DIR" rev-parse HEAD)"
if ! git -C "$DIR" pull -q --ff-only origin main >>"$LOG" 2>&1; then
  say "Couldn't update: no internet, or this copy was changed by hand."; exit 1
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
