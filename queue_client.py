"""Authenticate the worker using the SPMS Supabase Auth email/password.

Only the designated Auth account can use the worker-specific RPCs.
No GitHub PAT, Edge Function, service-role token or stored worker token.
"""
import asyncio
import base64
import json
import os
import urllib.error
import urllib.request
from urllib.parse import urlparse


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def public_key(key):
    if key.startswith("sb_publishable_"):
        return True
    # Accept legacy anon JWT only, not a service_role JWT.
    try:
        body = key.split(".")[1]
        payload = json.loads(base64.urlsafe_b64decode(body+"="*(-len(body)%4)))
        return payload.get("role") == "anon"
    except (ValueError, IndexError, TypeError, AttributeError):
        return False


class Queue:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.url = env.get("SUPABASE_URL", "https://soeagcllzvshccofaodt.supabase.co").rstrip("/")
        self.key = env.get("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_s_K7RiCMbo0Z52FrJGu2lQ_gJZKG3A3").strip()
        self.email = env.get("SPMS_EMAIL", "").strip()
        self.password = env.get("SPMS_PASSWORD", "")
        self.access_token = None
        try:
            u = urlparse(self.url)
            # Bind credentials to the existing SPMS project, not arbitrary hosts.
            valid = (u.scheme == "https" and
                     u.hostname == "soeagcllzvshccofaodt.supabase.co" and
                     u.port is None and not any((u.path, u.query, u.fragment, u.username, u.password)))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("SUPABASE_URL must be the existing HTTPS SPMS project URL.")
        if not public_key(self.key):
            raise ValueError("Configure a Supabase publishable or legacy anon key; never a secret/service-role key.")
        if not self.email or not self.password:
            raise ValueError("Set Actions variable SPMS_EMAIL and secret SPMS_PASSWORD.")

    def _request(self, path, payload, label, authenticated=False):
        headers = {"apikey": self.key, "Content-Type": "application/json"}
        if authenticated:
            if not self.access_token:
                raise RuntimeError("SPMS Auth session missing.")
            headers["Authorization"] = "Bearer " + self.access_token
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            req = urllib.request.Request(self.url+path, data=body, headers=headers, method="POST")
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=25) as response:
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise ValueError("response too large")
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{label} failed (HTTP {e.code}). Check SPMS login, designated worker account and SQL migration.") from None
        except Exception:
            raise RuntimeError(f"{label} unavailable or invalid response.") from None

    def _sign_in(self):
        data = self._request(
            "/auth/v1/token?grant_type=password",
            {"email": self.email, "password": self.password},
            "SPMS email/password login"
        )
        token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise RuntimeError("SPMS Auth did not return a user session.")
        self.access_token = token

    def _call(self, name, args):
        if not self.access_token:
            self._sign_in()
        return self._request("/rest/v1/rpc/"+name, args, f"Queue RPC {name}", True)

    async def call(self, name, **args):
        return await asyncio.to_thread(self._call, name, args)

    async def pending(self, posting):
        value = await self.call("spms_trm_auth_worker_pending", p_allow_post=posting)
        if type(value) is not bool:
            raise RuntimeError("Invalid queue pending response.")
        return value

    async def heartbeat(self, state, posting):
        return await self.call("spms_trm_auth_worker_heartbeat", p_state=state, p_posting=posting)

    async def claim(self, posting):
        return await self.call("spms_trm_auth_worker_claim", p_allow_post=posting)

    async def begin(self, j):
        return await self.call("spms_trm_auth_worker_begin_post", p_job_id=j["id"], p_lease_id=j["lease_id"])

    async def finish(self, j, status, message, data=None, invoice=None):
        return await self.call("spms_trm_auth_worker_finish", p_job_id=j["id"], p_lease_id=j["lease_id"],
                               p_status=status, p_message=message, p_data=data, p_invoice_number=invoice)

    async def settings(self, credentials=False):
        result = await self.call("spms_trm_auth_worker_settings",
                                 p_include_credentials=credentials)
        if not isinstance(result, dict) or type(result.get("posting_enabled")) is not bool:
            raise RuntimeError("Invalid backend settings. Check the settings SQL migration.")
        settings = {"posting_enabled": result["posting_enabled"]}
        if credentials:
            for field in ("trm_username", "trm_password"):
                value = result.get(field)
                if not isinstance(value, str) or not value.strip():
                    raise RuntimeError("TRM credentials are missing or empty in Vault.")
                settings[field] = value
        return settings
