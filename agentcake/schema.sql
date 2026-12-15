-- AgentCake's database (SQLite in WAL mode, $CAKE_HOME/cake.db). store.db() runs this on every open: every statement
-- is IF NOT EXISTS (the one INSERT, WHERE NOT EXISTS). A database made by an older cake gets the newer columns from
-- store.ADDED_COLUMNS.
-- Replays are not in here: they are compressed 10-second chunks in $CAKE_HOME/replays/<date>/<hour>.bin, and the
-- chunks table says where each one is (replay_chunks.py and streams.py).

-- One row per tab session (cake.js's s), the unit judged, replayed and stored: what cake.js reported, and the latest
-- verdict. A session across tabs is a visit (the visits table, below).
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, start_ms INT, end_ms INT, url TEXT, ua TEXT,
    webdriver INT, sec_fetch TEXT, source TEXT, group_id TEXT, verdict TEXT, human_pct INT, agent_pct INT, unsure_pct INT,
    segs TEXT, is_test INT DEFAULT 0,
    origin TEXT DEFAULT 'site',                         -- 0.3.2: site or other (site_origin.py); 'demo' = the demo shop, until 0.4.0
    judged_ms INT DEFAULT 0, net TEXT,                  -- 0.3.3: lazy judging, network facts
    replay_freed_ms INT, events_dropped INT DEFAULT 0,  -- 0.3.4: space
    events_refused INT DEFAULT 0,                       -- records over the per-session limit
    -- the four layers' verdict (judging.py): class, Agent row, name, confidence, reasons and layers (JSON), the
    -- rest of the verdict (JSON: judging, display name, operator, kind, name certainty and method, category,
    -- verification, impersonating). source, group_id, verdict, the *_pct columns and segs are written from it too.
    verdict_class TEXT, agent_row TEXT, agent_name TEXT, confidence TEXT, reasons TEXT, layers TEXT,
    verdict_detail TEXT,
    -- the first and the last recorded action on the events' clock (activity.py), kept with the verdict:
    -- a session's length is the time between them.
    first_action_ms INT, last_action_ms INT,
    -- the version of the judge that made the verdict (judging.model_version(): a fingerprint of its code and
    -- data files); a session an older judge judged is judged anew (judging.py).
    model_version TEXT);
-- The sessions whose judgement failed (judging.FAILED_ROWS, word for word: a query that repeats it reads them alone):
-- few, but the night and a visit's stylesheet look for them among every session the table keeps.
CREATE INDEX IF NOT EXISTS sessions_failed ON sessions(model_version)
    WHERE model_version >= 'failed:' AND model_version < 'failed;';

-- Small events the dashboard and the timeline count: one row each, body a JSON object with "kind" (pageview, click,
-- mark...). cake 0.3.4's collect wrote each rrweb event here too (a body without "kind"); since 0.4.0 collect keeps
-- them in chunks, and `agentcake migrate` copies the 0.3.4 rows into chunks and keeps them.
CREATE TABLE IF NOT EXISTS events(session_id TEXT, ts INT, body TEXT);
CREATE INDEX IF NOT EXISTS ev_s ON events(session_id, ts);

-- 0.3.3: the server half of each page, one row per verified token (token id = primary key: accepted once). Since 0.4.0:
-- the page view that brought it first (pv); how many other page views of the tab session brought it again (reuses: the
-- browser showed them a stored copy of the page, after a 304 or going back); whether the upload request collect saw has
-- the page request's User-Agent, Accept-Language and network (ua_match, lang_match, net_match: 1 the same, 0 different,
-- NULL when either side does not say), a signal for the verdict's reasons.
CREATE TABLE IF NOT EXISTS srv(id TEXT PRIMARY KEY, session_id TEXT, recv_ms INT, page_ms INT, path TEXT,
    body TEXT, net_match INT,
    pv TEXT, ua_match INT, lang_match INT, reuses INT DEFAULT 0);  -- reuse and the comparisons
CREATE INDEX IF NOT EXISTS srv_s ON srv(session_id, page_ms);

-- Where each sealed chunk of a tab session's stream (rrweb, raw, env) is: file under replays/, byte range, time
-- range, event count, codec and level, raw (uncompressed) size, the stylesheets it refers to (space-separated hashes),
-- and whether the night recompression wrote it (one archived chunk per stream holds a whole tab session).
CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, stream TEXT NOT NULL,
    t_start INT NOT NULL, t_end INT NOT NULL, n_events INT NOT NULL, file TEXT NOT NULL, byte_offset INT NOT NULL,
    byte_length INT NOT NULL, raw_bytes INT NOT NULL, codec TEXT NOT NULL, level INT NOT NULL, styles TEXT,
    archived INT NOT NULL DEFAULT 0, created_ms INT NOT NULL);
CREATE INDEX IF NOT EXISTS chunks_s ON chunks(session_id, stream, t_start);
CREATE INDEX IF NOT EXISTS chunks_f ON chunks(file);

-- Running totals the disk budget reads on every collect instead of summing a table (space.py). 'chunk_bytes'
-- is the bytes of all live chunks: SQLite keeps it on every insert, delete and resize of a chunks row, whoever
-- writes it (collect, recompression, reclaim, migrate). A database whose chunks are older than these triggers starts
-- from their sum, once: afterwards the row exists and the INSERT selects nothing.
CREATE TABLE IF NOT EXISTS totals(name TEXT PRIMARY KEY, value INT NOT NULL) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS chunks_bytes_add AFTER INSERT ON chunks BEGIN
    UPDATE totals SET value = value + NEW.byte_length WHERE name = 'chunk_bytes'; END;
CREATE TRIGGER IF NOT EXISTS chunks_bytes_drop AFTER DELETE ON chunks BEGIN
    UPDATE totals SET value = value - OLD.byte_length WHERE name = 'chunk_bytes'; END;
CREATE TRIGGER IF NOT EXISTS chunks_bytes_resize AFTER UPDATE OF byte_length ON chunks BEGIN
    UPDATE totals SET value = value - OLD.byte_length + NEW.byte_length WHERE name = 'chunk_bytes'; END;
INSERT INTO totals(name, value) SELECT 'chunk_bytes', (SELECT COALESCE(SUM(byte_length), 0) FROM chunks)
    WHERE NOT EXISTS (SELECT 1 FROM totals WHERE name = 'chunk_bytes');

-- The chunk files with dead bytes not yet zeroed (chunk_erase.py): a chunks row deleted (a replay dropped to free
-- space, a session the night's recompression rewrote, a retention, a deletion) or moved (a compaction) leaves its bytes
-- in its file, and their header names the session. Noted by these triggers whoever writes the row; chunk_erase.py
-- writes zeros over every byte of the file no chunks row points into, then forgets it. A database whose chunks are
-- older than these triggers notes every file a chunk is in, once: afterwards the trigger exists and the INSERT selects
-- nothing. A write never committed leaves a chunk no row pointed to: chunk_erase.note_round notes the files written.
CREATE TABLE IF NOT EXISTS dead_bytes(file TEXT PRIMARY KEY) WITHOUT ROWID;
INSERT OR IGNORE INTO dead_bytes(file) SELECT DISTINCT file FROM chunks
    WHERE NOT EXISTS (SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND name = 'chunk_dropped');
CREATE TRIGGER IF NOT EXISTS chunk_dropped AFTER DELETE ON chunks BEGIN
    INSERT OR IGNORE INTO dead_bytes(file) VALUES (OLD.file); END;
CREATE TRIGGER IF NOT EXISTS chunk_moved AFTER UPDATE OF file, byte_offset, byte_length ON chunks BEGIN
    INSERT OR IGNORE INTO dead_bytes(file) VALUES (OLD.file); END;

-- The 10-second windows still being filled, uncompressed (one JSON line per event), until they are sealed.
CREATE TABLE IF NOT EXISTS open_chunks(session_id TEXT NOT NULL, stream TEXT NOT NULL, window_ms INT NOT NULL,
    t_start INT NOT NULL, t_end INT NOT NULL, n_events INT NOT NULL, lines TEXT NOT NULL, updated_ms INT NOT NULL,
    PRIMARY KEY(session_id, stream, window_ms));
CREATE INDEX IF NOT EXISTS open_chunks_u ON open_chunks(updated_ms);

-- Each stylesheet text rrweb copied into a snapshot, stored once (compressed) and referred to by its hash.
CREATE TABLE IF NOT EXISTS styles(hash TEXT PRIMARY KEY, body BLOB NOT NULL, codec TEXT NOT NULL, raw_bytes INT NOT NULL,
    created_ms INT NOT NULL);

-- Stretches of a tab session judged human, agent or unsure (judging.py): actor is who the verdict says acted
-- (an Agent's or a Human's decided runs are all theirs), model the behaviour model's own label, share its mean chance
-- that an agent acted, n_actions its actions. sessions.segs keeps 0.3.4's JSON copy for the old pages.
CREATE TABLE IF NOT EXISTS segments(session_id TEXT NOT NULL, t_start INT NOT NULL, t_end INT NOT NULL,
    actor TEXT NOT NULL, share REAL, n_actions INT, model TEXT, reasons TEXT, PRIMARY KEY(session_id, t_start)) WITHOUT ROWID;

-- Who an agent is, one row per candidate name and the layer that found it: method, certainty, evidence (JSON).
CREATE TABLE IF NOT EXISTS labels(session_id TEXT NOT NULL, name TEXT NOT NULL, layer TEXT NOT NULL, method TEXT,
    certainty TEXT, evidence TEXT, judged_ms INT, PRIMARY KEY(session_id, name, layer)) WITHOUT ROWID;

-- The network facts of each collect request, copies of a batch too (netfacts.request_facts, JSON: the kept
-- header values, header names in order, where it came from; with the load balancer, the address's published range,
-- relay / CDN / cloud class, country and its salted hashes), and the batch it brought (page view, number; NULL for a
-- cake 0.3.4 batch). Results only: never the visitor's address.
CREATE TABLE IF NOT EXISTS requests(session_id TEXT NOT NULL, recv_ms INT NOT NULL, seq INT, facts TEXT NOT NULL,
    pv TEXT);
CREATE INDEX IF NOT EXISTS requests_s ON requests(session_id, recv_ms);
-- The latest requests first, for the address check (address_check.py: it reads back from a time until it has seen
-- enough sessions).
CREATE INDEX IF NOT EXISTS requests_t ON requests(recv_ms);

-- Each batch cake.js sent (upload format v1, docs/collect-format.md), keyed the way the format tells a batch sent
-- twice: tab session, page view, batch number. Its header: when cake.js made it (t, epoch ms) and when it arrived, the
-- page's URL then (u: a single-page app changes it), what made it (why), cake.js's own drop counts so far (dr, JSON),
-- its records per stream, and the id of the server-half token it brought (srv.id) when cake verified one.
CREATE TABLE IF NOT EXISTS batches(session_id TEXT NOT NULL, pv TEXT NOT NULL, seq INT NOT NULL, recv_ms INT NOT NULL,
    t REAL, url TEXT, why TEXT, dropped TEXT, n_rrweb INT NOT NULL, n_raw INT NOT NULL, n_env INT NOT NULL,
    token_id TEXT, PRIMARY KEY(session_id, pv, seq)) WITHOUT ROWID;

-- What collect refused, by reason (bad_body, too_large, site_key, version, no_session, bad_batch, post_limit,
-- session_limit, bad_record): how many uploads, how many records they held, and when the last one came.
CREATE TABLE IF NOT EXISTS refusals(reason TEXT PRIMARY KEY, posts INT NOT NULL, records INT NOT NULL,
    last_ms INT NOT NULL) WITHOUT ROWID;

-- What the web analytics tables group a tab session by (web_props.py), one row per tab session: the tab's id cake.js
-- sent and the activity clock the collector cuts sessions by (session_split.py: a continuation of a tab's session gets
-- an id of its own, tab_id keeps the id cake.js sent); the visit the session belongs to (visit_id: visits.id), the
-- browser session id its uploads carried (browser_session: cake.js's bs, which names that visit; NULL from a script
-- that sends none, whose sessions the collector joins by the visitor id, visit_join.py) and the tab cake.js named
-- (window_id: its w, the same for every session of one tab within a visit; NULL from a script that sends none); the
-- visitor id; the entry source (the referring domain, '' for none, the campaign parameters, the ad-click parameters
-- that were there, space-separated, never their values; entry_t: when the record they came from was made, NULL until
-- one was read) and its channel; browser, system and device type; country, region (a CLDR subdivision id) and city from
-- the load balancer; the browser's language and time zone offset; the first and last time of its records and how long
-- its page was hidden (hidden_since: since when it is hidden now; vis_t: the time of the latest change of visibility
-- followed; vis_pv: the page view that is the tab's after it), which its active time is made of (web_time.py); person:
-- the identify hash the session's uploads carried (the SHA-256 of the site key and the id a site gave
-- window.cake.identify(), never the id), which visitors are counted by.
CREATE TABLE IF NOT EXISTS session_web(session_id TEXT PRIMARY KEY, tab_id TEXT NOT NULL, active_from REAL,
    active_last REAL, visitor TEXT, entry_t REAL, referring_domain TEXT, utm_source TEXT, utm_medium TEXT,
    utm_campaign TEXT, utm_content TEXT, utm_term TEXT, gad_source TEXT, click_ids TEXT, channel TEXT, browser TEXT,
    os TEXT, device_type TEXT, country TEXT, subdivision TEXT, city TEXT, language TEXT, tz_offset INT,
    first_t REAL, last_t REAL, hidden_ms REAL NOT NULL DEFAULT 0, hidden_since REAL,
    person TEXT, vis_t REAL, vis_pv TEXT, visit_id TEXT, window_id TEXT, browser_session TEXT) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS session_web_tab ON session_web(tab_id, active_from);
CREATE INDEX IF NOT EXISTS session_web_visit ON session_web(visit_id);
CREATE INDEX IF NOT EXISTS session_web_visitor ON session_web(visitor, active_from);

-- One row per visit: a session as the dashboard counts it and PostHog defines it, the sessions of one browser's tabs
-- while no 30 minutes pass without activity in any of them, 24 hours at most (visit_join.py). The sessions table
-- above keeps one row per tab session, the unit that is judged, replayed and stored. id: the browser session id its
-- tab sessions' uploads carried (bs), or, when they carried none (an older cake.js, another script, every session
-- recorded before 0.6.2), the id of one of its tab sessions, the one it began with: when a late upload joins two
-- visits, the one made first keeps its id, and the other id stays the id of a tab session in it. joined_by: 'browser'
-- for a visit its tabs' uploads named (bs), 'collector' for one the collector joined by the visitor id. visitor: the
-- visitor id of its tabs (NULL: a tab session whose uploads carried none is a visit of its own). start_ms and end_ms:
-- the earliest start_ms and latest end_ms of its tab sessions (when the collector received their first and latest
-- upload); active_from and active_last: the first and latest activity of its tabs on the browser's clock, which the
-- rules join by. verdict_class: its verdict, merged from its tabs' (visit_verdict.py) in the values of
-- sessions.verdict_class: 'excluded' when none of its tabs counts (each a self-check, another site's or a prefetch the
-- browser never showed), NULL while none of those that count is judged. created_ms: when it was made. intent: its
-- likely intent's key (intent.py; NULL until it is computed), intent_detail its reasons as JSON, intent_basis the
-- rules' version and shop settings it was computed under (visit_intent.py; NULL: stale, computed again), intent_rev
-- its revision (below). active_ms and total_ms: its active time and time as the dashboard counts them (web_time.
-- session_active over its tabs; both NULL: none), time_basis what they were worked out under (visit_time.py: a
-- fingerprint of AgentCake's files and the codecs this Python reads; NULL: stale, worked out again), time_rev their
-- revision (below).
CREATE TABLE IF NOT EXISTS visits(id TEXT PRIMARY KEY, joined_by TEXT NOT NULL, visitor TEXT, start_ms INT,
    end_ms INT, active_from REAL, active_last REAL, verdict_class TEXT, created_ms INT NOT NULL, intent TEXT,
    intent_detail TEXT, intent_basis TEXT, intent_rev INT DEFAULT 0, active_ms REAL, total_ms REAL,
    time_basis TEXT, time_rev INT DEFAULT 0) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS visits_start ON visits(start_ms);
CREATE INDEX IF NOT EXISTS visits_end ON visits(end_ms);
CREATE INDEX IF NOT EXISTS visits_visitor ON visits(visitor, joined_by, active_from);
CREATE INDEX IF NOT EXISTS visits_intent ON visits(intent_basis, start_ms, id);  -- the stale ones, newest first
CREATE INDEX IF NOT EXISTS visits_time ON visits(time_basis, start_ms, id);  -- the stale times, newest first

-- A visit's likely intent is computed outside any write (visit_intent.py), and so is its active time (visit_time.py).
-- Whoever writes, these triggers make each stale on every write it rests on, and on no other. Both rest on an upload
-- (its batch, and the events it adds to an open window, as `agentcake migrate` adds them too), a tab session joining,
-- leaving or deleted, a tab's first or last record time or hidden time rewritten (web_props.fill rewrites them with no
-- upload, an upload with its batch), and a write of what makes a tab session count (visits.tab_counts: its class,
-- found to be another site's, its self-check mark) or of its replay freed. The intent alone rests on the rest of a
-- tab session's verdict and on its address, and on a new merged verdict. A judgement that writes the same verdict
-- again (after an upgrade that changed the judge, every session is judged again, and nearly every verdict stays as it
-- was) writes a new judged_ms and model_version and nothing either rests on: neither goes stale, and neither is worked
-- out twice. Each stale one gets a new revision (intent_rev, time_rev: intent_revision's one value, which only goes
-- up), and so does each of a new visits row: one is kept only on the revision it was read at, so neither a change
-- meanwhile nor a visit deleted and made again under its id is overwritten. The time rests on its tabs' records too,
-- which the night's recompression and compaction move without a revision, the same records: a time is kept only when
-- every record was read. A tab session that leaves its visit (for another or none) or is deleted takes the visit's
-- reasons with it, in a backup too (the triggers are in the file): they can name its pages.
-- intent_changed and intent_only_changed hold no rows: a trigger marks a visit by inserting its id in one: the first
-- makes both stale, in one write of the visits row, the second the intent alone. A database an older AgentCake set up
-- gets the triggers that changed anew (DROP, then CREATE: CREATE ... IF NOT EXISTS leaves one there as it was).
CREATE TABLE IF NOT EXISTS intent_revision(value INT NOT NULL);
INSERT INTO intent_revision(value) SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM intent_revision);
CREATE VIEW IF NOT EXISTS intent_changed(visit_id) AS SELECT NULL WHERE 0;
CREATE VIEW IF NOT EXISTS intent_only_changed(visit_id) AS SELECT NULL WHERE 0;
DROP TRIGGER IF EXISTS intent_mark;
CREATE TRIGGER IF NOT EXISTS intent_mark INSTEAD OF INSERT ON intent_changed WHEN NEW.visit_id IS NOT NULL BEGIN
    UPDATE intent_revision SET value = value + 1;
    UPDATE visits SET intent_basis = NULL, intent_rev = (SELECT value FROM intent_revision), time_basis = NULL,
        time_rev = (SELECT value FROM intent_revision) WHERE id = NEW.visit_id;
    END;
CREATE TRIGGER IF NOT EXISTS intent_only_mark INSTEAD OF INSERT ON intent_only_changed WHEN NEW.visit_id IS NOT NULL
    BEGIN
    UPDATE intent_revision SET value = value + 1;
    UPDATE visits SET intent_basis = NULL, intent_rev = (SELECT value FROM intent_revision) WHERE id = NEW.visit_id;
    END;
DROP TRIGGER IF EXISTS time_visit_changed;  -- 0.6.7's candidates: a new intent revision made the time stale
CREATE TRIGGER IF NOT EXISTS intent_visit_made AFTER INSERT ON visits BEGIN
    INSERT INTO intent_changed VALUES (NEW.id); END;
DROP TRIGGER IF EXISTS intent_visit_merged;
CREATE TRIGGER IF NOT EXISTS intent_visit_merged AFTER UPDATE OF verdict_class ON visits
    WHEN OLD.verdict_class IS NOT NEW.verdict_class BEGIN INSERT INTO intent_only_changed VALUES (NEW.id); END;
CREATE TRIGGER IF NOT EXISTS intent_upload AFTER INSERT ON batches BEGIN
    INSERT INTO intent_changed SELECT visit_id FROM session_web WHERE session_id = NEW.session_id; END;
CREATE TRIGGER IF NOT EXISTS intent_events AFTER INSERT ON open_chunks BEGIN
    INSERT INTO intent_changed SELECT visit_id FROM session_web WHERE session_id = NEW.session_id; END;
CREATE TRIGGER IF NOT EXISTS intent_more_events AFTER UPDATE OF n_events ON open_chunks BEGIN
    INSERT INTO intent_changed SELECT visit_id FROM session_web WHERE session_id = NEW.session_id; END;
-- What makes a tab session count (visits.tab_counts) or its records go (space.py): both. A class is what the tab's
-- counting reads of its verdict, whichever two classes it changes between (no mapping to keep in step here).
DROP TRIGGER IF EXISTS intent_tab_changed;
CREATE TRIGGER IF NOT EXISTS intent_tab_changed AFTER UPDATE OF verdict_class, origin, is_test, replay_freed_ms
    ON sessions WHEN OLD.verdict_class IS NOT NEW.verdict_class OR OLD.origin IS NOT NEW.origin
    OR OLD.is_test IS NOT NEW.is_test OR OLD.replay_freed_ms IS NOT NEW.replay_freed_ms BEGIN
    INSERT INTO intent_changed SELECT visit_id FROM session_web WHERE session_id = NEW.id; END;
-- The rest of what judging.py writes of a verdict, every column but judged_ms and model_version (test_visit_intent_
-- changes.py holds it to the columns a judgement writes), and the address a tab session's first upload gives: the
-- intent alone, unless the write is one of the above as well, which marks both already.
CREATE TRIGGER IF NOT EXISTS intent_tab_judged AFTER UPDATE OF agent_row, agent_name, confidence, reasons, layers,
    verdict_detail, verdict, human_pct, agent_pct, unsure_pct, source, group_id, segs, first_action_ms, last_action_ms,
    url ON sessions WHEN (OLD.agent_row IS NOT NEW.agent_row OR OLD.agent_name IS NOT NEW.agent_name
    OR OLD.confidence IS NOT NEW.confidence OR OLD.reasons IS NOT NEW.reasons OR OLD.layers IS NOT NEW.layers
    OR OLD.verdict_detail IS NOT NEW.verdict_detail OR OLD.verdict IS NOT NEW.verdict
    OR OLD.human_pct IS NOT NEW.human_pct OR OLD.agent_pct IS NOT NEW.agent_pct OR OLD.unsure_pct IS NOT NEW.unsure_pct
    OR OLD.source IS NOT NEW.source OR OLD.group_id IS NOT NEW.group_id OR OLD.segs IS NOT NEW.segs
    OR OLD.first_action_ms IS NOT NEW.first_action_ms OR OLD.last_action_ms IS NOT NEW.last_action_ms
    OR OLD.url IS NOT NEW.url) AND OLD.verdict_class IS NEW.verdict_class AND OLD.origin IS NEW.origin
    AND OLD.is_test IS NEW.is_test AND OLD.replay_freed_ms IS NEW.replay_freed_ms BEGIN
    INSERT INTO intent_only_changed SELECT visit_id FROM session_web WHERE session_id = NEW.id; END;
CREATE TRIGGER IF NOT EXISTS intent_tab_joined AFTER INSERT ON session_web BEGIN
    INSERT INTO intent_changed VALUES (NEW.visit_id); END;
CREATE TRIGGER IF NOT EXISTS intent_tab_moved AFTER UPDATE OF visit_id ON session_web
    WHEN OLD.visit_id IS NOT NEW.visit_id BEGIN
    UPDATE visits SET intent = NULL, intent_detail = NULL WHERE id = OLD.visit_id;
    INSERT INTO intent_changed VALUES (OLD.visit_id), (NEW.visit_id); END;
CREATE TRIGGER IF NOT EXISTS intent_tab_deleted AFTER DELETE ON session_web BEGIN
    UPDATE visits SET intent = NULL, intent_detail = NULL WHERE id = OLD.visit_id;
    INSERT INTO intent_changed VALUES (OLD.visit_id); END;
CREATE TRIGGER IF NOT EXISTS intent_tab_timed AFTER UPDATE OF first_t, last_t, hidden_ms, hidden_since ON session_web
    WHEN OLD.first_t IS NOT NEW.first_t OR OLD.last_t IS NOT NEW.last_t OR OLD.hidden_ms IS NOT NEW.hidden_ms
    OR OLD.hidden_since IS NOT NEW.hidden_since BEGIN INSERT INTO intent_changed VALUES (NEW.visit_id); END;
-- A session's page views by path, as PostHog counts $pageview (web_time.py): each page load and each new path
-- within it; a session's page views are the sum of its rows.
CREATE TABLE IF NOT EXISTS web_paths(session_id TEXT NOT NULL, path TEXT NOT NULL, views INT NOT NULL,
    PRIMARY KEY(session_id, path)) WITHOUT ROWID;

-- The database's own state as JSON values: schema version, what `agentcake migrate` did. A person's settings stay
-- in config.json.
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_ms INT NOT NULL) WITHOUT ROWID;

-- A deletion this database has done while a backup or cake.log may still hold what it took (delete.py): id, its own
-- (random, so that no other deletion replaces it; an AgentCake older than 0.6.5 used the first id it was asked for);
-- tabs and visits, JSON arrays of the tab sessions and visits it took; created_ms, when. Written
-- in the deletion's own transaction and deleted once no backup and no log line is left, so that running the deletion
-- again finishes it even when its ids name nothing here any more. No session_id column: not a session's rows.
CREATE TABLE IF NOT EXISTS deletions(id TEXT PRIMARY KEY, tabs TEXT NOT NULL, visits TEXT NOT NULL,
    created_ms INT NOT NULL) WITHOUT ROWID;

-- The dashboard at a web address (option A, SERVER.md): its password and its logins, which are the site owner's, not
-- any visitor's. Tables of their own without a session_id column, out of a deletion's reach: deleting a session
-- rewrites its id wherever the settings table's values name it (delete.py), and a visitor chooses a session's id.
-- dashboard_password (dashboard_password.py) has one row while the dashboard's one account is set up: scrypt's
-- parameters, the salt and the hash (hex), when the password was set, how many logins setting it ended, the failed
-- login attempts in a row since then (dashboard_logins.py: at data/login.json's total_tries, logging in is closed until
-- a password is set again), and the email address that logs in with it.
CREATE TABLE IF NOT EXISTS dashboard_password(id INTEGER PRIMARY KEY CHECK (id = 1), algorithm TEXT NOT NULL,
    n INT NOT NULL, r INT NOT NULL, p INT NOT NULL, salt TEXT NOT NULL, hash TEXT NOT NULL, set_ms INT NOT NULL,
    logins_ended INT NOT NULL DEFAULT 0, failures INT NOT NULL DEFAULT 0, email TEXT);
-- dashboard_logins (dashboard_logins.py): one row per login, the SHA-256 of its cookie's value (never the value), when
-- it began and when it ends (data/login.json's session_days later, never extended).
CREATE TABLE IF NOT EXISTS dashboard_logins(hash TEXT PRIMARY KEY, created_ms INT NOT NULL, expires_ms INT NOT NULL)
    WITHOUT ROWID;
