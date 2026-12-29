"""Controlled positive zero-loss Others closing pilot.

Explicit admin queue + separate closing posting flag. No retry after any
possible write. Only validated lookups, edit-lock requests and approved save/close POSTs may leave
the page. Never print raw request bodies, browser errors or record content.
"""
import asyncio
import json
import re
import tempfile
from collections import Counter
from datetime import date, datetime
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qsl, urlparse, urljoin

from trm_browser import BrowserManager
from closing_scan import (approved_supplier_id,
    ORIGIN, HOSTS, DATE, SUBMIT, TRIGGER, READ_ACTION_SURFACE, OTHERS_DRAFT_DOM,
    inspect, money, norm, others_preview_plan, result_for, handle_read_only_route,
    prepare_existing_service, service_hash
)

VERSION="closing-live-group-v8-verified-form"

def valid_url(url,folder,allow_ajax=False):
    try:
        u=urlparse(url)
        return (u.scheme=="https" and u.hostname in HOSTS and
            u.port is None and not any((u.username,u.password,u.query,u.fragment)) and
            (u.path.rstrip("/")==f"/{folder}/manage-booking" or
             (allow_ajax and u.path=="/ajax.php")))
    except ValueError:
        return False

def posted_pairs(request):
    """Decode bounded form data only. Do not log or return it outside memory."""
    try:
        body=request.post_data_buffer
        if not isinstance(body,bytes) or not 0<len(body)<=2_000_000:
            return None
        ct=request.headers.get("content-type","")
        if ct.split(";",1)[0].strip().lower()=="application/x-www-form-urlencoded":
            return parse_qsl(body.decode("utf-8"),keep_blank_values=True,
                             encoding="utf-8",errors="strict",max_num_fields=20000)
        if ct.lower().startswith("multipart/form-data;") and "\n" not in ct and "\r" not in ct:
            msg=BytesParser(policy=policy.default).parsebytes(
                ("Content-Type: "+ct+"\r\nMIME-Version: 1.0\r\n\r\n").encode()+body)
            if not msg.is_multipart():return None
            pairs=[]
            for part in msg.iter_parts():
                key=part.get_param("name",header="content-disposition")
                if not isinstance(key,str) or not key or len(pairs)>=20000:return None
                raw=part.get_payload(decode=True)
                if part.get_filename() is not None:
                    if part.get_filename() or raw:return None
                    value=""
                else:value=raw.decode("utf-8")
                pairs.append((key,value))
            return pairs
    except Exception:
        return None
    return None

def matches_save(request,folder,snapshot):
    if not valid_url(request.url,folder,True) or request.url.rstrip("/")!=snapshot["action"].rstrip("/"):
        return False
    actual=posted_pairs(request)
    if actual is None:return False
    found=Counter(actual)
    return any(found==Counter(tuple(p) for p in form) for form in snapshot["forms"])

def matches_close(request,folder,selection):
    if not valid_url(request.url,folder,True):return False
    pairs=posted_pairs(request)
    if pairs is None:return False
    fields={}
    for k,v in pairs:
        fields.setdefault(k,[]).append(v)
    name=selection["checkbox_name"]
    if fields.get(name)!=[selection["checkbox_value"]] or fields.get("closing_date")!=[selection["date_value"]]:
        return False
    if any(k in fields for k in selection["other_checkbox_names"]):return False
    # Only the one selected closing item plus simple metadata. If the live
    # site uses another encoding, fail closed for operator review.
    allowed={name,"closing_date","h","folder","folder_id","folderId","folderClosing","csrf_token","_token"}
    # Some TRM forms serialize a separate action marker. Bind it to the
    # inspected form and require the exact approved destination and totals.
    if 'folderClosingBtn' in fields:
        marker=selection.get('closing_action_marker')
        if (not isinstance(marker,str) or len(marker)>64 or
            request.url!=selection.get('closing_form_url') or
            fields['folderClosingBtn'] not in ([marker],['add-Closing']) or
            not all('closing['+k+']' in fields for k in ('buying','selling','commission'))):
            return False
        allowed.add('folderClosingBtn')
    # TRM can serialize the three readonly modal totals with the checkbox.
    totals={f"closing[{k}]":k for k in ("buying","selling","commission")}
    if set(fields).intersection(totals):
        try:
            if any(len(fields[n])!=1 or money(fields[n][0])!=money(selection[k]) for n,k in totals.items()):
                return False
        except (KeyError,ValueError,ArithmeticError,TypeError):
            return False
        allowed.update(totals)
    if "folderClosing" in fields and fields["folderClosing"] not in (["add-Closing"],[""]):return False
    if set(fields)-allowed or any(len(v)!=1 for v in fields.values()):return False
    return all(fields[k]==[folder] for k in ("folder","folder_id","folderId") if k in fields)

# Only process_live can arm this phase. Never grant edit access during a scan.
def matches_takeover(req, folder):
    try:
        if (req.method != "POST" or req.resource_type not in ("xhr", "fetch")
                or req.frame.parent_frame is not None or not valid_url(req.frame.url, folder)
                or not valid_url(req.url, folder, True)
                or urlparse(req.url).netloc != urlparse(req.frame.url).netloc):
            return False
        pairs = posted_pairs(req)
        if not pairs or len(pairs)>6 or len(dict(pairs))!=len(pairs):
            return False
        fields = dict(pairs)
        for name in ("csrf_token","_token"):
            fields.pop(name,None)
        def canonical(name):
            return name.lower().replace("_","").replace("-","")
        operations = {"takeeditpermission","takeoverpermission","takeovereditpermission",
                      "takefoldereditpermission","takeoverfolderpermission"}
        keys = {"folder","folderid","folderno","foldernumber","id"}
        if len(fields)==1:
            name, value = next(iter(fields.items()))
            return canonical(name) in operations and value==folder
        return (len(fields)==2 and any(k in ("h","action","operation") and canonical(v) in operations
                                       for k,v in fields.items())
                and any(canonical(k) in keys and v==folder for k,v in fields.items()))
    except Exception:
        return False


ACCESS_STATE=r"""() => {
 const shown=e=>e.getClientRects().length && getComputedStyle(e).visibility==='visible';
 const banner=[...document.querySelectorAll('.alert')].filter(e=>shown(e)&&
    /record is opened in read[- ]only mode/i.test(e.innerText));
 const links=[...document.querySelectorAll('a#takeEditPermission')].filter(shown);
 if(!banner.length&&!links.length)return 'clear';
 if(banner.length!==1||links.length!==1||!banner[0].contains(links[0])||
    !/editing process on some other account or machine/i.test(banner[0].innerText)||
    links[0].innerText.trim()!=='Take Over Permission')return 'ambiguous';
 return 'locked';
}"""

_ACCESS_ERRORS = {
    "Edit lock unclear; take over manually",
    "Takeover not verified; check TRM edit access",
    "Unsupported TRM takeover request blocked",
    "Edit lock returned after takeover",
    "Wrong folder during takeover",
    "TRM edit controls unavailable after takeover",
}


async def edit_access(page, guard):
    if not valid_url(page.url,guard.folder):
        raise ValueError("Wrong folder during takeover")
    state=await page.evaluate(ACCESS_STATE)
    if state=="clear":
        return False
    if state!="locked":
        raise ValueError("Edit lock unclear; take over manually")
    if guard.takeover_attempted:
        raise ValueError("Edit lock returned after takeover")
    guard.takeover_attempted=True
    guard.arm("takeover",None)
    async def answer(dialog):
        # Never accept a submission, closing, deletion or general-purpose prompt.
        if (dialog.type=="confirm" and re.fullmatch(
            r"(?:are you sure you want to )?take over (?:edit )?permission[?.!]*",
            dialog.message.strip(),re.I)):
            await dialog.accept()
        else:
            await dialog.dismiss()
    page.on("dialog",answer)
    try:
        await page.locator("a#takeEditPermission:visible").click(timeout=4000)
        for _ in range(40):
            if guard.takeover_blocked or guard.response_status is not None:break
            await asyncio.sleep(.25)
        if guard.takeover_blocked:
            raise ValueError("Unsupported TRM takeover request blocked")
        if not guard.accepted or guard.response_status not in (200,204):
            raise ValueError("Takeover not verified; check TRM edit access")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Takeover not verified; check TRM edit access") from None
    finally:
        page.remove_listener("dialog",answer)
        guard.read_mode()
    # Discard the stale page. The caller must read all financial fields again.
    return True

class NetworkGuard:
    def __init__(self,folder):
        self.folder=folder;self.phase="read";self.snapshot=None
        self.takeover_attempted=False;self.takeover_blocked=False
        self.accepted=False;self.response_status=None;self.stats=Counter()
    def arm(self,phase,snapshot):
        self.phase=phase;self.snapshot=snapshot;self.accepted=False;self.response_status=None
    async def route(self,route):
        req=route.request
        if self.phase=="offline":
            await route.abort();return
        if self.phase=="takeover" and req.method not in ("GET","HEAD"):
            if self.accepted or not matches_takeover(req,self.folder):
                self.takeover_blocked=True
                await route.abort()
                return
            self.accepted=True
            try:
                response=await route.fetch(max_redirects=0,max_retries=0,timeout=8000)
                try:
                    if response.status not in (200,204):
                        await route.abort()
                        self.response_status=-1
                    else:
                        await route.fulfill(response=response)
                        self.response_status=response.status
                finally:
                    await response.dispose()
            except Exception:
                self.response_status=-1
                try:await route.abort()
                except Exception:pass
            return
        if self.phase in ("save","close") and not self.accepted:
            try:
                same_page=valid_url(req.frame.url,self.folder)
                match=(matches_save(req,self.folder,self.snapshot) if self.phase=="save"
                    else matches_close(req,self.folder,self.snapshot))
                if req.method=="POST" and same_page and match:
                    # Mark accepted BEFORE a single attempted POST; no automatic repeat.
                    self.accepted=True
                    response=await route.fetch(max_redirects=0,max_retries=0,timeout=15000)
                    self.response_status=response.status
                    try:
                        redirect=response.headers.get("location")
                        if (response.status in (307,308) or
                            (redirect and not valid_url(urljoin(req.url,redirect),self.folder,True))):
                            await route.fulfill(status=409,body="Redirect blocked for review")
                        else:await route.fulfill(response=response)
                    finally:await response.dispose()
                    return
            except Exception:
                pass
            await route.abort();return
        await handle_read_only_route(route,self.folder,self.stats)
    def read_mode(self):
        self.phase="read";self.snapshot=None

FORM_BASELINE=r"""() => {
 const b=document.querySelector('button#submitHandle[name="folderData"]');
 if(!b?.form||b.disabled||b.type!=='submit')return false;
 const controls=[...b.form.querySelectorAll('input[name],select[name],textarea[name]')];
 if(controls.length>20000)return false;
 window.__spmsLiveFormBaseline={form:b.form,controls:controls.map(e=>({
    element:e,id:e.id,name:e.name,value:e.value,checked:e.checked,disabled:e.disabled,readOnly:e.readOnly,
    summary:e.tagName==='INPUT'&&e.getAttribute('type')==='text'&&e.readOnly&&!e.disabled&&!e.closest('table')
 }))};
 return true;
}"""

SAVE_FORM=r"""(plan) => {
 const fail=reason=>({blocked:reason});
 const existing=window.__spmsServiceDraftV1,st=existing||window.__spmsOthersDraftV1;
 if(!st)return fail('Draft state missing');
 const buttons=document.querySelectorAll('button#submitHandle[name="folderData"]');
 if(buttons.length!==1)return fail('Update Record button missing or duplicated');
 const b=buttons[0],form=b.form;
 if(!b.getClientRects().length||getComputedStyle(b).visibility!=='visible')return fail('Update Record hidden');
 if(b.matches(':disabled')||b.type!=='submit'||!form)return fail('Update Record disabled or detached');
 if(b.hasAttribute('formaction')||b.hasAttribute('formmethod'))return fail('Submit destination or method overridden');
 // Named inputs can mask native form properties, including action.
 const native=k=>Object.getOwnPropertyDescriptor(HTMLFormElement.prototype,k).get.call(form);
 if(native('method')!=='post')return fail('Booking form is not POST');
 const action=native('action');
 const contains=e=>Node.prototype.contains.call(form,e);
 if(existing?!existing.verified:!st.prepared)return fail('Draft verification missing');
 if(!contains(existing?existing.row:st.newRow))return fail('Service row detached');
 const baseline=window.__spmsLiveFormBaseline;
 if(!baseline||baseline.form!==form)return fail('Booking form replaced');
 const allowed=existing?[...existing.allowed,...(existing.verifiedDerived||[])]:[];
 if(existing){
   const current=form.querySelectorAll('input[name],select[name],textarea[name]');
   if(current.length!==baseline.controls.length)return fail('Booking control count changed');
   if(existing.form!==form)return fail('Draft belongs to another form');
   for(const [i,e] of allowed.entries()){
     const sig=[e.name,e.value,Boolean(e.checked),Boolean(e.disabled),Boolean(e.readOnly)];
     if(JSON.stringify(sig)!==JSON.stringify(existing.verifiedSignatures?.[i]))
       return i<existing.allowed.length?fail('Verified service field changed'):fail('Verified summary changed');
   }
 }
 // A new Others service starts at zero. Only the same read-only totals
 // as the service scanner may change, by the exact authorized delta.
 if(!existing && plan){
   const cents=value=>{
     const s=String(value??'').trim();
     if(!/^-?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(s))return null;
     const [whole,part='']=s.replace(/,/g,'').replace(/^-/,'').split('.');
     return (s.startsWith('-')?-1n:1n)*BigInt(whole+part.padEnd(2,'0'));
   };
   const buy=cents(plan.buying),sell=cents(plan.selling);
   if(buy===null||buy<=0n||sell!==buy||cents(plan.commission)!==0n||
      cents(st.fields?.total?.value)!==buy||cents(st.fields?.selling?.value)!==sell||
      cents(st.fields?.commission?.value)!==0n)return fail('Others amounts changed before save');
   for(const [id,name,delta] of [['BUYING','f[buy]',buy],['SELLING','f[sell]',sell],
       ['COMMISSION','f[comm]',0n],['RECIEVEABLE','receivable',sell],['balanceAmt','balance',sell]]){
     const candidates=baseline.controls.filter(o=>o.id===id&&o.name===name);
     if(!candidates.length)continue;
     const o=candidates[0],e=o.element;
     if(candidates.length!==1||document.querySelectorAll('#'+id).length!==1||
        form.querySelectorAll('[name="'+name+'"]').length!==1)return fail('Duplicate Others summary');
     if(e.value===o.value)continue;
     const before=cents(o.value);
     if(!o.summary||e.id!==id||e.form!==form||e.closest('table')||e.getAttribute('type')!=='text'||
        !e.readOnly||e.disabled||before===null||cents(e.value)!==before+delta)
       return fail('Others summary delta not verified');
     allowed.push(e);
   }
 }
 for(const o of baseline.controls){
   const e=o.element;
   if(!contains(e)||e.name!==o.name)return fail('Original control removed or renamed');
   if(!allowed.includes(e)&&e.value!==o.value)return fail('Unapproved field value changed');
   if(e.checked!==o.checked)return fail('Checkbox or radio selection changed');
   if(e.disabled!==o.disabled||e.readOnly!==o.readOnly)return fail('Field editability changed');
 }
 const normalize=v=>v.replace(/\r\n|\r|\n/g,'\r\n');
 const clean=fd=>{const pairs=[];for(const [k,v] of fd.entries()){
    if(typeof v==='string')pairs.push([k,normalize(v)]);
    else if(!v.name&&!v.size)pairs.push([k,'']);
    else return null;
 }return pairs};
 let f,g;
 try{f=clean(new FormData(form,b));g=clean(new FormData(form));}
 catch{return fail('Browser could not serialize booking form');}
 if(!f||!g)return fail('Unexpected file attachment');
 if(f.length>20000||g.length>20000)return fail('Form entry limit exceeded');
 for(const e of Object.values(st.fields||{})){
   if(!e.name||e.form!==form||e.matches(':disabled'))return fail('Required service control unavailable');
   if(!f.some(([k,v])=>k===e.name&&v===normalize(e.value))){
     if(e===st.fields.supplier)return fail('Supplier missing from submitted form');
     if(e===st.fields.reference)return fail('Invoice reference missing from submitted form');
     return fail('Required service value missing from submitted form');
   }
 }
 return {action,forms:[f,g]};
}"""

# Only fixed messages from this source may appear in the job history.
_SAVE_FAILURES = frozenset(re.findall(r"fail\('([^']+)'\)", SAVE_FORM)) | {
    "Invalid save snapshot", "Unexpected booking destination", "Save form evaluation failed"
}


async def verified_save_snapshot(page, folder, plan=None):
    try:
        snapshot = await page.evaluate(SAVE_FORM, plan) if plan is not None else await page.evaluate(SAVE_FORM)
    except Exception:
        raise ValueError("Save form evaluation failed") from None
    if not isinstance(snapshot, dict):
        raise ValueError("Invalid save snapshot")
    if "blocked" in snapshot:
        reason = snapshot["blocked"]
        if isinstance(reason, str) and reason in _SAVE_FAILURES:
            raise ValueError(reason)
        raise ValueError("Invalid save snapshot")
    action = snapshot.get("action")
    if not isinstance(action, str) or not valid_url(action, folder, True):
        raise ValueError("Unexpected booking destination")
    forms = snapshot.get("forms")
    if not isinstance(forms, list) or len(forms) != 2 or not all(
        isinstance(form, list) and 0 < len(form) <= 20000 and all(
            isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair)
            for pair in form
        ) for form in forms
    ):
        raise ValueError("Invalid save snapshot")
    return snapshot


FIND_SERVICE=r"""req => {
 const clean=v=>String(v??'').replace(/\s+/g,' ').trim(),norm=v=>clean(v).toUpperCase();
 const visible=e=>Boolean(e&&e.getClientRects().length&&getComputedStyle(e).visibility==='visible');
 const wanted=['X','DESCRIPTION','QTY','RATE','PAYABLE','VAT','TOTAL','COMM.','SELL','SUPPLIER'];
 const headers=t=>[...t.querySelectorAll('thead tr:last-child th')].map(c=>norm(c.innerText).replace(/\*/g,'').trim().replace(/^SUPLIER$/,'SUPPLIER'));
 if(['visa','transport'].includes(req.section)){
   const visa=req.section==='visa',prefix=visa?'v':'tr';
   const required=visa?['PAX','COUNTRY','VISA TYPE','TOTAL']:['VEHICLE TYPE','STATUS','TOTAL'];
   if(!/^[0-9]{1,20}$/.test(req.key||''))return null;
   const ts=[...document.querySelectorAll('table')].filter(t=>visible(t)&&required.every(k=>headers(t).includes(k)));
   if(ts.length!==1)return null;
   const h=headers(ts[0]),matched=[];
   const text=c=>{const a=[...(c?.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit]):not([type=checkbox]):not([type=radio]),select,textarea')||[])].filter(visible);
       if(a.length>1)return null;
       const e=a[0];return clean(e?(e.tagName==='SELECT'?e.selectedOptions[0]?.textContent:e.value):c?.innerText);};
   for(const row of [...ts[0].tBodies].flatMap(b=>[...b.rows]).filter(visible)){
     if(row.cells.length!==h.length)continue;
     const names=[...row.querySelectorAll('input[name],select[name],textarea[name]')].map(e=>e.name);
     if(!names.some(n=>n.startsWith(prefix+'['+req.key+'][')))continue;
     const ids=new Set(names.map(n=>n.match(new RegExp('^'+prefix+'\\[([0-9]{1,20})\\]\\['))?.[1]).filter(Boolean));
     if(ids.size!==1) return null;
     const locked=Boolean(row.querySelector('.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'));
     if(locked!==req.locked)continue;
     const get=(...k)=>text(row.cells[h.findIndex(x=>k.includes(x))]);
     const reference=norm(get(visa?'PAX':'STATUS'));
     if(req.approved_supplier_id){
       const supplierCell=row.cells[h.indexOf('SUPPLIER')];
       const controls=[...(supplierCell?.querySelectorAll('select')||[])].filter(e=>e.tagName==='SELECT');
       if(controls.length>1||(!req.locked&&controls.length!==1)||
          (controls.length===1&&controls[0].value!==req.approved_supplier_id))continue;
     }
     if(norm(get('SUPPLIER'))!==norm(req.supplier)||
        (visa?!reference.endsWith(' / '+norm(req.invoice)):reference!==norm(req.invoice)))continue;
     matched.push({key:req.key,buying:get('TOTAL'),selling:get('SELL','SELLING'),commission:get('COMM.'),
        payable:get('PAYABLE'),vat:get('VAT'),reference_normalized:reference});
   }
   return matched.length===1?matched[0]:null;
 }
 const tables=[...document.querySelectorAll('table')].filter(t=>visible(t)&&JSON.stringify(headers(t))===JSON.stringify(wanted));
 if(tables.length!==1)return null;
 const ctl=c=>{const a=[...c.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit]),select,textarea')].filter(visible);return a.length===1?a[0]:null};
 const value=c=>{const e=ctl(c);return clean(e?(e.tagName==='SELECT'?e.selectedOptions[0]?.textContent:e.value):c.innerText)};
 const found=[];
 for(const row of [...tables[0].tBodies].flatMap(b=>[...b.rows]).filter(visible)){
   if(row.cells.length!==wanted.length||norm(value(row.cells[1]))!==norm(req.invoice)||
      norm(value(row.cells[9]))!==norm(req.supplier))continue;
   const lock=Boolean(row.querySelector('.lockedEntry,.ti-lock-check,[title="Item is Closed and Locked"]'));
   if(lock!==req.locked)continue;
   const names=[...row.querySelectorAll('input[name],select[name],textarea[name]')].map(e=>e.name);
   const ids=[...new Set(names.map(n=>n.match(/^[A-Za-z_]+\[([0-9]{1,20})\]\[[A-Za-z_]+\]$/)?.[1]).filter(Boolean))];
   if(ids.length!==1||(!lock&&!row.querySelector('button.removeRowRecord,button.removeRow,button.bg-danger')))return null;
   if(req.key&&ids[0]!==req.key)continue;
   found.push({key:ids[0],buying:value(row.cells[6]),selling:value(row.cells[8]),commission:value(row.cells[7])});
 }
 return found.length===1?found[0]:null;
}"""

RECORDS=r"""() => {
 const clean=v=>String(v??'').replace(/\s+/g,' ').trim();
 const visible=e=>Boolean(e&&e.getClientRects().length&&getComputedStyle(e).visibility==='visible');
 const hdr=t=>[...t.querySelectorAll('thead tr:last-child th')].map(c=>clean(c.innerText).toUpperCase());
 const ts=[...document.querySelectorAll('table')].filter(t=>visible(t)&&
   ['REC#','CLOSING DATE','BUYING','SELLING','COMMISSION'].every(h=>hdr(t).includes(h)));
 if(ts.length!==1)return null;
 const h=hdr(ts[0]),result=[];
 for(const r of [...ts[0].tBodies].flatMap(b=>[...b.rows]).filter(visible)){
   const get=k=>clean(r.cells[h.indexOf(k)]?.innerText);
   const id=get('REC#').replace(/^#\s*/,'');
   if(!id&&(!clean(r.innerText)||/^no\s+(?:records|data)/i.test(clean(r.innerText))))continue;
   if(r.cells.length!==h.length||!/^[-A-Za-z0-9/]{1,80}$/.test(id)||!/[0-9]/.test(id))return null;
   result.push({record_number:id,date:get('CLOSING DATE'),buying:get('BUYING'),selling:get('SELLING'),commission:get('COMMISSION')});
 }
 if(new Set(result.map(r=>r.record_number)).size!==result.length)return null;
 return result;
}"""

SELECT_DIALOG=r"""req => {
 const clean=v=>String(v??'').replace(/\s+/g,' ').trim(),norm=v=>clean(v).toUpperCase();
 const visible=e=>Boolean(e&&e.getClientRects().length&&getComputedStyle(e).visibility==='visible');
 const all=[...document.querySelectorAll('input.itemClose')];
 if(all.some(e=>e.checked))return null;
 const matching=[];
 for(const e of all.filter(visible)){
   const existing=['visa','transport'].includes(req.section);
   if((existing?e.name!==req.section+'['+req.key+']':!new RegExp('^[A-Za-z_]+\\['+req.key+'\\]$').test(e.name))||e.disabled)continue;
   const row=e.closest('tr'),table=e.closest('table');
   const h=[...(table?.querySelectorAll('thead tr:last-child th')||[])].map(c=>norm(c.innerText).replace(/\*/g,'').trim().replace(/^SUPLIER$/,'SUPPLIER'));
   const get=(...k)=>clean(row?.cells[h.findIndex(x=>k.includes(x))]?.innerText);
   if(norm(get('SUPPLIER'))!==norm(req.supplier))continue;
   if(existing){
     const required=req.section==='visa'?['PAX','COUNTRY','TYPE']:['DESCRIPTION','FROM','TO','VEHICLE TYPE'];
     if(!required.every(k=>h.includes(k)))continue;
   }else if(!h.includes('DESCRIPTION')||norm(get('DESCRIPTION'))!==norm(req.invoice))continue;
   matching.push({e,buying:get('BUYING'),selling:get('SELL','SELLING'),commission:get('COMMISSION','COMM.')});
 }
 if(matching.length!==1)return null;
 const item=matching[0],d=[...document.querySelectorAll('input[name="closing_date"]')].filter(visible);
 const s=[...document.querySelectorAll('button[name="folderClosing"]')].filter(visible);
 if(d.length!==1||d[0].disabled||d[0].readOnly||s.length!==1||s[0].disabled)return null;
 const date=d[0],iso=req.date;
 if(!/^\d{4}-\d{2}-\d{2}$/.test(iso))return null;
 if(req.command==='inspect')return {buying:item.buying,selling:item.selling,commission:item.commission};
 if(req.command!=='select')return null;
 if(date.type==='date'){date.value=iso;if(date.value!==iso)return null;}
 else if(window.jQuery&&window.jQuery.fn.datepicker&&date.classList.contains('hasDatepicker')){
   const [y,m,day]=iso.split('-').map(Number),dp=window.jQuery(date);
   dp.datepicker('setDate',new Date(y,m-1,day));
   const selected=dp.datepicker('getDate');
   if(!selected||selected.getFullYear()!==y||selected.getMonth()!==m-1||selected.getDate()!==day)return null;
 }else return null;
 date.dispatchEvent(new Event('change',{bubbles:true}));
 if(!clean(date.value))return null;
 item.e.click();
 const scope=s[0].closest('.modal,[role="dialog"],form');
 if(!scope||!scope.contains(item.e)||!scope.contains(date))return null;
 for(const [k,v] of Object.entries({buying:item.buying,selling:item.selling,commission:item.commission})){
   const inputs=[...scope.querySelectorAll('input[name="closing['+k+']"]')].filter(visible);
   const cents=x=>{const a=clean(x).replace(/,/g,'');return /^-?\d+(?:\.\d{1,2})?$/.test(a)?Math.round(Number(a)*100):null;};
   if(inputs.length!==1||cents(v)===null||cents(inputs[0].value)!==cents(v))return null;
 }
 if(date.value!==iso)return null;
 if(all.filter(e=>e.checked).length!==1||!item.e.checked)return null;
 const form=s[0].form;
 if(!form||item.e.form!==form||date.form!==form||form.method!=='post')return null;
 const markers=[...form.elements].filter(e=>e.name==='folderClosingBtn');
 if(markers.length>1||markers.some(e=>e.type!=='hidden'||e.disabled||e.value.length>64))return null;
 return {closing_action_marker:markers[0]?.value??null,closing_form_url:form.action,
   checkbox_name:item.e.name,checkbox_value:item.e.value,date_value:date.value,
   other_checkbox_names:[...new Set(all.filter(e=>e!==item.e).map(e=>e.name).filter(Boolean))],
   buying:item.buying,selling:item.selling,commission:item.commission};
}"""

def amounts_match(observed,plan):
    try:return isinstance(observed,dict) and all(money(observed[k])==money(plan[k]) for k in ("buying","selling","commission"))
    except (KeyError,ValueError,TypeError,ArithmeticError):return False

def closing_date_matches(value,iso):
    for fmt in ("%Y-%m-%d","%a %b %d, %Y","%b %d, %Y","%d-%b-%Y","%d %b %Y","%d-%m-%Y"):
        try:
            if datetime.strptime(value,fmt).date().isoformat()==iso:return True
        except (ValueError,TypeError):pass
    return False

def verify_new_record(before,after,plan):
    if not isinstance(before,list) or not isinstance(after,list):return None
    old={r["record_number"]:r for r in before}
    new={r["record_number"]:r for r in after}
    if len(old)!=len(before) or len(new)!=len(after) or any(new.get(k)!=v for k,v in old.items()):
        return None
    additions=[r for k,r in new.items() if k not in old]
    if len(additions)!=1:return None
    r=additions[0]
    return r["record_number"] if amounts_match(r,plan) and closing_date_matches(r["date"],plan["closing_date"]) else None

async def stage(queue,job,name,key=None):
    r=await queue.call("spms_trm_closing_live_stage",p_job_id=job["id"],p_lease_id=job["lease_id"],p_stage=name,p_service_key=key)
    if r!={"ok":True,"status":name}:raise ValueError("Live intent not confirmed")

async def finish(queue,job,status,message,number=None):
    r=await queue.call("spms_trm_closing_live_finish",p_job_id=job["id"],p_lease_id=job["lease_id"],
                       p_status=status,p_message=message,p_record_number=number)
    if not isinstance(r,dict) or r.get("job_id")!=job["id"] or r.get("status")!=status:
        raise ValueError("Live result not confirmed")

async def fresh(page,row,job,guard=None,after_save=False):
    raw=await inspect(page,row,job)
    if guard is not None and await edit_access(page,guard):
        raw=await inspect(page,row,job)
        if not valid_url(page.url,row["folder"]) or await page.evaluate(ACCESS_STATE)!="clear":
            raise ValueError("Takeover not verified; check TRM edit access")
        selector=TRIGGER+":visible" if after_save else 'button#submitHandle[name="folderData"]:visible'
        control=page.locator(selector)
        if await control.count()!=1 or not await control.is_enabled():
            raise ValueError("TRM edit controls unavailable after takeover")
    if not isinstance(raw,dict) or not raw.get("verified"):raise ValueError("Folder not verified")
    raw["action_surface"]=await page.evaluate(READ_ACTION_SURFACE,
        {"folder":row["folder"],"invoice":row["supplier_invoice"],"supplier":job["supplier"],"payment_for":row["payment_for"]})
    return raw

async def populate_draft(page,row,job,plan):
    approved=job["plan"]
    section=approved.get("service_section")
    if section in ("visa","transport"):
        if await page.evaluate(FORM_BASELINE) is not True:raise ValueError("Original form not verified")
        prepared=await prepare_existing_service(page,row,job,plan,section,approved=approved)
        if prepared.get("status")!="draft_values_verified" or prepared.get("candidate_key")!=approved["service_key"]:
            raise ValueError("Approved existing service draft did not verify")
        return await verified_save_snapshot(page, row["folder"])
    req={"folder":row["folder"],"invoice":row["supplier_invoice"],"supplier":job["supplier"],"plan":plan}
    trigger=page.locator("button:visible").filter(has_text=re.compile(r"^\s*Add More Others\s*$",re.I))
    if await trigger.count()!=1 or not await trigger.is_enabled():raise ValueError("Add Others not verified")
    async def command(name,expected):
        result=await asyncio.wait_for(page.evaluate(OTHERS_DRAFT_DOM,dict(req,command=name)),5)
        if not isinstance(result,dict) or result.get("status")!=expected:raise ValueError("Draft preflight mismatch")
    if await page.evaluate(FORM_BASELINE) is not True:raise ValueError("Original form not verified")
    await command("capture","captured")
    await trigger.click(timeout=3000)
    await asyncio.sleep(1)
    for name,expected in [("prepare","row_fields_verified"),("fill_base","base_filled"),
        ("fill_payable","payable_checked"),("fill_commission","commission_checked"),("fill_selling","selling_checked"),
        ("verify","draft_values_verified")]:
        await command(name,expected);await asyncio.sleep(.3)
    return await verified_save_snapshot(page, row["folder"], plan)

def persisted_service_matches(service,plan):
    if not amounts_match(service,plan):return False
    if plan.get("service_section") in ("visa","transport"):
        try:
            return (service_hash(service.get("reference_normalized"))==plan["expected_reference_hash"]
                    and money(service["payable"])==money(plan["buying"])
                    and money(service["vat"])==money("0.00"))
        except (ValueError,TypeError,KeyError,ArithmeticError):return False
    return True


async def verify_group_predecessors(page, job, raw, before):
    """Require every earlier independent closing to have a unique verified
    service identity and record receipt. No inference from totals alone."""
    plan=job["plan"]
    prior=job.get("prior_group_jobs")
    sequence=plan.get("group_sequence")
    size=plan.get("group_size")
    if (type(sequence) is not int or type(size) is not int
            or not 1<=sequence<=size<=10 or not isinstance(prior,list)
            or len(prior)!=sequence-1 or not isinstance(before,list)):
        raise ValueError("Sequential group history incomplete")
    receipts={r["record_number"]:r for r in before}
    if len(receipts)!=len(before):
        raise ValueError("Ambiguous closing history")
    seen_keys=set()
    seen_records=set()
    matched=0
    net=money("0.00")
    for n,item in enumerate(prior,1):
        p=item["plan"]
        if (p.get("repeat_group_id")!=plan["repeat_group_id"]
                or p.get("group_sequence")!=n or p.get("group_size")!=size
                or not isinstance(item.get("service_key"),str)
                or not re.fullmatch(r"[0-9]{1,20}",item["service_key"])
                or not item.get("record_number")
                or (p.get("service_section","others"),item["service_key"]) in seen_keys or item["record_number"] in seen_records):
            raise ValueError("Previous group identity invalid")
        seen_keys.add((p.get("service_section","others"),item["service_key"]))
        seen_records.add(item["record_number"])
        rec=receipts.get(item["record_number"])
        if not amounts_match(rec,p) or not closing_date_matches(rec["date"],p["closing_date"]):
            raise ValueError("Previous closing receipt no longer verified")
        req={"invoice":item["supplier_invoice"],"supplier":job["supplier"],
             "key":item["service_key"],"locked":True,"section":p.get("service_section","others")}
        choice=approved_supplier_id({"folder":job["row"]["folder"],"supplier_invoice":item["supplier_invoice"]},job,req["section"])
        if p.get('saved_only'):choice=p['supplier_id']
        if choice:req["approved_supplier_id"]=choice
        service=await page.evaluate(FIND_SERVICE,req)
        if not persisted_service_matches(service,p):
            raise ValueError("Previous locked service no longer verified")
        if norm(item["supplier_invoice"])==norm(job["row"]["supplier_invoice"]):
            matched+=1
            net+=money(p["buying"])
    if net!=money(plan["net_existing"]) or net+money(plan["buying"])!=money(plan["net_after"]):
        raise ValueError("Sequential net amounts differ")
    if sum(len(v.get("matched_locked",[])) for v in raw.get("sections",{}).values())!=matched:
        raise ValueError("Unexpected matching historical service")
    return seen_keys

async def saved_plan(page, job, raw, result):
    # The recovery RPC authorizes only already-saved services. No booking edit.
    p=job["plan"]; row=job["row"]; seq=p["group_sequence"]
    expected={n:line for n,line in enumerate(p["saved_pair"],1)}
    section,key,amount,net,balance=expected[seq]
    d=result["details"]; history=d["credit_history"]
    if (len(expected)!=2 or seq not in (1,2) or section!=("visa" if seq==1 else "transport")
        or not re.fullmatch(r"[0-9]{1,20}",p["supplier_id"])
        or p["service_section"]!=section or p["service_key"]!=key
        or p["group_size"]!=2 or result.get("base_currency")!=p["base_currency"]
        or money(amount)<=0
        or money(p["target"])!=money(amount) or money(p["net_existing"])!=money(net)
        or money(d["available_balance_observed"])!=money(balance)
        or d["historical_credit_notes_verified"] is not True or history["matched_reference_records"]!=0
        or money(history["observed_matched_credit_buying"])!=0):
        raise ValueError("Saved booking no longer matches approval")
    expected_open={"transport"} if seq==2 else {"visa","transport"}
    sections=raw["sections"]
    if not expected_open.issubset(sections) or any(
        x["ambiguous"] or x["matched_unlocked"]!=int(k in expected_open) for k,x in sections.items()):
        raise ValueError("Saved service row not unique")
    for n in range(seq,3):
        name,item,cost,_,_=expected[n]
        data=await page.evaluate(FIND_SERVICE,dict(section=name,key=item,invoice=row["supplier_invoice"],
            supplier=job["supplier"],locked=False,approved_supplier_id=p["supplier_id"]))
        if 'baseline_receipts' in p:
            if (not data or service_hash(json.dumps([p['supplier_id'],data],sort_keys=True))!=p['saved_hashes'][n-1]
                or (n==seq and p['saved_hashes'][n-1]!=p['service_candidate_hash'])):
                raise ValueError('Saved booking no longer matches approval')
        if (not data or data["key"]!=item or money(data["vat"])!=0 or money(data["payable"])!=money(cost)
            or not amounts_match(data,dict(buying=cost,selling=cost,commission="0.00"))):
            raise ValueError("Saved booking no longer matches approval")
    return dict(base_currency=p["base_currency"],buying=amount,selling=amount,commission="0.00",loss_approval_required=False)


async def process_live(queue,job,browser):
    row=job["row"];approved=job["plan"];folder=row["folder"]
    if not re.fullmatch(r"[0-9]{1,30}",folder):raise ValueError("Invalid folder")
    date.fromisoformat(approved["closing_date"])
    guard=NetworkGuard(folder);page=await browser.context.new_page()
    write_intent=False
    try:
        if page.context.service_workers:raise ValueError("Service worker prevents safe routing")
        await page.route("**/*",guard.route)
        saved_only=approved.get("saved_only") is True
        raw=await fresh(page,row,job,guard,after_save=True) if saved_only else await fresh(page,row,job,guard)
        group=bool(approved.get("repeat_group_id"))
        section=approved.get("service_section","others")
        is_existing=section in ("visa","transport")
        if is_existing and not group:raise ValueError("Existing service requires explicit group approval")
        review=result_for(row,raw)
        d=review["details"]
        if saved_only:
            plan=await saved_plan(page,job,raw,review)
        else:
            plan=(others_preview_plan(row,raw,group_net=approved["net_existing"],existing_service=is_existing)
                  if group else others_preview_plan(row,raw))
        balance=money(d["available_balance_observed"])
        if (not plan or plan["loss_approval_required"] or not amounts_match(plan,approved)
            or plan["base_currency"]!=approved["base_currency"] or raw["booked_by"]!=approved["salesperson"]
            or money(d["target_in_base"])!=money(approved["target"])
            or money(d["verified_net_buying"])!=money(approved["net_existing"])
            or (balance < money(approved["remaining_total"]) if group
                else balance!=money(approved["available_balance"]))):
            raise ValueError("Fresh calculation differs from approval")
        before=await page.evaluate(RECORDS)
        if not isinstance(before,list):raise ValueError("Closing record history not verified")
        prior_keys=await verify_group_predecessors(page,job,raw,before) if group else set()
        if saved_only:
            baseline=approved.get('baseline_receipts')
            if baseline is None:baseline=[approved['baseline_receipt']]
            permitted=set(baseline)|{str(x['record_number']) for x in job['prior_group_jobs']}
            if len(permitted)!=len(baseline)+len(job['prior_group_jobs']) or len(before)!=len(permitted):
                raise ValueError('Receipt history changed before closing')
            if {x["record_number"] for x in before}!=permitted:
                raise ValueError("Receipt history changed before closing")
        else:
            guard.phase="offline";await page.context.set_offline(True)
            snapshot=await populate_draft(page,row,job,plan)
            # The following durable intent authorizes at most one exact save POST.
            await stage(queue,job,"saving")
            write_intent=True
            guard.arm("save",snapshot);await page.context.set_offline(False)
            await page.locator('button#submitHandle[name="folderData"]:visible').click(timeout=5000)
            for _ in range(30):
                if guard.accepted and guard.response_status is not None:break
                await asyncio.sleep(.5)
            if not guard.accepted or guard.response_status not in (200,201,302,303):
                raise ValueError("Save acknowledgement not confirmed")
            guard.read_mode()
            raw=await fresh(page,row,job,guard,after_save=True)
        check=result_for(row,raw)["details"]
        if money(check["verified_net_buying"])!=money(approved["net_existing"]):
            raise ValueError("Existing closed amount changed after save")
        if raw.get("sections",{}).get(section,{}).get("matched_unlocked")!=1:
            raise ValueError("Saved service row not unique")
        req={"invoice":row["supplier_invoice"],"supplier":job["supplier"],"locked":False,"section":section}
        if is_existing:
            req["key"]=approved["service_key"]
            choice=approved["supplier_id"] if saved_only else approved_supplier_id(row,job,section)
            if choice:req["approved_supplier_id"]=choice
        service=await page.evaluate(FIND_SERVICE,req)
        if not persisted_service_matches(service,approved):raise ValueError("Saved row values unverified")
        key=service["key"]
        if (not re.fullmatch(r"[0-9]{1,20}",key) or (section,key) in prior_keys
                or is_existing and key!=approved["service_key"]):raise ValueError("Saved service identity not verified")
        if await page.evaluate(RECORDS)!=before:raise ValueError("Closing history changed before closing")
        if saved_only:
            # Existing lease protocol reserves the service before marking it saved.
            # Neither stage submits Update Record to TRM.
            await stage(queue,job,"saving")
            write_intent=True
        await stage(queue,job,"saved",key)
        # Check for unexpected open dialogs before activating the closing control.
        guard.phase="offline";await page.context.set_offline(True)
        trigger=page.locator(TRIGGER+":visible")
        if await trigger.count()!=1 or not await trigger.is_enabled():raise ValueError("Closing button not verified")
        if await page.locator(DATE).count() or await page.locator(SUBMIT).count():raise ValueError("Unexpected open dialog")
        # Let the sliding button finish moving and load the dialog under the
        # existing read guard. No closing POST is allowed until stage closing.
        if hasattr(trigger,"hover"):
            guard.read_mode()
            await page.context.set_offline(False)
            await trigger.hover(timeout=4000)
            await asyncio.sleep(.55)
        await trigger.click(timeout=5000)
        await page.locator(SUBMIT).wait_for(state="visible",timeout=15000)
        guard.phase="offline";await page.context.set_offline(True)
        dr=dict(req,key=key,date=approved["closing_date"])
        observed=await page.evaluate(SELECT_DIALOG,dict(dr,command="inspect"))
        if not amounts_match(observed,plan):raise ValueError("Modal row did not match saved entry")
        selected=await page.evaluate(SELECT_DIALOG,dict(dr,command="select"))
        if not amounts_match(selected,plan):raise ValueError("Modal selection not verified")
        # Durable closing intent BEFORE the one possible closing POST.
        await stage(queue,job,"closing",key)
        guard.arm("close",selected);await page.context.set_offline(False)
        await page.locator(SUBMIT).click(timeout=5000)
        for _ in range(30):
            if guard.accepted and guard.response_status is not None:break
            await asyncio.sleep(.5)
        if not guard.accepted:raise ValueError('No matching closing POST accepted by worker')
        if guard.response_status not in (200,201,302,303):
            raise ValueError("Closing acknowledgement not confirmed")
        guard.read_mode()
        raw=await fresh(page,row,job)
        check=result_for(row,raw)["details"]
        locked=await page.evaluate(FIND_SERVICE,dict(req,key=key,locked=True))
        if not persisted_service_matches(locked,approved) or money(check["verified_net_buying"])!=money(approved.get("net_after",approved["target"])):
            raise ValueError("Locked service or net buying not verified")
        number=verify_new_record(before,await page.evaluate(RECORDS),approved)
        if not number:raise ValueError("New closing record not uniquely verified")
        await finish(queue,job,"created","Verified exact locked service and new TRM closing record.",number)
        return "created"

    except Exception as exc:

        status = "unknown" if write_intent else "needs_review"

        if write_intent:
            known=_ACCESS_ERRORS | {'No matching closing POST accepted by worker',
                "Save acknowledgement not confirmed","Existing closed amount changed after save",
                "Saved service row not unique","Saved row values unverified","Saved service identity not verified",
                "Closing history changed before closing","Closing button not verified","Unexpected open dialog",
                "Modal row did not match saved entry","Modal selection not verified","Closing acknowledgement not confirmed",
                "Locked service or net buying not verified","New closing record not uniquely verified","Folder not verified"
            }
            reason=str(exc) if isinstance(exc,ValueError) and str(exc) in known else "Outcome unverified"
            message = (
                f"{reason}. "
                "A live write may have occurred. "
                "Inspect TRM manually; never retry."
            )

        else:

            allowed_errors = {
                "Saved booking no longer matches approval","Receipt history changed before closing",
                "Saved row values unverified","Saved service row not unique","Saved service identity not verified",
                "Folder not verified",
                "Original form not verified",
                "Approved existing service draft did not verify",
                "Existing-service save form not verified",
                "Fresh calculation differs from approval",
                "Closing record history not verified",
                "Sequential group history incomplete",
                "Ambiguous closing history",
                "Previous group identity invalid",
                "Previous closing receipt no longer verified",
                "Previous locked service no longer verified",
                "Sequential net amounts differ",
                "Unexpected matching historical service",
                "Live intent not confirmed",
                "Unrecognized amount"
            }

            reason = (
                str(exc)
                if isinstance(exc, ValueError)
                and str(exc) in (allowed_errors | _SAVE_FAILURES | _ACCESS_ERRORS)
                else type(exc).__name__
            )

            import traceback

            frames = traceback.extract_tb(exc.__traceback__)

            line = frames[-1].lineno if frames else 0

            message = (
                f"Closing blocked before save | "
                f"Reason: {reason} | "
                f"Line: {line}"
            )

        print(message, flush=True)
        
        try:await finish(queue,job,status,message)
        except Exception:print("Live job outcome not recorded; lease recovery required.",flush=True)
        return status
    finally:
        # Discard even an unsaved offline form before returning.
        try:await page.close(run_before_unload=False)
        finally:
            if page.is_closed():await browser.context.set_offline(False)
            else:await browser.context.close()

async def run_live_if_pending(queue,env,invoice_enabled):
    job=await queue.call("spms_trm_closing_live_claim")
    if job is None:return False
    browser=None
    with tempfile.TemporaryDirectory(prefix="trm-closing-live-") as work:
        try:
            browser=BrowserManager(work,headless=True)
            status=await browser.login(env["TRM_USERNAME"],env["TRM_PASSWORD"])
            if not status.get("connected"):raise ValueError("TRM login not verified")
            await queue.heartbeat("authenticated",invoice_enabled)
            # A successful group step may release its successor. Process
            # those serially in the same authenticated browser, stop on any
            # failed or uncertain step. Single-row jobs retain prior behaviour.
            while True:
                result=await process_live(queue,job,browser)
                print(VERSION+": "+result,flush=True)
                p=job["plan"]
                if (result!="created" or not p.get("repeat_group_id")
                        or p["group_sequence"]>=p["group_size"]):
                    break
                next_job=await queue.call("spms_trm_closing_live_claim")
                if next_job is None:
                    break
                job=next_job
                if (job["plan"].get("repeat_group_id")!=p["repeat_group_id"]
                        or job["plan"].get("group_sequence")!=p["group_sequence"]+1):
                    raise ValueError("Unexpected sequential claim")
        except Exception:
            # If processing reached an intent, do not overwrite that status.
            # SQL accepts needs_review only while verifying.
            try:await finish(queue,job,"needs_review","Live pilot stopped before write or requires lease review.")
            except Exception:print("Live pilot requires manual review.",flush=True)
        finally:
            if browser:
                try:await browser.close()
                except Exception:pass
    return True
