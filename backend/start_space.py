import os
import signal
import subprocess
import sys
import time


def build_commands(port: str, *, include_worker: bool = True) -> list[tuple[str, list[str]]]:
    commands = [
        (
            "api",
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                "0.0.0.0",
                "--port",
                str(port),
                "--no-access-log",
            ],
        ),
    ]
    if include_worker:
        commands.append(("worker", [sys.executable, "-m", "backend.worker"]))
    return commands


def _stop_all(processes: list[tuple[str, object]], grace_seconds: float) -> None:
    for _, proc in processes:
        if proc.poll() is None:
            proc.terminate()
    deadline = time.monotonic() + grace_seconds
    for _, proc in processes:
        if proc.poll() is not None:
            continue
        remaining = max(0.0, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def supervise(
    *,
    port: str | None = None,
    include_worker: bool | None = None,
    run_migrations: bool | None = None,
    popen=subprocess.Popen,
    run_cmd=subprocess.run,
    poll_interval: float = 0.2,
    grace_seconds: float = 10.0,
    install_signals: bool = True,
) -> int:
    target_port = str(port or os.environ.get("PORT", "7860"))
    with_worker = (
        os.environ.get("CURIO_RUN_WORKER", "1") == "1"
        if include_worker is None
        else include_worker
    )
    do_migrate = (
        os.environ.get("CURIO_RUN_MIGRATIONS", "0") == "1"
        if run_migrations is None
        else run_migrations
    )

    if do_migrate:
        result = run_cmd([sys.executable, "-m", "backend.data_access.database", "--wait-for-db"])
        if result.returncode != 0:
            return result.returncode or 1

    stopping = False

    def _handle_stop(signum, frame):
        nonlocal stopping
        stopping = True

    if install_signals:
        signal.signal(signal.SIGINT, _handle_stop)
        signal.signal(signal.SIGTERM, _handle_stop)

    child_env = dict(os.environ)
    child_env["CURIO_ENRICHMENT_ENABLED"] = "0"

    processes: list[tuple[str, object]] = []
    try:
        for name, cmd in build_commands(target_port, include_worker=with_worker):
            processes.append((name, popen(cmd, env=child_env)))

        while not stopping:
            for name, proc in processes:
                code = proc.poll()
                if code is not None:
                    sys.stderr.write(f"curio-supervisor: {name} exited with code {code}\n")
                    _stop_all(processes, grace_seconds)
                    return code if code != 0 else 1
            time.sleep(poll_interval)
    finally:
        _stop_all(processes, grace_seconds)
    return 0


def main() -> None:
    raise SystemExit(supervise())


if __name__ == "__main__":
    main()
