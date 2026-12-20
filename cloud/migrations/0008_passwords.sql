-- Email and password accounts (src/password.js). users.pw: 'pbkdf2-sha256$<iterations>$<salt>$<hash>' (base64url),
-- never the password itself; NULL: no password yet (set one from the Mac, or from Your account).
ALTER TABLE users ADD COLUMN pw TEXT;
-- Create account: the password's hash waits with the request; Approve makes the account with it. ticket: SHA-256 of
-- the secret the Mac that asked holds, so it is connected by itself once the administrator says yes.
ALTER TABLE join_requests ADD COLUMN pw TEXT;
ALTER TABLE join_requests ADD COLUMN ticket TEXT;
CREATE INDEX join_requests_ticket ON join_requests(ticket);
-- Forgot password: the administrator's one-time reset link (hash only), a day.
CREATE TABLE password_resets (
  hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  created INTEGER NOT NULL,
  expires INTEGER NOT NULL
);
