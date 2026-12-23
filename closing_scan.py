"""Read-only TRM folder diagnostics. No save/closing/credit-note action."""
import asyncio
import json
import re
import tempfile
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlparse, parse_qsl
from uuid import UUID
from trm_browser import BrowserManager

ORIGIN = "https://travelresourcemanager.com"
HOSTS = {"travelresourcemanager.com", "www.travelresourcemanager.com"}
BASES = {"TL": "GBP", "BT": "GBP", "CA": "CAD", "ML": "USD"}
CENT = Decimal("0.01")
SCANNER_VERSION = "closing-scan-v6"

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


READ_CREDIT_HISTORY = r"""(request) => {
  const out = {status:'unverified', heading_found:false, table_found:false,
    table_count:0, visible_records:0, skipped_empty_rows:0,
    structural_issues:0, rows:[]};
  const clean = s=>String(s??'').replace(/\s+/g,' ').trim();
  const norm = s=>clean(s).toUpperCase();
  const vis = e=>Boolean(e && e.getClientRects().length &&
      getComputedStyle(e).visibility==='visible' && !e.closest('[hidden]'));
  if (location.pathname.replace(/\/$/,'') !==
      '/'+request.folder+'/manage-booking') {
    out.status='folder_not_verified'; return out;
  }
  const wanted=['X','CREATE DATE','SUMMARY','SUPPLIER','BUYING','SELLING','COMMISSION'];
  const header=t=>[...t.querySelectorAll('thead tr:last-child th')]
      .map(c=>norm(c.innerText).replace(/\*/g,'').trim());
  const tables=[...document.querySelectorAll('table')].filter(t=>
    vis(t) && JSON.stringify(header(t))===JSON.stringify(wanted));
  out.table_count=tables.length;
  out.table_found=tables.length===1;
  // Require the actual caption as well as the observed column signature.
  const headingText='CREDIT NOTES / PURCHASE REFUNDS';
  const headings=[...document.querySelectorAll(
    'h1,h2,h3,h4,h5,h6,.card-title,.section-title,label,p,strong,span,div'
  )].filter(e=>vis(e)&&norm(e.innerText)===headingText);
  out.heading_found=headings.length>0;
  if(!tables.length){out.status='section_not_found';return out;}
  if(tables.length!==1){out.status='multiple_history_tables';return out;}
  const table=tables[0];
  let associated=false, parent=table.parentElement;
  for(let i=0;parent&&i<6;i++,parent=parent.parentElement){
    if(parent===document.body||parent===document.documentElement)break;
    if(headings.some(h=>parent.contains(h)&&!table.contains(h))){
      associated=true;break;
    }
  }
  if(!associated){out.status='heading_not_associated';return out;}
  const controls=c=>[...c.querySelectorAll(
    'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]),select,textarea'
  )];
  function cell(c,hidden=false) {
    if(!c)return null;
    const a=controls(c);
    if(a.length>1)return null;
    if(a.length===1){
      const e=a[0];return clean(e.tagName==='SELECT'?
        e.selectedOptions[0]?.textContent:e.value);
    }
    return clean(hidden?c.textContent:c.innerText);
  }
  const rows=[...table.tBodies].flatMap(b=>[...b.rows]);
  if(rows.length>500){out.status='history_too_large';return out;}
  let emptyMarker=false;
  const emptyText=/^(?:NO (?:RECORDS?|CREDIT NOTES?|PURCHASE REFUNDS?|DATA)(?: FOUND| AVAILABLE)?|NO DATA AVAILABLE IN TABLE)$/i;
  for(const r of rows){
    const cells=[...r.cells], hidden=!vis(r);
    const whole=clean(hidden?r.textContent:r.innerText);
    if(cells.length!==7||cells.some(c=>c.colSpan!==1||c.rowSpan!==1)){
      if(!whole && !r.querySelector('input:not([type=hidden]),select,textarea')){
        out.skipped_empty_rows++;continue;
      }
      if(!hidden&&cells.length===1&&emptyText.test(whole)){
        emptyMarker=true;out.skipped_empty_rows++;continue;
      }
      out.structural_issues++;continue;
    }
    const values=cells.slice(1).map(c=>cell(c,hidden));
    if(values.every(x=>x==='') && !whole){
      out.skipped_empty_rows++;continue;
    }
    if(hidden || values.some(x=>x===null) ||
       !values[0] || !values[1] || !values[2] || !values[3]){
      out.structural_issues++;continue;
    }
    const supplierMatch=norm(values[2])===norm(request.supplier);
    // The observed AIR TICKET summary explicitly contains a TKT NO line.
    // Hotel and visa summaries did not expose an invoice reference.
    // Never guess from passenger, hotel, dates, or a substring.
    const summary=controls(cells[2]).length ? '' : cells[2].innerText;
    const lines=String(summary??'').split(/\r?\n/).map(clean).filter(Boolean);
    const refs=lines.map(line=>line.match(/^TKT NO\s*:\s*(.+)$/i))
      .filter(Boolean).map(m=>norm(m[1]));
    const ticketMode=['TICKETS','AVIATE','AVIATE TICKET','AVIATE TICKETS'].includes(norm(request.payment_for));
    const referenceMatch=Boolean(ticketMode && norm(lines[0])==='AIR TICKET' &&
      refs.length===1 && norm(request.invoice) && refs[0]===norm(request.invoice));
    out.visible_records++;
    out.rows.push({supplier_match:supplierMatch, reference_match:referenceMatch,
      buying:values[3], locked:Boolean(r.querySelector(
        '.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'))});
  }
  if(out.structural_issues){out.status='ambiguous_history_structure';return out;}
  if(!out.visible_records&&!emptyMarker){out.status='empty_history_not_verified';return out;}
  if(out.visible_records&&emptyMarker){out.status='ambiguous_history_structure';return out;}
  out.status='history_parsed';return out;
}
"""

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


def credit_history_details(raw):
    """Return counts and refund magnitudes; never save document summaries."""
    h = raw.get("credit_history")
    if not isinstance(h, dict):
        h = {}
    result = {
        "status": h.get("status", "history_not_scanned"),
        "heading_found": h.get("heading_found") is True,
        "table_found": h.get("table_found") is True,
        "visible_records": h.get("visible_records", 0),
        "skipped_empty_rows": h.get("skipped_empty_rows", 0),
        "structural_issues": h.get("structural_issues", 0),
        "same_supplier_records": 0,
        "matched_reference_records": 0,
        "unresolved_same_supplier_records": 0,
        "observed_matched_credit_buying": None,
        "observed_unresolved_credit_buying": None,
        "observed_total_refunds": None,
    }
    if (result["status"] != "history_parsed" or
        not result["heading_found"] or not result["table_found"] or
        h.get("table_count") != 1 or result["structural_issues"] != 0):
        return result, False
    rows = h.get("rows")
    if (not isinstance(rows, list) or len(rows)>500 or
        type(result["visible_records"]) is not int or
        len(rows)!=result["visible_records"]):
        result["status"]="invalid_history_response"
        return result, False
    total = matched = unresolved = Decimal("0.00")
    try:
        for row in rows:
            if not isinstance(row, dict) or any(type(row.get(k)) is not bool
                    for k in ("supplier_match","reference_match","locked")):
                raise ValueError("Invalid history row")
            amount = money(row.get("buying"))
            # The observed table displays positive refund magnitudes.
            # Unexpected negative values or unlocked notes need investigation.
            if amount < 0 or not row["locked"]:
                raise ValueError("Unexpected refund sign or lock state")
            total += amount
            if row["supplier_match"]:
                result["same_supplier_records"] += 1
                if row["reference_match"]:
                    result["matched_reference_records"] += 1
                    matched += amount
                else:
                    result["unresolved_same_supplier_records"] += 1
                    unresolved += amount
    except (ValueError, InvalidOperation, TypeError):
        result["status"]="invalid_refund_amount_or_unlocked_record"
        return result, False
    result.update(observed_matched_credit_buying=str(matched),
                  observed_unresolved_credit_buying=str(unresolved),
                  observed_total_refunds=str(total))
    if result["unresolved_same_supplier_records"]:
        result["status"]="same_supplier_reference_unresolved"
        return result, False
    result["status"]="history_verified"
    return result, True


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
    lookup = raw.get("agent_lookup_diagnostic")
    if isinstance(lookup, dict):
        details["agent_lookup_diagnostic"] = {
            key: lookup.get(key, 0) for key in (
                "approved_requests", "validated_responses", "rejected_responses",
                "other_posts_blocked", "lookup_errors"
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
    # Refunds are listed as positive magnitudes in the historical table.
    # Compute the net only with a fully parsed and linked history and a
    # complete matched locked-service snapshot.
    history, history_verified = credit_history_details(raw)
    details["credit_history"] = history
    details["historical_credit_notes_verified"] = history_verified
    sections = list(details["service_sections"].values())
    if history_verified and base and not repeated and sections and all(
            not x["ambiguous_structure"] and x["observed_matched_locked_buying"] is not None
            for x in sections):
        try:
            original = sum((money(x["observed_matched_locked_buying"]) for x in sections),
                           Decimal("0.00"))
            # A negative original locked total could already include refunds;
            # avoid double-subtracting in that unverified representation.
            original_values = [money(v) for x in raw.get("sections", {}).values()
                               for v in x.get("matched_locked", [])]
            if any(v < 0 for v in original_values):
                raise ValueError("Signed original service amount")
            matched_credit = money(history["observed_matched_credit_buying"])
            details["verified_net_buying"] = str(original - matched_credit)
        except (ValueError, InvalidOperation, TypeError):
            details["verified_net_buying"] = None
    else:
        details["verified_net_buying"] = None
    result["details"] = details
    if not base:
        result["message"] = "Folder inspected, but TRM base currency needs verification."
    elif details["target_in_base"] is None:
        result["message"] = "Folder inspected; compatible batch exchange rate required."
    elif repeated:
        result["message"] = "Repeated reference preserved; reconcile existing closings per row."
    elif not history_verified:
        result["message"] = "Read-only snapshot; historical credit note reconciliation requires review."
    elif details["verified_net_buying"] is None:
        result["message"] = "Credit history inspected; original locked buying needs verification."
    else:
        result["message"] = "Read-only net buying calculated; verify exact service and preview before posting."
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


def approved_agent_lookup(request, folder):
    """Recognize ONLY the observed read-only TRM agent lookup.

    The IDs are checked for shape but deliberately not hardcoded to
    company 96 or user 1607. The actual page supplies its own IDs.
    Return the requested agent ID, or None to fail closed.
    """
    try:
        if not isinstance(folder, str) or not re.fullmatch(r"[0-9]{1,30}", folder):
            return None
        if request.method != "POST" or request.url != ORIGIN + "/ajax.php":
            return None
        if request.resource_type not in ("xhr", "fetch"):
            return None
        frame_url = request.frame.url
        if frame_url not in (f"{ORIGIN}/{folder}/manage-booking",
                             f"{ORIGIN}/{folder}/manage-booking/"):
            return None
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
            return None
        body = request.post_data
        if not isinstance(body, str) or not 1 <= len(body) <= 256:
            return None
        pairs = parse_qsl(body, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=3)
        if len(pairs) != 3 or {k for k, _ in pairs} != {"h", "company", "selected"}:
            return None
        params = dict(pairs)
        if params["h"] != "loadCompanyUsers":
            return None
        if not all(re.fullmatch(r"[1-9][0-9]{0,14}", params[k])
                   for k in ("company", "selected")):
            return None
        return params["selected"]
    except Exception:
        return None


def valid_agent_lookup_response(body, expected_agent):
    """Validate the observed JSON shape and exactly one matching selection."""
    if not isinstance(body, bytes) or not 1 <= len(body) <= 1000000:
        return False
    try:
        def unique_pairs(pairs):
            result = {}
            for k, v in pairs:
                if k in result:
                    raise ValueError("Duplicate agent response key")
                result[k] = v
            return result
        users = json.loads(body.decode("utf-8-sig"), object_pairs_hook=unique_pairs)
        if not isinstance(users, dict) or not 1 <= len(users) <= 5000:
            return False
        selected = []
        for key, value in users.items():
            if not re.fullmatch(r"[1-9][0-9]{0,14}", key):
                return False
            if not isinstance(value, dict) or set(value) != {"name", "selected"}:
                return False
            name = value["name"]
            if not isinstance(name, str) or not name.strip() or len(name) > 250:
                return False
            if type(value["selected"]) is not bool:
                return False
            if value["selected"]:
                selected.append(key)
        return selected == [expected_agent]
    except (UnicodeError, ValueError, TypeError):
        return False


async def handle_read_only_route(route, folder, stats):
    """Keep the normal read-only browsing guard; admit one verified lookup."""
    req = route.request
    u = urlparse(req.url)
    if (req.method in ("GET", "HEAD") and u.scheme == "https" and
        u.hostname in HOSTS and not (u.username or u.password or u.port)):
        await route.continue_()
        return
    selected = approved_agent_lookup(req, folder)
    if selected is None:
        if req.method == "POST":
            stats["other_posts_blocked"] += 1
        await route.abort()
        return
    stats["approved_requests"] += 1
    response = None
    try:
        # Fetch ONLY the already-validated page request; never follow a
        # redirect or retry a POST. Do not log bodies, IDs, or credentials.
        response = await route.fetch(max_redirects=0, max_retries=0, timeout=8000)
        if (response.status != 200 or
            not valid_agent_lookup_response(await response.body(), selected)):
            stats["rejected_responses"] += 1
            await route.abort()
            return
        # Fulfill the original XHR with its validated response, so the
        # site's own code can populate the dropdown without any DOM writes.
        await route.fulfill(response=response)
        stats["validated_responses"] += 1
    except Exception:
        stats["lookup_errors"] += 1
        try:
            await route.abort()
        except Exception:
            pass
    finally:
        if response is not None:
            try:
                await response.dispose()
            except Exception:
                pass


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
                   "supplier": job["supplier"], "commission": job["mode"] == "commission",
                   "payment_for": row.get("payment_for")}
        raw = await asyncio.wait_for(page.evaluate(READ_FOLDER, request), timeout=5)
        # Agent options may arrive asynchronously after the form is visible.
        # Give the verified page a bounded extra settling period. Only the
        # allowlisted read-only agent lookup may POST; do not submit a form.
        for _ in range(2):
            if not (isinstance(raw, dict) and raw.get("verified") and not raw.get("booked_by")):
                break
            await asyncio.sleep(4)
            raw = await asyncio.wait_for(page.evaluate(READ_FOLDER, request), timeout=5)
        if isinstance(raw, dict) and raw.get("verified"):
            try:
                raw["credit_history"] = await asyncio.wait_for(
                    page.evaluate(READ_CREDIT_HISTORY, request), timeout=5)
            except Exception:
                raw["credit_history"] = {"status": "history_read_failed"}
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

                current_folder = None
                lookup_stats = Counter()

                async def read_only(route):
                    await handle_read_only_route(route, current_folder, lookup_stats)

                await page.route("**/*", read_only)
                counts = Counter((r["folder"], norm(r["supplier_invoice"])) for r in rows)
                deadline = asyncio.get_running_loop().time() + 12*60
                results = []
                for row in rows:
                    if asyncio.get_running_loop().time() < deadline:
                        current_folder = row["folder"]
                        lookup_stats.clear()
                        raw = await inspect(page, row, job)
                        if isinstance(raw, dict) and raw.get("verified"):
                            raw["agent_lookup_diagnostic"] = dict(lookup_stats)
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
