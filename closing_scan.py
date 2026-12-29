"""TRM diagnostics with offline unsaved Others draft and Visa modal probes; no save/closing/credit-note action."""
import asyncio
import hashlib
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
SCANNER_VERSION = "closing-scan-v8"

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
      .map(c=>norm(vis(c)?c.innerText:c.textContent).replace(/\*/g,'').trim());
  const allTables=[...document.querySelectorAll('table')];
  const allHistoryTables=allTables.filter(t=>JSON.stringify(header(t))===JSON.stringify(wanted));
  const tables=allHistoryTables.filter(vis);
  out.table_count=tables.length;
  out.table_found=tables.length===1;
  // Require the actual caption as well as the observed column signature.
  const headingText='CREDIT NOTES / PURCHASE REFUNDS';
  const allHeadings=[...document.querySelectorAll(
    'h1,h2,h3,h4,h5,h6,.card-title,.section-title,label,p,strong,span,div'
  )].filter(e=>norm(e.textContent)===headingText||norm(e.innerText)===headingText);
  const headings=allHeadings.filter(vis);
  out.heading_found=headings.length>0;
  if(!tables.length){
    // The operator confirmed that TRM omits the whole section when
    // a folder has never had a credit note. Only recognise this on a
    // fully loaded booking with a unique, visible Closing Information table.
    const closeHeader=['','REC#','LAST MODIFIED DATE','CLOSING DATE','ADMIN ID','BUYING','SELLING','COMMISSION','ACTION'];
    const closingTables=allTables.filter(t=>vis(t)&&
       JSON.stringify(header(t))===JSON.stringify(closeHeader));
    const busy=[...document.querySelectorAll('[aria-busy="true"],.spinner-border,.spinner-grow')].some(vis);
    out.absence_evidence={page_complete:document.readyState==='complete',
       closing_information_count:closingTables.length,
       history_tables_any_visibility:allHistoryTables.length,
       history_headings_any_visibility:allHeadings.length,
       loading_indicator_visible:busy};
    const a=out.absence_evidence;
    if(a.page_complete&&a.closing_information_count===1&&
       a.history_tables_any_visibility===0&&a.history_headings_any_visibility===0&&
       !a.loading_indicator_visible){
      out.status='history_absence_confirmed';
    }else out.status='section_not_found';
    return out;
  }
  if(tables.length!==1||allHistoryTables.length!==1){out.status='multiple_history_tables';return out;}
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
    const supplierName=norm(values[2]), requestedSupplier=norm(request.supplier);
    const supplierMatch=supplierName===requestedSupplier;
    // Exclude only unlocked notes with a recognizable different supplier.
    // Blank, numeric-only and placeholder labels are not proof of ownership.
    const namedSupplier=t=>Boolean(t && /[A-Z]/i.test(t) &&
      !/^(?:(?:PLEASE\s+)?(?:SELECT|CHOOSE)\b|NONE$|N\/A$|NA$|UNKNOWN$|UNDEFINED$|NULL$|NIL$|NOT SELECTED$|NOT AVAILABLE$|UNASSIGNED$|SUPPLIER$)/i.test(t));
    const otherSupplierIdentified=!supplierMatch &&
      namedSupplier(supplierName) && namedSupplier(requestedSupplier);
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
      other_supplier_identified:otherSupplierIdentified,
      buying:values[3], locked:Boolean(r.querySelector(
        '.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'))});
  }
  if(out.structural_issues){out.status='ambiguous_history_structure';return out;}
  if(!out.visible_records&&!emptyMarker){out.status='empty_history_not_verified';return out;}
  if(out.visible_records&&emptyMarker){out.status='ambiguous_history_structure';return out;}
  out.status='history_parsed';return out;
}
"""

READ_ACTION_SURFACE = r"""(request) => {
  const clean=s=>String(s??'').replace(/\s+/g,' ').trim();
  const norm=s=>clean(s).toUpperCase();
  const vis=e=>Boolean(e&&e.getClientRects().length&&getComputedStyle(e).visibility==='visible'&&!e.closest('[hidden]'));
  const short=s=>clean(s).slice(0,160)||null;
  const name=s=>short(String(s||'').replace(/\[\d+\]/g,'[ROW_ID]').replace(/\d{5,}/g,'[ID]'));
  const fields='input:not([type=hidden]):not([type=button]):not([type=submit]),select,textarea';
  const meta=e=>({tag:e.tagName.toLowerCase(),name:name(e.getAttribute('name')),
    id:name(e.id),type:e.getAttribute('type'),class:short(e.getAttribute('class')),
    disabled:Boolean(e.disabled),read_only:Boolean(e.readOnly),visible:vis(e)});
  const headers=t=>[...t.querySelectorAll('thead tr:last-child th')].map(c=>
    norm(vis(c)?c.innerText:c.textContent).replace(/\*/g,'').trim());
  const rows=t=>[...t.tBodies].flatMap(b=>[...b.rows]);
  const tableSection=h=>{
    if(h.includes('TICKET NO')&&h.includes('TOTAL'))return 'tickets';
    if(h.includes('HOTEL NAME')&&h.includes('TOTAL')&&h.includes('STATUS'))return 'hotel';
    if(h.includes('VEHICLE TYPE')&&h.includes('TOTAL')&&h.includes('STATUS'))return 'transport';
    if(h.includes('VISA TYPE')&&h.includes('TOTAL')&&h.includes('PAX'))return 'visa';
    if(h.includes('DESCRIPTION')&&h.includes('QTY')&&h.includes('TOTAL'))return 'others';
    return null;
  };
  const pm=norm(request.payment_for);
  const target=['TICKETS','AVIATE','AVIATE TICKET','AVIATE TICKETS'].includes(pm)?'tickets':
    pm==='HOTEL'?'hotel':['TRANSFER','TRANSFERS','TRANSPORT'].includes(pm)?'transport':
    ['VISA','VISAS'].includes(pm)?'visa':'others';
  const required={tickets:['PAX','TRAVEL DATE','FROM','TO'],hotel:['HOTEL NAME','DATE IN','DATE OUT'],
    transport:['FROM','TO','DATE','VEHICLE TYPE'],visa:['PAX','COUNTRY'],others:['DESCRIPTION','QTY']};
  function populated(c) {
    if(!c)return false;
    const a=[...c.querySelectorAll(fields)].filter(vis);
    if(a.length!==1&&a.length!==0)return false;
    const e=a[0];
    const v=clean(e?(e.tagName==='SELECT'?e.selectedOptions[0]?.textContent:e.value):c.innerText);
    return !!v&&!/^(-+|0(?:\.0+)?|SELECT(?:\s.*)?|CHOOSE(?:\s.*)?)$/i.test(v);
  }
  const report={version:'action-surface-v1',target_section:target,service_tables:[],
    action_controls:[],closing_date_controls:[],closing_checkbox_tables:[]};
  if(location.pathname.replace(/\/$/,'')!=='/'+request.folder+'/manage-booking'){
    return {version:'action-surface-v1',status:'folder_not_verified'};
  }
  const tables=[...document.querySelectorAll('table')];
  for(const t of tables.filter(vis)){
    const h=headers(t),section=tableSection(h);
    if(!section||!['others',target].includes(section))continue;
    const service={section,table_id:name(t.id),headers:h,unlocked_populated_rows:0,
      candidate:null};
    for(const [index,r] of rows(t).entries()){
      if(!vis(r)||r.cells.length!==h.length)continue;
      const locked=Boolean(r.querySelector('.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'));
      const unlocked=!locked&&Boolean(r.querySelector('button.removeRowRecord,button.removeRow,button.bg-danger'));
      const enough=required[section].every(k=>h.includes(k)&&populated(r.cells[h.indexOf(k)]));
      if(!unlocked||!enough)continue;
      service.unlocked_populated_rows++;
      if(service.candidate)continue;
      const cols=['TICKET NO','STATUS','PAX','DESCRIPTION','QTY','FARE','TAX','RATE','PAYABLE','VAT','TOTAL',
        'COMM.','SELL','SELLING','SUPPLIER','SUPLIER'];
      service.candidate={row_ordinal:index+1,fields:[...r.cells].map((c,i)=>({
        column:h[i],controls:[...c.querySelectorAll(fields)].filter(vis).slice(0,3).map(meta)
      })).filter(c=>cols.includes(c.column)&&c.controls.length).slice(0,14)};
    }
    report.service_tables.push(service);
  }
  const allowed=[
    'MAKE A CLOSING','MARK ITEMS AS CLOSED','MANAGE CREDIT NOTE','CREATE CREDIT NOTE',
    'ADD MORE OTHERS','UPDATE RECORD','SAVE RECORD','ADD MORE','MAKE CLOSING','CLOSING'
  ];
  for(const e of document.querySelectorAll('button,a,[role=button],input[type=submit],input[type=button]')){
    const variants=[e.innerText,e.textContent,e.getAttribute('title'),e.getAttribute('aria-label'),
      e.matches('input')?e.value:''].map(norm);
    const matched=allowed.find(k=>variants.includes(k));
    if(!matched)continue;
    const target=e.getAttribute('data-bs-target')||e.getAttribute('data-target');
    report.action_controls.push({label:matched,...meta(e),
      dialog_target:/^#[A-Za-z0-9_-]{1,80}$/.test(target||'')?target:null});
    if(report.action_controls.length>=16)break;
  }
  for(const l of document.querySelectorAll('label')){
    if(norm(l.textContent).replace(/\*/g,'').trim()!=='CLOSING DATE')continue;
    const a=l.control?[l.control]:[...l.parentElement.querySelectorAll('input,select')];
    for(const e of a.slice(0,3))report.closing_date_controls.push(meta(e));
    if(report.closing_date_controls.length>=6)break;
  }
  for(const t of tables){
    const h=headers(t);
    if(!h.includes('BUYING')||!h.includes('COMMISSION')||!h.some(x=>['SELL','SELLING'].includes(x)))continue;
    const checkbox=t.querySelector('tbody input[type=checkbox]');
    if(!checkbox)continue;
    report.closing_checkbox_tables.push({id:name(t.id),visible:vis(t),headers:h,
      checkbox:meta(checkbox)});
    if(report.closing_checkbox_tables.length>=8)break;
  }
  return report;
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
        "excluded_unlocked_other_supplier_records": 0,
        "excluded_unlocked_other_supplier_buying": "0.00",
        "verification_scope": "requested_supplier_locked_history",
    }
    # Distinguish an intentionally omitted empty section from unverified,
    # hidden or partially loaded history. Operator-confirmed TRM behaviour.
    a = h.get("absence_evidence")
    if isinstance(a, dict):
        result["absence_evidence"] = {k: a.get(k) for k in (
            "page_complete", "closing_information_count", "history_tables_any_visibility",
            "history_headings_any_visibility", "loading_indicator_visible")}
    if (result["status"] == "history_absence_confirmed" and isinstance(a, dict)
        and a.get("page_complete") is True and a.get("closing_information_count") == 1
        and a.get("history_tables_any_visibility") == 0
        and a.get("history_headings_any_visibility") == 0
        and a.get("loading_indicator_visible") is False
        and h.get("table_count") == 0 and h.get("visible_records") == 0
        and h.get("rows") == [] and h.get("structural_issues") == 0
        and h.get("heading_found") is False and h.get("table_found") is False):
        result.update(status="history_verified", verification_basis="section_absent_on_complete_booking",
                      observed_matched_credit_buying="0.00",
                      observed_unresolved_credit_buying="0.00",
                      observed_total_refunds="0.00")
        return result, True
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
    total = matched = unresolved = excluded = Decimal("0.00")
    try:
        for row in rows:
            if not isinstance(row, dict) or any(type(row.get(k)) is not bool
                    for k in ("supplier_match","reference_match","locked")):
                raise ValueError("Invalid history row")
            amount = money(row.get("buying"))
            # The displayed refund magnitude must still parse and be nonnegative.
            if amount < 0:
                raise ValueError("Unexpected refund sign")
            if not row["locked"]:
                # The operator confirmed that these unrelated unlocked
                # records must be left alone. Exclude them from ALL totals
                # used for the requested supplier. An unknown supplier or
                # an unlocked note for this supplier still blocks planning.
                if (row["supplier_match"] is False and
                        row.get("other_supplier_identified") is True):
                    excluded += amount
                    result["excluded_unlocked_other_supplier_records"] += 1
                    result["excluded_unlocked_other_supplier_buying"] = str(excluded)
                    continue
                raise ValueError("Unverified lock for requested or unknown supplier")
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
    result["verification_basis"]=(
        "parsed_credit_history_excluding_unlocked_other_suppliers"
        if result["excluded_unlocked_other_supplier_records"] else "parsed_credit_history"
    )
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
    if history_verified and base and sections and all(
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
    # Keep the aggregate reference evidence separate from an allocation to
    # any one repeated payment row. Existing single-row planner stays blocked.
    details["reference_net_buying"] = details["verified_net_buying"]
    if repeated:
        details["verified_net_buying"] = None
    surface = raw.get("action_surface")
    if isinstance(surface, dict):
        if len(json.dumps(surface).encode()) <= 20000:
            details["action_surface"] = surface
        others_probe = surface.get("others_draft_probe")
        if isinstance(others_probe, dict) and len(json.dumps(others_probe).encode()) <= 10000:
            details["others_draft_preflight"] = others_probe
        service_probe = surface.get("service_draft_probe")
        if isinstance(service_probe,dict) and len(json.dumps(service_probe).encode())<=10000:
            details["service_draft_preflight"]=service_probe
    result["details"] = details
    if not base:
        result["message"] = "Folder inspected, but TRM base currency needs verification."
    elif details["target_in_base"] is None:
        result["message"] = "Folder inspected; compatible batch exchange rate required."
    elif repeated:
        result["message"] = ("Repeated reference preserved; aggregate historical net is shared, not allocated to individual rows. "
                             "Sequential group verification required.")
    elif not history_verified:
        result["message"] = "Read-only snapshot; historical credit note reconciliation requires review."
    elif details["verified_net_buying"] is None:
        result["message"] = "Credit history inspected; original locked buying needs verification."
    else:
        result["message"] = "Read-only net buying calculated; verify exact service and preview before posting."
    # Surface the warning directly in the existing Status/Remarks column.
    # A negative balance alone is not a reason to discard the row.
    try:
        balance = money(details["available_balance_observed"])
        if balance < 0:
            details["negative_available_balance"] = True
            amount = money(row["source_amount"])
            if amount < 0:
                result["message"] += " Available balance is negative; direct credit-note rules apply."
            elif (details["verified_net_buying"] is not None and
                    details["target_in_base"] is not None):
                delta = money(details["target_in_base"]) - money(details["verified_net_buying"])
                if delta > 0:
                    details["negative_balance_loss_preview"] = str(delta)
                    result["message"] = (
                        f"Available balance is negative ({base} {balance}); "
                        f"can close with a loss of {base} {delta}. "
                        "Loss approval and exact service row verification required."
                    )
            else:
                result["message"] += " Available balance is negative; reconcile history before calculating loss."
        else:
            details["negative_available_balance"] = False
    except (ValueError, InvalidOperation, TypeError):
        pass
    other = details.get("others_draft_preflight", {})
    if other.get("status") == "draft_values_verified":
        result["message"] += (" Independent Others draft verified offline; group balance must be checked before posting."
                              if other.get("shared_folder_probe") else " New Others draft verified offline; not saved.")
    elif other.get("status") not in (None, "not_applicable"):
        result["message"] += " Others draft needs review; not saved."
    sp=details.get("service_draft_preflight",{})
    if sp.get('status')=='saved_values_verified':
        result['message']='Saved service and receipt history verified. Group approval required. No booking edits.'
    elif sp.get("status")=="draft_values_verified":
        result["message"] += " Existing "+str(sp.get("section"))+" row verified offline; not saved."
    elif sp.get("status") not in (None,"not_applicable"):
        result["message"] += " Existing-service draft needs review; not saved."
    return result


async def closing_pending(queue):
    pending = await queue.call("spms_trm_closing_worker_pending")
    if type(pending) is not bool:
        raise RuntimeError("Invalid closing queue pending response.")
    if pending:
        return True
    live_pending = await queue.call("spms_trm_closing_live_pending")
    if type(live_pending) is not bool:
        raise RuntimeError("Invalid live closing queue pending response.")
    return live_pending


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


DIALOG_PROBE_VERSION = "closing-dialog-preflight-v1"
TRIGGER = "button.closing-folder"
DATE = 'input[name="closing_date"]:visible'
SUBMIT = 'button[name="folderClosing"]:visible'

# Never return a raw service ID, passenger name, or page content.
VISA_KEY = r"""ordinal => {
    const visible = e => Boolean(e && e.getClientRects().length &&
      getComputedStyle(e).visibility === 'visible' && !e.closest('[hidden]'));
    const headers = t => [...t.querySelectorAll('thead tr:last-child th')]
      .map(e => String(e.innerText || '').replace(/\*/g,'').trim().toUpperCase());
    const tables = [...document.querySelectorAll('table')].filter(t =>
      visible(t) && ['PAX','VISA TYPE','TOTAL'].every(h => headers(t).includes(h)));
    if (tables.length !== 1) return null;
    const rows = [...tables[0].tBodies].flatMap(t => [...t.rows]);
    const r = rows[ordinal - 1];
    if (!visible(r) || r.querySelector('.lockedEntry,.ti-lock-check') ||
        !r.querySelector('button.removeRowRecord,button.removeRow,button.bg-danger'))
      return null;
    const fields = [...r.querySelectorAll('input[name]')].filter(e =>
      /^v\[[0-9]+\]\[payable\]$/.test(e.name));
    if (fields.length !== 1 || !visible(fields[0]) ||
        fields[0].disabled || fields[0].readOnly) return null;
    return fields[0].name.match(/^v\[([0-9]+)\]/)[1];
}"""

READ_DIALOG = r"""key => {
    const visible = e => Boolean(e && e.getClientRects().length &&
      getComputedStyle(e).visibility === 'visible' && !e.closest('[hidden]'));
    const clean = v => String(v ?? '').replace(/\s+/g,' ').trim();
    const all = [...document.querySelectorAll('input.itemClose')];
    const candidates = all.filter(e => e.name === 'visa[' + key + ']');
    const checks = candidates.filter(visible);
    const item = checks.length === 1 && candidates.length === 1 ? checks[0] : null;
    const dates = [...document.querySelectorAll('input[name="closing_date"]')].filter(visible);
    const submits = [...document.querySelectorAll('button[name="folderClosing"]')].filter(visible);
    const d = dates.length === 1 ? dates[0] : null;
    const s = submits.length === 1 ? submits[0] : null;
    const result = {
      date_visible: Boolean(d), date_editable: Boolean(d && !d.readOnly && !d.disabled),
      submit_visible: Boolean(s), submit_enabled: Boolean(s && !s.disabled),
      total_selectable_items: all.filter(visible).length,
      selected_items: all.filter(e => e.checked).length,
      matching_visa_checkboxes: checks.length,
      candidate_checkbox_enabled: Boolean(item && !item.disabled),
      existing_buying: null, existing_selling: null, existing_commission: null,
    };
    if (item) {
      const row = item.closest('tr'), table = item.closest('table');
      const headers = [...(table?.querySelectorAll('thead tr:last-child th') || [])]
        .map(e => clean(e.innerText).replace(/\*/g,'').toUpperCase());
      function val(aliases) {
        const index = headers.findIndex(h => aliases.includes(h));
        const cell = row?.cells[index];
        if (!cell) return null;
        const v = clean(cell.innerText);
        return /^-?[0-9,]+(?:\.[0-9]{1,2})?$/.test(v) ? v : null;
      }
      result.existing_buying = val(['BUYING']);
      result.existing_selling = val(['SELL','SELLING']);
      result.existing_commission = val(['COMMISSION']);
    }
    // This result confirms controls/identity, not pricing or permission.
    result.status = d && !d.disabled && !d.readOnly && s && !s.disabled &&
      item && !item.disabled && result.selected_items === 0
      ? 'controls_and_identity_verified' : 'review_required';
    return result;
}"""

async def probe_closing_dialog(page, folder, surface):
    report = {"version": DIALOG_PROBE_VERSION, "status": "not_applicable", "can_post": False}
    if not isinstance(surface, dict) or surface.get("target_section") != "visa":
        return report
    candidates = [t.get("candidate") for t in surface.get("service_tables", [])
                  if t.get("section") == "visa"]
    ordinal = candidates[0].get("row_ordinal") if (
        len(candidates) == 1 and isinstance(candidates[0], dict)) else None
    if type(ordinal) is not int or ordinal < 1:
        return dict(report, status="candidate_not_verified")
    u = urlparse(page.url)
    if (u.scheme != "https" or u.hostname != "travelresourcemanager.com" or
        u.username or u.password or u.port or
        u.path.rstrip("/") != f"/{folder}/manage-booking"):
        return dict(report, status="folder_not_verified")
    # The existing scanner already restricts POSTs. Temporarily block ALL
    # browser network during modal opening, and discard the UI before restore.
    if page.context.service_workers:
        return dict(report, status="service_worker_present")
    if await page.locator(DATE).count() or await page.locator(SUBMIT).count():
        return dict(report, status="dialog_already_open")
    key = await page.evaluate(VISA_KEY, ordinal)
    if not isinstance(key, str) or not re.fullmatch(r"[0-9]+", key):
        return dict(report, status="candidate_id_unverified")
    trigger = page.locator(TRIGGER + ":visible")
    if await trigger.count() != 1 or not await trigger.is_enabled():
        return dict(report, status="trigger_not_verified")
    async def block(route):
        await route.abort()
    context = page.context
    await context.set_offline(True)
    try:
        await page.route("**/*", block)
        try:
            await trigger.click(timeout=3000)
            await page.locator(SUBMIT).wait_for(state="visible", timeout=5000)
            return dict(report, **await page.evaluate(READ_DIALOG, key))
        except Exception:
            return dict(report, status="dialog_probe_failed")
        finally:
            # No closing date, row checkbox, save, or submit is ever modified.
            # Destroy the modal/document while still offline.
            try:
                await page.goto("about:blank", timeout=3000)
            except Exception:
                await page.close()
            if not page.is_closed():
                await page.unroute("**/*", block)
    finally:
        await context.set_offline(False)


OTHERS_DRAFT_DOM = r"""(request) => {
  const clean=v=>String(v??'').replace(/\s+/g,' ').trim();
  const norm=v=>clean(v).toUpperCase();
  const vis=e=>Boolean(e&&e.getClientRects().length&&
    getComputedStyle(e).visibility==='visible'&&!e.closest('[hidden]'));
  const locked=r=>Boolean(r.querySelector('.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'));
  const wanted=['X','DESCRIPTION','QTY','RATE','PAYABLE','VAT','TOTAL','COMM.','SELL','SUPPLIER'];
  const controls='input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]),select,textarea';
  const headers=t=>[...t.querySelectorAll('thead tr:last-child th')].map(
    c=>norm(c.innerText).replace(/\*/g,'').trim().replace(/^SUPLIER$/,'SUPPLIER'));
  const rows=t=>[...t.tBodies].flatMap(b=>[...b.rows]).filter(vis);
  const result=(status,more={})=>({status,...more});
  const fieldMap={description:1,quantity:2,rate:3,payable:4,vat:5,
    total:6,commission:7,selling:8,supplier:9};
  const amount=e=>{
    let v=clean(e?.value).replace(/^(?:GBP|CAD|USD|£|\$)\s*/, '');
    if(/^\([^()]+\)$/.test(v))v='-'+v.slice(1,-1);
    if(!/^-?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(v))return null;
    return Number(v.replace(/,/g,'')).toFixed(2);
  };
  const writable=e=>Boolean(e&&vis(e)&&!e.disabled&&!e.readOnly);
  const rowSignature=r=>JSON.stringify({
    html:[...r.cells].map(c=>clean(c.innerText)),locked:locked(r),
    fields:[...r.querySelectorAll('input,select,textarea')].map(e=>[
      e.name,e.value,e.checked,Boolean(e.disabled),Boolean(e.readOnly)
    ])
  });
  if(location.pathname.replace(/\/$/,'')!=='/'+request.folder+'/manage-booking')
    return result('folder_not_verified');
  const tables=[...document.querySelectorAll('table')].filter(
    t=>vis(t)&&JSON.stringify(headers(t))===JSON.stringify(wanted));
  if(tables.length!==1)return result('others_table_not_unique');
  const table=tables[0], current=rows(table);
  if(request.command==='capture'){
    if(current.length>200)return result('too_many_existing_rows');
    window.__spmsOthersDraftV1={table,previous:current,
      signatures:current.map(rowSignature),newRow:null,fields:null};
    return result('captured',{existing_rows:current.length});
  }
  const state=window.__spmsOthersDraftV1;
  if(!state||state.table!==table)return result('snapshot_not_verified');
  const same=state.previous.every((r,i)=>current.includes(r)&&
    rowSignature(r)===state.signatures[i]);
  if(!same)return result('existing_rows_changed');
  const added=current.filter(r=>!state.previous.includes(r));
  if(added.length!==1||current.length!==state.previous.length+1)
    return result('new_row_not_unique',{added_visible_rows:added.length});
  const row=added[0];
  if(locked(row)||row.cells.length!==wanted.length||
     [...row.cells].some(c=>c.colSpan!==1||c.rowSpan!==1)||
     !row.querySelector('button.removeRow,button.removeRowRecord,button.bg-danger'))
    return result('new_row_structure_unverified');
  const f={};
  for(const [key,index] of Object.entries(fieldMap)){
    const a=[...row.cells[index].querySelectorAll(controls)].filter(vis);
    if(a.length!==1)return result('field_not_unique',{field:key});
    f[key]=a[0];
  }
  if(f.supplier.tagName!=='SELECT' ||
     Object.entries(f).some(([key,e])=>key!=='supplier'&&
      !['INPUT','TEXTAREA'].includes(e.tagName)))
    return result('unsupported_field_type');
  if(state.newRow&&state.newRow!==row)return result('new_row_identity_changed');
  if(state.fields&&Object.keys(f).some(k=>state.fields[k]!==f[k]))
    return result('new_row_controls_changed');
  state.newRow=row;state.fields=f;
  const meta=Object.fromEntries(Object.entries(f).map(([k,e])=>[k,{
    tag:e.tagName.toLowerCase(),name:(e.name||'').replace(/\[\d+\]/g,'[ROW_ID]').replace(/\d{5,}/g,'[ID]').slice(0,140),
    type:e.getAttribute('type'),read_only:Boolean(e.readOnly),
    disabled:Boolean(e.disabled),editable:writable(e)
  }]));
  const matches=[...f.supplier.options].filter(o=>!o.disabled&&clean(o.value)&&
    norm(o.textContent)===norm(request.supplier));
  const report={added_visible_rows:1,existing_rows_unchanged:true,
    row_ordinal:current.indexOf(row)+1,fields:meta,supplier_options:f.supplier.options.length,
    exact_supplier_matches:matches.length};
  const baseValid=e=>writable(e)&&(e.tagName==='INPUT'||e.tagName==='TEXTAREA');
  const set=(e,v)=>{
    if(!writable(e))return false;
    e.value=String(v);
    for(const type of ['input','change','keyup','blur']){
      e.dispatchEvent(new Event(type,{bubbles:true}));
    }
    return true;
  };
  if(request.command==='prepare'){
    if(clean(f.description.value)||
       ['rate','payable','vat','total','commission','selling'].some(k=>
          clean(f[k].value)&&amount(f[k])!=='0.00'))
      return result('new_row_not_blank',report);
    if(!['description','quantity','rate','vat'].every(k=>baseValid(f[k]))||
       !writable(f.supplier)||!(baseValid(f.commission)||baseValid(f.selling)))
      return result('required_fields_not_editable',report);
    if(matches.length!==1)return result('exact_supplier_not_available',report);
    if(!request.invoice||clean(request.invoice)!==request.invoice||
       /[\r\n\x00-\x1f]/.test(request.invoice)||
       (f.description.maxLength>=0&&request.invoice.length>f.description.maxLength))
      return result('invoice_reference_not_supported',report);
    state.prepared=true;
    return result('row_fields_verified',report);
  }
  if(!state.prepared||matches.length!==1)return result('draft_not_prepared',report);
  const plan=request.plan||{};
  if(!/^[0-9]{1,12}\.\d{2}$/.test(plan.buying||'')||
     !/^[0-9]{1,12}\.\d{2}$/.test(plan.selling||'')||
     !/^-?[0-9]{1,12}\.\d{2}$/.test(plan.commission||'')||
     Number(plan.buying)<=0||Number(plan.selling)>Number(plan.buying)||
     Math.round(Number(plan.selling)*100)-Math.round(Number(plan.buying)*100)!==Math.round(Number(plan.commission)*100))
    return result('invalid_preview_plan',report);
  if(request.command==='fill_base'){
    if(!set(f.supplier,matches[0].value)||!set(f.description,request.invoice)||
       !set(f.quantity,'1')||!set(f.rate,plan.buying)||!set(f.vat,'0.00'))
      return result('base_fill_failed',report);
    state.baseFilled=true;
    return result('base_filled',report);
  }
  if(!state.baseFilled)return result('base_not_filled',report);
  if(request.command==='fill_payable'){
    if(amount(f.payable)!==plan.buying&&writable(f.payable))set(f.payable,plan.buying);
    return result('payable_checked',report);
  }
  if(request.command==='fill_commission'){
    if(writable(f.commission))set(f.commission,plan.commission);
    return result('commission_checked',report);
  }
  if(request.command==='fill_selling'){
    if(amount(f.selling)!==plan.selling&&writable(f.selling))set(f.selling,plan.selling);
    // Financial field handlers may also rewrite the description. Restore
    // the exact requested reference once, on the same new row, if needed.
    // The next command verifies reference AND all amounts after settling.
    if(norm(f.description.value)!==norm(request.invoice)){
      if(!set(f.description,request.invoice))return result('reference_restore_failed',report);
    }
    return result('selling_checked',report);
  }
  if(request.command==='verify'){
    const actual=Object.fromEntries(['quantity','rate','payable','vat','total','commission','selling'].map(k=>[k,amount(f[k])]));
    const supplierVerified=f.supplier.selectedOptions.length===1&&
      norm(f.supplier.selectedOptions[0].textContent)===norm(request.supplier)&&
      f.supplier.value===matches[0].value;
    // TRM may uppercase descriptions. Use the same full-reference
    // comparison as the persisted-row scanner and closing dialog.
    const actualReference=clean(f.description.value);
    const expectedReference=clean(request.invoice);
    const referenceVerified=Boolean(expectedReference&&
      norm(actualReference)===norm(expectedReference));
    const referenceMatchType=!actualReference?'missing':
      actualReference===expectedReference?'exact':
      referenceVerified?'case_normalized':'different';
    const ok=supplierVerified&&referenceVerified&&actual.quantity==='1.00'&&
      actual.rate===plan.buying&&actual.payable===plan.buying&&actual.vat==='0.00'&&
      actual.total===plan.buying&&actual.commission===plan.commission&&actual.selling===plan.selling;
    return result(ok?'draft_values_verified':'draft_values_mismatch',{
      ...report,reference_verified:referenceVerified,
      reference_match_type:referenceMatchType,
      reference_actual:actualReference.slice(0,200),
      reference_actual_truncated:actualReference.length>200,
      supplier_verified:supplierVerified,actual
    });
  }
  return result('unsupported_command');
}
"""

SERVICE_DRAFT_VERSION = "service-draft-preflight-v1"
SERVICE_DRAFT_DOM = r"""(req) => {
 const clean=v=>String(v??'').replace(/\s+/g,' ').trim(),norm=v=>clean(v).toUpperCase();
 const vis=e=>Boolean(e&&e.getClientRects().length&&getComputedStyle(e).visibility==='visible'&&!e.closest('[hidden]'));
 const lock=r=>Boolean(r.querySelector('.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'));
 const selector='input:not([type=hidden]):not([type=button]):not([type=submit]):not([type=checkbox]):not([type=radio]),select,textarea';
 const configs={
  visa:{prefix:'v',keys:['PAX','COUNTRY','VISA TYPE','TOTAL'],required:['PAX','COUNTRY'],ref:'PAX',refName:'pax'},
  transport:{prefix:'tr',keys:['VEHICLE TYPE','STATUS','TOTAL'],required:['FROM','TO','DATE','VEHICLE TYPE'],ref:'STATUS',refName:'status'}
 };
 const cfg=configs[req.section];
 const out=(status,data={})=>({status,...data});
 const amount=e=>{
  let v=clean(e?.value).replace(/^(?:GBP|CAD|USD|£|\$)\s*/,'');
  if(/^\([^()]+\)$/.test(v))v='-'+v.slice(1,-1);
  if(!/^-?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(v))return null;
  return Number(v.replace(/,/g,'')).toFixed(2);
 };
 if(!cfg||location.pathname.replace(/\/$/,'')!=='/'+req.folder+'/manage-booking')return out('folder_or_section_unverified');
 const headers=t=>[...t.querySelectorAll('thead tr:last-child th')].map(c=>norm(c.innerText).replace(/\*/g,'').trim().replace(/^SUPLIER$/,'SUPPLIER'));
 const tables=[...document.querySelectorAll('table')].filter(t=>vis(t)&&cfg.keys.every(k=>headers(t).includes(k)));
 if(tables.length!==1)return out('service_table_not_unique');
 const t=tables[0],h=headers(t);
 const rows=[...t.tBodies].flatMap(b=>[...b.rows]);
 const cell=(r,names)=>r.cells[h.findIndex(x=>names.includes(x))];
 const ctl=c=>{const a=[...(c?.querySelectorAll(selector)||[])].filter(vis);return a.length===1?a[0]:null};
 const val=c=>{const e=ctl(c);return clean(e?(e.tagName==='SELECT'?e.selectedOptions[0]?.textContent:e.value):c?.innerText)};
 const populated=c=>{const v=val(c);return !!v&&!/^(-+|0(?:\.0+)?|SELECT(?:\s.*)?|CHOOSE(?:\s.*)?)$/i.test(v)};
 const eligible=rows.filter(r=>vis(r)&&r.cells.length===h.length&&!lock(r)&&
  r.querySelector('button.removeRowRecord,button.removeRow,button.bg-danger')&&cfg.required.every(k=>populated(cell(r,[k]))));
 const state=window.__spmsServiceDraftV1;
 const writable=e=>Boolean(e&&vis(e)&&!e.readOnly&&!e.disabled);
 const pairs=(form)=>[...form.querySelectorAll('input[name],select[name],textarea[name]')];
 const signature=e=>[e.name,e.value,Boolean(e.checked),Boolean(e.disabled),Boolean(e.readOnly)];
 const amountFields=['payable','vat','total','commission','selling'];
 // Only these exact, read-only folder summary controls may recalculate.
 // Their values must track the observed delta of the selected service.
 
 
 const summarySpecs={

    BUYING:{
        name:'f[buy]',
        metric:'total'
    },

    SELLING:{
        name:'f[sell]',
        metric:'selling'
    },

    COMMISSION:{
        name:'f[comm]',
        metric:'commission'
    },

    RECIEVEABLE:{
        name:'receivable',
        metric:'selling'
    },

    balanceAmt:{
        name:'balance',
        metric:'selling'
    }

};

 
 const cents=v=>v===null?null:Math.round(Number(v)*100);
 const getAmounts=f=>Object.fromEntries(amountFields.map(k=>[k,amount(f[k])]));
 const supplierLabel=e=>clean(e.selectedOptions[0]?.textContent);
 if(req.command==='capture'){
  const offset=req.offset??0;
  if(!Number.isInteger(offset)||offset<0||offset>9)return out('service_offset_unverified');
  const row=eligible[offset];
  if(!row)return out('populated_service_not_available',{candidate_count:eligible.length});
  const cols={reference:[cfg.ref],supplier:['SUPPLIER'],payable:['PAYABLE'],vat:['VAT'],total:['TOTAL'],commission:['COMM.'],selling:['SELL','SELLING']};
  const names={reference:cfg.refName,supplier:'supplier',payable:'payable',vat:'vat',total:'amount',commission:'commission',selling:'selling'};
  const f=Object.fromEntries(Object.entries(cols).map(([k,v])=>[k,ctl(cell(row,v))]));
  const m=f.payable?.name.match(new RegExp('^'+cfg.prefix+'\\[([0-9]{1,20})\\]\\[payable\\]$'));
  if(!m||Object.entries(f).some(([k,e])=>!e||e.name!==cfg.prefix+'['+m[1]+']['+names[k]+']')||
     f.supplier.tagName!=='SELECT'||Object.keys(f).filter(k=>k!=='supplier').some(k=>f[k].tagName!=='INPUT'))
    return out('service_identity_unverified');
  const key=m[1];
  if(req.key&&req.key!==key)return out('approved_service_no_longer_first',{candidate_key:key});
  if(!['reference','supplier','payable','vat'].every(k=>writable(f[k]))||
      !(writable(f.commission)||writable(f.selling))||f.total.disabled)return out('required_fields_not_editable');
  const b=document.querySelector('button#submitHandle[name="folderData"]'),form=b?.form;
  if(!form||!form.contains(row)||Object.values(f).some(e=>e.form!==form))return out('service_form_not_verified');
  const oldRef=clean(f.reference.value),invoice=clean(req.invoice);
  if(!invoice||invoice!==req.invoice||/[\r\n\x00-\x1f]/.test(req.invoice)||invoice.includes(' / '))
    return out('invoice_reference_not_supported');
  // Preserve the full passenger text. Do not replace any existing linked
  // reference; an ambiguous previously annotated passenger needs review.
  if(req.section==='visa'&&(!oldRef||oldRef.includes(' / ')))return out('visa_reference_already_annotated');
  const reference=req.section==='visa'?oldRef+' / '+invoice:invoice;
  if(f.reference.maxLength>=0&&reference.length>f.reference.maxLength)return out('invoice_reference_too_long');
  const exactOptions=e=>[...e.options].filter(o=>norm(o.textContent)===norm(req.supplier));
  const usableOptions=e=>exactOptions(e).filter(o=>!o.disabled&&clean(o.value));
  const distinctValues=a=>new Set(a.map(o=>o.value)).size;
  const allMatches=usableOptions(f.supplier);
  // Optional explicitly chosen ID, restricted to the approved batch by Python.
  // It must still be an available option bearing the exact supplier label.
  const matches=req.approved_supplier_id
    ?allMatches.filter(o=>o.value===req.approved_supplier_id):allMatches;
  // Duplicate option elements with the *same* exact label and internal
  // value still designate one supplier. Different IDs remain ambiguous.
  if(distinctValues(matches)!==1){
    const words=norm(req.supplier).split(' ').filter(w=>w.length>=3&&
      !['TRANSPORT','TRAVEL','TRAVELS','TOURS','TOUR','HOTEL','HOTELS','LTD','LIMITED','COMPANY','INTERNATIONAL','PRIVATE'].includes(w));
    const check=(r,i)=>{
      const e=ctl(cell(r,['SUPPLIER']));
      if(e?.tagName!=='SELECT')return {eligible_row:i+1,select_found:false};
      const exact=exactOptions(e),usable=usableOptions(e);
      const similar=[...new Set([...e.options].map(o=>clean(o.textContent)).filter(x=>
         words.some(w=>norm(x).includes(w))))].slice(0,6).map(x=>x.slice(0,120));
      return {eligible_row:i+1,table_row_ordinal:rows.indexOf(r)+1,select_found:true,
        selected_supplier:supplierLabel(e).slice(0,200),option_count:e.options.length,
        exact_label_count:exact.length,usable_exact_count:usable.length,
        distinct_exact_suppliers:distinctValues(usable),exact_supplier_ids:[...new Set(usable.map(o=>o.value))],similar_supplier_labels:similar};
    };
    return out('exact_supplier_not_available',{candidate_key:key,section:req.section,
      candidate_ordinal:rows.indexOf(row)+1,exact_supplier_matches:matches.length,
      supplier_diagnostic:{selected:check(row,offset),eligible_rows:eligible.slice(0,10).map(check)}});
  }
  const before=getAmounts(f);
  if(Object.values(before).some(v=>v===null))return out('existing_amounts_unverified');
  const controls=pairs(form);
  if(controls.length>20000||Object.values(f).some(e=>!controls.includes(e)))return out('service_form_too_large');
  const allowed=Object.values(f);
  const baseline=controls.map(e=>({e,sig:signature(e)}));
  const summaries=new Map();
  for(const [id,spec] of Object.entries(summarySpecs)){
    const matching=controls.filter(e=>e.id===id&&e.name===spec.name);
    if(matching.length>1)return out('summary_control_not_unique');
    const e=matching[0];
    if(e&&e.tagName==='INPUT'&&e.getAttribute?.('type')==='text'&&e.readOnly&&!e.disabled&&
        !e.closest('table')&&!allowed.includes(e)){
      summaries.set(e,{id,name:spec.name,metric:spec.metric,initial:cents(amount(e))});
    }
  }
  // Candidate signature is hashed immediately in Python and never stored or
  // logged raw; it binds all row controls, including untouched metadata.
  const candidateSignature=JSON.stringify({
    original:[...row.querySelectorAll('input,select,textarea')].map(signature),
    selected_supplier_id:matches[0].value
  });
  window.__spmsServiceDraftV1={row,form,fields:f,allowed,baseline,summaries,initialAmounts:before,key,reference,
     supplierValue:matches[0].value,initialReference:oldRef,section:req.section,verified:false};
  return out('captured',{candidate_key:key,section:req.section,candidate_signature:candidateSignature,
      selected_supplier_id:matches[0].value,expected_reference_normalized:norm(reference),before_values:{supplier:supplierLabel(f.supplier),...before,
      transport_status:req.section==='transport'?oldRef.slice(0,200):null},candidate_ordinal:rows.indexOf(row)+1});
 }
 if(!state||state.section!==req.section||!eligible.includes(state.row)||state.row!==eligible[req.offset??0])
   return out('service_candidate_changed');
 const f=state.fields;
 const verifiedSummary=(e,before,now)=>{
  const rule=state.summaries.get(e);
  if(!rule||e.id!==rule.id||e.name!==rule.name||e.tagName!=='INPUT'||e.getAttribute?.('type')!=='text'||!e.readOnly||e.disabled||e.closest('table')||
      before.some((v,i)=>i!==1&&v!==now[i]))return false;
  const initial=rule.initial;
  const old=cents(state.initialAmounts[rule.metric]);
  const current=cents(amount(f[rule.metric]));
  const actual=cents(amount(e));
  return [initial,old,current,actual].every(Number.isSafeInteger)&&
      actual===initial+current-old;
 };
 const difference=()=>{
  const current=pairs(state.form),found=[];
  const name=v=>clean(v).replace(/\[\d+\]/g,'[ROW_ID]').replace(/\d{5,}/g,'[ID]').slice(0,140);
  const describe=(e,before,after,kind)=>{
    const n=e.name||'';
    const parent=e.closest('tr');
    const financial=/(?:amount|payable|total|commission|selling|balance|buying|vat|fare|tax|rate|sell|receivable|recieveable)/i.test(n+' '+(e.id||'')+' '+(e.className||''));
    const d={name:name(n),id:name(e.id),class_name:name(e.className),tag:String(e.tagName||'').toLowerCase(),
      type:e.getAttribute?.('type')||null,kind,read_only:Boolean(e.readOnly),disabled:Boolean(e.disabled),
      scope:state.allowed.includes(e)?'approved_control':
        parent===state.row?'same_service_row':parent?'other_table_row':'outside_service_table'};
    if(before&&after){
      d.changes=['name','value','checked','disabled','read_only'].filter((_,i)=>before[i]!==after[i]);
      if(financial&&d.changes.includes('value')){
         d.before_amount=amount({value:before[1]});
         d.after_amount=amount({value:after[1]});
      }
    }
    return d;
  };
  for(const o of state.baseline){
    if(!current.includes(o.e)){found.push(describe(o.e,o.sig,null,'removed'));continue;}
    const now=signature(o.e);
    const dif=now.some((v,i)=>v!==o.sig[i]&&!(i===1&&state.allowed.includes(o.e)));
    if(dif&&!verifiedSummary(o.e,o.sig,now))found.push(describe(o.e,o.sig,now,'changed'));
  }
  const original=new Set(state.baseline.map(o=>o.e));
  for(const e of current)if(!original.has(e))found.push(describe(e,null,null,'added'));
  return found;
 };
 const differences=difference();
 if(differences.length)return out('unrelated_fields_changed',{
    failed_command:req.command,changed_control_count:differences.length,
    changed_controls:differences.slice(0,18),changed_controls_truncated:differences.length>18
 });
 const unchanged=()=>difference().length===0;
 const p=req.plan||{};
 if(!/^[0-9]{1,12}\.\d{2}$/.test(p.buying||'')||!/^[0-9]{1,12}\.\d{2}$/.test(p.selling||'')||
   !/^-?[0-9]{1,12}\.\d{2}$/.test(p.commission||'')||
   Number(p.buying)<=0||Number(p.selling)>Number(p.buying)||
   Math.round(Number(p.selling)*100)-Math.round(Number(p.buying)*100)!==Math.round(Number(p.commission)*100))
    return out('invalid_preview_plan');
 const set=(e,v)=>{if(!writable(e))return false;e.value=String(v);
    for(const type of ['input','change','keyup','blur'])e.dispatchEvent(new Event(type,{bubbles:true}));
    return true;};
 if(req.command==='fill_base'){
    if(!set(f.supplier,state.supplierValue)||!set(f.reference,state.reference)||
      !set(f.payable,p.buying)||!set(f.vat,'0.00'))return out('base_fill_failed');
    return out('base_filled');
 }
 if(req.command==='fill_commission'){
    if(writable(f.commission))set(f.commission,p.commission);
    return out('commission_checked');
 }
 if(req.command==='fill_selling'){
    if(amount(f.selling)!==p.selling&&writable(f.selling))set(f.selling,p.selling);
    if(norm(f.reference.value)!==norm(state.reference)&&!set(f.reference,state.reference))return out('reference_restore_failed');
    return out('selling_checked');
 }
 if(req.command==='verify'){
    const actual=getAmounts(f);
    const supplierVerified=f.supplier.selectedOptions.length===1&&f.supplier.value===state.supplierValue&&norm(supplierLabel(f.supplier))===norm(req.supplier);
    const referenceVerified=norm(f.reference.value)===norm(state.reference);
    const ok=unchanged()&&supplierVerified&&referenceVerified&&actual.payable===p.buying&&
      actual.vat==='0.00'&&actual.total===p.buying&&actual.commission===p.commission&&actual.selling===p.selling;
    const summaryOk=[...state.summaries.keys()].every(e=>{
       const o=state.baseline.find(o=>o.e===e);
       return o&&verifiedSummary(e,o.sig,signature(e));
    });
    state.verified=ok&&summaryOk;
    state.verifiedDerived=state.verified?[...state.summaries.keys()]:[];
    state.verifiedSignatures=state.verified?[...state.allowed,...state.verifiedDerived].map(e=>signature(e)):null;
    return out(state.verified?'draft_values_verified':ok?'summary_calculation_unverified':'draft_values_mismatch',{candidate_key:state.key,section:req.section,
        actual,reference_verified:referenceVerified,supplier_verified:supplierVerified,
        unrelated_fields_unchanged:unchanged(),summary_calculations_verified:summaryOk,
        verified_summary_controls:state.verifiedDerived.map(e=>({id:e.id,name:e.name,
          before_amount:amount({value:state.baseline.find(o=>o.e===e).sig[1]}),after_amount:amount(e)}))});
 }
 return out('unsupported_command');
}"""

OTHERS_PROBE_VERSION = "others-draft-preflight-v3"

def others_preview_plan(row, raw, repeated_folder=False, group_net=None, existing_service=False, reserved_slots=0):
    """Only derive a provisional positive delta from a reconciled folder."""
    if not isinstance(raw, dict) or not raw.get("verified"):
        return None
    surface=raw.get("action_surface")
    if not isinstance(surface,dict):
        return None
    target=surface.get("target_section")
    if target not in ("hotel","tickets","transport","visa","others"):
        return None
    tables=surface.get("service_tables")
    if not isinstance(tables,list):
        return None
    targets=[t for t in tables if t.get("section")==target]
    others=[t for t in tables if t.get("section")=="others"]
    if existing_service:
        if target not in ("visa","transport") or len(targets)!=1 or not targets[0].get("candidate"):
            return None
    else:
        if len(targets)>1 or len(others)!=1:
            return None
        if targets and (targets[0].get("candidate") is not None or
                        targets[0].get("unlocked_populated_rows")!=0):
            # Offline preview only. At posting, the original live check still
            # requires all earlier slots to be locked before using Others.
            count=targets[0].get("unlocked_populated_rows")
            if not (repeated_folder and group_net is None and target in ("visa","transport")
                    and type(count) is int and 0<count<=reserved_slots<=9):
                return None
    sections=raw.get("sections",{})
    if not sections or any(s.get("ambiguous") or s.get("matched_unlocked")!=0
                           for s in sections.values()):
        return None
    d=result_for(row,raw,False).get("details",{})
    if not d.get("historical_credit_notes_verified") or not raw.get("booked_by"):
        return None
    try:
        base=BASES.get(raw.get("prefix"))
        amount=money(row["source_amount"])
        target_amount=money(d["target_in_base"])
        balance=money(d["available_balance_observed"])
        net=money(d["verified_net_buying"])
        # A repeated-folder row is an independent payment instruction,
        # not a cumulative invoice target. At scan time require NO matching
        # history; at execution use only verified preceding group postings.
        if repeated_folder or group_net is not None:
            match_count=sum(len(x.get("matched_locked", [])) for x in sections.values())
            history=d["credit_history"]
            if (money(history["observed_matched_credit_buying"])!=0
                    or history["matched_reference_records"]!=0):
                return None
            if group_net is None:
                if net!=0 or match_count!=0:
                    return None
            elif net!=money(group_net):
                return None
            delta=target_amount
        else:
            delta=target_amount-net
        if base is None or amount<=0 or target_amount<=0 or delta<=0:
            return None
        selling=min(delta,max(balance,Decimal("0.00")))
        return {"base_currency":base,"buying":str(delta),
                "selling":str(selling),"commission":str(selling-delta),
                "loss_approval_required":selling<delta}
    except (KeyError,ValueError,InvalidOperation,TypeError):
        return None


async def probe_others_draft(page, row, job, raw, repeated_folder=False, reserved_slots=0):
    """Add and fill exactly one new row offline, then destroy the page.

    Never save the booking, select a closing checkbox, set the closing date,
    or submit a closing. No raw supplier IDs or page content leave the probe.
    """
    report={"version":OTHERS_PROBE_VERSION,"status":"not_applicable",
            "can_post":False,"save_attempted":False}
    plan=others_preview_plan(row,raw,repeated_folder,reserved_slots=reserved_slots)
    if plan is None:
        return report
    folder=row["folder"]
    u=urlparse(page.url)
    if (u.scheme!="https" or u.hostname not in HOSTS or u.port is not None
            or u.username or u.password or u.path.rstrip("/")!=f"/{folder}/manage-booking"):
        return dict(report,status="folder_not_verified")
    report["planned_amounts"]=plan
    report["shared_folder_probe"]=bool(repeated_folder)
    if page.context.service_workers:
        return dict(report,status="service_worker_present")
    if await page.locator(DATE).count() or await page.locator(SUBMIT).count():
        return dict(report,status="dialog_already_open")
    trigger=page.locator("button:visible").filter(has_text=re.compile(r"^\s*Add More Others\s*$",re.I))
    if await trigger.count()!=1 or not await trigger.is_enabled():
        return dict(report,status="add_button_not_verified")
    invoice=row.get("supplier_invoice")
    supplier=job.get("supplier")
    if not isinstance(invoice,str) or not invoice.strip() or not isinstance(supplier,str) or not supplier.strip():
        return dict(report,status="missing_supplier_or_reference")
    req={"folder":folder,"invoice":invoice,"supplier":supplier,"plan":plan}
    ctx=page.context
    safe_to_restore=False
    await ctx.set_offline(True)
    try:
        async def block(route):
            await route.abort()
        await page.route("**/*",block)
        try:
            async def command(name):
                result=await asyncio.wait_for(page.evaluate(OTHERS_DRAFT_DOM,dict(req,command=name)),timeout=5)
                if not isinstance(result,dict):
                    raise ValueError("Invalid draft diagnostic")
                return result
            baseline=await command("capture")
            if baseline.get("status")!="captured":
                return dict(report,**baseline)
            await trigger.click(timeout=3000)
            # Local template creation may be asynchronous. No request can
            # reach TRM while the context is offline and all routes abort.
            prepared={}
            for _ in range(5):
                await asyncio.sleep(.25)
                prepared=await command("prepare")
                if prepared.get("status")!="new_row_not_unique":
                    break
            if prepared.get("status")!="row_fields_verified":
                return dict(report,**prepared)
            for name,expected in (("fill_base","base_filled"),
                                  ("fill_payable","payable_checked"),
                                  ("fill_commission","commission_checked"),
                                  ("fill_selling","selling_checked")):
                step=await command(name)
                if step.get("status")!=expected:
                    return dict(report,**step)
                await asyncio.sleep(.35)
            return dict(report,**await command("verify"))
        except Exception:
            return dict(report,status="draft_probe_failed")
        finally:
            # Destroy the unsaved row (and all page state) BEFORE going online.
            try:
                await page.goto("about:blank",timeout=3000)
            except Exception:
                await page.close(run_before_unload=False)
            if not page.is_closed() and page.url!="about:blank":
                await page.close(run_before_unload=False)
            safe_to_restore=page.is_closed() or page.url=="about:blank"
            if not safe_to_restore:
                raise RuntimeError("Could not safely discard draft")
            if not page.is_closed():
                await page.unroute("**/*",block)
    finally:
        if safe_to_restore:
            await ctx.set_offline(False)
        else:
            # Do not resume connectivity with any unsaved draft present.
            await ctx.close()



def service_hash(value):
    if not isinstance(value,str) or not value or len(value)>100000:
        raise ValueError("Service signature not verified")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# Only set this after an administrator verifies the correct BASMA TRANSPORT
# master supplier ID. Empty string deliberately leaves duplicate IDs blocked.
# This exception is scoped to the one explicitly reviewed batch and row type.
BASMA_TRANSPORT_APPROVED_ID = "337"

def approved_supplier_id(row,job,section):
    if (job.get("batch_id",job.get("id"))=="42d276a1-59a9-464f-91f4-7aa7d985c189"
            and row.get("folder")=="123646" and norm(row.get("supplier_invoice"))=="SI-14812"
            and norm(job.get("supplier"))=="BASMA TRANSPORT" and section=="transport"
            and re.fullmatch(r"[0-9]{1,20}",BASMA_TRANSPORT_APPROVED_ID)):
        return BASMA_TRANSPORT_APPROVED_ID
    return None


async def prepare_existing_service(page,row,job,plan,section,offset=0,approved=None):
    """Offline UI-only preparation shared by scan and live execution.

    Return a verified draft and hashed original candidate. Never store a
    passenger name or raw row signature in Supabase or logs.
    """
    req={"folder":row["folder"],"invoice":row["supplier_invoice"],"supplier":job["supplier"],
         "section":section,"offset":offset,"plan":plan}
    choice=approved_supplier_id(row,job,section)
    if choice: req["approved_supplier_id"]=choice
    if approved:
        req["key"]=approved["service_key"]
    async def cmd(name):
        response=await asyncio.wait_for(page.evaluate(SERVICE_DRAFT_DOM,dict(req,command=name)),timeout=5)
        if not isinstance(response,dict):
            raise ValueError("Service diagnostic invalid")
        return response
    opened=await cmd("capture")
    if opened.get("status")!="captured":
        return opened
    # Raw signatures (including passenger information) stay in local memory.
    got_hash=service_hash(opened.pop("candidate_signature",None))
    ref_hash=service_hash(opened.pop("expected_reference_normalized",None))
    meta=dict(opened,candidate_hash=got_hash,expected_reference_hash=ref_hash)
    if approved and (got_hash!=approved["service_candidate_hash"]
                     or ref_hash!=approved["expected_reference_hash"]):
        return dict(meta,status="approved_service_changed")
    for name,expected in (("fill_base","base_filled"),("fill_commission","commission_checked"),
                          ("fill_selling","selling_checked")):
        step=await cmd(name)
        if step.get("status")!=expected:return dict(meta,**step)
        await asyncio.sleep(.35)
    return dict(meta,**await cmd("verify"))



async def inspect_saved_service(page,row,job,raw,report,section):
    """Inspect persisted values only. Never edit a previously linked service."""
    from closing_live import FIND_SERVICE, RECORDS, amounts_match
    out=dict(report,section=section,status='saved_history_unverified',saved_only=True)
    d=result_for(row,raw,False)['details']
    h=d['credit_history']
    sections=raw['sections']
    if (not raw.get('booked_by') or not norm(job.get('supplier')) or not norm(row.get('supplier_invoice'))
        or d.get('historical_credit_notes_verified') is not True or h['status']!='history_verified'
        or h['matched_reference_records']!=0 or money(h['observed_matched_credit_buying'])!=0
        or money(d['verified_net_buying'])!=0 or sections[section]['matched_unlocked']!=1
        or any(v['ambiguous'] or v['matched_locked'] or v['matched_unlocked']!=int(k in ('visa','transport'))
               for k,v in sections.items()) or not {'visa','transport'}.issubset(sections)):
        return out
    amount=money(d['target_in_base'])
    if amount<=0 or money(d['available_balance_observed'])<amount:
        return dict(out,status='saved_balance_insufficient')
    plan=dict(buying=str(amount),selling=str(amount),commission='0.00',base_currency=BASES[raw['prefix']],loss_approval_required=False)
    prefix='v' if section=='visa' else 'tr'
    candidates=await page.evaluate(r"""prefix=>[...document.querySelectorAll('select[name]')].flatMap(e=>{
        const m=e.name.match(/^(v|tr)\[([0-9]{1,20})\]\[supplier\]$/);
        return m&&m[1]===prefix&&e.selectedOptions.length===1&&e.getClientRects().length&&
          e.closest('tr')?.querySelector('button.removeRowRecord,button.removeRow,button.bg-danger')?[[m[2],e.value]]:[]})""",prefix)
    if not 1<=len(candidates)<=100:return dict(out,status='saved_controls_unverified')
    matches=[]
    for key,sid in candidates:
        if not re.fullmatch('[0-9]{1,20}',sid):continue
        req=dict(section=section,key=key,supplier=job['supplier'],invoice=row['supplier_invoice'],locked=False,approved_supplier_id=sid)
        data=await page.evaluate(FIND_SERVICE,req)
        if data:matches.append((key,sid,data))
    if len(matches)!=1:return dict(out,status='saved_identity_unverified')
    key,sid,data=matches[0]
    if not amounts_match(data,plan) or money(data['payable'])!=amount or money(data['vat'])!=0:
        return dict(out,status='saved_amounts_differ')
    records=await page.evaluate(RECORDS)
    if not isinstance(records,list) or len(records)>100 or len({r['record_number'] for r in records})!=len(records):return out
    if any(money(r['buying'])==amount for r in records):return dict(out,status='possible_prior_receipt')
    return dict(out,status='saved_values_verified',candidate_key=key,selected_supplier_id=sid,
        candidate_hash=service_hash(json.dumps([sid,data],sort_keys=True)),expected_reference_hash=service_hash(data['reference_normalized']),
        reference_verified=True,supplier_verified=True,unrelated_fields_unchanged=True,planned_amounts=plan,
        baseline_receipts=sorted(r['record_number'] for r in records))

async def probe_existing_service(page,row,job,raw,repeated_folder=False,offset=0):
    report={"version":SERVICE_DRAFT_VERSION,"diagnostic_version":"service-diagnostic-v3","status":"not_applicable","can_post":False,
            "save_attempted":False,"shared_folder_probe":bool(repeated_folder)}
    # Current live group authorizer supports existing Visa/Transport rows.
    target=selected_service_section(row.get('payment_for'))
    if not target:return report
    if target and raw.get('sections',{}).get(target,{}).get('matched_unlocked'):
        if not repeated_folder:return report
        return await inspect_saved_service(page,row,job,raw,report,target)
    plan=others_preview_plan(row,raw,repeated_folder=True,existing_service=True)
    if plan is None:return report
    section=raw["action_surface"]["target_section"]
    u=urlparse(page.url)
    if (u.scheme!="https" or u.hostname not in HOSTS or u.port is not None or u.username or u.password
            or u.path.rstrip("/")!=f"/{row['folder']}/manage-booking"):
        return dict(report,status="folder_not_verified")
    if page.context.service_workers:return dict(report,status="service_worker_present")
    if await page.locator(DATE).count() or await page.locator(SUBMIT).count():
        return dict(report,status="dialog_already_open")
    report["planned_amounts"]=plan
    report["section"]=section
    ctx=page.context
    discarded=False
    await ctx.set_offline(True)
    try:
        async def block(route):await route.abort()
        await page.route("**/*",block)
        try:
            return dict(report,**await prepare_existing_service(page,row,job,plan,section,offset=offset))
        except Exception:
            return dict(report,status="service_draft_probe_failed")
        finally:
            try:await page.goto("about:blank",timeout=3000)
            except Exception:await page.close(run_before_unload=False)
            if not page.is_closed() and page.url!="about:blank":await page.close(run_before_unload=False)
            discarded=page.is_closed() or page.url=="about:blank"
            if discarded and not page.is_closed():await page.unroute("**/*",block)
    finally:
        if discarded:await ctx.set_offline(False)
        else:await ctx.close()


def selected_service_section(payment_for):
    p=norm(payment_for)
    if p in ("VISA","VISAS"):return "visa"
    if p in ("TRANSPORT","TRANSFER","TRANSFERS"):return "transport"
    return None


async def inspect(page, row, job, include_action_surface=False, repeated_folder=False, service_offset=0):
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
            # Wait briefly for the load event before deciding that a section
            # has been omitted. A timeout does not prove absence.
            try:
                await page.wait_for_load_state("load", timeout=5000)
            except Exception:
                pass
            try:
                raw["credit_history"] = await asyncio.wait_for(
                    page.evaluate(READ_CREDIT_HISTORY, request), timeout=5)
            except Exception:
                raw["credit_history"] = {"status": "history_read_failed"}
            if include_action_surface:
                try:
                    raw["action_surface"] = await asyncio.wait_for(
                        page.evaluate(READ_ACTION_SURFACE, request), timeout=5)
                except Exception:
                    raw["action_surface"] = {"status": "probe_failed"}
                try:
                    surface = raw["action_surface"]
                    surface["others_draft_probe"] = await probe_others_draft(page,row,job,raw,repeated_folder,service_offset)
                except Exception:
                    raw["action_surface"]["others_draft_probe"] = {
                        "version": OTHERS_PROBE_VERSION,
                        "status": "draft_probe_failed", "can_post": False}
                # Attempt existing-service draft only if the Others probe did
                # not prepare or destroy a document.
                if not page.is_closed() and page.url != "about:blank":
                    try:
                        surface["service_draft_probe"] = await probe_existing_service(page,row,job,raw,repeated_folder,service_offset)
                    except Exception:
                        surface["service_draft_probe"] = {
                            "version":SERVICE_DRAFT_VERSION,"status":"service_draft_probe_failed","can_post":False}
                # Probes destroy all unsaved state before reconnecting.
                if not page.is_closed() and page.url != "about:blank":
                    try:
                        surface = raw["action_surface"]
                        surface["dialog_probe"] = await probe_closing_dialog(page, folder, surface)
                    except Exception:
                        raw["action_surface"]["dialog_probe"] = {
                            "version": DIALOG_PROBE_VERSION,
                            "status": "dialog_probe_failed", "can_post": False}
        return raw
    except Exception:
        return None


async def run_closing_scan(queue, env, invoice_posting_enabled):
    # Lazy import avoids changing worker.py or check_queue.py. Install SQL
    # and closing_live.py before replacing this scanner.
    from closing_live import run_live_if_pending
    if await run_live_if_pending(queue, env, invoice_posting_enabled):
        return
    print(f"TRM closing scanner version: {SCANNER_VERSION}; {DIALOG_PROBE_VERSION}; {OTHERS_PROBE_VERSION}; {SERVICE_DRAFT_VERSION}", flush=True)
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
                folder_counts = Counter(r["folder"] for r in rows)
                deadline = asyncio.get_running_loop().time() + 12*60
                results = []
                service_offsets=Counter()
                for index, row in enumerate(rows):
                    kind=selected_service_section(row.get("payment_for"))
                    scope=(row["folder"],kind)
                    service_offset=service_offsets[scope]
                    if asyncio.get_running_loop().time() < deadline:
                        current_folder = row["folder"]
                        lookup_stats.clear()
                        if page.is_closed():
                            page = await browser.context.new_page()
                            await page.route("**/*", read_only)
                        # Verify each eligible supplier payment row within the scan time budget.
                        raw = await inspect(page, row, job,
                            include_action_surface=folder_counts[row["folder"]] <= 10 and job["mode"] == "supplier_payment",
                            repeated_folder=folder_counts[row["folder"]] > 1,service_offset=service_offset)
                        if isinstance(raw, dict) and raw.get("verified"):
                            raw["agent_lookup_diagnostic"] = dict(lookup_stats)
                        # Only a verified service actually reserves a populated slot.
                        if kind and isinstance(raw,dict) and raw.get("verified"):
                            probe=(raw.get("action_surface") or {}).get("service_draft_probe") or {}
                            if probe.get("status")=="draft_values_verified" and probe.get("section")==kind:
                                service_offsets[scope]+=1
                        result = result_for(row, raw, counts[(row["folder"], norm(row["supplier_invoice"]))] > 1)
                    else:
                        result = {"row_id": row["id"], "status": "needs_review",
                                  "message": "Scan time budget reached; split into smaller batches."}
                    results.append(result)
                    await queue.heartbeat("processing", invoice_posting_enabled)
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
