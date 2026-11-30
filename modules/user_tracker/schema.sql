-- user-tracker tables. Run on every startup (SQLite and Postgres), so only CREATE ... IF NOT EXISTS here.
-- Names predate the module system and are kept so existing data keeps working.
-- New modules: prefix your tables with the module name (e.g. message_analysis_...).

-- History of online/offline changes
CREATE TABLE IF NOT EXISTS updates (
    id bigint,
    state boolean,
    time timestamptz
);

CREATE INDEX IF NOT EXISTS updates_id ON updates(id);
CREATE INDEX IF NOT EXISTS updates_time ON updates(time);

-- Current status of each tracked user
CREATE TABLE IF NOT EXISTS users (
    id bigint PRIMARY KEY,
    status_online boolean,
    status_time timestamptz,
    status_expires timestamptz,
    username varchar(32),
    first_name varchar(255),
    last_name varchar(255),
    phone_number varchar(20)
);

-- Who to record (managed with /add and /remove)
CREATE TABLE IF NOT EXISTS tracked (
    id bigint PRIMARY KEY,
    label varchar(255)
);
