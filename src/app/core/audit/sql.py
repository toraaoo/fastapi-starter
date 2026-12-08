"""The audit trigger functions, kept current by ``ensure_audit_triggers``.

``ensure_audit_triggers`` (run by ``migrations/env.py`` after every upgrade and
by ``database push``) applies these with CREATE OR REPLACE once the ``audit_logs`` table exists, so a
change made here reaches every database on its next ``database push`` without a
new migration.

The setting names come from ``APP_SLUG`` (see ``context.py``); changing the
slug takes effect on the database at the next ``database push``.

``GUARD_FUNCTION`` keeps ``audit_logs`` append-only: its BEFORE UPDATE/DELETE
and BEFORE TRUNCATE triggers raise unless ``<slug>.audit_off`` is 'on' for the
transaction (``SELECT set_config('<slug>.audit_off', 'on', true)``), so clearing
the log has to be deliberate. A rollback is not a DELETE and is unaffected. The
table owner can still drop or disable the triggers: this stops accidents, not
a superuser.
"""

from .context import OFF_SETTING_NAME, SETTING_NAME

ROW_JSONB_FUNCTION = r"""
CREATE OR REPLACE FUNCTION audit_row_jsonb(p_text text) RETURNS jsonb
LANGUAGE plpgsql
AS $fn$
BEGIN
    -- The usual case: no \u escape, nothing jsonb can refuse.
    IF strpos(p_text, '\u') = 0 THEN
        RETURN p_text::jsonb;
    END IF;
    -- json keeps escapes that jsonb refuses (\u0000, a lone surrogate). Try
    -- as is; else keep each such escape as literal text in the audit copy;
    -- else store the raw text. Never raise.
    BEGIN
        RETURN p_text::jsonb;
    EXCEPTION WHEN others THEN
        NULL;
    END;
    BEGIN
        RETURN regexp_replace(
            p_text,
            '(?<!\\)((?:\\\\)*)\\u(0000|[dD][89a-fA-F][0-9a-fA-F]{2})',
            '\1\\\\u\2',
            'g'
        )::jsonb;
    EXCEPTION WHEN others THEN
        RETURN jsonb_build_object('_unparsed', p_text);
    END;
END;
$fn$;
"""

CAPTURE_FUNCTION = r"""
CREATE OR REPLACE FUNCTION audit_capture_row() RETURNS trigger
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_ctx jsonb;
    v_full_old jsonb;
    v_full_new jsonb;
    v_row jsonb;
    v_old jsonb;
    v_new jsonb;
    v_changed text[];
    v_action text;
    v_parent_table text := nullif(TG_ARGV[0], '');
    v_parent_column text := nullif(TG_ARGV[1], '');
    v_entity_column text := coalesce(nullif(TG_ARGV[2], ''), 'id');
    v_parent_id text;
    v_secret text;
BEGIN
    IF current_setting('__AUDIT_OFF__', true) = 'on' THEN
        RETURN NULL;
    END IF;

    v_ctx := nullif(current_setting('__AUDIT_CTX__', true), '')::jsonb;

    -- row_to_json + audit_row_jsonb, not to_jsonb: a json column may hold
    -- an escape jsonb refuses, and the business write must never fail on
    -- its audit row.
    IF TG_OP <> 'INSERT' THEN
        v_full_old := public.audit_row_jsonb(row_to_json(OLD)::text);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        v_full_new := public.audit_row_jsonb(row_to_json(NEW)::text);
    END IF;

    IF TG_OP = 'INSERT' THEN
        v_row := v_full_new;
        v_new := v_full_new;
        v_action := 'create';
    ELSIF TG_OP = 'DELETE' THEN
        v_row := v_full_old;
        v_old := v_full_old;
        v_action := 'delete';
    ELSE
        v_row := v_full_new;

        SELECT array_agg(n.key ORDER BY n.key)
          INTO v_changed
          FROM jsonb_each(v_full_new) AS n
         WHERE n.value IS DISTINCT FROM v_full_old -> n.key
           AND n.key <> 'updated_at';

        IF v_changed IS NULL THEN
            RETURN NULL;
        END IF;

        SELECT jsonb_object_agg(o.key, o.value) INTO v_old
          FROM jsonb_each(v_full_old) AS o
         WHERE o.key = ANY (v_changed);
        SELECT jsonb_object_agg(n.key, n.value) INTO v_new
          FROM jsonb_each(v_full_new) AS n
         WHERE n.key = ANY (v_changed);

        v_action := CASE
            WHEN 'deleted_at' = ANY (v_changed)
                 AND v_full_old ->> 'deleted_at' IS NULL THEN 'soft_delete'
            WHEN 'deleted_at' = ANY (v_changed)
                 AND v_full_new ->> 'deleted_at' IS NULL THEN 'restore'
            WHEN 'deactivated_at' = ANY (v_changed)
                 AND v_full_old ->> 'deactivated_at' IS NULL THEN 'deactivate'
            WHEN 'deactivated_at' = ANY (v_changed)
                 AND v_full_new ->> 'deactivated_at' IS NULL THEN 'reactivate'
            ELSE 'update'
        END;
    END IF;

    -- Keep the fact that a secret changed, never its value.
    FOREACH v_secret IN ARRAY ARRAY['password_hash'] LOOP
        IF v_old ? v_secret THEN
            v_old := jsonb_set(v_old, ARRAY[v_secret], '"[redacted]"');
        END IF;
        IF v_new ? v_secret THEN
            v_new := jsonb_set(v_new, ARRAY[v_secret], '"[redacted]"');
        END IF;
    END LOOP;

    IF v_parent_column IS NOT NULL THEN
        -- A child detached from its parent stays in the old parent's history.
        v_parent_id := coalesce(
            v_full_new ->> v_parent_column, v_full_old ->> v_parent_column
        );
    END IF;

    INSERT INTO public.audit_logs (
        occurred_at, actor_id, source, action, entity_type, entity_id,
        parent_type, parent_id, changed_fields, old_values, new_values,
        request_id, ip_address, user_agent, http_method, path,
        transaction_id, db_user, meta
    ) VALUES (
        clock_timestamp(),
        (v_ctx ->> 'actor_id')::uuid,
        coalesce(v_ctx ->> 'source', 'db'),
        v_action,
        TG_TABLE_NAME,
        v_row ->> v_entity_column,
        CASE WHEN v_parent_id IS NOT NULL THEN v_parent_table END,
        v_parent_id,
        v_changed,
        v_old,
        v_new,
        v_ctx ->> 'request_id',
        v_ctx ->> 'ip',
        v_ctx ->> 'user_agent',
        v_ctx ->> 'method',
        v_ctx ->> 'path',
        txid_current(),
        CASE WHEN v_ctx IS NULL THEN session_user::text END,
        v_ctx -> 'meta'
    );

    RETURN NULL;
END;
$fn$;
"""

TRUNCATE_FUNCTION = r"""
CREATE OR REPLACE FUNCTION audit_capture_truncate() RETURNS trigger
LANGUAGE plpgsql
AS $fn$
DECLARE
    v_ctx jsonb;
BEGIN
    IF current_setting('__AUDIT_OFF__', true) = 'on' THEN
        RETURN NULL;
    END IF;
    v_ctx := nullif(current_setting('__AUDIT_CTX__', true), '')::jsonb;
    INSERT INTO public.audit_logs (
        occurred_at, actor_id, source, action, entity_type,
        request_id, ip_address, user_agent, http_method, path,
        transaction_id, db_user, meta
    ) VALUES (
        clock_timestamp(),
        (v_ctx ->> 'actor_id')::uuid,
        coalesce(v_ctx ->> 'source', 'db'),
        'truncate',
        TG_TABLE_NAME,
        v_ctx ->> 'request_id',
        v_ctx ->> 'ip',
        v_ctx ->> 'user_agent',
        v_ctx ->> 'method',
        v_ctx ->> 'path',
        txid_current(),
        CASE WHEN v_ctx IS NULL THEN session_user::text END,
        v_ctx -> 'meta'
    );
    RETURN NULL;
END;
$fn$;
"""

GUARD_FUNCTION = r"""
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger
LANGUAGE plpgsql
AS $fn$
BEGIN
    IF current_setting('__AUDIT_OFF__', true) = 'on' THEN
        -- A BEFORE row trigger returning NULL would skip the row silently.
        IF TG_LEVEL = 'STATEMENT' THEN
            RETURN NULL;
        ELSIF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;
    RAISE EXCEPTION '% on audit_logs refused: the audit log is append-only', TG_OP
        USING ERRCODE = 'insufficient_privilege',
              HINT = 'To clear it on purpose, first run '
                     'SELECT set_config(''__AUDIT_OFF__'', ''on'', true) '
                     'in the same transaction.';
END;
$fn$;
"""

# The append-only triggers on audit_logs (see GUARD_FUNCTION).
GUARD_TRIGGER_FUNCTION = "audit_logs_append_only"
GUARD_TRIGGER_NAME = "audit_logs_append_only"
GUARD_TRUNCATE_TRIGGER_NAME = "audit_logs_no_truncate"


def _render(sql: str) -> str:
    return sql.replace("__AUDIT_OFF__", OFF_SETTING_NAME).replace(
        "__AUDIT_CTX__", SETTING_NAME
    )


FUNCTIONS = tuple(
    _render(sql)
    for sql in (ROW_JSONB_FUNCTION, CAPTURE_FUNCTION, TRUNCATE_FUNCTION, GUARD_FUNCTION)
)
