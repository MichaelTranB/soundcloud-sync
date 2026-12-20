-- How far the account's Mac is in sending its songs (cloud.py's progress, POST /api/mac/progress): the phone's one
-- line, "Your Mac is sending your songs: 120 of 2,400", or, when it hasn't heard from the Mac for a while, to open it.
ALTER TABLE users ADD COLUMN mac_progress TEXT;     -- {"n": songs in the cloud, "N": the Mac's songs, "sending": bool}
ALTER TABLE users ADD COLUMN mac_at INTEGER NOT NULL DEFAULT 0;  -- when the Mac last said so (seconds)
-- Which songs the account keeps on its phone (the phone's first question): NULL until chosen; {"all": true}, or
-- {"lists": ["JL 🐉", ...]} (its playlists by name). The Mac sends the sound only for those; every song's details go.
ALTER TABLE users ADD COLUMN phone_songs TEXT;
