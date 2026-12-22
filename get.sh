crate_get() {
  local D="${CRATE_DIR:-$HOME/TheCrate}" n=0 w=
  if xcode-select -p >/dev/null 2>&1; then :; else
    echo "First, Apple’s free tools: in the window, click Install, then Agree. The rest carries on by itself."
    xcode-select --install >/dev/null 2>&1
    echo "Waiting for Apple’s tools to finish installing…"
    until xcode-select -p >/dev/null 2>&1 || [ "$n" -ge 1080 ]; do
      if pgrep -f "Install Command Line Developer Tools" >/dev/null 2>&1; then w=1; elif [ -n "$w" ] || [ "$n" -ge 270 ]; then break; fi
      sleep 10; n=$((n + 1))
    done
    if xcode-select -p >/dev/null 2>&1; then :; elif [ "$n" -ge 1080 ]; then
      echo "Apple’s tools aren’t in yet. Once their window says it’s done, paste the line again."; return 1
    else
      echo "Apple’s tools didn’t install. Paste the line again and click Install, then Agree."; return 1
    fi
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
