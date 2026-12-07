#!/bin/bash

graceful_shutdown() {
    echo "Get signal to shutdown..."

    if [ -n "$PYTHON_PID" ]; then
        echo "Sending SIGTERM to Python process (PID: $PYTHON_PID)..."
        kill -TERM "$PYTHON_PID"

        for i in {1..30}; do
            if ! kill -0 "$PYTHON_PID" 2>/dev/null; then
                echo "Python process successfully shutdown"
                exit 0
            fi
            sleep 0.1
        done

        echo "Process not shutdown, sending SIGKILL..."
        kill -KILL "$PYTHON_PID" 2>/dev/null
    fi

    exit 0
}

trap graceful_shutdown SIGTERM SIGINT

if [ "${1:-}" != "--check-migrations" ] && [ "${DEVELOP_MODE:-}" != "bot" ] && [ ! -f /app/sessions/telethon-user.session ]; then
    echo "Telethon session is missing. Run python create_tg_sessions.py."
    exit 1
fi

export PGHOST="$POSTGRES_HOST" PGPORT="${POSTGRES_PORT:-5432}"
export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGPASSWORD="$POSTGRES_PASSWORD"

if [ "${1:-}" = "--check-migrations" ]; then
    export PGCONNECT_TIMEOUT=5
else
    echo 'Waiting for database...'
    while ! pg_isready; do
        sleep 2
    done
fi

echo 'Checking database migration state...'
migration_state=$(psql -X -v ON_ERROR_STOP=1 -tAc "
    SELECT CASE
        WHEN to_regclass('alembic_version') IS NOT NULL THEN 'alembic'
        WHEN to_regclass('_yoyo_migration') IS NOT NULL THEN 'yoyo'
        ELSE 'fresh'
    END
") || exit 1

if [ "$migration_state" = "yoyo" ]; then
    applied=$(psql -X -v ON_ERROR_STOP=1 -tAc 'SELECT migration_id FROM _yoyo_migration') || exit 1
    # Legacy migration IDs required by Alembic baseline 0001.
    while IFS= read -r migration_id; do
        if ! grep -Fxq -- "$migration_id" <<< "$applied"; then
            echo "Missing Yoyo migration: $migration_id. Apply pending migrations from the previous release before upgrading."
            exit 1
        fi
    done <<'YOYO_MIGRATION_IDS'
001-initial
002-rename_tables
003-optimize-history-tables
004-delete-not-use-fields
005-cleanup_list
006-rename-cleanup
007-change-source-pk
008-change-category-pk
009-recreate-index
010-change-admin-pk
011-source-history
012-message-history-idxs
013-add-source-title-alias
014-users
015-alerts
016-history-timestamptz
017-history-index
018-global_alert_rules
019-message-history-data-reorganize
020-user-expansion
021-extend-alert_rule
022-add-source-is_deleted
YOYO_MIGRATION_IDS
fi

if [ "${1:-}" = "--check-migrations" ]; then
    exit 0
fi

echo 'Applying database migrations...'
if [ "$migration_state" = "yoyo" ]; then
    alembic stamp 0001 || exit 1
fi
alembic upgrade head || exit 1
echo 'Database migrations applied.'

cd src

echo '🔄 Starting application...'
eval "$@" &
PYTHON_PID=$!

wait "$PYTHON_PID"
