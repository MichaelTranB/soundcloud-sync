-- Asking to join (src/signup.js): the front page's form keeps a friend's name and email here until the administrator
-- answers. Approve makes a one-use invite (the same row and /join link as deploy.sh invite); Decline closes it. The
-- address is only for him to see: it never goes on the invite or the account (an address typed here isn't verified).
CREATE TABLE join_requests (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL,                    -- lower case, as typed
  created INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',    -- open, approved, declined
  decided INTEGER,
  invite TEXT                             -- approved: its invite's hash
);
CREATE INDEX join_requests_open ON join_requests(status, created);
-- one open request an address (asked again: nothing new kept, the same answer)
CREATE UNIQUE INDEX join_requests_once ON join_requests(email) WHERE status = 'open';
