/* TRM DOM adapter. Deliberately does not use TRM's private APIs or credentials. */
(()=>{
'use strict';
if(globalThis.TRMWorkerAdapter)return;
if(!globalThis.TRMConnection||TRMConnection.classify(location.href)!=='purchase')return;

const E=globalThis.InvoiceEngine;
const txt=e=>E.tidy(e?.textContent);
const norm=s=>E.tidy(s).replace(/\s+/g,' ').toUpperCase();
const vis=e=>!!e&&e.isConnected&&e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden'&&getComputedStyle(e).display!=='none';
const err=m=>{throw new Error(m)};
let prepared=null;
function button(label){const a=[...document.querySelectorAll('button,input[type="button"],input[type="submit"],a[role="button"]')].filter(e=>vis(e)&&norm(e.tagName==='INPUT'?e.value:e.textContent)===norm(label)&&!e.disabled);if(!a.length)err('Could not locate the '+label+' control in TRM.');return a[0]}
function inputBy(placeholder,label){
 const a=[...document.querySelectorAll('input:not([type="hidden"]):not([type="checkbox"])')].filter(e=>vis(e)&&!e.disabled&&norm(e.placeholder)===norm(placeholder));if(a.length===1)return a[0];const labels=[...document.querySelectorAll('label')].filter(e=>vis(e)&&norm(e.textContent)===norm(label));if(labels.length===1){const l=labels[0],el=l.control||l.parentElement.querySelector('input:not([type="hidden"])');if(vis(el)&&!el.disabled)return el;}err('Could not uniquely identify TRM '+label+' field.');
}
function fieldFor(label){const labels=[...document.querySelectorAll('label')].filter(e=>vis(e)&&norm(e.textContent)===norm(label));if(labels.length===1)return labels[0].control||labels[0].parentElement.querySelector('select,input,[role="combobox"],.select2-selection');return null}
const supplierSelector='form#fetch-sales-form select[name="supplier_id"]';
function supplierField(){
 const fields=[...document.querySelectorAll(supplierSelector)];
 return fields.length===1 ? fields[0] : null;
}
function supplierName(){return txt(supplierField()?.selectedOptions[0]);}
function branchName(){const el=fieldFor('Branch');if(el?.tagName==='SELECT')return txt(el.selectedOptions[0]);return el?.value||txt(el)}
function read(){
 if(TRMConnection.classify(location.href)!=='purchase')err('Open the TRM Purchase Order page first.');
 const filter=[...document.querySelectorAll('input')].find(e=>vis(e)&&norm(e.placeholder)==='FOLDER NUMBER');if(filter&&E.tidy(filter.value))err('Clear the Highlight Folder filter before scanning. It can auto-select every closing.');const tables=[...document.querySelectorAll('table')].filter(vis);let table,header,cols;
 for(const t of tables){for(const tr of [...t.querySelectorAll('thead tr,tr')]){if(!vis(tr))continue;const names=[...tr.cells].map(c=>norm(txt(c)));const fi=names.indexOf('FOLDER'),ai=names.indexOf('AMOUNT'),si=names.indexOf('SERVICE');if(fi>=0&&ai>=0&&si>=0){table=t;header=tr;cols={fi,ai,si,ri:names.indexOf('REFERENCE')};break}}if(table)break}
 if(!table)err('Purchase rows not found. Choose the supplier and click Fetch Purchases in TRM before scanning.');
 // Narrow scan to active table rows with a selectable closing.
 const rows=[];let index=0;for(const tr of [...table.rows]){if(tr===header||!vis(tr)||tr.closest("thead"))continue;const check=tr.querySelector('input[type="checkbox"]');if(!check||check.disabled||!vis(check)&&!vis(check.closest('label')||check.parentElement))continue;const cells=[...tr.cells];if(cells.length<=Math.max(cols.ai,cols.fi,cols.si))continue;
 const folder=txt(cells[cols.fi]),amountText=E.tidy(cells[cols.ai].querySelector('input')?.value??txt(cells[cols.ai]));if(!folder)continue;let amount;try{amount=E.money(amountText,{allowNegative:true})}catch(e){err('TRM contains an unreadable amount in folder '+folder+': '+amountText)}
 const reference=cols.ri>=0?txt(cells[cols.ri]):'',service=txt(cells[cols.si]);let stable=check.getAttribute('value');if(!stable||stable==='on')stable=check.id||'';const key=JSON.stringify([folder,amount,reference,service,stable,index++]);rows.push({id:key,folder,amount,reference,service,selected:check.checked,check});
 }
 if([...table.querySelectorAll('tr')].some(tr=>!vis(tr)&&tr.querySelector('input[type=checkbox]:checked')))err('TRM has hidden selected closing records. Clear the filter and reset selection.');
 if(!rows.length)err('No visible selectable closings found. Clear the Highlight Folder filter and fetch purchases.');
 const pagination=[...document.querySelectorAll('.pagination,[aria-label*="pagination" i]')].some(p=>vis(p)&&[...p.querySelectorAll('a,button')].filter(e=>vis(e)&&!e.disabled&&!e.closest('.disabled')).length>1);
 if(pagination)err('TRM appears to paginate results. Display all purchase rows before scanning, or use a separately verified folder export.');
 return {supplier:supplierName(),branch:branchName(),rows,signature:JSON.stringify(rows.map(r=>r.id)),url:location.href};
}
const publicSnapshot=s=>({supplier:s.supplier,branch:s.branch,rows:s.rows.map(({check,...x})=>x),signature:s.signature,url:s.url});
function setInput(el,value){if(el.readOnly){if(el.value!==value)err('TRM field is read-only and does not match expected value');return}const setter=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;setter.call(el,value);el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}))}
function verifySupplier(s,name,branch){const native=supplierField();const fetchedId=new URL(location.href).searchParams.get('supplier_id');if(!native||!fetchedId||new URL(location.href).searchParams.getAll('supplier_id').length!==1||String(native.value)!==fetchedId)err('The selected supplier differs from the fetched purchase list. Click Fetch Purchases again.');if(!s.supplier||norm(s.supplier)!==norm(name))err('TRM supplier could not be verified. Expected "'+name+'"; read "'+s.supplier+'". Select the exact supplier and Fetch Purchases.');if(branch&&norm(s.branch)!==norm(branch))err('TRM branch does not match the requested branch.');}
function verifyPrepared(p){
 const s=read();verifySupplier(s,p.supplier,p.branch);if(s.signature!==p.signature)err('TRM row list changed. Scan and match again.');const actual=s.rows.filter(r=>r.selected);if(JSON.stringify(actual.map(r=>r.id).sort())!==JSON.stringify([...p.ids].sort()))err('TRM selected closing rows changed. Prepare again.');
 const total=actual.reduce((v,r)=>v+r.amount,0);if(total!==p.total)err('Selected rows do not equal invoice total.');
 const full=inputBy('Amount','FULL AMOUNT'),ref=inputBy('Enter Reference','REFERENCE');if(E.money(full.value)!==total)err('TRM FULL AMOUNT does not match selected closing total.');if(E.tidy(ref.value)!==p.reference)err('TRM reference changed.');const dateEl=dateInput();if(dateEl.value!==p.date)err('TRM post date changed.');return {total,count:actual.length,reference:p.reference,date:p.date};
}
function dateInput(){const a=[...document.querySelectorAll('input[type="date"]')].filter(vis);if(a.length===1)return a[0];const el=fieldFor('POST DATE');if(el?.tagName==='INPUT'&&vis(el))return el;const dates=[...document.querySelectorAll('input')].filter(e=>vis(e)&&/^\d{4}-\d{2}-\d{2}$/.test(e.value)&&!e.disabled);if(dates.length===1)return dates[0];err('TRM post date input could not be identified.');}
async function prepare(p){
 prepared=null;const s=read();verifySupplier(s,p.supplier,p.branch);if(s.signature!==p.signature)err('TRM table changed. Scan again.');const ids=new Set(p.ids);if(ids.size!==p.ids.length||!ids.size)err('Invalid closing selection');const targets=s.rows.filter(r=>ids.has(r.id));if(targets.length!==ids.size||targets.reduce((v,r)=>v+r.amount,0)!==p.total)err('Closing selection does not equal requested invoice total.');
 // Do not silently clear other manually selected purchases.
 if(s.rows.some(r=>r.selected&&!ids.has(r.id)))err('TRM already has unrelated checked closings. Uncheck them in TRM, then scan again.');
 const full=inputBy('Amount','FULL AMOUNT'),ref=inputBy('Enter Reference','REFERENCE'),date=dateInput();if(date.value!==p.date){if(date.readOnly)err('Set the requested post date manually in TRM first.');setInput(date,p.date)}
 for(const row of targets){if(!row.check.checked){if(!row.check.isConnected)err('TRM re-rendered during selection. Rescan.');row.check.click();if(!row.check.checked)err('A TRM closing checkbox did not remain selected.');}}
 // TRM may populate FULL AMOUNT from checkbox changes; never override a conflicting amount.
 await new Promise(r=>setTimeout(r,250));const freshFull=inputBy('Amount','FULL AMOUNT');if(!E.tidy(freshFull.value))setInput(freshFull,E.fmt(p.total));if(E.money(freshFull.value)!==p.total)err('TRM calculated FULL AMOUNT differently. Review the checked rows.');setInput(inputBy('Enter Reference','REFERENCE'),p.reference);const result=verifyPrepared(p);prepared={...p};return result;
}
// Only the GET filter form is eligible. No purchase or invoice controls here.
async function fetchExact(supplier,branch){
 const deadline=Date.now()+15000;
 async function waitFor(probe,message){
   do {
     const value=probe();
     if(value)return value;
     await new Promise(resolve=>setTimeout(resolve,200));
   } while(Date.now()<deadline);
   err(message);
 }
 if(!norm(supplier))err('Empty supplier.');
 const s=await waitFor(()=>supplierField(),'Supplier form missing or ambiguous.');
 const form=s.form;
 function validateForm(){
   if(!form || form.id!=='fetch-sales-form' || s!==supplierField() ||
      form.method.toLowerCase()!=='get' || new URL(form.action,location.href).origin!==location.origin ||
      TRMConnection.classify(new URL(form.action,location.href).href)!=='purchase')
     err('Unexpected purchase filter form.');
 }
 validateForm();
 async function choose(field,name,label){
   const option=await waitFor(()=>{
     const options=[...field.options].filter(o=>norm(o.textContent)===norm(name));
     if(options.length>1)err(label+' has duplicate exact matches.');
     const o=options[0];
     if(!o||field.disabled||o.disabled||o.closest('optgroup[disabled]'))return null;
     if(!o.value.trim()||[...field.options].filter(x=>x.value===o.value).length!==1)
       err(label+' has an invalid or duplicate ID.');
     return o;
   },label+' exact option unavailable or disabled.');
   field.value=option.value;
   for(const event of ['input','change'])field.dispatchEvent(new Event(event,{bubbles:true}));
   return option.value;
 }
 const id=await choose(s,supplier,'Supplier');
 if(branch){
   const b=await waitFor(()=>{
     const el=fieldFor('Branch');
     return el?.tagName==='SELECT'&&el.form===form?el:null;
   },'Branch selector not recognized.');
   await choose(b,branch,'Branch');
 }
 const fetchButton=await waitFor(()=>{
   const buttons=[...form.querySelectorAll('button,input[type="button"],input[type="submit"],a[role="button"]')]
     .filter(el=>vis(el)&&!el.disabled&&norm(el.tagName==='INPUT'?el.value:el.textContent)==='FETCH PURCHASES');
   if(buttons.length>1)err('Multiple Fetch Purchases buttons.');
   return buttons[0];
 },'Fetch Purchases button unavailable.');
 validateForm();
 if(s.value!==id||norm(supplierName())!==norm(supplier))err('Selected supplier changed.');
 if(branch&&norm(branchName())!==norm(branch))err('Selected branch changed.');
 if(fetchButton.hasAttribute('formaction')||fetchButton.hasAttribute('formmethod')||
    (fetchButton.form && fetchButton.form!==form))err('Unexpected fetch button destination.');
 if([...document.querySelectorAll('table')].some(t=>vis(t)&&t.querySelector('input[type="checkbox"]')))
   err('Purchase table already present before fetch.');
 fetchButton.click();
 return true;
}
// Only act on a new, exact TRM invoice-generation dialog.
const dialogSelector='.swal2-popup,.swal2-modal,.swal-modal,.sweet-alert,[role="dialog"],[role="alertdialog"],dialog[open]';
function visibleDialogs(){
 const a=[...document.querySelectorAll(dialogSelector)].filter(vis);
 return a.filter(e=>!a.some(other=>other!==e&&e.contains(other)));
}
async function clickCreate(){
 const plan=prepared;
 prepared=null;
 if(!plan)err('No prepared invoice');
 const checked=verifyPrepared(plan);
 const url=location.href;
 if(visibleDialogs().length)err('Pre-existing dialog. Invoice stopped.');
 const el=button('Create Trade Invoice');
 if(norm(el.tagName==='INPUT'?el.value:el.textContent)!=='CREATE TRADE INVOICE')
   err('Unexpected invoice control.');
 el.click();
 const until=performance.now()+7000;
 const clean=t=>norm(t).replace(/[’‘]/g,"'");
 while(performance.now()<until){
   await new Promise(resolve=>setTimeout(resolve,100));
   const dialogs=visibleDialogs();
   if(!dialogs.length)continue;
   if(dialogs.length!==1)err('Multiple dialogs. No confirmation.');
   const d=dialogs[0];
   const buttons=[...d.querySelectorAll('button,[role="button"],input[type="button"],input[type="submit"]')].filter(vis);
   const label=b=>clean(b.tagName==='INPUT'?b.value:b.innerText);
   const yes=buttons.filter(b=>label(b)==="YES, I'M SURE!");
   const no=buttons.filter(b=>label(b)==='NOT NOW');
   if(buttons.length!==2||yes.length!==1||no.length!==1)continue;
   const content=clean(d.innerText).replace(/^!\s*/,'')
     .replace("YES, I'M SURE!",'').replace('NOT NOW','').trim();
   if(content!=='ARE YOU SURE TO PROCEED? BECAUSE THIS WILL GENERATE INVOICE!')
     err('Unexpected confirmation message.');
   const b=yes[0];
   if(b.disabled||b.getAttribute('aria-disabled')==='true')continue;
   if(location.href!==url||TRMConnection.classify(url)!=='purchase')
     err('Invoice page changed.');
   verifyPrepared(plan);
   if(!b.isConnected||!vis(b)||!d.contains(b))err('Dialog changed.');
   // Notify the browser controller before navigation can replace this page.
   console.debug('SPMS_TRM_VERIFIED_CONFIRM_V3');
   b.click();
   return checked;
 }
 err('No recognized invoice confirmation. Check TRM before retrying.');
}

globalThis.TRMWorkerAdapter={
 fetch:fetchExact,
 snapshot:(supplier,branch)=>{const s=read();verifySupplier(s,supplier,branch);return publicSnapshot(s)},
 prepare:async p=>{return await prepare(p)},
 verify:()=>{if(!prepared)err('No prepared invoice');return verifyPrepared(prepared)},
 clickCreate
};
})();
