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

    def test_google_hidden_without_credentials(self):
        with patch.object(main, "google_config", return_value=None):
            self.assertFalse(self.client.get("/api/auth/google/available").json()["enabled"])
            self.assertEqual(self.client.get("/api/auth/google/start").status_code, 404)

    def test_google_callback_checks_state_and_issues_cookie(self):
        config = ("client", "secret", "https://example.com/api/auth/google/callback")
        with patch.object(main, "google_config", return_value=config), patch.object(main, "db") as db, \
                patch.object(main.httpx, "post") as exchange, patch.object(main.id_token, "verify_oauth2_token") as verify:
            browser = TestClient(main.app, base_url="https://example.com", follow_redirects=False)
            self.addCleanup(browser.close)
            from urllib.parse import parse_qs, urlsplit

            start = browser.get("/api/auth/google/start")
            query = parse_qs(urlsplit(start.headers["location"]).query)
            self.assertEqual(query["code_challenge_method"], ["S256"])
            result = browser.get("/api/auth/google/callback", params={"code": "code", "state": "wrong"})
            self.assertEqual(result.headers["location"], "/?google=error")
            exchange.assert_not_called()

            start = browser.get("/api/auth/google/start")
            query = parse_qs(urlsplit(start.headers["location"]).query)
            exchange.return_value.json.return_value = {"id_token": "id-token"}
            verify.return_value = {"sub": "subject", "email": "customer@example.com",
                                   "email_verified": True, "nonce": query["nonce"][0]}
            result = browser.get("/api/auth/google/callback", params={"code": "code", "state": query["state"][0]})
            self.assertEqual(result.headers["location"], "/?google=continue")
            self.assertIn("HttpOnly", result.headers.get_list("set-cookie")[-1])
            self.assertEqual(db.google_tickets.insert_one.call_args.args[0]["subject"], "subject")

    def test_google_onboarding_waits_for_profile(self):
        with patch.object(main, "google_config", return_value=True), patch.object(main, "db") as db:
            db.google_tickets.find_one.return_value = {"subject": "subject", "email": "customer@example.com"}
            db.users.find_one.return_value = None
            response = self.client.post("/api/auth/google/finish",
                                        headers={"Cookie": "twiggy_google_ticket=ticket",
                                                 "Content-Type": "application/json"}, content="null")
            self.assertEqual(response.json(), {"needs_profile": True})
            db.google_tickets.find_one_and_delete.assert_not_called()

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

    def test_signup_location_must_match_delivery_city(self):
        profile = dict(city="Hyderabad", diet="veg", allergens=[], budget=500,
                       latitude=17.41, longitude=78.48)
        with patch.object(main, "db") as db:
            def register(data):
                return self.client.post("/api/signup", json={
                    "email": "test@example.com", "password": "test-pass", "profile": data
                })
            self.assertEqual(register(dict(profile, longitude=None)).status_code, 422)
            self.assertEqual(register(dict(profile, city="Pune")).status_code, 422)
            self.assertEqual(register(profile).status_code, 201)
            self.assertEqual(db.users.insert_one.call_args.args[0]["profile"]["latitude"], 17.41)

    def test_location_update_clears_cart_on_city_change(self):
        with patch.object(main, "db") as db, patch.object(main, "authenticate", return_value="owner"), \
                patch.dict(main.genie.conversations, {}, clear=True):
            db.users.find_one.return_value = {"profile": {
                "diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500,
                "address": "MG Road", "latitude": 12.97, "longitude": 77.59,
            }}
            same_city = self.client.patch(
                "/api/profile", headers={"Authorization": "Bearer session"},
                json={"city": "Bangalore", "address": "Indiranagar"},
            )
            self.assertEqual(same_city.status_code, 200)
            self.assertFalse(same_city.json()["city_changed"])
            self.assertEqual(same_city.json()["profile"]["city"], "Bengaluru")
            self.assertEqual(same_city.json()["profile"]["address"], "Indiranagar")
            _, update = db.users.update_one.call_args.args
            self.assertEqual(set(update["$unset"]), {"preview"})

            changed_city = self.client.patch(
                "/api/profile", headers={"Authorization": "Bearer session"},
                json={"city": "Mumbai", "address": "Bandra"},
            )
            self.assertEqual(changed_city.status_code, 200)
            self.assertTrue(changed_city.json()["city_changed"])
            self.assertEqual(changed_city.json()["profile"]["city"], "Mumbai")
            self.assertNotIn("latitude", changed_city.json()["profile"])
            _, update = db.users.update_one.call_args.args
            self.assertEqual(set(update["$unset"]), {"preview", "cart", "share"})

    def test_detect_nearest_city_snaps_far_coordinates(self):
        with patch.object(main, "db") as db, patch.object(main, "authenticate", return_value="owner"):
            db.users.find_one.return_value = {"profile": {
                "diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, "address": "",
            }}
            near = self.client.patch(
                "/api/profile", headers={"Authorization": "Bearer session"},
                json={"latitude": 17.41, "longitude": 78.48},
            )
            self.assertEqual(near.status_code, 200)
            self.assertEqual(near.json()["profile"]["city"], "Hyderabad")
            self.assertFalse(near.json()["snapped_to_centre"])
            self.assertAlmostEqual(near.json()["profile"]["latitude"], 17.41)

            far = self.client.patch(
                "/api/profile", headers={"Authorization": "Bearer session"},
                json={"latitude": 40.71, "longitude": -74.0},
            )
            self.assertEqual(far.status_code, 200)
            self.assertTrue(far.json()["snapped_to_centre"])
            self.assertNotIn("latitude", far.json()["profile"])
