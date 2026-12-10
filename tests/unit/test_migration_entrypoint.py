import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "state, known_ids, exit_code, alembic_calls",
    [
        ("fresh", "complete", 0, ["upgrade head"]),
        ("yoyo", "complete", 0, ["stamp 0001", "upgrade head"]),
        ("yoyo", "partial", 1, []),
        ("alembic", "complete", 0, ["upgrade head"]),
        ("unreachable", "complete", 1, []),
    ],
)
def test_migration_preflight_never_writes_and_startup_checks_state(
    tmp_path, state, known_ids, exit_code, alembic_calls
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    legacy_ids = """001-initial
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
021-extend-alert_rule"""

    stubs = {
        "pg_isready": "exit 0",
        "psql": """
if [ "$TEST_DB_STATE" = unreachable ]; then exit 2; fi
case "${!#}" in
    *to_regclass*) echo "$TEST_DB_STATE";;
    *migration_id*)
        printf '%s\\n' "$TEST_LEGACY_IDS"
        if [ "$TEST_KNOWN_IDS" = complete ]; then echo "022-add-source-is_deleted"; fi;;
    *) exit 2;;
esac
""",
        "alembic": 'echo "$*" >> "$TEST_ALEMBIC_LOG"',
    }
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(f"#!/bin/bash\n{body}\n")
        stub.chmod(0o755)

    (tmp_path / "src").mkdir()
    log = tmp_path / "alembic.log"
    env = {
        **os.environ,
        "DEVELOP_MODE": "bot",
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TEST_DB_STATE": state,
        "TEST_KNOWN_IDS": known_ids,
        "TEST_LEGACY_IDS": legacy_ids,
        "TEST_ALEMBIC_LOG": str(log),
    }

    def invoke(argument):
        return subprocess.run(
            ["bash", ROOT / "docker/scripts/backend_entrypoint.sh", argument],
            cwd=tmp_path,
            env=env,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )

    preflight = invoke("--check-migrations")
    assert preflight.returncode == exit_code, preflight.stderr
    assert not log.exists()
    if known_ids == "partial":
        assert "Missing Yoyo migration: 022-add-source-is_deleted" in preflight.stdout

    startup = invoke("true")
    assert startup.returncode == exit_code, startup.stderr
    assert (log.read_text().splitlines() if log.exists() else []) == alembic_calls
