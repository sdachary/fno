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

CREATE TABLE config (
    config_key VARCHAR2(100) PRIMARY KEY,
    value      CLOB NOT NULL
);
