import asyncio
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from queue_client import Queue, NoRedirect, public_key

ENV = {
    "SUPABASE_URL": "https://soeagcllzvshccofaodt.supabase.co",
    "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_example",
    "SPMS_EMAIL": "worker@example.invalid",
    "SPMS_PASSWORD": "example-only-password",
}


class MockOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, req, timeout):
        self.requests.append(req)
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return io.BytesIO(json.dumps(r).encode())


class AuthTests(unittest.IsolatedAsyncioTestCase):
    def test_wrong_project_rejected(self):
        for url in ["https://other.supabase.co", "http://soeagcllzvshccofaodt.supabase.co",
                    "https://soeagcllzvshccofaodt.supabase.co.evil.test", "https://soeagcllzvshccofaodt.supabase.co:443"]:
            with self.assertRaises(ValueError):
                Queue(dict(ENV, SUPABASE_URL=url))

    def test_secret_key_rejected(self):
        with self.assertRaises(ValueError):
            Queue(dict(ENV, SUPABASE_PUBLISHABLE_KEY="sb_secret_example"))

    def test_missing_password(self):
        with self.assertRaises(ValueError):
            Queue(dict(ENV, SPMS_PASSWORD=""))

    def test_redirects_denied(self):
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.invalid"))

    async def test_auth_uses_existing_password_login_and_bearer_rpc(self):
        opener = MockOpener([{"access_token": "fake-access-token"}, True, {"ok": True}])
        with patch("queue_client.urllib.request.build_opener", return_value=opener):
            q = Queue(ENV)
            self.assertTrue(await q.pending(False))
            self.assertEqual(await q.heartbeat("idle", False), {"ok": True})
        self.assertEqual(len(opener.requests), 3)
        auth, pending, heart = opener.requests
        self.assertTrue(auth.full_url.endswith("/auth/v1/token?grant_type=password"))
        self.assertEqual(json.loads(auth.data), {"email": ENV["SPMS_EMAIL"], "password": ENV["SPMS_PASSWORD"]})
        self.assertIsNone(auth.get_header("Authorization"))
        self.assertEqual(pending.get_header("Authorization"), "Bearer fake-access-token")
        self.assertTrue(pending.full_url.endswith("/spms_trm_auth_worker_pending"))
        self.assertEqual(json.loads(pending.data), {"p_allow_post": False})
        self.assertEqual(json.loads(heart.data), {"p_state": "idle", "p_posting": False})
        self.assertNotIn("p_token", json.loads(heart.data))

    async def test_login_error_safe(self):
        opener = MockOpener([HTTPError("https://test.invalid", 400, ENV["SPMS_PASSWORD"], None, None)])
        with patch("queue_client.urllib.request.build_opener", return_value=opener):
            with self.assertRaises(RuntimeError) as err:
                await Queue(ENV).pending(False)
        self.assertIn("HTTP 400", str(err.exception))
        self.assertNotIn(ENV["SPMS_PASSWORD"], str(err.exception))

    async def test_invalid_session_fails_closed(self):
        opener = MockOpener([{}])
        with patch("queue_client.urllib.request.build_opener", return_value=opener):
            with self.assertRaises(RuntimeError):
                await Queue(ENV).pending(False)
        self.assertEqual(len(opener.requests), 1)

    async def test_invalid_pending_response_fails_closed(self):
        opener = MockOpener([{"access_token": "fake"}, {"pending": True}])
        with patch("queue_client.urllib.request.build_opener", return_value=opener):
            with self.assertRaises(RuntimeError):
                await Queue(ENV).pending(False)

    async def test_worker_claim_begin_finish_contract(self):
        opener = MockOpener([{"access_token": "fake"}, None, {"ok": True}, {"id": "job", "status": "failed"}])
        with patch("queue_client.urllib.request.build_opener", return_value=opener):
            q = Queue(ENV)
            self.assertIsNone(await q.claim(False))
            j = {"id": "job", "lease_id": "lease"}
            await q.begin(j)
            await q.finish(j, "failed", "test")
        names = [r.full_url.rsplit("/", 1)[-1] for r in opener.requests[1:]]
        self.assertEqual(names, ["spms_trm_auth_worker_claim", "spms_trm_auth_worker_begin_post", "spms_trm_auth_worker_finish"])
        self.assertEqual(json.loads(opener.requests[2].data), {"p_job_id": "job", "p_lease_id": "lease"})
        self.assertEqual(json.loads(opener.requests[3].data)["p_status"], "failed")


if __name__ == "__main__":
    unittest.main()
