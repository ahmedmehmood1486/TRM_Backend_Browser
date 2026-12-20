import unittest
from unittest.mock import AsyncMock,patch
from queue_client import Queue
from test_auth_queue import ENV
import worker

class VaultTests(unittest.IsolatedAsyncioTestCase):
    async def test_idle_poll(self):
        q = Queue(ENV)
        q.call = AsyncMock(return_value=dict(posting_enabled=False,trm_password="dummy"))
        self.assertEqual(await q.settings(),dict(posting_enabled=False))
        q.call.assert_awaited_once_with("spms_trm_auth_worker_settings",p_include_credentials=False)

    async def test_credentials(self):
        q = Queue(ENV)
        q.call = AsyncMock(return_value=dict(posting_enabled=False,trm_password="dummy",trm_username="mock"))
        self.assertEqual((await q.settings(True))["trm_password"],"dummy")
        q.call.assert_awaited_once_with("spms_trm_auth_worker_settings",p_include_credentials=True)

    async def test_invalid_switch(self):
        q = Queue(ENV)
        for bad in (None, {}, {"posting_enabled":"false"}, {"posting_enabled":1}):
            q.call = AsyncMock(return_value=bad)
            with self.assertRaises(RuntimeError):
                await q.settings()

    async def test_missing_secret(self):
        q = Queue(ENV)
        q.call = AsyncMock(return_value=dict(posting_enabled=False,trm_username="mock"))
        with self.assertRaises(RuntimeError):
            await q.settings(True)

    async def test_health_never_claims(self):
        q=AsyncMock()
        q.settings.return_value=dict(posting_enabled=False,trm_password="dummy",trm_username="mock")
        browser=AsyncMock()
        browser.login.return_value={"connected":True}
        with patch.dict(worker.os.environ,{"TRM_MODE":"health","TRM_ENABLE_POSTING":"true"}), patch.object(worker,"Queue",return_value=q), patch.object(worker,"BrowserManager",return_value=browser):
            await worker.main()
        q.claim.assert_not_called()
        browser.login.assert_awaited_once_with("mock","dummy")
        q.heartbeat.assert_awaited_with("idle",False)

    async def test_missing_settings_before_claim(self):
        q=AsyncMock()
        q.settings.side_effect=RuntimeError("settings unavailable")
        with patch.object(worker,"Queue",return_value=q),self.assertRaises(RuntimeError):
            await worker.main()
        q.claim.assert_not_called()
