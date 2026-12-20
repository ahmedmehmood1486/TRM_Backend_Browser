"""Async Playwright controller for a dedicated, persistent TRM browser."""
import asyncio
import os
import re
from pathlib import Path
from urllib.parse import urlparse

PURCHASE_URL="https://travelresourcemanager.com/purchase-order"
SCRIPTS=Path(__file__).parent/"browser_scripts"

def classify(url):
    try:
        u=urlparse(url)
        if u.scheme!="https" or u.hostname not in {"travelresourcemanager.com","www.travelresourcemanager.com"} or u.username or u.password or u.port is not None:
            return "other"
        path=u.path.rstrip("/").lower()
        if path=="/purchase-order": return "purchase"
        if re.search(r"(?:^|/)(login|sign-in|signin)(?:/|$)",path): return "login"
        return "trm"
    except ValueError:
        return "other"

def login_response_category(visible_text):
    """Return only a fixed diagnostic label; never return the page's text."""
    t=" ".join(visible_text.lower().split())
    if re.search(r"\b(?:invalid|incorrect|wrong|bad)\s+(?:login|credentials|username|user name|password)|\b(?:username|user name|password|credentials|login)\b.{0,35}\b(?:invalid|incorrect|wrong|not recognized)\b|\b(?:login|sign[ -]?in)\s+failed\b", t):
        return "credentials_rejected_or_login_failed"
    if re.search(r"\b(?:account\b.{0,30}\b(?:locked|disabled|suspended)|too many (?:login |sign[ -]?in )?attempts|access denied|automated access (?:is )?(?:blocked|denied))\b", t):
        return "account_or_access_restriction"
    if re.search(r"\b(?:enter|provide|type)\b.{0,40}\b(?:verification|security|authentication|one[ -]time) code\b|\b(?:enter|provide|type)\b.{0,30}\botp\b|\b(?:verify|confirm) (?:that )?you are (?:a )?human\b|\b(?:complete|solve) (?:the |this )?captcha\b|\btwo[ -]factor authentication required\b|\bverification required\b", t):
        return "additional_authentication_or_human_verification_required"
    return None

def invoice_evidence(before, after):
    if before==after: return None
    m=re.search(r"trade invoice\s+(?:created|generated)\s+successfully[^\r\n]{0,100}(?:\r?\n|\s)+(?:trade\s+)?invoice\s*(?:number|no\.?|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9/-]{2,80})",after,re.I)
    return m.group(1) if m and m.group(0) not in before else None

class BrowserManager:
    def __init__(self,directory,headless=True):
        self.profile=Path(directory)/"browser-profile"
        self.headless=headless
        self.pw=None
        self.context=None
        self.page=None

    def _on_close(self,context):
        if self.context is context:
            self.context=None
            self.page=None

    async def active_page(self):
        if not self.context: return None
        pages=[p for p in self.context.pages if not p.is_closed()]
        if self.page in pages and classify(self.page.url)=="purchase": return self.page
        self.page=next((p for kind in ("purchase","login","trm") for p in pages if classify(p.url)==kind),None)
        return self.page

    async def kind(self,p):
        k=classify(p.url)
        if k!="other":
            try:
                if await p.locator('input[type="password"]:visible').first.is_visible():
                    return "login"
            except Exception:
                pass
        return k

    async def status(self):
        p=await self.active_page()
        if not self.context: return dict(browserRunning=False,trmState="browser_closed",connected=False)
        if not p: return dict(browserRunning=True,trmState="no_trm_tab",connected=False)
        k=await self.kind(p)
        if k=="purchase":
            try: ready=await p.get_by_role("button",name=re.compile(r"^Fetch Purchases$",re.I)).first.is_visible()
            except Exception: ready=False
            return dict(browserRunning=True,trmState="purchase_ready" if ready else "purchase_loading_or_unrecognized",connected=ready)
        return dict(browserRunning=True,trmState={"login":"login_required","trm":"trm_other_page"}.get(k,"no_trm_tab"),connected=False)

    async def start(self):
        if not self.context:
            try:
                from playwright.async_api import async_playwright
                if not self.pw: self.pw=await async_playwright().start()
                self.profile.mkdir(parents=True,exist_ok=True)
                options=dict(headless=self.headless,accept_downloads=False)
                if not self.headless: options["no_viewport"]=True
                if os.getenv("TRM_BROWSER_CHANNEL")=="chrome": options["channel"]="chrome"
                ctx=await self.pw.chromium.launch_persistent_context(str(self.profile),**options)
                self.context=ctx
                ctx.on("close",lambda _:self._on_close(ctx))
            except Exception:
                raise ValueError("Could not launch browser. Run python -m playwright install chromium and close other processes using the profile.") from None
        p=await self.active_page() or next(iter(self.context.pages),None) or await self.context.new_page()
        self.page=p
        if await self.kind(p) not in {"purchase","login"}:
            try: await p.goto(PURCHASE_URL,wait_until="domcontentloaded",timeout=45000)
            except Exception: raise ValueError("TRM page could not load. Check internet and TRM availability, then check TRM availability.") from None
        await p.bring_to_front()
        return await self.status()

    async def login_outcome(self,p,timeout=25):
        """Wait for the existing sign-in submission; never submit again."""
        loop=asyncio.get_running_loop()
        deadline=loop.time()+timeout
        while True:
            if p.is_closed():
                p=await self.active_page()
                if not p: raise ValueError("Open the TRM login page.")
            k=await self.kind(p)
            if k=="other":
                raise ValueError("Unexpected sign-in destination. Inspect the visible browser.")
            if k!="login":
                self.page=p
                return p,k
            try:
                # Read only to categorize the visible response. Never log its text.
                visible_text=await p.locator("body").inner_text(timeout=1000)
                category=login_response_category(visible_text)
            except Exception:
                category=None
            if category is not None:
                print("TRM sign-in response category:",category,flush=True)
                raise ValueError("TRM still shows login. Complete any verification or sign in manually.")
            if loop.time()>=deadline:
                print("TRM sign-in response category: login_not_completed_within_25_seconds",flush=True)
                raise ValueError("TRM still shows login. Complete any verification or sign in manually.")
            await asyncio.sleep(min(1,max(0,deadline-loop.time())))

    async def wait_purchase_ready(self,timeout=15):
        loop=asyncio.get_running_loop()
        deadline=loop.time()+timeout
        while True:
            result=await self.status()
            if result.get("connected") or result.get("trmState")=="login_required" or loop.time()>=deadline:
                return result
            await asyncio.sleep(min(1,max(0,deadline-loop.time())))

    async def login(self,username,password):
        await self.start()
        p=await self.active_page()
        if not p: raise ValueError("Open the TRM login page.")
        k=await self.kind(p)
        if k=="purchase": return await self.wait_purchase_ready()
        if k!="login" or classify(p.url)=="other": raise ValueError("TRM login page not verified.")
        pw=p.locator('input[type="password"]:visible')
        if await pw.count()!=1: raise ValueError("TRM login form not recognized. Manual authentication is required.")
        valid=await pw.evaluate("""el=>{
          const f=el.form||el.closest('form'); if(!f)return false;
          const u=new URL(f.getAttribute('action')||location.href,location.href);
          if(u.origin!==location.origin||u.protocol!=='https:')return false;
          const a=[...f.querySelectorAll('input')].filter(e=>e.getClientRects().length&&!e.disabled&&!e.readOnly&&['text','email','tel'].includes(e.type));
          const b=a.filter(e=>/username|user.?name|email|login.?id/i.test([e.name,e.id,e.placeholder,e.autocomplete].join(' ')));
          const field=b.length===1?b[0]:b.length===0&&a.length===1?a[0]:null;
          if(!field)return false;field.setAttribute('data-trm-local-username','1');return true
        }""")
        if not valid: raise ValueError("TRM form destination or username field not verified. Manual authentication is required.")
        submit=p.get_by_role("button",name=re.compile(r"^(sign in|log in|login)$",re.I))
        if await submit.count()!=1: raise ValueError("Sign-in button not uniquely recognized. Manual authentication is required.")
        try:
            if classify(p.url)=="other": raise ValueError()
            await p.locator('[data-trm-local-username="1"]').fill(username)
            await pw.fill(password)
            if classify(p.url)=="other": raise ValueError()
            await submit.click(timeout=10000)
        except Exception:
            # Do not expose Playwright logs containing credential field values.
            raise ValueError("Automatic sign-in could not complete. Inspect the TRM sign-in requirements.") from None
        p,k=await self.login_outcome(p)
        if k!="purchase":
            try: await p.goto(PURCHASE_URL,wait_until="domcontentloaded",timeout=45000)
            except Exception: raise ValueError("TRM page could not load. Check internet and TRM availability, then check TRM availability.") from None
        return await self.wait_purchase_ready()

    async def purchase_page(self):
        p=await self.active_page()
        if not p or await self.kind(p)!="purchase": raise ValueError("Connect, sign in, and open the TRM Purchase Order page.")
        return p

    async def attach(self,p):
        if classify(p.url)!="purchase": raise ValueError("Not on the purchase-order page.")
        for name in ("engine.js","trm-connection.js","dom-adapter.js"):
            await p.evaluate((SCRIPTS/name).read_text(encoding="utf-8"))
        if not await p.evaluate("()=>!!globalThis.TRMWorkerAdapter"): raise ValueError("TRM page adapter not ready.")

    async def scan(self,r,mode):
        p=await self.purchase_page()
        args={k:r[k] for k in ("supplier","branch")}
        if mode=="fetch":
            await p.goto(PURCHASE_URL,wait_until="domcontentloaded",timeout=45000)
            await self.attach(p)
            try:
                await p.evaluate("({supplier,branch})=>TRMWorkerAdapter.fetch(supplier,branch)",args)
            except Exception as e:
                if not re.search(r"context was destroyed|navigation",str(e),re.I):
                    messages = (
                        "Empty supplier.", "Supplier form missing or ambiguous.",
                        "Unexpected purchase filter form.", "Branch selector not recognized.",
                        "Multiple Fetch Purchases buttons.", "Fetch Purchases button unavailable.",
                        "Selected supplier changed.", "Selected branch changed.",
                        "Unexpected fetch button destination.", "Purchase table already present before fetch.",
                    ) + tuple(label + suffix for label in ("Supplier","Branch") for suffix in (
                        " has duplicate exact matches.", " has an invalid or duplicate ID.",
                        " exact option unavailable or disabled."))
                    detail=next((x for x in messages if x in str(e)), "Check the TRM purchase form controls.")
                    raise ValueError("TRM fetch stopped. "+detail) from None
        last="TRM table unavailable."
        previous=None
        for attempt in range(25 if mode=="fetch" else 1):
            if attempt:
                await asyncio.sleep(1)
            try:
                await p.wait_for_load_state("domcontentloaded",timeout=5000)
                await self.attach(p)
                current=await p.evaluate("({supplier,branch})=>TRMWorkerAdapter.snapshot(supplier,branch)",args)
                if mode!="fetch" or (current.get("signature") and current==previous):
                    return current
                previous=current
                last="Purchase rows still changing."
            except Exception as e:
                previous=None
                reasons=("TRM appears to paginate results","TRM supplier could not be verified",
                         "The selected supplier differs from the fetched purchase list",
                         "TRM branch does not match","TRM contains an unreadable amount",
                         "Purchase rows not found","No visible selectable closings found",
                         "Clear the Highlight Folder filter","TRM has hidden selected closing records")
                last=next((x+"." for x in reasons if x in str(e)),"Purchase page or controls unavailable.")
        raise ValueError("TRM table not verified. "+last)

    async def prepare(self,r,pv):
        p=await self.purchase_page()
        await self.attach(p)
        data={k:r[k] for k in ("supplier","branch","date","reference")}
        data.update({k:pv[k] for k in ("ids","total","signature")})
        return await p.evaluate("data=>TRMWorkerAdapter.prepare(data)",data)

    async def verify(self):
        p=await self.purchase_page()
        return await p.evaluate("()=>TRMWorkerAdapter.verify()")

    async def create(self):
        p=await self.purchase_page()
        before=await p.locator("body").inner_text()
        dialog_seen=False
        async def dialog(d):
            nonlocal dialog_seen
            dialog_seen=True
            await d.dismiss()
        p.on("dialog",dialog)
        try:
            try: await p.evaluate("()=>TRMWorkerAdapter.clickCreate()")
            except Exception: pass
            for _ in range(10):
                await asyncio.sleep(1)
                if dialog_seen or classify(p.url)=="other" or p.is_closed(): break
                try: body=await p.locator("body").inner_text(timeout=2000)
                except Exception: continue
                evidence=invoice_evidence(before,body)
                if evidence: return {"status":"created","invoice":evidence}
            return {"status":"unknown","message":"No verified invoice number detected. Inspect TRM. Do not retry an uncertain attempt."}
        finally:
            p.remove_listener("dialog",dialog)

    async def close(self):
        try:
            if self.context: await self.context.close()
        finally:
            self.context=None
            self.page=None
            if self.pw:
                await self.pw.stop()
                self.pw=None
