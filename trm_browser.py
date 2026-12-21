"""Async Playwright controller for a dedicated, persistent TRM browser."""
import asyncio
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from invoice_matcher import money, norm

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

# Only accept explicitly labelled numbers next to a new success message.
_SUCCESS = re.compile(
    r"\b(?:(?:trade\s+)?invoice\s+(?:(?:has been|was|is)\s+)?"
    r"(?:successfully\s+(?:created|generated|saved)|(?:generated|created|saved)\s+successfully)"
    r"|successfully\s+(?:created|generated|saved)\s+(?:the\s+)?(?:trade\s+)?invoice)\b", re.I)
_LABEL = re.compile(
    r"\b(?:trade\s+)?(?:doc(?:ument)?\.?|invoice)\s*(?:number|no\.?|#)\s*[:#-]?\s*"
    r"([A-Z0-9][A-Z0-9/-]{0,79})(?![A-Z0-9/-])", re.I)
_FAILURE = re.compile(r"(?:invoice.{0,35}(?:failed|not created|not generated)|failed to (?:create|generate)|duplicate invoice|validation error|could not create)",re.I)

def _valid_number(value):
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9/-]{0,79}",value)
                and re.search(r"[0-9]",value))

def _receipt(before, text):
    if not text or _FAILURE.search(text) or not _SUCCESS.search(text):
        return False, set()
    if _SUCCESS.search(before):
        return False, set()
    numbers = set()
    for found in _SUCCESS.finditer(text):
        nearby = text[found.end():found.end()+140]
        for number in _LABEL.findall(nearby):
            if _valid_number(number):
                numbers.add(number)
    return True, numbers

def invoice_evidence(before,after):
    _, values = _receipt(before,after)
    return next(iter(values)) if len(values)==1 else None

def _json_creation(data, checked):
    if not isinstance(data,dict):
        return False, set()
    msg = str(data.get("message") or "")
    if data.get("success") is False or data.get("error") or _FAILURE.search(msg):
        raise ValueError("Rejected TRM response")
    ok, numbers = _receipt("",msg)
    positive = ok or data.get("success") is True or data.get("status") == "success"
    if not positive:
        return False, set()
    for item in (data, data.get("data"), data.get("invoice")):
        if not isinstance(item,dict):
            continue
        for key, value in item.items():
            field = key.lower().replace("_","")
            if field in ("reference","invoicereference") and norm(value)!=norm(checked["reference"]):
                raise ValueError("Reference mismatch")
            if field in ("invoiceamount","fullamount") and money(str(value))!=checked["total"]:
                raise ValueError("Amount mismatch")
            if field in ("invoiceno","invoicenumber","documentno","documentnumber","docno","docnumber","tradeinvoiceno","tradeinvoicenumber"):
                number = str(value).strip()
                if not _valid_number(number):
                    raise ValueError("Bad document field")
                numbers.add(number)
    return ok or bool(numbers), numbers

def _matches_post(req, checked):
    # Do not log request contents, headers, page text or credentials.
    raw = req.post_data or ""
    ref = norm(checked["reference"])
    if not ref:
        return False
    try:
        fields = json.loads(raw)
    except ValueError:
        fields = None
    if isinstance(fields,dict):
        return any(norm(v)==ref for v in fields.values() if isinstance(v,str))
    if "Content-Disposition: form-data" in raw:
        return any(norm(line)==ref for line in raw.splitlines())
    return any(norm(v)==ref for values in parse_qs(raw).values() for v in values)

# Read-only document lookup. The supplier balance in the option label is
# unrelated to the new invoice amount. Never fill or submit payment fields.
_DOCUMENTS = r"""() => {
 const visible = e => e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
 const clean = s => s.trim().replace(/\s+/g,' ').toUpperCase().replace(/\.$/,'');
 const selects = [...document.querySelectorAll('select[name="supplier_id"],select#supplierList,select#suplierList')];
 if(selects.length !== 1 || selects[0].selectedOptions.length !== 1 ||
    document.querySelector('input[type=password],.pagination,.dataTables_paginate,.dt-paging,[aria-busy=true]') ||
    new URL(location.href).searchParams.has('page')) return null;
 const option = selects[0].selectedOptions[0];
 const headers = ['DOCUMENT NO','INVOICE AMOUNT','PAID AMOUNT','BALANCE','AMOUNT TO PAY'];
 const matches = [...document.querySelectorAll('table')].filter(visible).flatMap(t =>
   [...t.rows].filter(r => r.cells.length === 5 &&
      headers.every((h,i) => clean(r.cells[i].innerText) === h)));
 if(matches.length !== 1 || !visible(matches[0])) return null;
 const header = matches[0], table = header.closest('table');
 const rows = [...table.rows].slice(header.rowIndex+1);
 if(!rows.length || rows.some(r=>!visible(r))) return null;
 const empty = rows.length===1 && rows[0].cells.length===1 &&
    /^NO (?:TRADE )?(?:INVOICES|RECORDS|DATA)(?: FOUND| AVAILABLE)?$/.test(clean(rows[0].innerText));
 if(!empty && rows.some(r=>r.cells.length!==5 || [...r.cells].some(c=>!visible(c)))) return null;
 return {id:option.value, label:option.textContent, empty,
         rows:empty ? [] : rows.map(r=>[...r.cells].slice(0,4).map(c=>c.innerText.trim()))};
}"""

def _supplier_id(url):
    values = parse_qs(urlparse(url).query, keep_blank_values=True).get("supplier_id", [])
    if len(values) != 1 or not re.fullmatch(r"[1-9][0-9]*", values[0]):
        raise ValueError("Supplier ID unavailable")
    return values[0]

def _documents(raw, supplier_id, supplier):
    if not raw or raw["id"] != supplier_id:
        raise ValueError("Supplier ID mismatch")
    label = re.sub(r"\s*-\s*\(\s*-?[0-9,]+(?:\.\d{1,2})?\s*\)\s*$", "", raw["label"])
    if norm(label) != norm(supplier) or not norm(supplier):
        raise ValueError("Supplier name mismatch")
    if not raw["rows"] and raw.get("empty") is not True:
        raise ValueError("Incomplete invoice list")
    docs = {}
    for number, amount, paid, balance in raw["rows"]:
        if not _valid_number(number) or number in docs:
            raise ValueError("Invalid or duplicate document")
        if any(not re.fullmatch(r"(?:GBP\s*|£\s*)?-?[0-9,]+(?:\.[0-9]{1,2})?", s)
               for s in (amount, paid, balance)):
            raise ValueError("Invalid GBP row")
        docs[number] = tuple(money(v, allow_negative=True) for v in (amount, paid, balance))
    return docs

def _new_document(old, current, total):
    if old == current:
        return None
    added = current.keys() - old.keys()
    if len(added) != 1 or not old.items() <= current.items():
        raise ValueError("Other invoice activity detected")
    number = next(iter(added))
    if total <= 0 or current[number] != (total, 0, total):
        raise ValueError("New invoice does not match")
    return number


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

    async def _read_documents(self, origin, sid, supplier):
        tab = await self.context.new_page()
        try:
            async def read_only(route):
                req = route.request
                if req.method != "GET" or not req.url.startswith(origin + "/"):
                    await route.abort()
                else:
                    await route.continue_()
            await tab.route("**/*", read_only)
            url = origin + "/pay-invoice?supplier_id=" + sid
            response = await tab.goto(url, wait_until="domcontentloaded", timeout=10000)
            if not response or response.status != 200 or tab.url != url:
                raise ValueError("Unexpected invoice list response")
            raw = None
            for _ in range(6):
                raw = await tab.evaluate(_DOCUMENTS)
                if raw:
                    break
                await asyncio.sleep(0.35)
            if tab.url != url:
                raise ValueError("Invoice list changed")
            return _documents(raw, sid, supplier)
        finally:
            await tab.close()

    async def prepare(self,r,pv):
        self._plan = None
        p=await self.purchase_page()
        await self.attach(p)
        data={k:r[k] for k in ("supplier","branch","date","reference")}
        data.update({k:pv[k] for k in ("ids","total","signature")})
        checked = await p.evaluate("data=>TRMWorkerAdapter.prepare(data)",data)
        origin = "https://" + urlparse(p.url).netloc
        baseline = None
        try:
            sid = _supplier_id(p.url)
            old = await self._read_documents(origin, sid, r["supplier"])
            baseline = (sid, r["supplier"], old)
            print("TRM document baseline captured (v3)",flush=True)
        except Exception:
            print("TRM document list unavailable. Only an explicit creation receipt can confirm this job.",flush=True)
        self._plan = (p, origin, checked, baseline)
        return checked

    async def verify(self):
        p=await self.purchase_page()
        return await p.evaluate("()=>TRMWorkerAdapter.verify()")

    async def create(self):
        def stop(reason):
            print("TRM document check stopped - " + reason, flush=True)
            return {"status":"unknown","message":"Inspect TRM. Do not retry an uncertain attempt."}
        plan = getattr(self, "_plan", None)
        self._plan = None
        if not plan:
            return stop("no prepared selection")
        p, origin, checked, baseline = plan
        if p is not await self.purchase_page() or not p.url.startswith(origin+"/"):
            return stop("purchase page changed")
        if baseline and _supplier_id(p.url) != baseline[0]:
            return stop("supplier changed")
        before=await p.locator("body").inner_text()
        dialog_seen = marker = False
        responses = []
        def console_event(message):
            nonlocal marker
            if message.text == "SPMS_TRM_VERIFIED_CONFIRM_V3":
                marker = True
        async def dialog(d):
            nonlocal dialog_seen
            dialog_seen=True
            await d.dismiss()
        def posting_response(response):
            try:
                req=response.request
                if (req.method=="POST" and response.url.startswith(origin+"/")
                        and req.frame==p.main_frame and _matches_post(req,checked)):
                    responses.append(response)
            except Exception:
                pass
        events = {"dialog":dialog,"console":console_event,"response":posting_response}
        for name,handler in events.items():
            p.on(name,handler)
        try:
            try:
                confirmed=await p.evaluate("()=>TRMWorkerAdapter.clickCreate()")
            except Exception:
                # A redirect can destroy the page's JS context after the click.
                # A marker alone never counts as a receipt. Never repeat the click.
                confirmed=None
            if confirmed is not None and confirmed != checked:
                return stop("confirmation fields changed")
            numbers=set()
            success=False
            candidate=None
            handled=0
            for attempt in range(10):
                await asyncio.sleep(1)
                if dialog_seen or p.is_closed() or not p.url.startswith(origin+"/") or classify(p.url)=="login":
                    return stop("unexpected browser destination or prompt")
                if len(responses)>1:
                    return stop("multiple matching submissions")
                while handled<len(responses):
                    response=responses[handled]
                    handled+=1
                    if response.status not in (200,201,202,204,302,303):
                        return stop("TRM rejected the submission")
                    if "json" in response.headers.get("content-type","").lower():
                        try:
                            data=await asyncio.wait_for(response.json(),timeout=4)
                            ok, values=_json_creation(data,checked)
                            success |= ok
                            numbers.update(values)
                        except Exception:
                            return stop("conflicting or unreadable TRM response")
                try:
                    body=await p.locator("body").inner_text(timeout=2000)
                except Exception:
                    continue
                if _FAILURE.search(body):
                    return stop("TRM reported an error")
                ok, values=_receipt(before,body)
                success |= ok
                numbers.update(values)
                if len(numbers)>1 or (baseline and numbers.intersection(baseline[2])):
                    return stop("conflicting or pre-existing document")
                clicked = confirmed==checked or (marker and handled==1)
                if not clicked:
                    continue
                if not baseline or attempt not in (0,2,4,6,8,9):
                    continue
                sid,supplier,old=baseline
                try:
                    current=await self._read_documents(origin,sid,supplier)
                except Exception:
                    print("TRM document list temporarily unavailable",flush=True)
                    candidate=None
                    continue
                try:
                    number=_new_document(old,current,checked["total"])
                except ValueError:
                    return stop("ambiguous supplier list or wrong amount")
                if candidate and candidate!=number:
                    return stop("document changed between reads")
                if number and numbers and number not in numbers:
                    return stop("receipt and document list disagree")
                if (number and number==candidate and success and not dialog_seen
                        and len(responses)==handled and handled<=1):
                    print("TRM verified creation and two stable supplier list reads",flush=True)
                    return {"status":"created","invoice":number}
                candidate=number
            if (len(numbers)==1 and success and not dialog_seen and len(responses)==handled
                    and handled<=1 and (confirmed==checked or (marker and handled==1))
                    and (not candidate or candidate in numbers)):
                print("TRM verified explicit creation receipt",flush=True)
                return {"status":"created","invoice":next(iter(numbers))}
            return stop("no unique receipt or verified new document")
        finally:
            for name,handler in events.items():
                p.remove_listener(name,handler)

    async def close(self):
        try:
            if self.context: await self.context.close()
        finally:
            self.context=None
            self.page=None
            if self.pw:
                await self.pw.stop()
                self.pw=None
