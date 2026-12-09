# The Crate (soundcloud-sync)

Michael's personal tool: keeps a SoundCloud playlist on his Mac as real files and copies them to his DJ USB.
Not Almari work; nothing here touches Almari's repo, board or accounts.

- **Page:** http://localhost:4780 (`app.py`, standard library only, bound to 127.0.0.1). `index.html` is the main page, `dj.html` the DJ library (on the page: "Library Manager") page (`/dj`).
- **`sync.sh`:** downloads the artist's ORIGINAL file for every playlist track with downloads switched on; the rest
  go to `to-buy.tsv` (and `To Buy.txt` in the music folder). Nightly at 3:10am, or Sync Now on the page.
- **Where files come from, best first:** (1) the artist's original upload on SoundCloud (`sync.sh`); (2) the artist's
  free-download link when it points straight to a file: Dropbox, Google Drive, pixeldrain, a direct audio/zip link
  (`freedl.py`; gates like Hypeddit, Bandcamp and Mega stay one click on the page); (3) Soulseek (`soulseek.sh`);
  (4) the Downloads pickup: `freedl.py inbox` (every minute from `app.py`, and in `sync.sh`) takes a track still to
  get from `~/Downloads` (a free gate, Bandcamp $0, or a purchase) when its title is in the file name, the length
  matches and it's top quality; (5) shop links on the page to buy lossless (Bandcamp, Beatport, Traxsource, Juno, Qobuz). Never YouTube or a
  recorded stream (lossy).
- **Top quality only** for anything fetched beyond the artist's upload: lossless, or 320 kbps (`audio.py`, macOS
  `afinfo`). The page flags any file under 320 kbps.
- **`soulseek.sh`:** last fallback: sockseek (`~/.local/bin/sockseek`, pinned in `install.sh`) searches every track
  still to get; pass 1 lossless only, pass 2 MP3 at a confirmed 320 kbps; exact title and within 5 s of the
  SoundCloud length (same version). Into the music folder with everything else (no folder of its own; `soulseek.py`
  `flatten` moves an older `From Soulseek/` in once, noting each move in `soulseek-moved.tsv` so the records, the
  decks' libraries and the USB copy follow instead of doubling). The artist's own file replaces it when it arrives.
  Download-only. Sign-in: `soulseek-login.sh` once (Keychain `soundcloud-sync-soulseek`).
- **The right-song check (`soulseek.py` `judge`):** sockseek only sees what the other person's computer says about
  a file, so every file is checked again once it's here: its real length against the playlist's, the song named
  inside it, a remix by someone else, the same size as a file thrown back before. A wrong one is thrown back: into
  the Trash (never deleted), back on the to-get list, remembered in `soulseek-wrong.tsv` so that file and that
  person are never taken again (`--banned-users`); three wrong files in a row and the track rests 30 days. The page
  has "Wrong or bad file" under every song on the Mac, wherever it came from (`soulseek.py` `bad`), for what the
  check can't hear (a bad copy); a file he marks is looked for again at once (`.soulseek-again`, `soulseek-now.sh`:
  the Soulseek step alone, one at a time with a sync) and leaves the USB too (`usb-thrown.tsv`, below).
- **Safety check (`safety.py`):** every file in the music folder must be real audio: an audio name, that type's own
  first bytes, opened by `afinfo`, and clean in ClamAV (Homebrew's, else `clamav.sh` unpacks Cisco's signed pkg into `~/.local/share/clamav` with wrappers in `~/.local/bin`; `freshclam` daily from `sync.sh`).
  Anything else goes to `Quarantine/` beside the app with its run permission removed. Runs after Soulseek (before a
  track counts as got), at the end of every sync, and before a USB copy. Never loosen it.
- **`usb.sh`:** adds new files to the chosen USB after every sync and whenever a drive is mounted, only those on
  the safety check's list (`safety-ok.tsv`). Never deletes, with one exception he asked for (`usb_tidy.py`, run
  first here and by `dj.py`, inside `<USB>/SoundCloud Sync/` only): a song he threw back on the page
  (`usb-thrown.tsv`: path, size) has its same-size copy moved to the USB's own Trash, now if plugged in, else at
  the next plug-in; and on a USB that already held songs (a friend's, or filled by hand), a file under a library
  song's name with another size is swapped for the library's file, and the same song as another kind of file
  (name.mp3 beside name.flac, not on the Mac) is taken off, both to the USB's Trash. Songs not in the library stay. When new tracks land it ejects the USB and shows a Mac
  notice (off when `usb-keep.txt` exists; the page's switch). An original the safety check blocks is added to
  `blocked-originals.txt` so it counts as not got.
- **DJ library (`dj.py`, page `/dj`):** after every sync and USB copy, every safety-checked track gets tempo and key
  (`dj_analyze.py`: Essentia, cached in `dj-analysis.json`; the tempo shown and written is settled by `tempo.py`
  into `dj-tempo.json`: rekordbox's beat grid, else the analysis a song came with, else Engine's deck analysis,
  else The Crate's own count only when its second count agrees, else none) and its genres (`genres.py`: his pick in `genres.json`
  wins, then the file's tag, SoundCloud's genre, what it sounds like, SoundCloud's tags, a genre word in the title;
  else "No genre yet"), and is
  written into the Engine DJ library on the USB (`engine.py`, plain sqlite3: Denon Prime and other Engine OS decks;
  a row in The Crate's folder whose file has left the USB goes, as in `rekordbox_usb.py`, never any other row)
  and rekordbox on the Mac (`rekordbox.py`, pyrekordbox; only while rekordbox is closed), then into the USB's own
  rekordbox library (`rekordbox_usb.py`: `PIONEER/rekordbox/exportLibrary.db`, the "OneLibrary" the CDJ-3000X,
  XDJ-AZ, OPUS-QUAD and OMNIS-DUO read and rekordbox shows under the USB; only its own `/SoundCloud Sync/` rows and
  "The Crate" folder, made fresh on a USB without one, left alone on a USB with only the older `export.pdb`, never
  while rekordbox is open, backed up first, the Mac's analysis files and covers carried along, each analysis in
  the folder rekordbox itself would pick (`spot()`: the CDJ-3000 looks there without asking); what it wrote is in
  `dj-rekordbox-usb.json`; when the USB also has the older `export.pdb` ("Device Library": CDJ-3000,
  CDJ-2000NXS2 and before), `rekordbox_pdb.py` brings The Crate's rows and playlists there in step in the same run
  (pure Python, its own rows only, copy kept first, written beside and swapped in, and a loud failure when the two
  libraries would not list the same playlists, which is what rekordbox 7.2 warns about; it never makes an
  `export.pdb` from nothing) and into Serato crates on the USB (`serato.py`: `_Serato_/Subcrates/The Crate*.crate`,
  only its own; written from Serato's published layout, not yet tried in Serato itself). A song can have several
  genres: the first is the decks' Genre column, and it sits in every one of its genre playlists. Both libraries get
  one folder, "The Crate" (All songs, Newest 50, the SoundCloud playlist, one list per genre); nothing outside that
  folder is read or changed, no track is ever deleted, the decks' own analysis and grids are never touched, and
  the library file is copied to `dj-backups/` before every change (last 20 kept). Music files change only through
  `aiff.py` and `details.py`, cues only through `cues.py` (all below).
  New rows are "not analysed", so the deck draws its own grid and waveform on first load. rekordbox rows get the
  file's cover (`share/PIONEER/Artwork`, its own three sizes). A genre changed in rekordbox or Engine DJ becomes
  his pick: `dj-written.json` remembers what each library showed after the last write, and a difference is his
  edit (not when emptied, not when it's just the file's own tag). `app.py` runs `dj.py` when rekordbox closes.
  Problems land in `dj.log` with the word PROBLEM and show on the page.
- **USB folders (`layout.py`, `usb-layout.json`, the card on `/dj`):** `flat` (the default), `group` (`EDM/`,
  `Other/`, `No genre yet/`) or `genre` (`EDM/<genre>/`, `Other/<genre>/`), inside `<USB>/SoundCloud Sync/` only.
  A song with any EDM genre is EDM, filed under its first EDM genre, the same rule as the always-there playlists
  "EDM (all)" and "Other (all)"; the non-EDM genres are `other` in the file. Only the USB is laid out, only
  library songs move (never copied twice, never deleted), and the USB itself is the record (`layout.where`).
  `usb.sh` copies a new song flat (`layout.py missing` skips ones already in a folder) and `dj.once()` files it
  (`layout.arrange`, only on a stick past the ask-first gate); every deck library keeps the song's row and is
  re-pointed, so cues and analysis stay. The page previews (`GET /api/dj/layout?mode=`, nothing touched) and
  switches only on "Use this" (`POST /api/dj/layout`). Not yet tried on a real stick or deck.
- **"All songs" as one copy (`layout.onecopy`, `"one": true`, set whenever All songs is turned on):** each song is
  stored once in its own folder and `CRATE/All songs.m3u8` (relative paths, `#THECRATE` line = ours) lists them all.
  A stick that already has the copies keeps them until "Keep one copy of each song" and its Go ahead (`usb_ask.allow`
  kind `one`, per stick); then a copy comes off only when its twin is byte-identical (sha256) and no deck library on
  the stick lists a file in `All songs/` (`layout.pointed`; `exportLibrary.db` read from a copy through the analyser's
  pyrekordbox; unreadable counts as listed, and the copies are then kept in step as before). Dry run, read-only: `python3 layout.py onecopy <CRATE>`.
- **"All songs" folder of copies (`layout.all_songs`, `"all": true, "one": false`, "Make copies instead"):** with
  `group`/`genre`, `CRATE/All songs/` holds a copy of every song (made after `arrange` in `dj.place`, re-made when the
  file changes, taken off when the song leaves or the toggle goes off). It keeps 5 GB free (`layout.ROOM`) or skips the
  copies and logs a PROBLEM. `where()`, `missing`, `doubles()`, `sweep` never look in it; deck libraries list each song
  once, from its own folder; `backup.py` matches the copies to the library by name and size.
- **USB-safe names and junk (`usbsafe.py`, run by `usb.sh`):** `names` renames a Mac song whose name has
  `\ : * ? " < > |` to the fullwidth look-alike (`：` `？`...), noted in `dj-moved.tsv` (so `usb_tidy` renames the
  USB copy and `dj.follow` the records and deck rows), `aiff.follow`, and the `safety-ok.tsv` row. `clean` takes off
  macOS's AppleDouble `._` files (magic `00 05 16 07`) inside The Crate's folder and its own `._<folder>` at the USB's
  top after each copy: djay on iPhone called the folder "not a valid directory" with them there.
- **Where The Crate's folder sits on a USB (`place.py`, `usb-place.json`, "Change" on the USB folders card):**
  `SoundCloud Sync` at the top unless he picks a parent folder and a name. Every module asks `place.folder(usb)` /
  `place.web(usb)`, never a fixed name. A new pick renames only that one folder (`usb.sh`, `dj.once()`, both after
  the `usb_ask` gate); deck rows at a former place (`place.others`) follow with the same ids. A folder counts as
  The Crate's only if it is the default one or carries the `.thecrate` mark: a user's folder is never taken.
- **Waveform and Open in rekordbox (`waveform.py`, the player on `/dj`):** `afconvert` reads the file at 8 kHz
  mono into 600 slices (loudest point and average), kept in `.waves/`; `/wave?f=` serves it, music folder only.
  `POST /api/dj/rekordbox` runs `open -a <rekordbox.app> <file>` (not while the libraries are being written);
  rekordbox has no documented way to load a track from outside, so the page also copies the song's name. Tests
  set `REKORDBOX_APP` to a stand-in and never open the real app.
- **Ask first (`usb_ask.py`):** a USB that already has files, folders or a DJ library is changed only after his
  "Go ahead" on the page (`/` and `/dj`: what is added, what is never touched, how to undo). `usb.sh` and
  `dj.once()` both stop at this gate; the yes is kept per stick (`.thecrate` in The Crate's folder on it,
  `usb-ok.json`), a new kind of change (`KINDS`) asks again, "Stop" takes it back. An empty USB isn't asked, nor
  one The Crate copied to before this gate existed (`used()`: a copy on record in `usb.log`, its folder there holding
  this library's songs, no note on the stick; the yes is recorded with `"how"`).
- **Backup and repair (`backup.py`, `usb-backups/<USB>/<day>/`, the card on `/dj`):** `usb.sh` runs it first,
  before the ask gate, because it only reads the USB: every non-audio file of `PIONEER`, `Engine Library` and
  `_Serato_`, plus songs that are only on the USB (`usb-backup.json`). Unchanged files are hard links; a library
  that fails its check marks the backup not ok and sets `repair` in `state.json`. `restore` backs up first,
  writes only library files and missing songs, and never erases or formats: that stays the user's step.
  With `"place": "icloud"` in `usb-backup.json` the files go to `<iCloud Drive>/The Crate/USB backups/<USB>/<day>/files/`
  (`CRATE_ICLOUD` overrides the folder for tests) and only the lists stay on the Mac; a manifest row then ends with
  the day whose folder holds the file (no hard links there). Plug-in copies the libraries only; `backup.py songs`
  (started detached by `after()`, one per USB, pid in `.backup-songs-<USB>`) sends the USB-only songs up in short turns under
  `.backup.lock`, never below the reserve, and evicts each from the Mac once iCloud has it. iCloud Drive not to be
  opened: the libraries are kept on the Mac that time and the log says so. `sweep()` only ever empties day folders
  this Mac itself pruned.
- **My own cloud (`owncloud.py`, `"place": "own"`; Options: Backup Off / This Mac / iCloud Drive / My own cloud):**
  rclone (MIT, pinned v1.76.0 by sha256 into `~/.local/bin` unless Homebrew's is there) signs in on the provider's
  own page (`config create crate <onedrive|dropbox|pcloud> config_is_local=true`; rclone's shared app, no key of
  ours; Google Drive left out: rclone's shared Drive client is being retired), token in `rclone.conf` (mode 600,
  git-ignored). Same layout as iCloud under `crate:The Crate/USB backups/<USB>/<day>/`; libraries go through the
  small `.up` folder (`rclone move`), songs straight from the USB (`copyto`, checked against the provider's hash);
  each backup's `sums.json` holds a sha256 per file, so `check()` (weekly) finds a damaged song on the USB and
  Repair puts the good copy back (bad one to the USB's Trash). What is up is what the cloud's own listing shows;
  full / sign in again / offline (`SAID`) is said on the card and logged as PROBLEM. `sweep_own()` drops a
  pushed-out backup's files by name only. "Off": no backup at plug-in; Back up now still makes one on this Mac.
  Tests use an rclone `alias` remote on a temp folder; never a real sign-in.
- **FLAC to AIFF (`aiff.py`):** `afconvert` writes the AIFF, Mutagen copies details and cover, the sound is
  compared with the FLAC's own checksum, the AIFF passes the safety check, and only then the FLAC goes to the
  Trash; every per-file record and the decks' rows follow, so cues and grids stay. New FLACs convert by
  themselves (`usb.sh`, `dj.py`; switch in `aiff.json`); FLACs already there the first time, and WAVs, are his
  pick on `/dj`. `aiff.py undo` brings the original back. A new 32-bit song (FLAC, WAV or float WAV) is converted by
  itself too (`aiff.waiting`); for one already there, `aiff.py deep` (the "Make a 24-bit copy" link on its row,
  `club.deep`) does it: its top 24 bits as an
  AIFF in our own code, checked against the FLAC's checksum and read back; a 32-bit FLAC is read through
  `ffmpeg` when the Mac has it (never installed by us), and above 96 kHz nothing is made.
- **Cover and details (`details.py`):** fills only EMPTY fields (cover of 500 px or more, title, artist, album,
  genre, year). Sources, best first: the song's own SoundCloud page, its sound (only with an AcoustID key), then
  iTunes Search and MusicBrainz by artist and title. Written by itself only when the length is within 3 s, artist
  and title match, and it is the song's own page or two sources agree; else "needs a look" with up to three
  candidates (`details-ask.json`). Every change is in `details-log.json` with what the file held before
  (`details-undo/`), one Undo each. Only artist and title (and a fingerprint) leave the Mac.
- **Names (`naming.py`):** a title and artist that are mixed up, put right in the file's own tags; time, tempo, key
  and everything else stay. `look()` only reads; `one()` writes when the fix is plain (the artist twice, a version
  after a dash) or iTunes/MusicBrainz confirms ONE reading, and never from the file's name alone; else the ways wait
  for a pick (`names.json`: fixed with its undo, ask, fine, and the names each song went by). A deck's row follows
  only where it still shows a name the song went by (`naming.follows`): a name typed on a deck stays.
- **Liked Songs on the decks (`dj.liked_songs`, the SoundCloud side files them: `liked.py`):** a Liked Song is
  `liked` in `dj.library()` and `apart` (no genre reaches a deck, its guess kept as `guess`) until his own pick;
  apart songs skip the genre lists, "No genre yet", "Newest 50" and `layout.arrange`, and all sit on one playlist
  named after `liked.folder()`. A file moved inside the music folder is followed, not re-added: `dj.moved()`
  notes `was<TAB>is` in `dj-moved.tsv`, `dj.follow()` carries the records (and `aiff.json`, `details.json`) and
  `usb_tidy.tidy()` moves the USB's copy. The page's switches that aren't a card's own live in
  `dj-settings.json` (`dj.options`, `POST /api/dj/options`: `cues`, `smartCues`, `likedApart`); **Options** on `/dj` lists
  every setting. A new feature's choice goes there, his way as the default.
- **Cues in step (`cues.py`, last step of `dj.once()`, only with the chosen USB plugged in and allowed):** hot
  cues, memory cues and loops across Engine DJ on the USB, rekordbox on the Mac and the USB's rekordbox library
  (its `cue` table and analysis files). `cues-state.json` keeps what each place held after the last run, so a
  difference is an edit there; the newest edit wins per slot; a missing cue is sent, never deleted; replaced
  values go to `cues-history.json` and the page's Undo (`dj.py --cues-back`) puts the last run's back. rekordbox's
  files are written only while it is closed (`app.py` runs `dj.py` when it closes). Not carried, and said on the
  page (`cues-unmapped.txt`): MP3/M4A cues to or from Engine, memory cues to Engine, beat grids. Tests must set
  `REKORDBOX_DB` to a scratch copy. Not yet tried on a real deck.
- **Smart cues (`smartcues.py`, through `cues.py`; option `smartCues`, on):** Intro, Build-up, Drop, Breakdown,
  Outro (never Chorus/Verse) from rekordbox's PSSI phrases, else the song's energy on its downbeats; results in
  `smart-cues.json`. Only empty hot pads, skipped within a bar of his cue; full pads → rekordbox memory cues.
  Serato: only each Serato USB's copy, in its tag's spare room (same size and time, so `usb_tidy` never swaps
  it), noted per USB (`serato@<USB>`); the Mac's file is never changed.
- **Help on the pages:** every card has one plain line and a "?" (closed) with two to four lines: how it works,
  what it never touches, how to undo. Keep new features to that shape; no blocks of text.
- **Copy from another USB (`friend.py`, the card on `/dj`):** lists a second plugged-in USB's rekordbox playlists
  (read from a copy of its `exportLibrary.db` made on the Mac) or its folders; the picked songs are copied into the
  music folder (never twice: same name, any file kind), so the normal pipeline does the rest. `dj-friends.json`
  remembers each copied playlist ("<name> (<whose>)") and each song's tempo, key, cue rows and analysis files
  (`friend-anlz/`), which `rekordbox_usb.py` carries into the USB's library (`repath()` re-addresses an analysis
  file byte for byte; pyrekordbox can't write one that holds cues). The other USB is only read.
- **Below gig quality (`friend.low`: MP3 under 320 kbps, AAC under 256):** "Find a better copy" adds a row to `better.tsv`,
  which `soulseek.to_get` reads beside `to-buy.tsv`; when it lands, `dj.better` puts the old file in the Trash
  (and `usb-thrown.tsv`, so it leaves the USB) and its playlists follow the new file. A better copy thrown back
  is looked for again for 30 days. `/play?f=` streams a file from the music folder only (ranges, same-origin).
- **Recognising songs by their sound (`recognise.py`):** as MusicBrainz Picard does: a Chromaprint fingerprint (from
  Essentia) is looked up on AcoustID, and MusicBrainz names the recording and its genres (`recognised.json`). Used
  for genres, and to flag (never throw back by itself) a Soulseek file that sounds like another song: flips and
  bootlegs are often not in the database. Needs an AcoustID application key: `acoustid-key.txt` (saved from the DJ
  page, mode 600, never sent back to the page) or `KEY`, the one the app ships with; without a key nothing runs.
  Only the fingerprint and the length leave the Mac, never file names; one question at a time, inside both
  services' limits. Standard library only at import (Essentia only when it runs, in the analyser's Python).
- **Club check (`club.py`, shown on the Library Manager page):** would the music play on a club's Pioneer decks: the
  USB's format (from `mount`; FAT32 or Mac OS Extended is read by all, exFAT only by the newest), FLAC (older decks
  skip it), songs no club deck plays (32-bit, or above 96 kHz) or only the newer ones do (above 48 kHz), whether the songs are in the USB's own rekordbox library (`dj-rekordbox-usb.json`, the newest decks),
  and whether each song's file name is in the USB's older rekordbox library (`PIONEER/rekordbox/export.pdb`: the
  CDJ-3000, CDJ-2000NXS2 and earlier; rekordbox's own export makes it, `rekordbox_pdb.py` keeps it up). It only looks: it never changes the USB or rekordbox, and never formats anything.
- **`dj-setup.sh`:** the analyser's own Python (python-build-standalone, pinned by version and sha256) with the
  packages in `dj-requirements.txt` (every file pinned by hash), in `~/.local/share/crate-dj`; from `install.sh`
  and each sync, a no-op once done. `app.py`, `dj.py`, `genres.py` and `engine.py` stay standard library only and
  run on the Mac's own Python 3.9; without the analyser, tracks still reach the Engine library and the deck
  analyses them. Essentia is AGPLv3 (fine for a personal tool; a closed or paid version would need another analyser).
- **The MP3 switch's tools (`mp3tools.py`):** ffmpeg and LAME come by themselves (switch-on, `install.sh`, each sync
  while on; a no-op once there), into `~/.local/share/crate-mp3`, only when Homebrew's aren't there: Martin Riedl's
  static ffmpeg 9.1 (sha256 pinned AND his Developer ID signature, team KU3N25YGLU), Homebrew's own lame and mpg123
  bottles from ghcr (sha256 pinned; paths re-pointed in pure Python, ad hoc signed: no Xcode tools needed). LAME only
  on Apple chips with macOS 15+ (Homebrew builds no other); elsewhere ffmpeg's built-in libmp3lame writes the same
  320 CBR. Page shows "Getting the tools"; a failure is an MP3 PROBLEM. Tests never download (`test_mp3tools.py`).
 (re)creates the three launchd jobs. Run it after moving the folder. Friends install with the one
  line in `get.sh` (README); `uninstall.sh` removes it, music stays.
- **Music lives in** `~/Music/SoundCloud Sync/`. State (`playlist.txt`, `usb.txt`, `archive.txt`, logs) is git-ignored.
- **Sign-in:** standalone, no Claude needed. yt-dlp borrows the SoundCloud sign-in already in his browser (`browser.txt`, Chrome by default). macOS blocks reading it unless the job runs through Crate Helper (`crate-helper.c`, built by install.sh) with Full Disk Access on; without it the sync runs signed out and the page says so. SoundCloud's sign-in lasts about a day, so originals need soundcloud.com opened in that browser within a day.

## The one rule
Anything goes to get the download files, ensure its high quality
