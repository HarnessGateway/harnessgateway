-- The core's schema. Every row that belongs to an organization carries its id, and every transaction on such rows
-- runs with the setting hg.org_id. A community installation has one organization; nothing here assumes that.

CREATE TABLE orgs (
    id          text PRIMARY KEY,
    name        text NOT NULL,
    given_at    timestamptz,                    -- when it was given what an organization starts with; NULL: not yet
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Identities: who or what acts. A user is a human, who signs in with a name and a password (kept as an Argon2 hash)
-- or however an edition signs people in. A service account is not, and acts only through API keys. Each has a role.
-- The core has one user, its admin, made when the installation is set up.
CREATE TABLE identities (
    id            text PRIMARY KEY,               -- user_… or svc_…: the id says which kind it is
    org_id        text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    kind          text NOT NULL CHECK (kind IN ('user', 'service_account')),
    name          text NOT NULL CHECK (name <> ''),
    email         text,
    role          text NOT NULL,
    password      text,                           -- its hash; NULL: this identity signs in with none
    failures      integer NOT NULL DEFAULT 0,     -- wrong passwords since the last right one
    locked_until  timestamptz,                    -- until when no password is tried at all
    active        boolean NOT NULL DEFAULT true,
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX identities_name ON identities (org_id, lower(name));

-- A login: what a user who signed in holds. Only a hash of its token is kept, with whose it is and when it ends.
CREATE TABLE logins (
    token_hash  text PRIMARY KEY,
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    identity    text NOT NULL REFERENCES identities (id) ON DELETE CASCADE,
    expires_at  timestamptz NOT NULL
);
CREATE INDEX logins_identity ON logins (identity);

-- API keys: programmatic access. Only a hash of a key is kept, with its last characters: by those, someone who finds
-- a key knows which it is. A key belongs to one identity (`subject`), of either kind, and acts as it; it says who
-- made it, and may be limited: to the patterns of actions in its scopes (none: it is not limited), and until a time.
CREATE TABLE keys (
    id            text PRIMARY KEY,
    org_id        text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    name          text NOT NULL,
    hash          text NOT NULL UNIQUE,
    subject       text NOT NULL,
    created_by    text NOT NULL,
    hint          text NOT NULL,
    scopes        jsonb NOT NULL DEFAULT '[]',
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz,
    last_used_at  timestamptz,
    revoked_at    timestamptz
);
CREATE INDEX keys_subject ON keys (org_id, subject);

-- Providers, environments and harnesses: one shape. `spec` is the definition; `sealed` its secret values, by name.
CREATE TABLE resources (
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('providers', 'environments', 'harnesses')),
    name        text NOT NULL,
    spec        jsonb NOT NULL,
    sealed      jsonb NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, kind, name)
);

-- A package archive that was added, by the digest of its files. Its bytes are in the blob store.
CREATE TABLE packages (
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    digest      text NOT NULL,
    bytes       bigint NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, digest)
);

-- A package installed for an image: once, whichever environments name that image.
CREATE TABLE installs (
    id          text PRIMARY KEY,
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    digest      text NOT NULL,
    image_id    text NOT NULL,
    status      text NOT NULL CHECK (status IN ('pending', 'ready', 'failed')),
    log         text NOT NULL DEFAULT '',
    bytes       bigint NOT NULL DEFAULT 0,      -- what it installed holds on the data volume
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (org_id, digest, image_id)
);

-- Uploaded files: what a request's input may name. A file is its uploader's. Their bytes are in the blob store.
CREATE TABLE files (
    id          text PRIMARY KEY,
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    owner       text NOT NULL,
    filename    text NOT NULL,
    purpose     text NOT NULL,
    bytes       bigint NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX files_owner ON files (org_id, owner, id DESC);

-- A session is a chain of turns on the same two folders. It is whoever sent its first turn's.
CREATE TABLE sessions (
    id                   text PRIMARY KEY,
    org_id               text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    owner                text NOT NULL,                 -- whoever started it: a session is its starter's
    title                text NOT NULL DEFAULT '',      -- the beginning of the first thing its user said
    head_turn_id         text,
    forked_from_turn_id  text,
    folder_snapshot_id   text,                         -- what its folders hold, where a driver keeps them; NULL: unknown
    folder_used_at       timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now(),
    last_active_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sessions_active ON sessions (org_id, last_active_at DESC);
CREATE INDEX sessions_owner ON sessions (org_id, owner, last_active_at DESC);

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

-- Folders whose session is gone: the process that deletes a session holds no folder, so it says which to remove
-- here, in the transaction that deletes the session, and the runner removes them.
CREATE TABLE removals (
    folder  text PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now()
);

-- A turn is one Responses request. The waiting ones are the queue; a runner takes one and keeps saying it is alive.
CREATE TABLE turns (
    id                 text PRIMARY KEY,
    org_id             text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    session_id         text NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    parent_id          text,                           -- may be a turn of another session: a fork
    number             integer NOT NULL,               -- its place in its chain, from 1
    status             text NOT NULL CHECK (status IN
                           ('queued', 'in_progress', 'completed', 'failed', 'cancelled', 'incomplete')),
    reason             text,
    code               text,
    message            text,
    incomplete_reason  text,
    environment        text NOT NULL,
    harness            text NOT NULL,
    provider           text,
    model              text,
    request            jsonb,                          -- as it was sent; NULL once the turn is deleted
    credentials        jsonb NOT NULL DEFAULT '{}',    -- what the request carried, sealed, by its placeholder: until it ends
    output             jsonb NOT NULL DEFAULT '[]',
    usage              jsonb,                          -- the tokens its harness reported
    used               jsonb,                          -- what its sandbox used; NULL when it never started
    snapshot_id        text,
    store              boolean NOT NULL DEFAULT true,
    cancel_requested   boolean NOT NULL DEFAULT false,
    principal          text NOT NULL,                  -- who sent it
    key_id             text,                           -- the API key they sent it with; NULL: they came with none
    runner_id          text,
    heartbeat_at       timestamptz,
    log                text NOT NULL DEFAULT '',
    bytes              bigint NOT NULL DEFAULT 0,      -- what its request, output, events, and log hold, once it ended
    created_at         timestamptz NOT NULL DEFAULT now(),
    started_at         timestamptz,
    completed_at       timestamptz,
    deleted_at         timestamptz
);
CREATE INDEX turns_queue ON turns (created_at) WHERE status = 'queued';
CREATE INDEX turns_running ON turns (heartbeat_at) WHERE status = 'in_progress';
CREATE INDEX turns_session ON turns (org_id, session_id, number);

-- A turn's stream, in order, so that it can be read again from any point.
CREATE TABLE events (
    turn_id  text NOT NULL REFERENCES turns (id) ON DELETE CASCADE,
    seq      integer NOT NULL,
    data     jsonb NOT NULL,
    PRIMARY KEY (turn_id, seq)
);

-- A chunk of a file, kept once for an organization under its hash. It counts the snapshots that name it.
CREATE TABLE chunks (
    org_id           text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    hash             text NOT NULL,
    bytes            integer NOT NULL,
    refs             integer NOT NULL DEFAULT 0 CHECK (refs >= 0),
    unreferenced_at  timestamptz DEFAULT now(),        -- since when nothing names it; NULL while something does
    PRIMARY KEY (org_id, hash)
);

CREATE TABLE snapshots (
    id          text PRIMARY KEY,
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    session_id  text NOT NULL,
    turn_id     text NOT NULL,
    bytes       bigint NOT NULL,
    files       integer NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX snapshots_session ON snapshots (org_id, session_id);

-- Usage: what the platform's own work costs to run, kept raw and never priced.
--
-- Work is one row for each sandbox that ran, under the id of the turn or the install it ran for: what it reserved
-- (processors and memory are held for as long as a sandbox exists, used or not), for how long, what it used as its
-- driver measured it, and the bytes it sent and received through the egress proxy. A turn runs once, so its row is
-- written once; an install that is tried again is a sandbox each time. `kind` is network for bytes the proxy could
-- no longer tell by sandbox. A row outlives the turn and the session it was for.
CREATE TABLE work (
    id                   text PRIMARY KEY,
    org_id               text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    kind                 text NOT NULL CHECK (kind IN ('turn', 'install', 'network')),
    day                  date NOT NULL,                  -- in UTC: when it was first counted
    subject              text NOT NULL DEFAULT '',       -- whose work it was, and the API key they came with: '' where
    key_id               text NOT NULL DEFAULT '',       -- it is nobody's in particular
    environment          text NOT NULL DEFAULT '',
    runs                 integer NOT NULL DEFAULT 0 CHECK (runs >= 0),         -- sandboxes that ran under this id
    cpus                 double precision NOT NULL DEFAULT 0 CHECK (cpus >= 0),               -- reserved
    memory_mb            integer NOT NULL DEFAULT 0 CHECK (memory_mb >= 0),                   -- reserved
    seconds              double precision NOT NULL DEFAULT 0 CHECK (seconds >= 0),            -- that a sandbox existed
    cpu_seconds          double precision NOT NULL DEFAULT 0 CHECK (cpu_seconds >= 0),        -- used
    memory_byte_seconds  double precision NOT NULL DEFAULT 0 CHECK (memory_byte_seconds >= 0),  -- used
    network_in_bytes     bigint NOT NULL DEFAULT 0 CHECK (network_in_bytes >= 0),
    network_out_bytes    bigint NOT NULL DEFAULT 0 CHECK (network_out_bytes >= 0)
);
CREATE INDEX work_day ON work (org_id, day);

-- Storage is what an organization keeps, times how long, a row a day, by kind: the state of its sessions (the
-- chunks its snapshots are made of), uploaded files, packages (their archives and what each installed), and
-- records (requests, responses, events, and logs).
CREATE TABLE storage (
    org_id                text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    day                   date NOT NULL,
    state_byte_seconds    double precision NOT NULL DEFAULT 0 CHECK (state_byte_seconds >= 0),
    file_byte_seconds     double precision NOT NULL DEFAULT 0 CHECK (file_byte_seconds >= 0),
    package_byte_seconds  double precision NOT NULL DEFAULT 0 CHECK (package_byte_seconds >= 0),
    record_byte_seconds   double precision NOT NULL DEFAULT 0 CHECK (record_byte_seconds >= 0),
    PRIMARY KEY (org_id, day)
);

-- What one running sandbox (a turn's, or an install's) may reach, for as long as it runs. The policy is sealed:
-- it holds the secrets the egress proxy puts in. The row is deleted when the sandbox is over.
CREATE TABLE grants (
    subject_id  text PRIMARY KEY,
    org_id      text NOT NULL REFERENCES orgs (id) ON DELETE CASCADE,
    token_hash  text NOT NULL,
    policy      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- What the installation makes once and keeps sealed: its certificate authority, the key view links are signed with.
CREATE TABLE platform (
    name   text PRIMARY KEY,
    value  jsonb NOT NULL
);

-- Work one process does on a timer though several may run: when each kind was last done.
CREATE TABLE rounds (
    name  text PRIMARY KEY,
    at    timestamptz NOT NULL
);
