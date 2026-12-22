# Installing The Crate (friends' copy)

This copy of The Crate isn't signed with an Apple Developer ID or checked by Apple ("notarized") yet, so the first
time you open it your Mac asks you to confirm. You do this once; after that it opens like any other app.

You need a Mac on macOS 12 or later, Apple silicon (M1 or newer) or Intel.

## Install

1. On The Crate's website, sign in and click **Download for Mac** (or download **TheCrate.dmg**:
   https://github.com/MichaelTranB/soundcloud-sync/releases/latest/download/TheCrate.dmg, or use the copy Michael
   sent you), then double-click it.
2. Drag **The Crate** onto the **Applications** folder in that window.
3. Eject the disk image (the eject button beside "The Crate" in Finder's sidebar).

The app only runs from your Applications folder: opened straight from the disk image, it tells you to move it first.

## Open it the first time

These steps are for macOS 15 Sequoia or later. On macOS 12 to 14, see the note at the end of this section.

1. Open your **Applications** folder and double-click **The Crate**. Your Mac says it can't verify the app: click
   **Done** (not Move to Trash).
2. Choose **Apple menu > System Settings**, then click **Privacy & Security** in the sidebar.
3. Scroll down to **Security**. Next to the line saying "The Crate" was blocked, click **Open Anyway**. The button is
   there for about an hour after step 1; if it's gone, do step 1 again.
4. Enter your Mac's login password, then click **OK**.
5. If your Mac asks once more, click **Open**.

On macOS 12 to 14: in step 1 the button is **OK**, and in step 2 it's **System Preferences > Security & Privacy**
(General tab) on macOS 12, or **System Settings > Privacy & Security** on macOS 13 and 14. Or, on those versions,
Control-click The Crate in Applications, choose **Open**, then click **Open**.

The Crate then opens its page in your web browser and puts a small icon in the menu bar at the top of the screen
(its menu has **Open The Crate**). macOS may also show a "Background Items Added" notice: that's The Crate's page and
its nightly sync, which keep running when the app's window isn't open. Leave them on.

## Good to know

- Everything is in this copy: paste your own SoundCloud playlist link, sign in with your own SoundCloud account in
  your browser, and make your own Soulseek name on the page. The tour on the page walks you through it.
- For SoundCloud, the page asks for **Full Disk Access** for **The Crate** (so it can use your browser's sign-in).
- The Crate updates itself: it checks about once an hour and installs a new version by itself. Nothing to do.
- Your music stays yours: The Crate keeps its own files in `~/Library/Application Support/The Crate`.

## If it still won't open

Open **Terminal** (Applications > Utilities), paste this line, press Return, then open The Crate again:

    xattr -dr com.apple.quarantine "/Applications/The Crate.app"

That clears the "downloaded from the internet" mark on this one app only.

Apple's own instructions: "Open a Mac app from an unknown developer",
https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac (macOS 27), and
"Safely open apps on your Mac", https://support.apple.com/en-us/102445 (checked 15 December 2026).
