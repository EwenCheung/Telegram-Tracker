-- chat-analysis: saved reports, one per chat. Re-analysing a chat replaces its report; /dashboard can delete it.
CREATE TABLE IF NOT EXISTS chat_analysis_reports (
    id varchar(64) PRIMARY KEY,  -- 'tg:<chat id>' (from your account) or 'file:<chat id>' (imported export)
    title text NOT NULL,
    source text NOT NULL,
    messages integer NOT NULL,
    created timestamptz NOT NULL,
    report text NOT NULL         -- JSON from analysis.analyse()
);

-- The analysed messages (zlib-compressed JSON), so the AI insight and Ask AI can read the chat. Deleted with the report.
CREATE TABLE IF NOT EXISTS chat_analysis_messages (
    id varchar(64) PRIMARY KEY,  -- report id
    data bytea NOT NULL
);

-- Ask AI conversation for each report: JSON list of {role, content, steps}
CREATE TABLE IF NOT EXISTS chat_analysis_conversations (
    id varchar(64) PRIMARY KEY,  -- report id
    messages text NOT NULL
);
