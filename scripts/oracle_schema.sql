-- FNO persistence schema for Oracle Autonomous Database (Free Tier).
-- Append-only evidence: book_rows has no unique key on date, because a
-- correction is a NEW row rather than an edit. Manifest keys are per feed so
-- an FO and an index record for the same date cannot collide.
-- Run once with: sqlplus user/pass@service @scripts/oracle_schema.sql

CREATE TABLE book_rows (
    row_id         NUMBER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_date   VARCHAR2(10) NOT NULL,
    provenance     VARCHAR2(20) NOT NULL,
    suggestion     VARCHAR2(20) NOT NULL,
    action         VARCHAR2(20) NOT NULL,
    config_version VARCHAR2(60),
    payload        CLOB NOT NULL,
    created_at     TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL
);

CREATE INDEX book_rows_date_idx ON book_rows(session_date);

CREATE TABLE manifest (
    feed         VARCHAR2(10) NOT NULL,
    session_date VARCHAR2(10) NOT NULL,
    status       VARCHAR2(30),
    payload      CLOB NOT NULL,
    updated_at   TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT manifest_pk PRIMARY KEY (feed, session_date)
);

CREATE TABLE index_cache (
    session_date VARCHAR2(10) NOT NULL,
    symbol       VARCHAR2(20) NOT NULL,
    payload      CLOB NOT NULL,
    CONSTRAINT index_cache_pk PRIMARY KEY (session_date, symbol)
);

-- Genuine daily option chain, one record per session and underlying. The
-- payload is the whole fetch record: raw rows plus provenance (source, URL,
-- sha256, counts), so a decision can always name the chain it read. Missing
-- sessions are never written here — an empty fetch is not a chain.
CREATE TABLE option_chain (
    session_date VARCHAR2(10) NOT NULL,
    symbol       VARCHAR2(20) NOT NULL,
    source       VARCHAR2(60) NOT NULL,
    row_count    NUMBER NOT NULL,
    payload      CLOB NOT NULL,
    updated_at   TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT option_chain_pk PRIMARY KEY (session_date, symbol)
);

CREATE TABLE config (
    config_key VARCHAR2(100) PRIMARY KEY,
    value      CLOB NOT NULL
);

-- Append-only research evaluations (baseline and advisory tev calibration).
-- One row per run: Brier scores, reliability curves and the sealed test result
-- are evidence, never decisions, so a correction is a new row.
CREATE TABLE model_evaluation (
    session_date VARCHAR2(10) NOT NULL,
    state        VARCHAR2(30) NOT NULL,
    payload      CLOB NOT NULL,
    created_at   TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL
);

-- Research-loop audit. Payloads are small JSON records; VARCHAR2(4000) keeps
-- these append-only rows simple (market bars stay in index_cache).
CREATE TABLE strategies (
    strategy_id    VARCHAR2(120) PRIMARY KEY,
    config_version VARCHAR2(60),
    payload        VARCHAR2(4000) NOT NULL,
    created_at     TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL
);

CREATE TABLE research_runs (
    cycle_id     VARCHAR2(50) NOT NULL,
    experiment_id VARCHAR2(200) NOT NULL,
    strategy_id  VARCHAR2(120) NOT NULL,
    status       VARCHAR2(20) NOT NULL,
    payload      VARCHAR2(4000) NOT NULL,
    created_at   TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL,
    CONSTRAINT research_runs_pk PRIMARY KEY (cycle_id, experiment_id)
);

CREATE TABLE weakness (
    cycle_id    VARCHAR2(50) NOT NULL,
    strategy_id VARCHAR2(120) NOT NULL,
    payload     VARCHAR2(4000) NOT NULL,
    created_at  TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL
);

CREATE TABLE feedback (
    cycle_id    VARCHAR2(50) NOT NULL,
    signal      VARCHAR2(40) NOT NULL,
    strategy_id VARCHAR2(120),
    payload     VARCHAR2(4000) NOT NULL,
    created_at  TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL
);

-- Index-level paper suggestions: research notes in points, never option fills.
CREATE TABLE suggestions (
    session_date VARCHAR2(10) NOT NULL,
    state        VARCHAR2(30) NOT NULL,
    payload      VARCHAR2(4000) NOT NULL,
    created_at   TIMESTAMP WITH TIME ZONE DEFAULT SYSTIMESTAMP NOT NULL
);
