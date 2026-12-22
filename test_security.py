"""Session and browser policy regressions. These tests do not require a database."""
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        limits = patch.object(main, "attempts", {})
        limits.start()
        self.addCleanup(limits.stop)

    def test_browser_policy(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
        self.assertIn("microphone=(self)", response.headers["Permissions-Policy"])

    def test_invalid_form_is_not_reflected_or_cached(self):
        result = self.client.post("/api/login", json={"email": "incomplete", "password": "private"})
        self.assertEqual(result.status_code, 422)
        self.assertNotIn("private", result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")

    def test_expiration_is_checked_on_lookup(self):
        with patch.object(main, "db") as db, patch.object(main.time, "time", return_value=1234):
            db.users.find_one.return_value = None
            self.assertIsNone(main.authenticate("test"))
            db.users.find_one.assert_called_once_with(
                {"token_hash": main.fingerprint("test"), "token_expires": {"$gt": 1234}}, {"_id": 1}
            )

    def test_signout_revokes_session_and_invite(self):
        with patch.object(main, "db") as db:
            db.users.find_one.return_value = {"_id": "owner"}
            result = self.client.post("/api/logout", headers={"Authorization": "Bearer session"})
            self.assertEqual(result.status_code, 204)
            match, update = db.users.update_one.call_args.args
            self.assertEqual(match, {"_id": "owner", "token_hash": main.fingerprint("session")})
            self.assertEqual(update["$set"]["token_expires"], 0)
            self.assertNotEqual(update["$set"]["token_hash"], match["token_hash"])
            self.assertEqual(set(update["$unset"]), {"share", "preview"})

    def test_rate_limit_is_scoped_and_recovers(self):
        with patch.dict(main.AUTH_LIMITS, {"/api/login": 1}):
            self.assertEqual(self.client.post("/api/login", json={}).status_code, 422)
            self.assertEqual(self.client.post("/api/login", json={}).status_code, 429)
            self.assertEqual(self.client.get("/").status_code, 200)
            for entries in main.attempts.values():
                entries[0] -= 61
            self.assertEqual(self.client.post("/api/login", json={}).status_code, 422)
