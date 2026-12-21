setopt interactivecomments 2>/dev/null
# The Crate, installed with one line pasted into Terminal (or the page that copies it: the cloud site, /get):
#   curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh
# The same line again any time updates it. Nothing here needs a password.
# This text pasted into Terminal works too: no exclamation marks, no apostrophes, no exit. And it is all one block,
# so nothing runs until the whole of it has arrived.
{
D="${CRATE_DIR:-$HOME/TheCrate}"
OK=1
if xcode-select -p >/dev/null 2>&1; then :; else
  echo "Installing Apple command line tools first. Click Install in the window. This carries on by itself when done."
  xcode-select --install >/dev/null 2>&1
  n=0  # a check every 10 seconds, for up to 45 minutes
  until xcode-select -p >/dev/null 2>&1 || [ "$n" -ge 270 ]; do sleep 10; n=$((n + 1)); done
  xcode-select -p >/dev/null 2>&1 || { OK=; echo "Apple command line tools are not in yet. Once they are, paste the line again."; }
fi
if [ -n "$OK" ] && [ -d "$D/.git" ]; then
  echo "Updating The Crate in $D ..."
  git -C "$D" pull -q --ff-only || { OK=; echo "Could not update. Check the internet and try again."; }
elif [ -n "$OK" ]; then
  echo "Downloading The Crate into $D ..."
  git clone -q https://github.com/MichaelTranB/soundcloud-sync.git "$D" || { OK=; echo "Could not download it. Check the internet and try again."; }
fi
[ -n "$OK" ] && CRATE_OPEN=1 zsh "$D/install.sh"
}
