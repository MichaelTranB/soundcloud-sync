-- Sync history away from home (safe.js): the account's Mac tells its Sync history here (users.safe_status, when:
-- safe_at), and an Undo, Redo or Undo the rest pressed on the phone waits here, one at a time (users.safe_ask), until
-- that Mac takes it on its next run (GET /api/mac/state's safe) and says it did (POST /api/mac/safe's took).
ALTER TABLE users ADD COLUMN safe_status TEXT;  -- {rows, rest, later, undo, mac, took} from the Mac
ALTER TABLE users ADD COLUMN safe_ask TEXT;     -- {n, op, id, redo, at, mac}: the phone's one waiting, or NULL
ALTER TABLE users ADD COLUMN safe_at INTEGER NOT NULL DEFAULT 0;  -- when the Mac last told it (seconds)
