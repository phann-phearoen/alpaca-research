import fcntl
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


@pytest.fixture
def job_environment(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    app_dir = tmp_path / "app"
    bin_dir = tmp_path / "bin"
    app_dir.mkdir()
    bin_dir.mkdir()
    (app_dir / ".env").write_text("TRADING_MODE=paper\n", encoding="utf-8")
    (app_dir / "healthchecks.ping").write_text(
        "https://hc-ping.com/test-check-id\n", encoding="utf-8"
    )
    shutil.copy(ROOT / "deploy/job-lock.sh", app_dir / "job-lock.sh")

    docker = bin_dir / "docker"
    docker.write_text(
        """#!/usr/bin/env python3
import os
import sys

args = sys.argv[1:]
with open(os.environ["DOCKER_CALLS"], "a", encoding="utf-8") as calls:
    calls.write("notify\\n" if "notify" in args else "run-daily\\n")
if "run-daily" in args:
    print(os.environ.get("DAILY_OUTPUT", '{"status":"completed"}'))
    raise SystemExit(int(os.environ.get("DOCKER_EXIT", "0")))
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    curl = bin_dir / "curl"
    curl.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ["CURL_CAPTURE"], "w", encoding="utf-8") as capture:
    json.dump({"args": sys.argv[1:], "stdin": sys.stdin.read()}, capture)
raise SystemExit(int(os.environ.get("CURL_EXIT", "0")))
""",
        encoding="utf-8",
    )
    curl.chmod(0o755)
    flock = bin_dir / "flock"
    flock.write_text(
        """#!/usr/bin/env python3
import fcntl
import sys

try:
    fcntl.flock(int(sys.argv[-1]), fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    raise SystemExit(1)
""",
        encoding="utf-8",
    )
    flock.chmod(0o755)

    env = os.environ.copy()
    env.update(
        {
            "APP_DIR": str(app_dir),
            "PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "DOCKER_CALLS": str(tmp_path / "docker-calls"),
            "CURL_CAPTURE": str(tmp_path / "curl-capture"),
        }
    )
    return app_dir, env


def run_script(script: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(ROOT / "deploy" / script)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.parametrize("status", ["completed", "not_trading_day", "already_completed"])
def test_daily_wrapper_checks_in_only_for_success_statuses(
    job_environment: tuple[Path, dict[str, str]], status: str
) -> None:
    app_dir, env = job_environment
    env["DAILY_OUTPUT"] = json.dumps({"status": status})

    result = run_script("run-daily.sh", env)

    assert result.returncode == 0
    assert f"check-in sent for status {status}" in result.stdout
    checkin = json.loads(Path(env["CURL_CAPTURE"]).read_text(encoding="utf-8"))
    assert checkin["args"][:2] == ["--config", "-"]
    assert checkin["stdin"] == 'url = "https://hc-ping.com/test-check-id"\n'
    assert "test-check-id" not in result.stdout + result.stderr
    assert "test-check-id" not in (app_dir / "cron.log").read_text(encoding="utf-8")


def test_daily_wrapper_does_not_check_in_for_before_close(
    job_environment: tuple[Path, dict[str, str]],
) -> None:
    _, env = job_environment
    env["DAILY_OUTPUT"] = json.dumps({"status": "before_close"})

    result = run_script("run-daily.sh", env)

    assert result.returncode == 1
    assert "unexpected run status before_close" in result.stderr
    assert not Path(env["CURL_CAPTURE"]).exists()
    assert Path(env["DOCKER_CALLS"]).read_text(encoding="utf-8").splitlines() == [
        "run-daily",
        "notify",
    ]


def test_daily_wrapper_does_not_check_in_after_failed_run(
    job_environment: tuple[Path, dict[str, str]],
) -> None:
    _, env = job_environment
    env["DOCKER_EXIT"] = "1"

    result = run_script("run-daily.sh", env)

    assert result.returncode == 1
    assert "no heartbeat sent" in result.stderr
    assert not Path(env["CURL_CAPTURE"]).exists()
    assert Path(env["DOCKER_CALLS"]).read_text(encoding="utf-8").splitlines() == ["run-daily"]


def test_daily_wrapper_alerts_when_heartbeat_request_fails(
    job_environment: tuple[Path, dict[str, str]],
) -> None:
    _, env = job_environment
    env["CURL_EXIT"] = "22"

    result = run_script("run-daily.sh", env)

    assert result.returncode == 1
    assert "check-in failed after a successful run" in result.stderr
    assert Path(env["DOCKER_CALLS"]).read_text(encoding="utf-8").splitlines() == [
        "run-daily",
        "notify",
    ]


@pytest.mark.parametrize("ping_content", [None, "https://example.com/not-healthchecks\n"])
def test_daily_wrapper_runs_but_alerts_when_ping_file_is_unusable(
    job_environment: tuple[Path, dict[str, str]], ping_content: str | None
) -> None:
    app_dir, env = job_environment
    ping_file = app_dir / "healthchecks.ping"
    if ping_content is None:
        ping_file.unlink()
    else:
        ping_file.write_text(ping_content, encoding="utf-8")

    result = run_script("run-daily.sh", env)

    assert result.returncode == 1
    assert "no heartbeat sent because the ping file is" in result.stderr
    assert not Path(env["CURL_CAPTURE"]).exists()
    assert Path(env["DOCKER_CALLS"]).read_text(encoding="utf-8").splitlines() == [
        "run-daily",
        "notify",
    ]


@pytest.mark.parametrize("script", ["run-daily.sh", "backup.sh"])
def test_scheduled_jobs_skip_and_alert_when_shared_lock_is_held(
    job_environment: tuple[Path, dict[str, str]], script: str
) -> None:
    app_dir, env = job_environment
    lock_file = (app_dir / "jobs.lock").open("w", encoding="utf-8")
    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)

    try:
        result = run_script(script, env)
    finally:
        lock_file.close()

    assert result.returncode == 75
    assert "skipped; another scheduled job holds the lock" in result.stderr
    assert Path(env["DOCKER_CALLS"]).read_text(encoding="utf-8").splitlines() == ["notify"]
