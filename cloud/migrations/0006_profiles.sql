-- Profiles: each account's own name (typed at Join, changed on Your account; at most 40 characters). None: the
-- account shows its email's first part (and the administrator's list its invite's label, else its email).
ALTER TABLE users ADD COLUMN name TEXT;
