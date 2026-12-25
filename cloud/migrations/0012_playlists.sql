-- Your own playlists ("My playlists"), kept on the account so the phone can change them while the Mac is off
-- (mylists.js): one row a playlist, so a change writes one row. users.lists_v goes up by one with every change.
CREATE TABLE playlists (
  user_id TEXT NOT NULL,
  id TEXT NOT NULL,                  -- the Mac's own id for it (my-playlists.json), or one the phone made
  name TEXT NOT NULL,
  usb INTEGER NOT NULL DEFAULT 1,    -- on the USB and the decks too
  smart INTEGER NOT NULL DEFAULT 0,  -- fills itself on the Mac: only shown here
  items TEXT NOT NULL DEFAULT '[]',  -- its songs in order: a path, or {link|url, artist, title} still on its way
  n INTEGER NOT NULL DEFAULT 0,
  pos INTEGER NOT NULL DEFAULT 0,
  t REAL NOT NULL DEFAULT 0,         -- when it was last changed (where the change was made)
  gone REAL NOT NULL DEFAULT 0,      -- when it was deleted (0: it's here); kept 90 days
  ops TEXT NOT NULL DEFAULT '[]',    -- the last changes taken, by id, of each phone (mylists.js): one sent twice counts once
  PRIMARY KEY (user_id, id)
);
ALTER TABLE users ADD COLUMN lists_v INTEGER NOT NULL DEFAULT 0;
