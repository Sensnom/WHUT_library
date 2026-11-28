import json
import runpy
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import reservation_captcha
from webui.__main__ import make_server
from webui.configuration import Configuration
from webui.jobs import JobRunner


class WidgetReservationTests(unittest.TestCase):
    def test_reservation_routes_use_automatic_verification_and_preserve_widget_seat(self):
        runner = Mock()
        runner.snapshot.return_value = {"status": "idle"}
        runner.start.return_value = {"status": "running"}
        with tempfile.TemporaryDirectory() as directory:
            config = Configuration(Path(directory) / ".env")
            for enabled, route in ((False, "/api/widget/reservation"),
                                   (True, "/api/widget/reservation"),
                                   (True, "/api/start")):
                with make_server(0, runner, config, widget_reservations=enabled) as server:
                    thread = Thread(target=server.serve_forever)
                    thread.start()
                    try:
                        base = f"http://127.0.0.1:{server.server_port}"
                        request = Request(
                            base + route,
                            data=json.dumps({
                                "date": "tomorrow", "floor": 7, "start": "09:00",
                                "duration": 120, "auto_confirm": True,
                                "room_id": "101", "seat_id": "203",
                                "manual_verification": True,
                            }).encode(),
                            headers={"Origin": base, "Content-Type": "application/json"},
                        )
                        if not enabled:
                            with self.assertRaises(HTTPError) as raised:
                                urlopen(request, timeout=2)
                            self.assertEqual(raised.exception.code, 404)
                            runner.start.assert_not_called()
                        else:
                            with urlopen(request, timeout=2) as response:
                                self.assertEqual(json.load(response)["status"], "running")
                            command, kind = runner.start.call_args.args
                            options = json.loads(command[-1])
                            self.assertEqual(kind, "reservation")
                            self.assertNotIn("manual_verification", options)
                            self.assertTrue(options["auto_confirm"])
                            if route == "/api/widget/reservation":
                                self.assertEqual((options["room_id"], options["seat_id"]), ("101", "203"))
                    finally:
                        server.shutdown()
                        thread.join()

    def test_guarded_booking_stops_before_solving_a_required_challenge(self):
        captcha = reservation_captcha.ReservationCaptcha(
            Mock(), "https://invalid.example", manual_verification=True,
        )
        captcha.settings = Mock(return_value={"mode": 2})
        captcha.solve = Mock()
        with self.assertRaises(reservation_captcha.ManualVerificationRequired):
            captcha.token(Mock())
        captcha.solve.assert_not_called()

    def test_guard_preserves_candidate_on_handoff(self):
        seat = runpy.run_path(str(Path(__file__).resolve().parents[1] / "whut-seat.py"))
        captcha = Mock()
        captcha.token.side_effect = reservation_captcha.ManualVerificationRequired()
        api = Mock(captcha=captcha)
        candidate = {"seat_id": 203}
        with self.assertRaises(reservation_captcha.ManualVerificationRequired) as raised:
            seat["book_candidate"](api, candidate, "2026-11-28")
        api.post.assert_not_called()
        self.assertEqual(raised.exception.candidate, candidate)
        self.assertEqual(raised.exception.date, "2026-11-28")

    def test_exact_seat_does_not_query_a_different_seat(self):
        seat = runpy.run_path(str(Path(__file__).resolve().parents[1] / "whut-seat.py"))
        api = Mock()
        api.post.side_effect = [
            {"status": True, "data": {
                "101": {"id": 101, "label": "006", "status": "FREE"},
                "203": {"id": 203, "label": "007", "status": "FREE"},
            }},
            {"status": True, "data": {"freeList": [{"label": "09:00-11:00"}]}},
        ]
        success, candidate = seat["find_candidate"](
            api, {"id": "9", "name": "Room"}, "2026-11-28", 540, 660, seat_id="203",
        )
        self.assertTrue(success)
        self.assertEqual(candidate["seat_id"], 203)
        self.assertEqual(api.post.call_count, 2)

    def test_result_includes_the_candidate_for_manual_handoff(self):
        runner = JobRunner()
        runner.kind = "reservation"
        runner._record(json.dumps({
            "type": "result", "result": "verification_required", "seat": {"label": "007"},
        }))
        self.assertEqual(runner.snapshot()["result"], "verification_required")
        self.assertEqual(runner.snapshot()["result_seat"], {"label": "007"})

    def test_guarded_booking_allows_a_challenge_free_policy(self):
        captcha = reservation_captcha.ReservationCaptcha(
            Mock(), "https://invalid.example", manual_verification=True,
        )
        captcha.settings = Mock(return_value={"mode": 0})
        captcha.solve = Mock()
        self.assertTrue(captcha.token(Mock()))
        captcha.solve.assert_not_called()
