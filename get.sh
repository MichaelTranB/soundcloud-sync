setopt interactivecomments 2>/dev/null
# The Crate, installed with one line pasted into Terminal (or the page that copies it: the cloud site, /get):
#   curl -fsSL https://raw.githubusercontent.com/MichaelTranB/soundcloud-sync/main/get.sh | zsh
# The same line again any time updates it. Nothing here needs a password. Its text pasted into Terminal works too:
# no exclamation marks, no apostrophes, no exit. All of it is one function, called on the last line, so a download
# cut off part way runs nothing.
crate_get() {
  local D="${CRATE_DIR:-$HOME/TheCrate}" n=0 w=
  if xcode-select -p >/dev/null 2>&1; then :; else
    echo "First, Apple’s free tools: in the window, click Install, then Agree. The rest carries on by itself."
    xcode-select --install >/dev/null 2>&1
    echo "Waiting for Apple’s tools to finish installing…"
    until xcode-select -p >/dev/null 2>&1 || [ "$n" -ge 270 ]; do  # (a check every 10 s, 45 minutes at most)
      if pgrep -f "Install Command Line Developer Tools" >/dev/null 2>&1; then w=1; elif [ -n "$w" ]; then break; fi
      sleep 10; n=$((n + 1))  # (and none once Apple’s window has closed without them: Not Now, Cancel)
    done
    xcode-select -p >/dev/null 2>&1 || { echo "Apple’s tools didn’t install. Paste the line again and click Install, then Agree."; return 1; }
  fi
  if [ -d "$D/.git" ]; then
    echo "Updating The Crate in $D ..."
    git -C "$D" pull -q --ff-only || { echo "Could not update. Check the internet and try again."; return 1; }
  else
    echo "Downloading The Crate into $D ..."
    git clone -q https://github.com/MichaelTranB/soundcloud-sync.git "$D" || { echo "Could not download it. Check the internet and try again."; return 1; }
  fi
  CRATE_OPEN=1 zsh "$D/install.sh"
}
crate_get
