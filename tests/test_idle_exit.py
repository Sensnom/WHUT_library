import time
import unittest
from threading import Lock, Thread
from urllib.error import HTTPError
from urllib.request import urlopen

from webui.__main__ import make_server


class StubRunner:
    def __init__(self, status="idle"):
        self.lock = Lock()
        self.status = status

    def snapshot(self):
        with self.lock:
            return {"status": self.status}

    def finish(self):
        with self.lock:
            self.status = "finished"


class WorkbenchIdleTests(unittest.TestCase):
    def launch(self, runner):
        server = make_server(0, runner)

        def run():
            with server:
                server.serve_until_idle(runner, idle_seconds=0.45)

        thread = Thread(target=run, daemon=True)
        self.addCleanup(thread.join, 2)
        thread.start()
        return f"http://127.0.0.1:{server.server_port}", thread

    def test_webui_polling_keeps_port_open_but_unrelated_requests_do_not(self):
        base, thread = self.launch(StubRunner())
        for _ in range(5):
            with urlopen(base + "/api/status", timeout=1) as response:
                self.assertEqual(response.status, 200)
            time.sleep(0.12)
        self.assertTrue(thread.is_alive())

        deadline = time.monotonic() + 2
        while thread.is_alive() and time.monotonic() < deadline:
            try:
                urlopen(base + "/api/dashboard", timeout=0.5)
            except HTTPError as exc:
                self.assertEqual(exc.code, 404)
                exc.close()
            except OSError:
                break
            time.sleep(0.065)
        thread.join(0.3)
        self.assertFalse(thread.is_alive())
        with self.assertRaises(OSError):
            urlopen(base + "/api/status", timeout=0.5)

    def test_idle_workbench_waits_for_the_reservation_to_finish(self):
        runner = StubRunner("running")
        base, thread = self.launch(runner)
        self.addCleanup(runner.finish)
        with urlopen(base + "/api/status", timeout=1) as response:
            self.assertEqual(response.status, 200)

        thread.join(0.8)
        self.assertTrue(thread.is_alive(), "Work was still running after the idle timeout")
        runner.finish()
        thread.join(1.5)
        self.assertFalse(thread.is_alive(), "The workbench should exit when the reservation finishes")
        with self.assertRaises(OSError):
            urlopen(base + "/api/status", timeout=0.5)
