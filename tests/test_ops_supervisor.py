import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from backend import start_space


class _FakeProcess:
    def __init__(self, exit_sequence):
        self._exits = iter(exit_sequence)
        self._code = None
        self.terminated = False
        self.killed = False

    def poll(self):
        if self._code is None:
            try:
                nxt = next(self._exits)
            except StopIteration:
                nxt = None
            if nxt is not None:
                self._code = nxt
        return self._code

    def terminate(self):
        self.terminated = True
        if self._code is None:
            self._code = 0

    def kill(self):
        self.killed = True
        self._code = -9

    def wait(self, timeout=None):
        return self._code if self._code is not None else 0


class OpsSupervisorTest(TestCase):
    def test_signal_shutdown_stops_both_children_and_returns_zero(self):
        api = _FakeProcess([None, None])
        worker = _FakeProcess([None, None])
        procs = iter([api, worker])
        envs = []
        handlers = {}

        def fake_popen(cmd, env=None):
            envs.append(env)
            return next(procs)

        def fake_signal(sig, handler):
            handlers[sig] = handler

        def trigger_stop(_interval):
            handlers[start_space.signal.SIGTERM](start_space.signal.SIGTERM, None)

        with (
            patch.object(start_space.signal, "signal", side_effect=fake_signal),
            patch.object(start_space.time, "sleep", side_effect=trigger_stop),
            patch.dict(os.environ, {"CURIO_ENRICHMENT_ENABLED": "1"}, clear=False),
        ):
            code = start_space.supervise(
                port="7860",
                include_worker=True,
                run_migrations=False,
                popen=fake_popen,
            )

        self.assertEqual(code, 0)
        self.assertTrue(api.terminated)
        self.assertTrue(worker.terminated)
        self.assertEqual(envs[0]["CURIO_ENRICHMENT_ENABLED"], "0")

    def test_unexpected_worker_exit_terminates_api_and_fails(self):
        api = _FakeProcess([None, None])
        worker = _FakeProcess([2])
        procs = iter([api, worker])

        code = start_space.supervise(
            port="7860",
            include_worker=True,
            run_migrations=False,
            popen=lambda cmd, env=None: next(procs),
            install_signals=False,
        )

        self.assertEqual(code, 2)
        self.assertTrue(api.terminated)

    def test_unexpected_api_exit_zero_still_returns_nonzero(self):
        api = _FakeProcess([0])
        worker = _FakeProcess([None, None])
        procs = iter([api, worker])

        code = start_space.supervise(
            port="7860",
            include_worker=True,
            run_migrations=False,
            popen=lambda cmd, env=None: next(procs),
            install_signals=False,
        )

        self.assertEqual(code, 1)
        self.assertTrue(worker.terminated)

    def test_failed_migration_prevents_child_startup(self):
        spawned = []
        code = start_space.supervise(
            run_migrations=True,
            run_cmd=lambda cmd: SimpleNamespace(returncode=3),
            popen=lambda cmd, env=None: spawned.append(cmd),
            install_signals=False,
        )
        self.assertEqual(code, 3)
        self.assertEqual(spawned, [])

    def test_dockerfile_supports_hf_spaces_and_opt_in_ocr_prefetch(self):
        dockerfile = Path("backend/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("CURIO_PREFETCH_OCR", dockerfile)
        self.assertIn("USER curio", dockerfile)
        self.assertIn("backend.start_space", dockerfile)
