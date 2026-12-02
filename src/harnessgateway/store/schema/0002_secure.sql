-- 3.0.0: every boundary made explicit. A released file is never edited: this one changes what 0001 made.

-- A session is its starter's, said on its own row, where it was read from its first turn before.
ALTER TABLE sessions ADD COLUMN owner text;
UPDATE sessions s SET owner = (SELECT f.principal FROM turns f WHERE f.session_id = s.id ORDER BY f.number, f.created_at LIMIT 1);
DELETE FROM sessions WHERE owner IS NULL;                  -- one with no turn was never anyone's
ALTER TABLE sessions ALTER COLUMN owner SET NOT NULL;
CREATE INDEX sessions_owner ON sessions (org_id, owner, last_active_at DESC);

-- Folders are kept under their organization from this version on: what was kept the old way is put back from
-- its snapshot, and installed again, the first time it is needed.
UPDATE sessions SET folder_snapshot_id = NULL, folder_used_at = NULL;
DELETE FROM installs;

-- A link to a session's files, by a hash of its token: whose it is, the key it was made with, and until when. It
-- opens nothing once that key is revoked or past its time, and nothing signs it: there is no key to keep.
CREATE TABLE views (
    token_hash  text PRIMARY KEY,
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    session_id  text NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    subject     text NOT NULL,                             -- who made it
    key_id      text,                                      -- the API key they made it with; NULL: they came with none
    expires_at  timestamptz NOT NULL
);
CREATE INDEX views_expiry ON views (expires_at);
DELETE FROM platform WHERE name = 'view-key';

-- Folders whose session is gone: the process that deletes a session holds no folder, so it says which to remove
-- here, in the transaction that deletes the session, and the runner removes them.
CREATE TABLE removals (
    folder  text PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now()
);

-- What was used, by who used it and with which key: '' where it is nobody's in particular (what is stored, an
-- install more than one turn waited for). An organization's use is still the sum of its rows.
ALTER TABLE usage ADD COLUMN subject text NOT NULL DEFAULT '', ADD COLUMN key_id text NOT NULL DEFAULT '';
ALTER TABLE usage DROP CONSTRAINT usage_pkey, ADD PRIMARY KEY (org_id, day, subject, key_id);
