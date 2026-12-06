-- Least-privilege database user for the FNO daily job.
-- Run as ADMIN after scripts/oracle_schema.sql. Replace the password with a
-- generated one and store ONLY that user in GitHub Secrets; remove the ADMIN
-- credentials from ORACLE_USER / ORACLE_PASSWORD.
--
-- No DBA, no CREATE ANY TABLE, no object creation: the app can only read the
-- four FNO tables and write the specific rows the job needs.

CREATE USER fno_app IDENTIFIED BY "REPLACE_WITH_GENERATED_PASSWORD";
GRANT CREATE SESSION TO fno_app;

-- Append-only evidence: SELECT + INSERT, never UPDATE or DELETE.
GRANT SELECT, INSERT ON admin.book_rows TO fno_app;

-- Manifests are idempotent per feed/date (MERGE needs UPDATE).
GRANT SELECT, INSERT, UPDATE ON admin.manifest TO fno_app;

-- Derived index cache and config are replaceable, not evidence.
GRANT SELECT, INSERT, UPDATE, DELETE ON admin.index_cache TO fno_app;
GRANT SELECT, INSERT, UPDATE ON admin.config TO fno_app;

-- Verify: the app must not be able to grant or alter anything.
-- REVOKE DBA FROM fno_app;  (never granted here)
