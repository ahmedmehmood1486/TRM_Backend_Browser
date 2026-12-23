"""Read-only TRM folder diagnostics. No save/closing/credit-note action."""
import asyncio
import json
import re
import tempfile
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlparse
from uuid import UUID
from trm_browser import BrowserManager

ORIGIN = "https://travelresourcemanager.com"
HOSTS = {"travelresourcemanager.com", "www.travelresourcemanager.com"}
BASES = {"TL": "GBP", "BT": "GBP", "CA": "CAD", "ML": "USD"}
CENT = Decimal("0.01")
SCANNER_VERSION = "closing-scan-v4"

# No field writes, button clicks or form submission. Only inspect the current DOM.
READ_FOLDER = r"""(request) => {
 const clean=v=>String(v??'').replace(/\s+/g,' ').trim();
 const norm=v=>clean(v).toUpperCase();
 const visible=e=>e && e.getClientRects().length &&
    getComputedStyle(e).visibility==='visible' && !e.closest('[hidden]');
 const value=e=>e.tagName==='SELECT' ? clean(e.selectedOptions[0]?.textContent) :
    clean(e.value ?? e.innerText);
 const controls=e=>[...e.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]),select,textarea')].filter(visible);
 const labels=name=>[...document.querySelectorAll('label')].filter(e=>visible(e)&&norm(e.innerText).replace(/\*|:$/g,'').trim()===name);
 function field(name){
   const ls=labels(name); if(ls.length!==1)return null;
   const l=ls[0]; if(visible(l.control))return value(l.control);
   let p=l.parentElement; for(let i=0;i<2&&p;i++,p=p.parentElement){
      const a=controls(p); if(a.length===1)return value(a[0]); if(a.length>1)return null;
   }
   return null;
 }
 // In both tested TRM folders, #seletcedUser holds the selected
 // internal option value, not the human-readable name. Resolve it
 // only against the options in the actual Booked By dropdown.
 // Never persist the raw internal value or invent a salesperson.
 function bookedBy(){
    const a=[...document.querySelectorAll('select#salesAgent[name="f[booked_by]"]')];
    const h=[...document.querySelectorAll('input#seletcedUser')];
    const diag={select_found:a.length===1,hidden_field_found:h.length===1,
      hidden_value_present:h.length===1&&!!clean(h[0].value),
      options_loaded:a.length===1?a[0].options.length:0,
      hidden_option_matches:0,selected_value_present:false,
      selected_matches_hidden:false,status:'unresolved'};
    const done=(name,status)=>({name,diagnostic:{...diag,status}});
    const label=o=>{
      const t=clean(o?.textContent);
      return t&&/[A-Za-z]/.test(t)&&
       !/^(?:please\s+)?(?:select|choose)\b|^(?:none|n\/a|not selected)$/i.test(t)?t:null;
    };
    if(a.length!==1||h.length>1)return done(null,'control_missing_or_ambiguous');
    const e=a[0], hidden=h.length===1?clean(h[0].value):'';
    const selected=e.selectedOptions[0], chosen=clean(e.value), chosenLabel=label(selected);
    diag.selected_value_present=!!chosen;
    diag.selected_matches_hidden=!!hidden&&chosen===hidden;
    const matches=hidden?[...e.options].filter(o=>clean(o.value)===hidden):[];
    diag.hidden_option_matches=matches.length;
    if(matches.length>1)return done(null,'ambiguous_hidden_option');
    if(hidden&&chosen&&chosenLabel&&chosen!==hidden)
      return done(null,'selected_hidden_conflict');
    if(matches.length===1&&label(matches[0]))
      return done(label(matches[0]),'matched_hidden_option');
    if(!hidden&&chosen&&chosenLabel&&!selected.disabled)
      return done(chosenLabel,'selected_option');
    return done(null,hidden?'hidden_option_not_loaded':'selected_option_not_loaded');
 }
 // The balance is a SMALL label, not an input. Only accept a uniquely
 // labelled text pair with no other field labels or numbers attached.
 // If the page layout differs, return null rather than guess a balance.
 function availableBalance(){
    const labels=[...document.querySelectorAll('small.white-transparent')].filter(e=>
      visible(e)&&norm(e.innerText).replace(/:$/,'').trim()==='AVAILABLE BALANCE');
    if(labels.length>1)return null;
    if(labels.length===0)return field('AVAILABLE BALANCE');
    const amount=/^(?:(?:GBP|CAD|USD|£|\$)\s*)?(?:-?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?|\((?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?\))$/i;
    let p=labels[0].parentElement;
    for(let i=0;i<3&&p;i++,p=p.parentElement){
      const m=clean(p.innerText).match(/^Available Balance\s*:?\s+(.+)$/i);
      if(m&&amount.test(m[1]))return m[1];
    }
    return null;
 }
 const folder=field('FOLDER');
 if(folder!==request.folder || [...document.querySelectorAll('input[type=password]')].some(visible))
    return {verified:false};
 const prefixes=new Set();
 for(const l of labels('VENDOR REFERENCE')){
    let p=l.parentElement;
    for(let i=0;i<2&&p;i++,p=p.parentElement)
      for(const e of p.querySelectorAll('.input-group-text,span,button')){
       const t=norm(e.innerText);
       if(visible(e)&&/^(TL|BT|CA|ML)$/.test(t))prefixes.add(t);
      }
 }
 const vendor=field('VENDOR REFERENCE');
 const vm=norm(vendor).match(/^(TL|BT|CA|ML)(?=\s|\d|[-/]|$)/);
 if(vm)prefixes.add(vm[1]);
 const prefix=prefixes.size===1?[...prefixes][0]:null;
 const column=(h,regex)=>h.findIndex(v=>regex.test(v));
 const cellValue=c=>{
    if(!c)return null;
    const a=controls(c);
    return a.length===1?value(a[0]):a.length===0?clean(c.innerText):null;
 };
 const refMatch=(s,section)=>{
    if(!s)return false;
    if(norm(s)===norm(request.invoice))return true;
    // In Others/VISA, accept an explicitly slash-separated reference,
    // never a fuzzy substring of a name or another invoice number.
    return ['others','visa'].includes(section) &&
      clean(s).split(/\s+\/\s+/).some(x=>norm(x)===norm(request.invoice));
 };
 const sections={}, exactSupplier=norm(request.supplier);
 for(const table of [...document.querySelectorAll('table')].filter(visible)){
    const hdr=[...table.querySelectorAll('thead tr')].at(-1);
    if(!hdr)continue;
    const h=[...hdr.cells].map(c=>norm(c.innerText).replace(/\*/g,'').trim());
    const supplier=column(h,/^(?:SUPPLIER|SUPLIER)$/);
    const total=column(h,/^TOTAL$/);
    if(supplier<0||total<0)continue;
    let section=null,reference=-1;
    if(h.includes('TICKET NO')){section='tickets';reference=h.indexOf('TICKET NO');}
    else if(h.includes('HOTEL NAME')&&h.includes('STATUS')){section='hotel';reference=h.indexOf('STATUS');}
    else if(h.includes('VEHICLE TYPE')&&h.includes('STATUS')){section='transport';reference=h.indexOf('STATUS');}
    else if(h.includes('VISA TYPE')&&h.includes('PAX')){section='visa';reference=h.indexOf('PAX');}
    else if(h.includes('DESCRIPTION')&&h.includes('QTY')){section='others';reference=h.indexOf('DESCRIPTION');}
    if(!section)continue;
    if(sections[section]){sections[section].ambiguous=true;continue;}
    const s=sections[section]={locked:0,unlocked:0,matched_locked:[],matched_unlocked:0,matched_supplier_rows:0,matched_reference_rows:0,reference_supplier_names:[],reference_supplier_names_truncated:false,ambiguous:false};
    for(const row of [...table.querySelectorAll('tbody tr')].filter(visible)){
        const cells=[...row.cells];if(cells.length!==h.length){s.ambiguous=true;continue;}
        const sup=cellValue(cells[supplier]);if(!sup)continue;
        const locked=!!row.querySelector('.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]');
        const unlocked=!locked&&!!row.querySelector('button.removeRow,button.bg-danger');
        if(locked)s.locked++;else if(unlocked)s.unlocked++;else{s.ambiguous=true;}
        const supplierMatches=norm(sup)===exactSupplier;
        const referenceMatches=refMatch(cellValue(cells[reference]),section);
        if(supplierMatches)s.matched_supplier_rows++;
        if(referenceMatches){
           s.matched_reference_rows++;
           if(!s.reference_supplier_names.some(n=>norm(n)===norm(sup))){
              if(s.reference_supplier_names.length<12&&sup.length<=250)
                s.reference_supplier_names.push(sup);
              else s.reference_supplier_names_truncated=true;
           }
        }
        if(!supplierMatches||!referenceMatches)continue;
        if(locked){
           const amount=cellValue(cells[total]);
           if(s.matched_locked.length<100)s.matched_locked.push(amount);
           else s.ambiguous=true;
        }else if(unlocked)s.matched_unlocked++;else s.ambiguous=true;
    }
 }
 const agent=bookedBy();
 return {verified:true,prefix,booked_by:agent.name,booked_by_diagnostic:agent.diagnostic,
   available_balance:availableBalance(),
   lead_pax_name:request.commission?field('LEAD PAX'):null,sections};
}"""


def money(value):
    s = str(value if value is not None else "").strip()
    s = re.sub(r"^(?:GBP|CAD|USD|£|\$)\s*", "", s)
    if re.fullmatch(r"\([^()]+\)", s):
        s = "-" + s[1:-1]
    if not re.fullmatch(r"-?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?", s):
        raise ValueError("Unrecognized amount")
    return Decimal(s.replace(",", "")).quantize(CENT)


def norm(value):
    return " ".join(str(value or "").upper().split())


def expected_base(row, base):
    amount = money(row["source_amount"])
    source = row.get("source_currency")
    if not base:
        return None
    if not source or source == base:
        return str(amount)
    if row.get("input_fx_base_currency") != base or not row.get("input_fx_rate"):
        return None
    try:
        rate = Decimal(row["input_fx_rate"])
        if not rate.is_finite() or rate <= 0:
            return None
        converted = (amount/rate).quantize(CENT, rounding=ROUND_HALF_UP)
        supplied = row.get("input_fx_base_amount")
        if abs(converted) >= Decimal("1000000000000"):
            return None
        if supplied is not None and converted != money(supplied):
            return None
        return str(converted)
    except (InvalidOperation, ValueError, TypeError):
        return None


def result_for(row, raw, repeated=False):
    result = {"row_id": row["id"], "status": "needs_review"}
    if not isinstance(raw, dict) or not raw.get("verified"):
        result["message"] = "Folder identity or page structure not verified; no changes made."
        return result
    base = BASES.get(raw.get("prefix"))
    if base:
        result["base_currency"] = base
    for field in ("booked_by", "lead_pax_name"):
        if isinstance(raw.get(field), str) and raw[field]:
            result[field] = raw[field][:250]
    details = {"scanner_version": SCANNER_VERSION, "folder_prefix": raw.get("prefix"), "target_in_base": expected_base(row, base),
               "historical_credit_notes_verified": False,
               "repeated_reference_in_batch": repeated, "service_sections": {}}
    diag = raw.get("booked_by_diagnostic")
    if isinstance(diag, dict):
        details["booked_by_diagnostic"] = {
            k: diag.get(k) for k in (
                "select_found", "hidden_field_found", "hidden_value_present",
                "options_loaded", "hidden_option_matches", "selected_value_present",
                "selected_matches_hidden", "status"
            )
        }
    try:
        details["available_balance_observed"] = str(money(raw.get("available_balance")))
    except ValueError:
        details["available_balance_observed"] = None
    for name, section in raw.get("sections", {}).items():
        try:
            matched = section["matched_locked"]
            total = str(sum((money(v) for v in matched), Decimal("0.00")))
            if section.get("ambiguous"):
                total = None
        except (KeyError, ValueError):
            total = None
        details["service_sections"][name] = {
            "locked_rows": section.get("locked"),
            "unlocked_rows": section.get("unlocked"),
            "matched_locked_rows": len(section.get("matched_locked", [])),
            "matched_unlocked_rows": section.get("matched_unlocked"),
            "matched_supplier_rows": section.get("matched_supplier_rows"),
            "matched_reference_rows": section.get("matched_reference_rows"),
            "matching_reference_suppliers": [
                n[:250] for n in section.get("reference_supplier_names", [])[:12]
                if isinstance(n, str)
            ],
            "matching_reference_suppliers_truncated": bool(section.get("reference_supplier_names_truncated")),
            "observed_matched_locked_buying": total,
            "ambiguous_structure": bool(section.get("ambiguous"))
        }
    result["details"] = details
    if not base:
        result["message"] = "Folder inspected, but TRM base currency needs verification."
    elif details["target_in_base"] is None:
        result["message"] = "Folder inspected; compatible batch exchange rate required."
    elif repeated:
        result["message"] = "Repeated reference preserved; reconcile existing closings per row."
    else:
        result["message"] = "Read-only snapshot; verify historical credit notes before planning a closing."
    return result


async def closing_pending(queue):
    pending = await queue.call("spms_trm_closing_worker_pending")
    if type(pending) is not bool:
        raise RuntimeError("Invalid closing queue pending response.")
    return pending


async def finish(queue, job, status, message, rows=None):
    r = await queue.call("spms_trm_closing_worker_finish",
                         p_batch_id=job["id"], p_lease_id=job["lease_id"],
                         p_status=status, p_message=message, p_results=rows)
    if not isinstance(r, dict) or r.get("batch_id") != job["id"]:
        raise RuntimeError("Closing scan result not confirmed.")


async def inspect(page, row, job):
    folder = row["folder"]
    if not isinstance(folder, str) or not re.fullmatch(r"[0-9]{1,30}", folder):
        return None
    try:
        response = await page.goto(f"{ORIGIN}/{folder}/manage-booking",
                                   wait_until="domcontentloaded", timeout=20000)
        u = urlparse(page.url)
        if (not response or response.status != 200 or u.scheme != "https" or
            u.hostname not in HOSTS or u.username or u.password or u.port or
            u.path.rstrip("/") != f"/{folder}/manage-booking"):
            return None
        # Let label/input widgets settle, but do not interact with them.
        await asyncio.sleep(1)
        request = {"folder": folder, "invoice": row["supplier_invoice"],
                   "supplier": job["supplier"], "commission": job["mode"] == "commission"}
        raw = await asyncio.wait_for(page.evaluate(READ_FOLDER, request), timeout=5)
        # Agent options may arrive asynchronously after the form is visible.
        # Give the verified page a bounded extra settling period. Keep the
        # existing GET/HEAD-only network restrictions; do not submit a form.
        if isinstance(raw, dict) and raw.get("verified") and not raw.get("booked_by"):
            await asyncio.sleep(4)
            raw = await asyncio.wait_for(page.evaluate(READ_FOLDER, request), timeout=5)
        return raw
    except Exception:
        return None


async def run_closing_scan(queue, env, invoice_posting_enabled):
    print(f"TRM closing scanner version: {SCANNER_VERSION}", flush=True)
    job = await queue.call("spms_trm_closing_worker_claim")
    if job is None:
        print("No eligible closing scan.", flush=True)
        return
    browser = None
    try:
        UUID(job["id"]); UUID(job["lease_id"])
        rows = job["rows"]
        if job.get("phase") != "scan" or job.get("mode") not in ("supplier_payment", "commission"):
            raise ValueError("Invalid closing scan")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
            raise ValueError("Invalid closing rows")
        if len({UUID(r["id"]) for r in rows}) != len(rows):
            raise ValueError("Duplicate closing row")
        with tempfile.TemporaryDirectory(prefix="trm-closing-scan-") as work:
            browser = BrowserManager(work, headless=True)
            try:
                status = await browser.login(env["TRM_USERNAME"], env["TRM_PASSWORD"])
                if not status.get("connected"):
                    raise ValueError("TRM login not verified")
                await queue.heartbeat("authenticated", invoice_posting_enabled)
                page = await browser.context.new_page()

                async def read_only(route):
                    u = urlparse(route.request.url)
                    if (route.request.method in ("GET", "HEAD") and
                        u.scheme == "https" and u.hostname in HOSTS and
                        not (u.username or u.password or u.port)):
                        await route.continue_()
                    else:
                        await route.abort()

                await page.route("**/*", read_only)
                counts = Counter((r["folder"], norm(r["supplier_invoice"])) for r in rows)
                deadline = asyncio.get_running_loop().time() + 12*60
                results = []
                for row in rows:
                    if asyncio.get_running_loop().time() < deadline:
                        raw = await inspect(page, row, job)
                        result = result_for(row, raw, counts[(row["folder"], norm(row["supplier_invoice"]))] > 1)
                    else:
                        result = {"row_id": row["id"], "status": "needs_review",
                                  "message": "Scan time budget reached; split into smaller batches."}
                    results.append(result)
                # Bound the result size; never silently omit row IDs.
                if len(json.dumps(results, ensure_ascii=False).encode()) > 700000:
                    for r in results:
                        r.pop("details", None)
                        r["message"] = "Diagnostic too large; use a smaller batch."
                await finish(queue, job, "needs_review",
                             f"{SCANNER_VERSION}: Read-only folder diagnostics returned; no TRM posting performed.", results)
                print("Closing scan finished; review required.", flush=True)
            finally:
                if browser:
                    try:
                        await browser.close()
                    except Exception:
                        print("Closing browser cleanup incomplete.", flush=True)
    except Exception:
        try:
            await finish(queue, job, "failed", "Closing scan failed; no TRM posting attempted.")
        except Exception:
            print("Closing scan outcome not recorded; lease recovery required.", flush=True)
        raise RuntimeError("Closing scan failed; sensitive browser details withheld.") from None
