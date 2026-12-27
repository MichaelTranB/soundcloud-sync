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
- **Already here counts as got (`freedl.py have`, each sync and every minute from `app.py`):** a to-get track whose
  song is already in the music folder under another copy (a Spotify Liked Song, a song moved into a folder by hand):
  its title in the file's name, one of its artists (featured too, any order) in the name or the file's tags, the
  same version and remixer, its real length within 3 s and the right-song check (`soulseek.judge`). Close but not
  sure (3 to 10 s off, or no artist on the file) is one "Same song?" tap on the main page (`library-ask.json`,
  `/api/same-song`); a No is never asked again, a file naming another artist is never asked. Noted in `library.tsv`
  (link, name, path) while the file is there; it follows a move in `dj-moved.tsv` (`freedl.follow`).
- **Top quality only** for anything fetched beyond the artist's upload: lossless, or 320 kbps (`audio.py`, macOS
  `afinfo`). The page flags any file under 320 kbps.
- **`soulseek.sh`:** last fallback: sockseek (`~/.local/bin/sockseek`, pinned in `install.sh`) searches every track
  still to get; pass 1 lossless only, pass 2 MP3 at a confirmed 320 kbps; exact title and within 5 s of the
  SoundCloud length (same version). A track it missed, or whose file was thrown back, is also searched up to three
  other ways, in that sync's both passes and then with its waits (`also()`, `soulseek-also.tsv`): whoever made the
  version first ("Levity - Toxic" for "Toxic (Levity Remix)"), its featured artists as artists, then plain spelling
  (no feat, prod., catalogue number, emoji, [FREE DL], doubled artist); a file found that way must name the maker,
  a file another track holds is never taken, and a second file for one track goes to the Trash. A file counts only for the track its run searched it for, by the name searched (`soulseek-searched.tsv`); one found by its title alone must name the artist. Into the music folder with everything else (no folder of its own; `soulseek.py`
  `flatten` moves an older `From Soulseek/` in once (`soulseek-flattened`: never again), noting each move in `soulseek-moved.tsv` so the records, the
  decks' libraries and the USB copy follow instead of doubling). The artist's own file replaces it when it arrives (the copy to the Trash).
  One song at a time (`--concurrent-jobs 1`): nobody is asked for two files at once, or they turn them all down.
  Sign-in: `soulseek-login.sh` once (Keychain `soundcloud-sync-soulseek`). Searches: at most 34 per 220 seconds,
  also between passes and runs (`.soulseek-searched`; Soulseek bars a name that searches faster, ~30 min).
  A search with more results than sockseek can hold ends it ("Out of memory."); a one-word title searched alone does
  that, so never alone when the song has an artist: those songs are a run of their own without the looser searches
  (`part()`; playlist songs before Liked ones). When it stops anyway, the pass goes on without the song it was on (5
  such stops at most). Only a song it ran out of memory on while searching is noted (5th column of
  `soulseek-missed.tsv`, for 30 days): searched with its artist only, one such song first in a pass, the rest last.
  Tests: `test_search_crash.py`.
- **Sharing while The Crate is open (`slskshare.py`, slskd from `soulseek-share.sh`: pinned, checksum checked, its
  own folder `~/.local/share/crate-slskd-<ver>`, started only while it matches `.slskd.sha256`):**
  sockseek can't share, and people on Soulseek turn away those who share nothing, so app.py runs slskd sharing only
  the music folder's songs the safety check passed (hard links in `Soulseek share/`, redone whenever
  `safety-ok.tsv` changes; never /Volumes, hidden files, other files or folders; 2 uploads at a time, 1 MB/s (976 KiB/s), 5 GB a
  day in `soulseek-sent.json`), on by default (`dj` option `share`) but never before its one-time banner is seen
  (`shareSeen`: friends who get it in an update too). app.py itself runs all day (launchd), so "open" is
  `slskshare.Open`: the menu-bar app running, or a page's heartbeat (`alive.js` -> `/api/alive`) in the last 10 min;
  Quit counts as closed. It stops when The Crate does (a watcher kills it if app.py dies) and while `soulseek.sh`,
  `soulseek-login.sh` or the page's sign-in check runs (`slskshare.py pause`, `.soulseek-busy`; one sign-in per
  name). How Soulseek treats the account goes in `soulseek-account.json`: people who turned the downloads away, a
  sign-in refused, two unanswered in a row = "may be blocked" (only while the server is reachable: no internet is
  "offline", never blocked). Every retry backs off (60 s up to an hour; 30 min after another app took the name),
  kept in `soulseek-share.json` across restarts, never a tight loop. Passwords never go on a command line.
- **The right-song check (`soulseek.py` `judge`):** sockseek only sees what the other person's computer says about
  a file, so every file is checked again once it's here: its real length against the playlist's, the song named
  inside it, a remix by someone else, the same size as a file thrown back before. A wrong one is thrown back: into
  the Trash (never deleted), back on the to-get list, remembered in `soulseek-wrong.tsv` so that file and that
  person are never taken again (`--banned-users`); a file it threw back that had reached the USB leaves it too, and
  a Soulseek leftover under a to-get track's name (its MP3 copy, say) is checked the same way each run (`strays`; never a purchase, free download, friend's song or original); three wrong files in a row and the track rests 30 days.
  Names can lie: a new file for a SoundCloud song whose own name and tags don't name the artist (a remix: its maker) is
  listened to against the song's stream (`streamheard.py`, `soulseek.listen`, before the list is locked) and thrown back
  under a quarter alike at any speed 6% either way; one kept before (`listen_kept`, 20 a sync, `soulseek.sh`'s last step,
  never a Search now; `soulseek-heard.json`) is only marked. Couldn't be told = kept. Tests: `test_streamheard.py`. The page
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
  the folder rekordbox itself would pick (`spot()`: the CDJ-3000 looks there without asking); a grid fixed later in
  rekordbox on the Mac follows (`newer()`/`carry()`, USB cue lists kept) only where the USB's copy is still the one
  it put there (`dj-rekordbox-copied.json`), never a grid a deck or rekordbox on the USB changed (`ours()` keeps a
  per-track grid mark, `grid:`; cue lists never count, so smart cues don't stop rekordbox's analysis going in, and
  those cues stay: `cueless`, `cues_set`); a grid moved in rekordbox on the USB itself is what Engine DJ follows (`edited()`
  into `tempo.settle`, Engine cues kept); what it wrote is in
  `dj-rekordbox-usb.json`; when the USB also has the older `export.pdb` ("Device Library": CDJ-3000,
  CDJ-2000NXS2 and before), `rekordbox_pdb.py` brings The Crate's rows and playlists there in step in the same run
  (pure Python, its own rows only, copy kept first, written beside and swapped in, and a loud failure when the two
  libraries would not list the same playlists, which is what rekordbox 7.2 warns about; it never makes an
  `export.pdb` from nothing) and into Serato crates on the USB (`serato.py`: `_Serato_/Subcrates/The Crate*.crate`,
  only its own; written from Serato's published layout, not yet tried in Serato itself). A song can have several
  genres: the first is the decks' Genre column, and it sits in every one of its genre playlists. Both libraries get
  one folder, "The Crate" (All songs, Newest 50, the SoundCloud playlist, one list per genre); nothing outside that
  folder is read or changed (exceptions, rekordbox on the Mac only, after the backup: a song deleted on the page
  leaves it, `forget()`; a row whose file moved, was renamed or became another kind of file (`left_behind()`: the
  records `dj.renamed()` reads, else the one same-name file of its size, else the one same-named song of another kind
  in the same folder within 2 s) is pointed at the file, or, when that file has its own row, joined into it
  (`merge()`: list places, every cue at a time the live row has none (a taken pad: a free one, else a memory cue),
  censor spots, gain, rating, colour, comment, plays) and taken out, unless it holds his own grid, a bank-list place or
  censor spots beside the live row's (`twins.apart`: both rows stay); a row whose file is nowhere is listed in
  `rekordbox-dead.json` (not one he threw back whose song is to get again, `dj.coming`), shown on `/dj` ("Gone from
  your Mac"), and leaves only on its Clear, with Undo until rekordbox is closed), no track is ever deleted, the decks' own analysis and grids are never touched, and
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
  `/wave?fine=1&f=` is rekordbox's 3Band look (low/mid/high, 150 slices a second, `bands()`), drawn by `cueeditor.js`
  (`window.crateWave`) in the Cue Editor and in the player, which scrolls past a still playhead like a deck (drag, flick, wheel). The Cue Editor plays each song decoded once
  through Web Audio (`deckAudio`): a jump or scrub plays at once with a 5 ms crossfade, never a re-buffer; over
  20 minutes it stays on `<audio>`. Every jump goes through `beatsOn` (playing: exact beats; stopped: onto the beat).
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
- **Room on this Mac (`macroom.py`):** `free(path, need)` is the bytes a write here may use: what is free, or macOS's
  own figure (which counts what it gives back) when that is more. For one song or a USB's libraries; hours of copying
  (the backup's songs, the liked songs' floor) and any other disk go by plain `shutil.disk_usage`. `full(e)`: it ran out.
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
- **A fetched file takes its source's name (`review.py auto`, `dj.fetched_names`, each deck run):** a Soulseek or
  free-download file is written with the SoundCloud (or Spotify) name it was fetched for, once `review.doubt` finds
  it is that song (a placeholder artist like "Promo" counts as empty, `NOBODY`); the artist's own file keeps its
  title (credit.py). Deck rows written before the fix follow (`rownames.py`: what each library shows, from
  `shown.py` and `engine.names_there`, joins `named`); a row follows only where it shows a name the song went by, what The Crate last wrote there, or (artist only) a placeholder; anything else, a name typed or trimmed on a deck, is kept (`hand`, `names-shown.json`, per stick by `usbcopy.ident` as the other hand-edit records).
- **The same song twice (`twins.py`, `twins.json`; in `dj.once()` after the names):** one from SoundCloud and one
  from Spotify Liked Songs (or two fetches) that are the same song (the title and version by `freedl.title_parts`/`version_of`, the rule `freedl.have` uses, a
  whole artist name shared ("Lil Baby" is not "Lil Durk"), within 1 s) become one file: the best (lossless, then 320, the artist's own upload, the name that
  fits, the older) stays and sits on both lists; the other goes to the Trash, off the USB and out of rekordbox on
  the Mac; its link stays on record so it is never fetched again. 1 to 3 s apart, or a name that says another
  version: one line on the song's row (Listen to the other, Yes, make one / No, keep both). As good copies: the one with his cues or grid stays, then SoundCloud's; the kept file takes the SoundCloud name (`review.sources`). A copy whose rekordbox row on the Mac holds his own beat grid (not the other copy's, nor
  a fresh count's, within 0.05 BPM and 20 ms) or a hot cue bank-list place is asked, never merged (`twins.apart`, from
  `rekordbox-facts.json` that `rekordbox.py` writes each run); one found only at the write keeps its row (`held`) and
  `twins.unheld` brings its file back as the question; on his Yes (`sure`) its bank-list places move to the kept row. An artist in front of a SoundCloud title ("X - Song") is left out when matching. The artist's own upload is never thrown out unasked.
  Before a copy's row leaves a deck library, its playlist places (his own lists too), rating, colour and My Tag pass to
  the kept copy's row (same spot; the ledger reads it as the same song, `ledger.plan(swap=)`), and a row waits while
  the kept copy has none; a USB row is matched by name and size (`twins.handed`); a link merged twice passes on to
  the file that finally stays (`twins.passes`).
  Undo in the ⋯ menu brings the copy back and never asks again.
- **Don't get this song (`ignore.py`, `ignored.json`; ⋯ menu on both pages; Options on `/dj`, "Deleted songs", Restore):** a song he never
  wants, keyed by its SoundCloud or Spotify link (or its name when no link is known). The file goes to the Trash and
  leaves the USB (`usb-thrown.tsv`) and rekordbox on the Mac (`rekordbox-forget.txt`, taken out by `rekordbox.py`
  `forget()` only once rekordbox is closed; Delete queues it too); the sync never downloads it (`ytfilter`), and the
  to-get list, Soulseek, free downloads, Spotify Liked Songs and a friend's USB skip it (`ignore.prune`,
  `Ignored.has`, also by its "artist - title"); the same song come in under another link goes to the Trash (`sweep`,
  each sync). Delete everywhere and Remove from Mac put it there; Restore brings its file back from the Trash too.
  Undo (`skipped.py`, `app.unskip`, one path for the toast, the main page's Skipped tab and Restore): a skip gets its
  own to-get line back (`line` in `ignored.json`); a thrown-back file (`thrown-back.json`) comes back from the Trash with
  its records, never over a newer copy, else the song is looked for again; never twice on the list.
- **Remove from USB / Remove from Mac / Delete everywhere (`removed.py`, `removed.json`; ⋯ menu and the ticked-songs
  bar on `/dj`, one confirm line and one Undo per press, the list in Options):** "usb": its same-size copy goes to the
  USB's Trash (`usb_tidy`) and `usb.sh` never copies it again (`removed.py filter`); kept on the Mac. "mac": the file
  to the Trash, on the never-get list (`ignore.py`), out of rekordbox on this Mac (`forget()`), kept on the USB and
  in its decks' libraries (`dj.deck_lists`, the row as it was; `friend.prune` keeps its record); nothing deletes the
  USB's copy; on a song already off the USB it is "all". "all": both; the main page's Delete is this. Undo brings
  the file back from the Trash (never over another file), takes back its USB-trash note, and the song may be got
  again. A "usb" record follows a rename or conversion (`removed.follow`). Rows show a small Mac or USB tag for songs on one side only.
- **The maker is credited (`credit.py`, `scnames.py`):** a SoundCloud song whose artist lacks its maker (the
  uploader, when the title names them or it's their own upload; never a label's re-post) gets them joined on
  ("Selena Gomez, COSTA"); its title stays as the file has it, file names stay. Found only by its source link or
  its exact "uploader - title" file name, never a guess by title. Last step of every deck run (`dj.convert`, so a
  new MP3 gets it) and in the sync; `naming.apply` never writes a name without it (`credit.keep`). Undo is the
  page's name Undo (`names.json`); an undone or since-changed name stays (`credit.json`). `scnames.py` keeps each
  track's name once seen (`sc-names.json`; one not found is asked again after a week, `sc-asked.json`).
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
  difference is an edit there; the newest edit wins per slot (an MP3's first run in step with Engine: rekordbox's cue wins a pad both hold, Engine's goes to Undo); a missing cue is sent, never deleted; replaced
  values go to `cues-history.json` and the page's Undo (`dj.py --cues-back`) puts the last run's back. rekordbox's
  files are written only while it is closed (`app.py` runs `dj.py` when it closes). An MP3 starts at a different
  sample in Engine (ffmpeg's gapless trim) and rekordbox, so `mp3clock.py` times each file once (rekordbox's PWV3
  waveform against ffmpeg's, snapped to a start the decoders can have, within 1 ms; `mp3-clock.json`, by its sound, so a tag edit keeps it; timed again when rekordbox re-analyses it) and `cues.CLOCK` shifts Engine's side by it; an MP3 it can't time, and M4A, stays apart from
  Engine, named on the page. Not carried, and said on the page (`cues-unmapped.txt`): memory cues to Engine, beat
  grids. A USB .DAT that rekordbox 7.3 left broken (a hot cue outside its list: no waveform, no cues there; it does this to its own exports
  too) is made
  whole each run (`cues.anlz_ok`, `anlz_mend`; `rekordbox_usb.mend`), cues kept, backed up, any song's on the USB
  (outside The Crate's folder too, only when broken); one that can't be mended so, and any USB song whose .DAT, .EXT
  or .2EX is missing or blank (`cues.anlz_lacking`, `anlz_blank`: no grid, or a flat waveform), gets the same song's
  analysis from rekordbox on the Mac when that one is good (`from_mac`: same file name and size, path set to the USB's
  song, the USB's cues put in, all three files or none, backed up `mac-anlz-*`, read back, once rekordbox is closed); never a
  step for him (rekordbox can't analyse a USB song). Also while rekordbox is open (only files untouched 60 s, `SETTLE`: rekordbox never holds
  them open; its databases still wait), and every minute while it is open (`app.usb_mend`, `rekordbox_usb.py mend`,
  library only read). Tests must set `REKORDBOX_DB` to a scratch copy. Not yet tried on a real deck.
- **Close rekordbox to finish (`waiting.py`, `rekordbox-waiting.json`, `rbwait.js`):** what only a closed rekordbox
  can take (`rekordbox_usb.waits`, cues' `heldSongs`) is counted; one Mac notice per plug-in or bigger batch, a banner
  on both pages (Quit rekordbox, Later), "USB ready" once done. rekordbox, Engine DJ or Serato closing runs `dj.py` at
  once (`app.rekordbox_closes`). Analysis mended on the USB while rekordbox is open (`rekordbox_usb.mend`) is right on the stick, but rekordbox keeps
  showing what it read before (blank waveform) and has no way to be told to look again: `waiting.swapped` gives one
  Mac notice and the banner "Restart rekordbox" (quits as Cmd+Q, the USB is finished, `waiting.told` opens it again). A genre typed in rekordbox on the USB becomes his pick too (`rekordbox-usb` in
  `dj.seen`); `test_hand_edits` holds one test per hand-edited field.
- **His playlist edits stick (`ledger.py`, `dj-lists-written.json` under `.lists.lock`, per library id and stick):** what The
  Crate last wrote to each playlist in its folder (JL, genre lists, All songs) is kept; a song he adds, removes or
  reorders there in rekordbox (Mac, `exportLibrary.db`), Engine DJ or Serato stays, a list he deleted isn't remade,
  only songs new to the library are added; when unsure it is his. `export.pdb` with his edits is left alone (PROBLEM:
  re-export from rekordbox). Gone rows go only when The Crate took the file off; a moved file is re-pointed
  (`dj.moved`, renames too). The USB: only The Crate's own copies (`usbcopy.py`, `usb-copied.json`) are swapped,
  trashed or filed, and a song he deleted there isn't copied back (keyed per stick by its `.thecrate` mark, a
  reformatted or same-named stick is a new one; `usbcopy.follow` carries Mac moves). A library made anew (another
  rekordbox DBID, a rebuilt `_Serato_`) gets the folder again; a folder he deleted stays deleted. Liked Songs are filed once (`liked-filed.json`).
  A Serato line waiting for its file stays its song's, so the crate keeps The Crate's order; a record from before that is
  put right only on proof in the sync copies (`serato.own_again`). Tests: `test_handmade`.
- **A SoundCloud list never shrinks by accident (`keeplists.py`, `dj-sc-rows.json`; `tobuy.py --keep`):** the sync
  keeps a track's last `.listing` row while it is still in `.playlist` (all of them when `.playlist` is empty); a file
  whose row is missing anyway gets its last row back while its link is in `.playlist`; a list that would still lose
  over 10% in one run keeps its last membership and logs one `LIST PROBLEM` line. No song moves between USB folders
  while rekordbox is open (`layout.arrange(held=)`, `.usb-held`, said once). Tests: `test_list_guard`, `test_listing`.
- **Beat grid edit (`gridedit.py`, the Cue Editor's Grid row in `cueeditor.js`, `/api/dj/grid`):** rekordbox's GRID
  EDIT: 1.1 here, shift 1 ms (Shift 10), Narrow/Widen 0.01 BPM (Shift 0.1), ×2/÷2, TAP, To cue, Reset, Undo, the
  same ⌥ keys; edited lines blue, red bar marks. Kept as (BPM, a downbeat in ms on rekordbox's clock) in
  `grid-edits.json`; `dj.grids()` (before `tempo.settle`) writes it exactly into rekordbox on the Mac (PQTZ, PQT2
  taken out, master.db BPM; only while closed), the USB's rekordbox library, Engine DJ's `beatData` (deck-analysed
  rows; The Crate's own follow the settled grid) and Serato's BeatGrid tag on each Serato USB's copy (spare room
  only). A grid moved later in any of them is adopted (newest wins); replaced grids go to `grid-history.json`.
  `tempo.py` ranks "you" first, so tempo, Engine rows and smart cues follow. MP3s via the measured clock. Tests:
  `test_gridedit.py` (scratch copies only). Not yet tried on a real deck.
- **Traktor and VirtualDJ on this Mac (`otherdj.py`; options `traktor`, `vdj`, on):** only for an app installed in
  /Applications or ~/Applications (`installed`; a test sees none unless it sets `CRATE_APPS`), its row and switch only
  then (`status`, `otherDj`). Libraries: Traktor's newest `collection.nml`, VirtualDJ's `database.xml` and `MyLists`.
  One way, The Crate to the app, only what's missing: songs, "The Crate" playlists (`ledger.py`'s known lists: his
  edits stay), TEMPO/grid marker/key where it has none (never `LOCK="1"`). Cues both ways through `cues.py` (places
  `traktor`, `vdj`; `other_take` imports through `GUARD`, must ask; `otherRead` marks a song read, so the first read
  holds every difference for review). Clock: rekordbox's; an MP3 runs ahead by lead − 10 ms (`shift`, as Serato).
  VirtualDJ takes hot cues only. Never while open (`running`, `safesync.apps_open`); backed up first
  (`dj-backups/traktor-*`, `virtualdj-*`), tmp + fsync + os.replace; Sync history diffs each record (`diff`,
  `revert`; parts `nml`, `vdjdb`, `vdjlists`). Not yet tried in either app. Tests: `test_otherdj.py`.
- **Every song on the USB in the Cue Editor (`usbsongs.py` in the analyser's Python, `usbedit.py` its bridge,
  `/api/dj/usbsongs`; page id `usb:<path on the stick>`):** the picker lists the chosen USB's songs outside The
  Crate's folder too (filter: The Crate's / other songs on the USB / also in rekordbox here; search by title, artist,
  file name). Cues, loops and grid are read from rekordbox on the USB (`exportLibrary.db` and the song's analysis
  files), rekordbox on the Mac (same file name and size, one row only), Engine DJ and Serato's tag; the newest is
  shown and a place that differs is said. Save writes only what changed into each, backed up first, read back,
  rolled back on a problem; behind the `usb_ask` gate and `.dj.lock`; an open app's part waits in `usb-edits.json`
  (banner) and `usbedit.flush` sends it when the app closes (`app.rekordbox_closes`), per stick (`usbcopy.ident`) and
  file size, never over a cue or grid set on a deck since the page read the song (`edit_for`, `grid_for`); a failing
  place is tried 5 times, each a USB CUES PROBLEM. The song itself is never moved, renamed or deleted; Serato's tag
  only in its spare room (size kept, written on a copy swapped in, time moved on). `export.pdb` holds no cues: not touched.
  Grid Undo/Reset are for Mac songs. Tests: `test_usbsongs.py`. Not yet tried on a real deck.
- **Smart cues (`smartcues.py`, through `cues.py`; option `smartCues`, on):** as he cues (`phrased()`, step
  `grid: "phrase"`; `"free"` is the older setter): A is 1.1 Bars, each section counts from its own real drop, Build-up N
  a phrase (8 or 16 bars) before Drop N (a drop is where the bass is full: `full` dB), Drop N Hit for a fake-out, Breakdown, Outro; at most
  8, kept 1.1 → Drop 1 → Build-up 1 → Drop 2 → Build-up 2 → Outro → Breakdown → Hit (`FIRST`). Lines from
  rekordbox's PSSI phrases, else the song's energy on its downbeats; results in `smart-cues.json`. Only empty hot pads (in time order; when some pads are his, by importance: `cues.IMPORTANCE`), skipped within a bar of his cue; full pads → rekordbox memory cues.
  **Cue layout (option `cueLayout`: `parts` "Song parts", as above and the default; `drops` "Count back from the drops",
  `droplayout.py`; Mac: Smart cues ⋯, phone: a playlist's ⋯; a pick only sets it):** D Drop 1 and H Drop 2, the rest
  counted back in bars: C, G Buildup (8, yellow), B Intro (16), F Breakdown (16, blue), A, E 32 before Drop 1 / 2 (green);
  drops red; every name ends with its bar (`droplayout.name`). A pad before bar 1, or E to G on or before Drop 1, stays
  empty; one drop: A to D. With it, `IMPORTANCE` and `FIRST` don't apply. Auto cues: `dropfind.py` finds the drops and
  `lay()` puts them on after the normal run, only when it's sure of every drop the song has; else the whole song keeps
  its cues and is under Drops to check (`to_check`: guess, tap opens it there). Never a song with cues of yours, nor one
  with cues in a playlist set to Keep its cues as they are (`dj.kept_songs`, `cueKeep`: no redo either).
  **Fill in from my drops** (`run`; its buttons show only with `drops`): a song whose only hot cues are your D and H (or
  D) gets the rest. H is Drop 2; only on a short song (`SHORT` bars) that surely winds down there is it the Outro
  (`dropear.py`), never a question. A song with any other pad only gets names on pads without one (`unnamed`): D Drop 1,
  H Drop 2, the others by their letter with their real bar, A and E with their real count ("30 before Drop 1"); a loop, a
  pad after the last drop or a song with no drop known stays blank and is listed. No pad of yours ever moves. Tests:
  `test_drop_layout.py`.
  Serato: only each Serato USB's copy, in its tag's spare room, written on a copy swapped in (`seratoswap.py`: same size, so `usb_tidy` never swaps
  it; its time moved on so backups see it; still The Crate's copy in `usb-copied.json`), noted per USB (`serato@<USB>`); the Mac's file is never changed.
  **His vs The Crate's:** a cue is his unless The Crate put it (`smartedit.placed`) and every library holding the
  song's smart cues still holds it at The Crate's time and name (`cues.smart_ours`, 2 ms; a page edit marks the point
  `you`). Raising `smartedit.VERSION` redoes once (`redo_due`, stamped `re`) every cued song with an untouched Crate cue,
  inside the normal deck run (USB in, rekordbox closed, backups first): `dj.relearn` first runs Learn (marked songs
  ×`cuelearn.WEIGHT` + every song with a part cue of his, `cuelearn.others`), then `smartcues.rerun` moves only the
  unlocked ones (`cues.smart_lock`); new parts go in empty pads (`fill`) only where no cue is his. Tests: `test_cue_redo.py`.
  One of The Crate's own cues changed by hand in any library or on the page (moved, renamed, colour or name off, another pad,
  taken out) sets the song's `touched` (`cues.smart_yours`, read against what that library held after the last run): no redo
  takes it from then on; Add auto cues clears it. Not a change: what a stopped run wrote (`cues-sending.json`: never a
  cue you changed), an MP3's start measured anew, a song back in a library without cues. The person is never asked
  whether they changed cues.
  A song on a deck is never redone by a raised VERSION alone (`REDO_ON_DECK`): the page's button **Redo N untouched
  songs** (`redo_older`, scope `older`) offers every song made by older rules or an older learnt style (`re`, `rst`; no
  mark = no style) that holds no cue of his, none waiting in `cue-edits.json` either (`cueedit.waiting`), and is on a
  deck (`away`); his press and its confirm start it. Undo stamps both, so it's offered again only for something newer.
  The page runs on a Python without numpy: nothing `dj_state` calls may import `smartcues`. Tests: `test_redo_auto.py`,
  `test_redo_guard.py`.
  **Lines, every auto cue:** where a song's drops share a count, each cue sits on bar 1+8k from 1.1, the first
  downbeat with the grid carried back to the start (`smartcues.carried`, as `smartedit.bar` and the Cue Editor count; or
  another offset the whole song shares: `phase`); where they don't, each section has its own lines, 8 bars apart, from
  the bar its bass really comes in on (`smartcues.sections`; a drop with no rise goes to a clear one 1 to 3 bars off).
  Off-line parts snap to the nearest line (tie: the heard change), clashes keep the more important cue and move the
  other one line (Build-up back, else on) or drop it (`smartcues.lines`); the check is `off_lines`. Only a "Drop N Hit"
  (a fake drop's real hit: sub-bass jumps right after a short dip) may sit off a
  line, and only on a pad left free. **Style:** `cuelearn.shape` (his habits in bars and part names) per genre group
  (`cuelearn.GROUPS`, the song's main genre; under `MIN_GROUP` songs → the overall style) goes to `style.json`
  (version, updated, bars and names only: `clean`); `load_style` takes a newer `style-cloud.json`/account copy;
  `summary` is the anonymous one to pool; `smartcues.learnt(dir, rel)` reads it.
  **Colour follows the name, whatever the pad** (`smartedit.part_color`, `cues.tint`): a deck's own pad colour
  (`DECK_DEFAULT`) or none is nobody's pick; a sync colours The Crate's own cues, yours only in a song you asked to redo.
  `cuecheck.py` counts cues whose name, bar and colour disagree after each sync (`cue-check.json`).
- **The Crate on the iPhone (`phone.py`, `m.html` at `/m/`, `sw.js`, `manifest.webmanifest`):** reached only over
  Tailscale (`python3 phone.py setup`: `tailscale serve` HTTPS to 127.0.0.1, tailnet only; never Funnel, never
  0.0.0.0); the page lets in only its tailnet name (`phone.json`) with Tailscale's own login header, the owner's.
  Add to Home Screen; song list (Needs review = smart cues not yet ✓), waveform, 8 pads (tap: set, or play from it;
  hold: ±1 beat, move/rename/delete), memory cues (same, `+ Memory`), ✓ looks good (`phone-reviewed.json`). The
  songs in the list view get their cues and a half-detail waveform (`phone.lite`, 75 slices/s; `wave=0` cues only)
  kept on the phone in the background every 6 h, so every song can be reviewed offline; "N edits waiting to sync"
  + Sync now. `sw.js` waits 4 s for the Mac, then opens the kept page. An open page updates itself: back on screen
  (and every 15 min) it asks `/m/version.json` (the page's fingerprint, also from `cloud/build.mjs`) and loads the newer
  one once nothing is going on, or offers Update. A saved song is never fetched twice: a rename, a move or a half-finished
  save keeps the sound by its version (`moveKept`, `keepSound`); only a replaced recording is. "Take these" keeps a 128k AAC copy (ffmpeg, made on the
  fly, never kept on the Mac) and the song's cues, grid and waveform on the phone; offline edits wait there and go back
  through `phone.sync` (`phone-sync.json`, one record per edit id, never merged twice): per pad, newest edit wins and
  the other is kept, with Swap and Undo, then `cueedit.queue` and on to every library as a Cue Editor save. The page talks only to
  one server address (`localStorage` `crate.api`, empty = the page's own), so the queue and `phone.merge` can later
  point at another store; tailnet requests reach only `/m/*`, `/play`, the icons, and read-only the decks' playlists
  (`/api/dj/playlists`, the song list's filter in their order) and covers (`/art`).
- **The Crate cloud (`cloud/`, `cloud.py`; DEPLOY.md):** the same `m.html` served by a Cloudflare Worker (D1 + R2) on
  Michael's own personal account, so the phone needs no Tailscale and no Mac of ours online. Never Almari's
  Cloudflare: `cloud/deploy.sh` signs in from `~/.config/crate-wrangler` and refuses @almari.store. Each Mac connects
  with a device code (Options > Connect) and `cloud.run` sends what changed (cues, `phone.lite` waves, 128k AAC,
  covers, the decks' playlists) and takes the phone's edits back through `phone.sync` (newest wins, Undo kept).
  Invite-only (`deploy.sh invite`, or the front page's Ask to join, approved by the administrator: `signup.js`), every query scoped to the signed-in account, per-account (none for the administrator's own: `spend.js isAdmin`) and whole-cloud caps
  in `wrangler.toml`. Tests: `cd cloud && npm test` (Miniflare), `test_cloud.py`.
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
- **Health check (`health.py`, `health.json`, the card on `/dj`):** after every deck run (detached, `.health.lock`):
  every song on the Mac and the USB played through to the end (ffmpeg, else afinfo; cached by size and time in
  `health-cache.json`), every ANLZ .DAT/.EXT/.2EX on both read as the decks do (`cues.anlz_ok` and pyrekordbox),
  exportLibrary.db, export.pdb, Engine's databases, Serato's crates and the Mac's master.db checked whole, every row
  pointing to a file that is there, and no song twice on the USB. Puts right only (on the USB, only copies The Crate put there itself: `usbcopy.mine`; his are listed): a song copy that won't play when its
  twin does (a copy The Crate made: same top-level name, time within 2 s; good one copied beside it first, then the
  bad one to the Trash), a broken analysis file of any song (`cues.anlz_mend`; the Mac's only while rekordbox is
  closed); never
  while rekordbox is open (asked again before each write; analysis files aside, settled 60 s), never past the
  `usb_ask` gate, never a rekordbox row deleted. `.dj.lock` is held only per write. Only good results are cached
  (USB songs played again after 30 days). The rest is listed; HEALTH PROBLEM is logged only for newly broken items
  (`said`) and never hides a deck's own PROBLEM. `--read-only` changes nothing and logs nothing.
  Songs twice on the USB are only found and counted by the check, a sync or plugging in: his one Merge in Duplicates
  (one confirm naming each file that goes and their size, one Undo) makes them one, never anything else (`usb_twins.py`,
  `usb-twins.json`). Two kinds go in it: the same sound twice outside The Crate's folder (a rekordbox export's "1405 -
  X" and "1665 - X"; `samesound.py` compares the audio without its tags; the copy with his cues stays, else the one in
  more lists), with a second copy in The Crate's folder no deck lists; and a Crate song also there as an older copy,
  even another encode (same name and version words, same length, both decoded and lined up; The Crate's stays). Only the
  pairs the confirm showed, on that stick, each unchanged and its sound read again; a file that changed stays, its rows
  put back. `usb_dedupe.py`: every library's rows, lists, tags, history, Engine's PerformanceData and Serato's crates
  pass to the copy that stays; all four libraries copied aside to `usb-dedupe-saved/` and put back on any failure; only
  while rekordbox, Engine DJ and Serato are closed and no library changed since it was read (`Decks.still`, asked again
  right before the write). The Undo is on disk and on the page before the first library is written, and each Trash
  place before its file moves (`Undo.going`): a merge or an Undo cut short (USB pulled, killed) says so and one Undo
  finishes it; the stick is asked for again (`pulled`) before anything counts as gone. Different cues, ratings or colours
  on the copies, an analysis file or Serato tag that can't be read (FLAC, M4A), cues or a grid of his on the older copy,
  or a library listing only the one that would go: they stay, listed with why. Try a change on copies first:
  `tools/rehearse_usb_doubles.py`. Analysis files no USB library
  names, untouched an hour, go to the USB's Trash ("Stray analysis files"); The Crate's lists must hold the same
  count in every deck library and no "Pop (1)" copy may be left ("Playlists", fixed by the next deck run). `gig` in
  health.json sums up the USB alone ("gig ready", the line and one Put it right on the card).
- **A damaged song gets a good copy (`swap.py`, `dj-replaced.tsv`):** a Mac song the health check finds doesn't play
  through (a timeout isn't damage), with no good twin, goes on `better.tsv` (column 2 `damaged`, the length its
  SoundCloud or Spotify source gives, never the file's own) so Soulseek looks for it now (and the sync for the
  artist's original); the damaged file stays to play. By itself only for a copy The Crate fetched (`fetched.tsv`);
  his own (bought, by hand, edited) waits for "Get a good copy" on the health card (`/api/dj/health-get`). A copy
  that lands must play through and be no lower quality (`swap.worse`), else thrown back and looked for again;
  `swap.replace` lines the two up by their sound (FFT, numpy in the analyser's Python: at the start, a third and two
  thirds in, each a clear winning peak, all agreeing) and moves his cues (`cueedit.queue`) and grid (`gridedit.put`;
  the old file's edit kept until `swap.done`, so a retry never writes the analysed grid over his) by the
  difference, notes `old<TAB>new<TAB>ms` so `dj.follow` carries every record and deck row through any conversion
  (not `okmark`), then the old file goes to the Trash and off the USB (`usb-thrown.tsv`). Copies that can't be lined
  up surely, on a song with cues or a grid, wait for "Use it anyway" on the health card (`swap-ask.json`,
  `/api/dj/swap-ok`; cues then stay where they were; meanwhile the copy is kept out of the library, the USB and
  the conversions, `swap.pending`, and not played or lined up again). The source's length outlives the to-get list
  (`.lengths.json`, Spotify's from `.spotify-cache.json`). The original replacing a Soulseek copy (`soulseek.prepare`)
  does the same, only once it plays through (a damaged one to the Trash, the copy kept; neither playing:
  `originals-damaged.json`, not tried again until it changes). Tests: `test_swap.py`.
- **Club check (`club.py`, shown on the Library Manager page):** would the music play on a club's Pioneer decks: the
  USB's format (from `mount`; FAT32 or Mac OS Extended is read by all, exFAT only by the newest), FLAC (older decks
  skip it), songs no club deck plays (32-bit, or above 96 kHz) or only the newer ones do (above 48 kHz), whether the songs are in the USB's own rekordbox library (`dj-rekordbox-usb.json`, the newest decks),
  and whether each song's file name is in the USB's older rekordbox library (`PIONEER/rekordbox/export.pdb`: the
  CDJ-3000, CDJ-2000NXS2 and earlier; rekordbox's own export makes it, `rekordbox_pdb.py` keeps it up). It only looks: it never changes the USB or rekordbox, and never formats anything.
- **The Mac app (`mac/`, `edition.py`):** `mac/build-app.sh` makes "The Crate.app": a Swift launcher
  (`TheCrate.swift`: menu-bar item, and the `app|sync|usb` jobs launchd runs, as Crate Helper does), its own Python
  (dj-setup.sh's pinned release), Sparkle 2 for updates (sha256 pinned; on only with a feed URL and public key), and
  the code copied into `~/Library/Application Support/The Crate/` (records there are never touched; the code is checked byte for byte at every start, stray code moved to `Old code/`, and a job won't run on a copy that isn't whole; Python runs with no user site or `.pyc`). Only tracked files go in. Same launchd
  labels; it refuses to take over a git install's jobs. The friends' app (`CRATE_EDITION=friends`, the default,
  `edition.json` `{"app": true, "downloads": true}`) has everything a git install has, SoundCloud and Soulseek
  downloads included (Michael, Dec 15); git updates are off (update.sh; the page's Update opens `thecrate://update`),
  and the page fetches yt-dlp and sockseek itself on a fresh Mac (`ytdlp.sh`, `sockseek.sh`; `CRATE_NO_TOOLS` in
  tests). The hiding (`CRATE_EDITION=paid`, `"downloads": false`: no downloads, no Soulseek scripts, app.py refuses
  the Soulseek sign-in) stays, switched off, only for a later paid edition with billing. `mac/sign.sh`: Developer
  ID, notarize (keychain profile, never a password), DMG, appcast. `mac/sign.sh --friends`: no Developer account,
  the ad hoc build as a DMG with `mac/FRIENDS-INSTALL.md` (Privacy & Security > Open Anyway); refuses a paid build.
  Updates: Sparkle installs by itself (hourly check, `SUAutomaticallyUpdate`, installed at once) from
  `https://github.com/MichaelTranB/soundcloud-sync/releases/latest/download/appcast.xml`; `mac/release.sh` builds,
  zips, signs the appcast (EdDSA key from `CRATE_SPARKLE_KEY`, a key file or the Keychain, never the repo) and makes
  the DMG; only `--publish` puts it on GitHub. Ad hoc signed updates work (Sparkle checks the EdDSA signature). A
  build with another `CRATE_BUNDLE_ID` is a trial: never registers jobs. Tests: `test_edition.py`, `test_macapp.py`
  (`CRATE_BUILD_TEST=1` builds; port 4794, temp `CRATE_HOME`, no jobs registered).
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
 (re)creates the three launchd jobs. Run it after moving the folder. Friends install from the
  cloud's `/get`, shown only signed in (let in; signed out it has just Sign in and Create account): on a phone the Add to
  Home Screen steps, on a Mac the one line in `get.sh` (README) + 3 steps, or with a release out Download for Mac
  (`/get/mac`: its TheCrate.dmg, `MAC_DMG` overrides) + 4 steps worded as macOS words its buttons (the approve email
  links `/signin?next=/get`). **Invite a friend** (the Mac's Admin and Options, the phone's Admin and account, `/link`)
  shares the cloud's own front page, its address never written in the code; only the administrator approves, on the
  phone or in the Mac's Admin (`/api/mac/admin/requests`, `/request`). get.sh is piped from main, so it stays
  tiny and safe to paste as text too (no `#`, `!`, `'` or `exit`; one `{ }` block); it waits for Apple's tools by itself. The
  first install opens the page in front of Terminal and adds the Dock icon once (`.in-dock`); Full Disk Access is the
  page's "One switch left" card, only while a SoundCloud sign-in needs it. Tests: `test_install.py`. `uninstall.sh`
  removes it, music stays.
- **What's new (`whatsnew.json`, `whatsnew.py`, the notice in `alive.js`):** after an update the next page open says "The Crate
  updated" once per version (seen kept in `whatsnew-seen.json`), with "What's new" listing the lines added since.
  **Every user-visible PR adds one plain line under today's date** (everyday words, no file names); never reword an
  old line (a changed line shows again). Small fixes add nothing. `test_whatsnew.py` fails if the file doesn't parse.
- **Music lives in** `~/Music/SoundCloud Sync/`. State (`playlist.txt`, `usb.txt`, `archive.txt`, logs) is git-ignored.
- **Sign-in:** standalone, no Claude needed. yt-dlp borrows the SoundCloud sign-in already in his browser (`browser.txt`, Chrome by default). macOS blocks reading it unless the job runs through Crate Helper (`crate-helper.c`, built by install.sh) with Full Disk Access on; without it the sync runs signed out and the page says so. SoundCloud's sign-in lasts about a day, so originals need soundcloud.com opened in that browser within a day. The page's status is one answer (`app.sc_status`, banner and chip alike): Sign in pressed or the page back in focus asks for a check at once (`ask_signin`, one at a time, at most every 10 s), "Checking…" until a check started after the ask answers (never for the background checks, so a real "Not signed in" keeps its button); a check newer than the sync's own reading (`signin.log`'s time) wins, and a sync that ran signed out syncs once more when it ends (`resync`, at most once an hour). Tests: `test_signin.py`.

## The one rule
Anything goes to get the download files, ensure its high quality
