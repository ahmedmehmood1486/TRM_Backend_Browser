"""Queue-specific authentication via a dedicated secret, never a service-role key."""
import asyncio
import json
import os
import urllib.request
import urllib.error
from urllib.parse import urlparse

class Queue:
    def __init__(self,env=None):
        env=os.environ if env is None else env
        self.url=env.get("SUPABASE_URL","").rstrip("/")
        self.key=env.get("SUPABASE_PUBLISHABLE_KEY","")
        self.token=env.get("SPMS_TRM_WORKER_TOKEN","")
        u=urlparse(self.url)
        if u.scheme!="https" or not (u.hostname or "").endswith(".supabase.co") or u.port or u.path or u.query or u.username or u.password:
            raise ValueError("Configure the HTTPS Supabase project URL.")
        if not self.key or not 32<=len(self.token)<=256: raise ValueError("Set queue authentication secrets.")
    def _call(self,name,args):
        headers={"apikey":self.key,"Content-Type":"application/json"}
        if self.key.startswith("eyJ"): headers["Authorization"]="Bearer "+self.key
        body=json.dumps(dict(p_token=self.token,**args),ensure_ascii=False).encode()
        try:
            req=urllib.request.Request(self.url+"/rest/v1/rpc/"+name,data=body,headers=headers,method="POST")
            # Deny redirects so a worker token cannot be sent to a different origin.
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self,*a,**k): return None
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as response:
                return json.loads(response.read(2_000_000))
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Queue RPC {name} failed (HTTP {e.code}). Check migration and worker secret.") from None
        except Exception:
            raise RuntimeError(f"Queue RPC {name} unavailable.") from None
    async def call(self,name,**args):
        return await asyncio.to_thread(self._call,name,args)
    async def heartbeat(self,state,posting):
        return await self.call("spms_trm_worker_heartbeat",p_state=state,p_posting=posting)
    async def claim(self,posting):
        return await self.call("spms_trm_worker_claim",p_allow_post=posting)
    async def begin(self,j):
        return await self.call("spms_trm_worker_begin_post",p_job_id=j["id"],p_lease_id=j["lease_id"])
    async def finish(self,j,status,message,data=None,invoice=None):
        return await self.call("spms_trm_worker_finish",p_job_id=j["id"],p_lease_id=j["lease_id"],p_status=status,p_message=message,p_data=data,p_invoice_number=invoice)
