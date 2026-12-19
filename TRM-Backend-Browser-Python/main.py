"""Local-only Python TRM backend. Start with python main.py."""
import asyncio
import json
import os
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from credentials import Vault, atomic_write
from invoice_matcher import fmt, parse_request, preview, public_preview
from trm_browser import BrowserManager

ROOT=Path(__file__).resolve().parent
HEADERS={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}
LIMIT=1024*1024
class ApiError(Exception):
    def __init__(self,message,status=400):
        super().__init__(message)
        self.status=status

async def json_body(req):
    if not req.headers.get("content-type","").lower().startswith("application/json"):
        raise ApiError("Send application/json.",415)
    data=bytearray()
    async for piece in req.stream():
        if len(data)+len(piece)>LIMIT: raise ApiError("Request too large.",413)
        data.extend(piece)
    try: b=json.loads(data)
    except (ValueError,UnicodeError): raise ApiError("Invalid JSON.") from None
    if not isinstance(b,dict): raise ApiError("JSON object required.")
    return b

def read_ledger(file):
    try:
        value=json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(value,list) or any(not isinstance(row,dict) for row in value): raise ValueError()
        return value
    except FileNotFoundError: return []
    except Exception: raise ApiError("Posting history cannot be read. Do not post until restored.",500) from None

def create_app(directory=None,manager=None,token=None,port=8787,posting_enabled=False):
    directory=Path(directory or ROOT/"data")
    manager=manager or BrowserManager(directory)
    vault=Vault(directory)
    token=token or secrets.token_urlsafe(32)
    hosts={f"127.0.0.1:{port}",f"localhost:{port}"}
    ledger=directory/"invoice-attempts.json"
    lock=asyncio.Lock()
    active=None
    @asynccontextmanager
    async def lifespan(_):
        yield
        try: await manager.close()
        except Exception: pass
    app=FastAPI(title="TRM local Python backend",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.token=token
    app.state.manager=manager

    def respond(message,status=400):
        return JSONResponse({"ok":False,"error":str(message)[:600]},status_code=status,headers=HEADERS)

    @app.middleware("http")
    async def local_guard(req,call_next):
        host=req.headers.get("host","")
        if host not in hosts: return respond("Unrecognized local host.",403)
        origin=req.headers.get("origin")
        if origin and origin!="http://"+host: return respond("Cross-origin access is disabled for this local backend.",403)
        if req.url.path.startswith("/api/"):
            supplied=req.headers.get("authorization","")
            if not secrets.compare_digest(supplied.encode(),("Bearer "+token).encode()):
                return respond("Local backend authorization required.",401)
        response=await call_next(req)
        for k,v in HEADERS.items(): response.headers[k]=v
        return response

    @app.get("/")
    @app.get("/index.html")
    async def dashboard():
        return HTMLResponse((ROOT/"public/index.html").read_text(encoding="utf-8").replace("__LOCAL_API_TOKEN__",token))

    @app.get("/{name}")
    async def assets(name:str):
        types={"style.css":"text/css","app.js":"application/javascript","engine.js":"application/javascript","xlsx-reader.js":"application/javascript"}
        if name not in types: return respond("File not found.",404)
        return Response((ROOT/"public"/name).read_bytes(),media_type=types[name])

    def current(pid):
        if not active or active["id"]!=pid or time.monotonic()-active["time"]>600:
            raise ApiError("Preview expired. Scan again.",409)
        return active

    def verify_result(r,p,result):
        if result.get("total")!=p["total"] or result.get("reference")!=r["reference"] or result.get("date")!=r["date"]:
            raise ApiError("TRM prepared invoice verification failed.")

    async def dispatch(endpoint,b):
        nonlocal active
        if endpoint=="status":
            # Avoid inspecting a document while another browser action navigates it.
            state=await manager.status() if not lock.locked() else dict(browserRunning=True,trmState="processing",connected=False)
            return dict(**state,credentialsSaved=vault.saved(),postingEnabled=posting_enabled,busy=lock.locked(),currentPreview=active["id"] if active else None)
        if endpoint=="attempts":
            return {"attempts":read_ledger(ledger)}
        if endpoint=="validate":
            r=parse_request(b)
            return {k:r[k] for k in ("sourceTotal","bankTotal","target","folders")}
        if endpoint=="offline-example":
            r=parse_request(dict(supplier="EXAMPLE",reference="Example payment",date="2026-12-19",currency="GBP",bankDebit="100.00",charges="0",bankDescription="Example only",paymentPaste="FOLDER\tTOTAL COST\n123456\t100.00"))
            p=preview(r,dict(supplier="EXAMPLE",branch="",signature="offline-example",rows=[dict(id="A",folder="123456",amount=4000,service="Transport"),dict(id="B",folder="123456",amount=6000,service="Transport"),dict(id="C",folder="123456",amount=8000,service="Other")]))
            return dict(offline=True,**public_preview(p))
        if endpoint=="connect":
            active=None
            return await manager.start()
        if endpoint=="close-browser":
            active=None
            await manager.close()
            return {"closed":True}
        if endpoint=="credentials/save":
            return await asyncio.to_thread(vault.save,b)
        if endpoint=="credentials/delete":
            if b.get("confirm")!="DELETE": raise ApiError("Explicit deletion confirmation required.")
            return vault.delete()
        if endpoint=="credentials/login":
            active=None
            c=await asyncio.to_thread(vault.unlock,b.get("passphrase"))
            try: return await manager.login(c["username"],c["password"])
            except Exception: raise ApiError("Saved-credential login could not complete. Check the visible TRM window.") from None
        if endpoint=="scan":
            active=None
            r=parse_request(b)
            p=preview(r,await manager.scan(r,"fetch" if b.get("mode")=="fetch" else "current"))
            active=dict(id=str(uuid.uuid4()),time=time.monotonic(),request=r,preview=p,prepared=False)
            return dict(previewId=active["id"],**public_preview(p))
        if endpoint=="prepare":
            job=current(b.get("previewId"))
            if not job["preview"]["exact"]: raise ApiError("Every folder needs a unique exact match.")
            job["prepared"]=False
            r=job["request"]
            fresh=preview(r,await manager.scan(r,"current"))
            if not fresh["exact"] or fresh["fingerprint"]!=job["preview"]["fingerprint"]:
                active=None
                raise ApiError("TRM data changed. Rescan before preparing.",409)
            result=await manager.prepare(r,fresh)
            verify_result(r,fresh,result)
            job["prepared"]=True
            return dict(prepared=True,previewId=job["id"],**result)
        if endpoint=="create":
            if not posting_enabled: raise ApiError("Actual posting disabled for local testing.",403)
            job=current(b.get("previewId"))
            if not job["prepared"]: raise ApiError("Prepare and inspect actual TRM page first.")
            r,p=job["request"],job["preview"]
            if b.get("confirmReference")!=r["reference"] or b.get("confirmTotal")!=fmt(p["total"]): raise ApiError("Reference or exact total confirmation does not match.")
            verify_result(r,p,await manager.verify())
            key=json.dumps([r["supplier"].upper(),r["reference"].upper()])
            history=read_ledger(ledger)
            if any(x.get("key")==key for x in history): raise ApiError("Previous attempt exists. Verify TRM; do not repeat an uncertain attempt.",409)
            entry=dict(key=key,id=job["id"],time=datetime.now(timezone.utc).isoformat(),supplier=r["supplier"],reference=r["reference"],total=p["total"],status="intent_recorded")
            history.append(entry)
            atomic_write(ledger,history)
            active=None
            try:
                result=await manager.create()
                entry.update(status="created" if result.get("status")=="created" and result.get("invoice") else "unknown",invoice=result.get("invoice"),message=result.get("message",""))
            except Exception:
                entry.update(status="unknown",invoice=None,message="Uncertain posting outcome. Verify TRM; do not retry.")
            try: atomic_write(ledger,history)
            except Exception: raise ApiError("Attempt recorded but result not saved. Verify TRM and do not retry.",500) from None
            return {k:entry[k] for k in ("status","invoice","message")}
        raise ApiError("Endpoint not found.",404)

    @app.api_route("/api/{endpoint:path}",methods=["GET","POST"])
    async def api(endpoint:str,req:Request):
        try:
            allowed_get={"status","attempts"}
            allowed_post={"validate","offline-example","connect","close-browser","credentials/save","credentials/delete","credentials/login","scan","prepare","create"}
            if not (req.method=="GET" and endpoint in allowed_get or req.method=="POST" and endpoint in allowed_post):
                return respond("Endpoint not found.",404)
            b=await json_body(req) if req.method=="POST" else {}
            if endpoint in allowed_get or endpoint in {"validate","offline-example"}:
                output=await dispatch(endpoint,b)
            else:
                if lock.locked(): raise ApiError("Another browser operation is running. Try shortly.",409)
                async with lock:
                    output=await dispatch(endpoint,b)
            return JSONResponse(dict(ok=True,**output))
        except ApiError as e: return respond(e,e.status)
        except (ValueError,TypeError,KeyError) as e: return respond(e,400)
        except Exception:
            # Avoid exposing server paths, browser internals, or credentials in error traces.
            return respond("Backend operation failed. Inspect the visible browser and retry only non-posting actions.",500)
    return app

def main():
    import uvicorn
    port=int(os.getenv("PORT","8787"))
    if not 1024<=port<=65535: raise ValueError("PORT must be between 1024 and 65535.")
    enabled=os.getenv("TRM_ENABLE_POSTING","").lower()=="true"
    print(f"TRM Python backend running: http://127.0.0.1:{port}\nPosting: {'ENABLED' if enabled else 'disabled (test mode)'}")
    uvicorn.run(create_app(port=port,posting_enabled=enabled),host="127.0.0.1",port=port,access_log=False)

if __name__=="__main__": main()
