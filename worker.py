"""Run on a GitHub-hosted runner. No local web server or persistent cookies."""
import asyncio
import os
import sys
import tempfile
import uuid
from invoice_matcher import parse_request, preview, public_preview, fmt, MAX_AMOUNT
from trm_browser import BrowserManager
from queue_client import Queue
from closing_scan import run_closing_scan

def minor(v, positive=False, allow_negative=False):

    if (
        type(v) is not int
        or abs(v) > MAX_AMOUNT
        or (not allow_negative and v < 0)
        or (positive and v == 0)
    ):

        raise ValueError(
            "Invalid SPMS amount in minor units."
        )

    return fmt(v)

def parse_spms(payload):

    if (
        not isinstance(payload, dict)
        or payload.get("source") != "SPMS"
        or payload.get("version") != 1
    ):

        raise ValueError(
            "Unsupported SPMS request."
        )

    uuid.UUID(payload["paymentId"])

    lines = payload.get("lines")

    if (
        not isinstance(lines, list)
        or not 1 <= len(lines) <= 1000
    ):

        raise ValueError(
            "Invalid SPMS folder rows."
        )

    req = dict(

        payload,

        bankDebit=minor(
            payload["bankDebit"],
            True
        ),

        charges=minor(
            payload["charges"]
        ),

        reviewRepeatedRows=True,

        lines=[

            dict(

                x,

                amount=minor(

                    x["amount"],

                    True,

                    allow_negative=True

                )

            )

            for x in lines

        ]

    )

    req.pop("paymentPaste", None)

    r = parse_request(req)

    minor(
        payload["requestedAmount"],
        True
    )

    if r["sourceTotal"] != payload["requestedAmount"]:

        raise ValueError(
            "SPMS amount does not equal the folder sum."
        )

    return r

def safe_message(error,env):
    s=" ".join(str(error).split())
    for k in ("TRM_USERNAME","TRM_PASSWORD","SPMS_EMAIL","SPMS_PASSWORD","SUPABASE_PUBLISHABLE_KEY"):
        v=env.get(k)
        if v: s=s.replace(v,"[redacted]")
    return s[:500]

# Only explicitly authored login errors may be printed. Never print raw Playwright
# exceptions, page content, URLs, cookies, credentials, or request headers.
_LOGIN_DIAGNOSTICS = frozenset({
    "TRM credentials not configured.",
    "TRM purchase order was not recognized. Login still needs verification.",
    "Could not launch browser. Run python -m playwright install chromium and close other processes using the profile.",
    "TRM page could not load. Check internet and TRM availability, then check TRM availability.",
    "Open the TRM login page.",
    "TRM login page not verified.",
    "TRM login form not recognized. Manual authentication is required.",
    "TRM form destination or username field not verified. Manual authentication is required.",
    "Sign-in button not uniquely recognized. Manual authentication is required.",
    "Automatic sign-in could not complete. Inspect the TRM sign-in requirements.",
    "TRM still shows login. Complete any verification or sign in manually.",
    "Unexpected sign-in destination. Inspect the visible browser.",
})

_LOGIN_STATES = frozenset({"browser_closed", "no_trm_tab", "purchase_ready", "purchase_loading_or_unrecognized", "login_required", "trm_other_page"})

def login_failure_detail(error):
    if isinstance(error, ValueError) and str(error) in _LOGIN_DIAGNOSTICS:
        return str(error)
    return "Unexpected login/browser error; raw diagnostic withheld for credential safety."

def result_preview(p):
    return dict(public_preview(p),fingerprint=p["fingerprint"],engine="python-v1")

async def process(queue,job,browser,enabled,env):
    intent=False
    try:
        r=parse_spms(job["request"])
        p=preview(r,await browser.scan(r,"fetch"))
        if job["phase"]=="scan":
            status="awaiting_approval" if p["exact"] else "needs_review"
            await queue.finish(job,status,"Exact matches verified. Review the combinations in SPMS." if p["exact"] else "At least one folder has no unique exact match.",result_preview(p))
            return status
        if job["phase"]!="post" or not enabled: raise ValueError("Live posting is disabled.")
        approved=job.get("preview") or {}
        if approved.get("engine")!="python-v1" or not p["exact"] or not approved.get("exact") or approved.get("fingerprint")!=p["fingerprint"] or approved.get("total")!=p["total"]:
            raise ValueError("Approved purchase list changed. Review again; posting blocked.")
        x=await browser.prepare(r,p)
        if x.get("total")!=p["total"] or x.get("reference")!=r["reference"] or x.get("date")!=r["date"]: raise ValueError("Prepared TRM invoice differs from approval.")
        x=await browser.verify()
        if x.get("total")!=p["total"] or x.get("reference")!=r["reference"] or x.get("date")!=r["date"]: raise ValueError("Prepared TRM invoice changed.")
        if not (await queue.begin(job)).get("ok"): raise ValueError("Posting intent not recorded.")
        intent=True
        result=await browser.create()
        if result.get("status")=="created" and result.get("invoice"):
            await queue.finish(job,"created","TRM acknowledged creation with an invoice number.",None,result["invoice"])
            return "created"
        await queue.finish(job,"unknown","Posting outcome unverified. Inspect TRM; do not retry.")
        return "unknown"
    except Exception as e:
        status="unknown" if intent else "needs_review" if job.get("phase")=="post" else "failed"
        try: await queue.finish(job,status,"Posting result uncertain. Inspect TRM; never retry automatically." if intent else safe_message(e,env))
        except Exception: print("Final status not recorded. Queue lease recovery will mark the outcome.",file=sys.stderr)
        return status

async def main():
    env=dict(os.environ)
    mode=env.get("TRM_MODE","process")
    if mode not in ("health","process"): raise ValueError("Unsupported worker mode.")
    q=Queue(env)
    # Load credentials before claiming any job. Never export them as environment variables.
    settings=await q.settings(credentials=True)
    enabled=settings["posting_enabled"]
    env.update(TRM_USERNAME=settings["trm_username"], TRM_PASSWORD=settings["trm_password"])
    print("Worker settings and TRM Vault entries loaded. Posting enabled:", enabled)
    await q.heartbeat("polling",enabled)
    job=await q.claim(enabled) if mode=="process" else None
    if mode=="process" and not job:
        await q.heartbeat("processing",enabled)
        try:
            await run_closing_scan(q,env,enabled)
        finally:
            await q.heartbeat("idle",enabled)
        return
    with tempfile.TemporaryDirectory(prefix="trm-worker-") as work:
        b=BrowserManager(work,headless=True)
        try:
            try:
                user,password=env.get("TRM_USERNAME"),env.get("TRM_PASSWORD")
                if not user or not password: raise ValueError("TRM credentials not configured.")
                print("Supabase worker heartbeat accepted. Starting TRM login check.", flush=True)
                status=await b.login(user,password)
                if not status.get("connected"):
                    state=status.get("trmState")
                    print("TRM browser state:", state if isinstance(state,str) and state in _LOGIN_STATES else "unknown", flush=True)
                    raise ValueError("TRM purchase order was not recognized. Login still needs verification.")
            except Exception as e:
                detail=login_failure_detail(e)
                print("TRM login diagnostic:", detail, file=sys.stderr, flush=True)
                await q.heartbeat("login_failed",enabled)
                if job: await q.finish(job,"needs_review" if job["phase"]=="post" else "failed",detail)
                raise RuntimeError("TRM connection failed: " + detail) from None
            await q.heartbeat("authenticated",enabled)
            print("TRM purchase-order connection verified.")
            # Drain several queued requests. A separate run can handle any remainder.
            if mode=="process":
                for i in range(4):
                    if not job: break
                    await q.heartbeat("processing",enabled)
                    status=await process(q,job,b,enabled,env)
                    print("Invoice job result:",status)
                    # Never proceed to another posting after an uncertain attempt.
                    if status=="unknown": break
                    job=await q.claim(enabled) if i<3 else None
            await q.heartbeat("idle",enabled)
        finally:
            await b.close()

if __name__=="__main__":
    try: asyncio.run(main())
    except Exception as e:
        if isinstance(e,(RuntimeError,ValueError)) and str(e).startswith(("SPMS ","Queue RPC ","TRM connection failed:","Configure ","Set Actions ","Invalid backend settings","TRM credentials are missing")):
            print(safe_message(e,os.environ),file=sys.stderr)
        else:
            print("Worker failed. Sensitive browser details withheld.",file=sys.stderr)
        sys.exit(1)
