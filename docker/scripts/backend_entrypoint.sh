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
    for migration in migrations/*.sql; do
        migration_id=${migration##*/}
        if ! grep -Fxq -- "${migration_id%.sql}" <<< "$applied"; then
            echo "Missing Yoyo migration: $migration_id. Apply pending migrations from main before upgrading."
            exit 1
        fi
    done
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
