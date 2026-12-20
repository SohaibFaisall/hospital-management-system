-- Runs once, on first start of an empty volume (an existing volume needs this applied by
-- hand, or `docker compose down -v`, which deletes its data). Safe to run more than once.
-- One database for the monolith and one per microservice, each service owning its own.
-- Local development passwords only.

SELECT 'CREATE DATABASE hms_mono OWNER hms'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'hms_mono')\gexec

DO $$
DECLARE
    service text;
BEGIN
    FOREACH service IN ARRAY ARRAY['patients', 'scheduling', 'admissions', 'billing', 'audit'] LOOP
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hms_' || service) THEN
            EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L',
                           'hms_' || service, 'hms_' || service || '_local_dev');
        END IF;
    END LOOP;
END $$;

SELECT format('CREATE DATABASE %I OWNER %I', 'hms_' || service, 'hms_' || service)
FROM unnest(ARRAY['patients', 'scheduling', 'admissions', 'billing', 'audit']) AS service
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'hms_' || service)\gexec

-- Only the owning service may connect to its database.
REVOKE CONNECT ON DATABASE hms_mono FROM PUBLIC;
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', 'hms_' || service)
FROM unnest(ARRAY['patients', 'scheduling', 'admissions', 'billing', 'audit']) AS service\gexec
