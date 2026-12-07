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
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    for name in ("001-first.sql", "002-second.sql"):
        (migration_dir / name).touch()

    stubs = {
        "pg_isready": "exit 0",
        "psql": """
if [ "$TEST_DB_STATE" = unreachable ]; then exit 2; fi
case "${!#}" in
    *to_regclass*) echo "$TEST_DB_STATE";;
    *migration_id*)
        echo "001-first"
        if [ "$TEST_KNOWN_IDS" = complete ]; then echo "002-second"; fi;;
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
        assert "Missing Yoyo migration: 002-second.sql" in preflight.stdout

    startup = invoke("true")
    assert startup.returncode == exit_code, startup.stderr
    assert (log.read_text().splitlines() if log.exists() else []) == alembic_calls
