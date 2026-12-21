-- SoundCloud playlists the phone asked to bring onto the USB (scimport.js): kept here until the account's Mac takes
-- them (GET /api/mac/sc), then marked taken. The Mac's word on how each is coming along (found, coming, not sure) is
-- one small JSON list on the account (users.sc_status), shown back on the phone.
CREATE TABLE sc_asks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  url TEXT NOT NULL,
  at INTEGER NOT NULL,
  taken INTEGER NOT NULL DEFAULT 0,  -- when the Mac took it (0: not yet)
  error TEXT                         -- the Mac's reason it couldn't add it, if any
);
CREATE INDEX sc_asks_user ON sc_asks (user_id, taken);
ALTER TABLE users ADD COLUMN sc_status TEXT;  -- [{id, url, title, n, N, coming, unsure, missing, state, error}] from the Mac
