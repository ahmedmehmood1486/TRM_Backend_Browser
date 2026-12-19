/* Admin-only SPMS→Supabase queue→GitHub Python worker. */
(function(root){
'use strict';
const E=InvoiceEngine,P=SPMSProtocol,DRAFT_KEY='spms-trm-daily-draft-v1';
let selectedId='',imported=null,rawRows=null,blocks=[],workbook=null,context=null,requestBusy=false,sourceNote='';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const val=id=>$(id).value.trim();
function dateLocal(){const d=new Date();return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-')}
function sessionOK(){if(!context||!context.requireSession())throw Error('Your SPMS session has expired. Sign in again.');if(context.current.role!=='Admin')throw Error('Only Admin users may request trade invoices.');}
function draft(userId,take=false){try{const s=JSON.parse(sessionStorage.getItem(DRAFT_KEY)||'null');if(!s)return null;if(s.userId!==userId||Date.now()-s.time>30*60*1000||!Array.isArray(s.rows)||s.rows.length>1000){sessionStorage.removeItem(DRAFT_KEY);return null}if(take)sessionStorage.removeItem(DRAFT_KEY);return s}catch{sessionStorage.removeItem(DRAFT_KEY);return null}}
function reset(){selectedId='';imported=null;rawRows=null;blocks=[];workbook=null;context=null;sourceNote='';requestBusy=false;workerPostingEnabled=false;clearInterval(refreshTimer);sessionStorage.removeItem(DRAFT_KEY)}
function message(text,kind=''){const n=$('trmRequestMessage');if(!n)return;n.textContent=text;n.className='trm-notice '+kind;n.hidden=false}
function selectedRequest(){return context?.requests.find(r=>r.id===selectedId&&r.status==='Paid')}
let refreshTimer=null, workerPostingEnabled=false;
const db=()=>window.spmsSupabase;
async function rpc(name,args={}){sessionOK();const {data,error}=await db().rpc(name,args);if(error)throw Error(error.message);return data;}
async function dispatch(jobId){try{const {data,error}=await db().functions.invoke('spms-trm-dispatch',{body:{job_id:jobId}});if(error)return 'Saved to queue. Retry dispatch or run the process workflow manually.';return data?.message||'Queued for GitHub worker.'}catch{return 'Saved to queue. Retry dispatch or run the process workflow manually.'}}
async function checkConnection(){
 const status=$('trmConnectionStatus');if(!status)return;status.textContent='Checking GitHub worker…';status.className='trm-badge';workerPostingEnabled=false;document.querySelectorAll('[data-trm-approve]').forEach(b=>b.disabled=true);
 try{const data=await rpc('spms_trm_worker_status');if(!status.isConnected)return;
  if(!data?.last_poll_at){status.textContent='Worker not started';status.className='trm-badge warn';$('trmWorkerInfo').textContent='Run the GitHub Actions workflow once after configuring the SQL migration and secrets.';return}
  const last=new Date(data.last_poll_at);
  workerPostingEnabled=data.posting_enabled===true;document.querySelectorAll('[data-trm-approve]').forEach(b=>b.disabled=!workerPostingEnabled);
  status.textContent=data.state==='login_failed'?'TRM login failed':data.state==='processing'?'Worker processing':data.last_login_at?'Last TRM login verified':'Worker checked queue';status.className='trm-badge '+(data.last_login_at&&data.state!=='login_failed'?'good':'warn');
  $('trmWorkerInfo').textContent='Last GitHub run check: '+last.toLocaleString()+' · '+(data.last_login_at?'Last TRM login: '+new Date(data.last_login_at).toLocaleString():'TRM not yet authenticated')+' · '+(data.posting_enabled?'Posting enabled':'Review-only mode (posting disabled)')+' · '+data.state;
 }catch(e){if(!status.isConnected)return;status.textContent='Backend not configured';status.className='trm-badge warn';$('trmWorkerInfo').textContent='Apply the Supabase TRM queue migration first. '+e.message}
}
const badgeStatus=s=>({queued:'Queued',scanning:'Scanning TRM',awaiting_approval:'Ready for approval',approved:'Approved / queued',verifying:'Verifying',posting:'Posting',created:'Created',needs_review:'Needs review',failed:'Failed',unknown:'Verify outcome in TRM',cancelled:'Cancelled'})[s]||s;
async function refreshJobs(){
 const root=$('trmJobs');if(!root)return;
 try{sessionOK();const {data,error}=await db().from('spms_trm_invoice_jobs').select('id,payment_id,requested_by,status,status_message,request_payload,preview,result,invoice_number,created_at,updated_at').order('created_at',{ascending:false}).limit(100);if(error)throw Error(error.message);if(!root.isConnected)return;
  root.replaceChildren();if(!data?.length){root.innerHTML='<p class="empty">No trade invoice requests yet.</p>';return}
  for(const job of data){const p=job.request_payload||{},preview=job.preview||job.result;const box=document.createElement('div');box.className='trm-job';
   const cls=job.status==='created'||job.status==='awaiting_approval'?'good':['failed','needs_review','unknown'].includes(job.status)?'warn':'';
   box.innerHTML=`<div class="trm-panel-head"><div><b>${esc(p.reference||'Trade invoice request')}</b><div class="muted">${esc(p.company||'')} · ${esc(p.supplier||'')} · ${esc(p.currency||'')} ${esc(E.fmt(Number(p.requestedAmount||0)))} · ${esc(new Date(job.created_at).toLocaleString())}</div></div><span class="trm-badge ${cls}">${esc(badgeStatus(job.status))}</span></div><p class="muted">${esc(job.status_message||'')}${job.invoice_number?' · Invoice '+esc(job.invoice_number):''}</p>`;
   if(preview?.folders&&Array.isArray(preview.folders)){const details=document.createElement('details');details.innerHTML='<summary>Review closing combinations · target '+esc(E.gbp(preview.total))+'</summary><div class="table-wrap"><table><thead><tr><th>Folder</th><th>GBP target</th><th>Match</th><th>Selected closing amounts / service / reference</th></tr></thead><tbody>'+preview.folders.map(f=>'<tr><td>'+esc(f.folder)+'</td><td>'+esc(E.gbp(f.target))+'</td><td>'+esc(f.status)+'</td><td>'+((f.closings||[]).map(c=>esc(E.gbp(c.amount)+' · '+(c.service||'')+' '+(c.reference||''))).join('<br>')||'—')+'</td></tr>').join('')+'</tbody></table></div>';box.append(details);}
   const action=document.createElement('div');action.className='trm-actions';
   if(context.current.role==='Admin'){
    if(job.status==='awaiting_approval'){const b=document.createElement('button');b.className='btn btn-primary';b.textContent='Approve TRM invoice';b.dataset.trmApprove='1';b.disabled=!workerPostingEnabled;b.title='Enable posting in the worker only after the dry run is verified.';b.onclick=()=>run(async()=>{if(!confirm('Approve the exact TRM invoice?\nSupplier: '+p.supplier+'\nReference: '+p.reference+'\nTotal: '+E.gbp(preview.total)+'\nReview the closing combinations first.'))return;await rpc('spms_trm_approve',{p_job_id:job.id});message(await dispatch(job.id),'good');await refreshJobs();await checkConnection()});action.append(b);}
    if(['queued','approved'].includes(job.status)){const b=document.createElement('button');b.className='btn btn-light';b.textContent='Retry dispatch';b.onclick=()=>run(async()=>{message(await dispatch(job.id),'good');await refreshJobs();await checkConnection()});action.append(b);}
    if(['queued','awaiting_approval','approved','needs_review','failed'].includes(job.status)){const b=document.createElement('button');b.className='btn btn-light';b.textContent='Cancel request';b.onclick=()=>run(async()=>{if(!confirm('Cancel this unposted invoice request?'))return;await rpc('spms_trm_cancel',{p_job_id:job.id});message('Request cancelled.','good');await refreshJobs()});action.append(b);}
   }
   if(job.status==='unknown'){const warn=document.createElement('p');warn.className='notice';warn.textContent='Do not submit again. Check actual TRM invoice records and update SPMS manually only after verification.';box.append(warn);}
   if(job.status==='created'){const warn=document.createElement('p');warn.className='notice';warn.textContent='Verify the invoice in TRM, then update the existing payment status to Trade Invoice.';box.append(warn);}
   box.append(action);root.append(box);
  }
 }catch(e){if(root.isConnected)root.textContent='Invoice queue unavailable. Apply migration and refresh. '+e.message;}
}
function scheduleJobs(){clearInterval(refreshTimer);refreshTimer=setInterval(()=>{if(!$('trmJobs')){clearInterval(refreshTimer);return}if(!document.hidden){refreshJobs();checkConnection()}},30000)}
function render(rootEl,ctx){
 context=ctx;if(ctx.current.role!=='Admin'){rootEl.textContent='Only Admin users may request trade invoices.';return;}sessionOK();const paid=ctx.requests.filter(r=>r.status==='Paid');if(!paid.some(r=>r.id===selectedId))selectedId='';
 const carried=draft(ctx.current.id,true);
 rootEl.innerHTML=`<div class="page-head"><div><h1>Trade Invoices</h1><p>Prepare a verified supplier payment and queue it for the GitHub Python TRM worker.</p></div><span class="trm-badge" id="trmConnectionStatus">Checking GitHub worker…</span></div>
 <div class="trm-notice" id="trmRequestMessage" hidden role="status"></div>
 <section class="trm-panel"><div class="trm-panel-head"><h2>Backend worker status</h2><button type="button" class="btn btn-light btn-small" id="trmRefreshJobs">Refresh status & requests</button></div><p id="trmWorkerInfo" class="muted">Checking backend…</p></section><section class="trm-panel"><div class="trm-panel-head"><h2>Payment request</h2><button type="button" class="btn btn-light btn-small" id="trmCheckConnection">Check connection</button></div>
 <div class="field"><label>Paid payment request *</label><select id="trmPaymentSelect"><option value="">Select a paid payment request</option>${paid.map(r=>`<option value="${esc(r.id)}" ${r.id===selectedId?'selected':''}>${esc(r.paymentName)} · ${esc(r.company)} · ${esc(r.currency)} ${esc(r.amount)}</option>`).join('')}</select></div>
 <div id="trmRequestDetails" class="trm-details"></div>
 <div class="form-grid"><div class="field"><label>TRM supplier (exact name) *</label><input id="trmSupplier" placeholder="HIJAZ WAY TRANSPORT"></div><div class="field"><label>Invoice reference / payment heading *</label><input id="trmReference" placeholder="Hijaz Way Transport Pmt 12"></div>
 <div class="field"><label>Currency</label><input id="trmCurrency" readonly></div><div class="field"><label>Post date *</label><input type="date" id="trmPostDate" value="${dateLocal()}"></div>
 <div class="field"><label>TRM branch (optional)</label><input id="trmBranch" placeholder="Exact TRM branch"></div><label class="trm-check"><input type="checkbox" id="trmNormalize" checked> Treat TL123456 as folder 123456</label></div>
 </section>
 <section class="trm-panel"><div class="trm-panel-head"><h2>Bank statement</h2></div><div class="form-grid"><div class="field"><label>Bank statement description *</label><textarea id="trmBankDescription" rows="3" placeholder="Paste bank payment description"></textarea></div><div class="field"><label>Actual GBP principal debit (£) *</label><input id="trmBankDebit" inputmode="decimal" placeholder="0.00"><small>Check the actual bank debit, not an estimated exchange rate.</small></div>
 <div class="field"><label>Separate charges statement description</label><textarea id="trmChargesDescription" rows="3"></textarea></div><div class="field"><label>Separate GBP charges (£)</label><input id="trmCharges" inputmode="decimal" value="0.00"><small>Enter zero if charges are already included in the debit.</small></div></div><div class="notice">GBP payments use the sheet total; foreign currency payments allocate the actual GBP bank debit plus separate charges. Verify the source amount and bank descriptions before requesting an invoice.</div></section>
 <section class="trm-panel"><div class="trm-panel-head"><h2>Invoice details / folder lines</h2><span id="trmLineCount" class="trm-badge">0 rows</span></div><p class="muted">Import the Excel payment chunk with FOLDER or PROFILE # and TOTAL COST / TOTAL AMOUNT headers. You can also select rows from Daily Supplier Sheet.</p><div class="field"><label>Upload Excel or CSV</label><input id="trmFile" type="file" accept=".xlsx,.csv,.tsv,.txt"></div><div class="form-grid"><div class="field" id="trmSheetWrap" hidden><label>Worksheet</label><select id="trmSheet"></select></div><div class="field" id="trmBlockWrap" hidden><label>Payment chunk</label><select id="trmBlock"></select></div></div><div class="field"><label>Or paste Excel rows</label><textarea id="trmPaste" rows="6" placeholder="FOLDER&#9;TOTAL COST&#10;123456&#9;100.00"></textarea></div><div class="trm-actions"><button class="btn btn-light" id="trmImportPaste">Import pasted lines</button><button class="btn btn-light" id="trmClearLines">Clear lines</button><a href="daily-supplier-sheet.html" class="btn btn-light trm-link">Daily Supplier Sheet</a></div><div id="trmImportNote" class="muted trm-import-note"></div><div id="trmLines" class="table-wrap"><p class="empty">No folder lines imported.</p></div></section>
 <section class="trm-panel"><div class="trm-panel-head"><h2>Request trade invoice</h2></div><div id="trmPreview" class="trm-details"></div><label class="trm-check"><input type="checkbox" id="trmReviewConfirmed"> I verified the supplier, folder lines, currency and actual bank deduction.</label><div class="trm-actions"><button type="button" class="btn btn-light" id="trmValidate">Validate & preview</button><button type="button" class="btn btn-primary" id="trmSend">Request Trade Invoice</button><button type="button" class="btn btn-light" id="trmDownload">Download request file</button></div><p class="muted">The request enters the Supabase queue. The GitHub Python worker launches on demand, scans TRM, and returns exact closing combinations for approval. Review-only mode blocks approval until posting is enabled. SPMS status remains Paid until you verify creation and update it yourself.</p></section><section class="trm-panel"><div class="trm-panel-head"><h2>Trade invoice request history</h2></div><div id="trmJobs">Loading requests…</div></section>`;
 if(!paid.length)message('No Paid payment requests are available. Record the payment and change its status to Paid first.','warn');
 $('trmPaymentSelect').onchange=()=>{selectedId=val('trmPaymentSelect');prefill();$('trmReviewConfirmed').checked=false;clearPreview()};
 $('trmCheckConnection').onclick=checkConnection;
 $('trmRefreshJobs').onclick=()=>{checkConnection();refreshJobs()};
 $('trmImportPaste').onclick=()=>run(()=>importRows(E.parseDelimited($('trmPaste').value)));
 $('trmClearLines').onclick=()=>{imported=null;workbook=null;rawRows=null;blocks=[];sourceNote='';$('trmFile').value='';$('trmPaste').value='';$('trmSheetWrap').hidden=true;$('trmBlockWrap').hidden=true;renderLines()};
 $('trmFile').onchange=()=>run(async()=>{const file=$('trmFile').files[0];if(!file)return;imported=null;renderLines();workbook=null;$('trmSheetWrap').hidden=true;if(/\.xlsx$/i.test(file.name)){workbook=await XlsxReader.open(file);$('trmSheet').replaceChildren(...workbook.sheets.map((n,i)=>new Option(n,String(i))));$('trmSheetWrap').hidden=false;importRows(await workbook.readSheet(0))}else{if(file.size>20*1024*1024)throw Error('File too large');importRows(E.parseDelimited(await file.text()))}});
 $('trmSheet').onchange=()=>run(async()=>importRows(await workbook.readSheet(Number(val('trmSheet')))));
 $('trmBlock').onchange=()=>run(()=>importBlock(Number(val('trmBlock'))));
 $('trmValidate').onclick=()=>run(()=>{const p=payload(false);showPreview(p);message('Amount and folder totals validated. Check the invoice request details.','good')});
 $('trmSend').onclick=()=>run(async()=>{const p=payload(true);showPreview(p);const job=await rpc('spms_trm_enqueue',{p_request:p});message('Trade invoice request queued. '+await dispatch(job.id),'good');await refreshJobs();await checkConnection()});
 $('trmDownload').onclick=()=>run(()=>{const p=payload(true);showPreview(p);download(p);message('Validated request file downloaded for your records. No job was queued.','good')});
 for(const id of ['trmSupplier','trmReference','trmPostDate','trmBranch','trmNormalize','trmBankDescription','trmBankDebit','trmChargesDescription','trmCharges'])$(id).addEventListener('input',()=>{$('trmReviewConfirmed').checked=false;clearPreview()});
 prefill();if(imported)renderLines();
 if(carried){run(()=>loadDaily(carried));}
 checkConnection();refreshJobs();scheduleJobs();
}
function prefill(){
 const r=selectedRequest();$('trmRequestDetails').innerHTML=r?`<div><small>Company</small><b>${esc(r.company)}</b></div><div><small>Vendor</small><b>${esc(r.vendor)}</b></div><div><small>Request amount</small><b>${esc(r.currency)} ${esc(r.amount)}</b></div><div><small>Recorded settled amount</small><b>${r.settled===''?'—':esc(r.currency)+' '+esc(r.settled)}</b></div><div><small>Status</small><b>Paid</b></div>`:'<span class="muted">Select the paid payment request to prefill its details.</span>';
 $('trmSupplier').value=r?.vendor||'';$('trmReference').value=r?.paymentName||'';$('trmCurrency').value=r?.currency||'';$('trmBankDescription').value=r?.statement||'';
 $('trmBankDebit').value=r?.currency==='GBP'?String(r.amount):'';$('trmCharges').value='0.00';$('trmChargesDescription').value='';
 if(imported?.reference)$('trmReference').value=imported.reference;
}
function clearPreview(){$('trmPreview').replaceChildren();$('trmPreview').textContent='Validate to preview the amount and folder targets.';}
function renderLines(){
 $('trmReviewConfirmed').checked=false;clearPreview();
 if(!imported){$('trmLineCount').textContent='0 rows';$('trmLines').innerHTML='<p class="empty">No folder lines imported.</p>';$('trmImportNote').textContent='';return}
 $('trmLineCount').textContent=imported.lines.length+' rows';
 const sum=imported.lines.reduce((a,b)=>a+b.amount,0);$('trmImportNote').textContent=(sourceNote?sourceNote+' · ':'')+'Source total: '+E.fmt(sum)+(imported.currency?' '+imported.currency:' (verify currency)')+(imported.warnings?.length?' · '+imported.warnings.length+' non-Closed remarks require review':'');
 $('trmLines').innerHTML='<table><thead><tr><th>Row</th><th>Folder</th><th>Supplier invoice</th><th>Service</th><th>Total amount</th><th>Remarks</th></tr></thead><tbody>'+imported.lines.map(r=>'<tr><td>'+esc(r.row)+'</td><td>'+esc(r.folder)+'</td><td>'+esc(r.invoice)+'</td><td>'+esc(r.service)+'</td><td>'+esc(E.fmt(r.amount))+'</td><td>'+esc(r.remarks)+'</td></tr>').join('')+'</tbody></table>';
}
function importRows(rows){imported=null;renderLines();rawRows=rows;blocks=E.paymentBlocks(rows);if(!blocks.length)throw Error('No FOLDER / PROFILE # and amount header found.');$('trmBlockWrap').hidden=blocks.length<2;$('trmBlock').replaceChildren(...blocks.map((b,i)=>new Option(b.heading+' · row '+(b.header+1),String(i))));importBlock(0)}
function importBlock(i){imported=null;renderLines();const b=blocks[i];if(!b)throw Error('Choose a valid payment chunk.');imported=E.parseSheet(rawRows.slice(b.start,b.end));imported.lines.forEach(x=>x.row+=b.start);sourceNote='Imported invoice details';if(imported.reference)$('trmReference').value=imported.reference;renderLines();message('Invoice lines imported. Review the currency and payment totals.','good')}
function loadDaily(d){
 imported=null;renderLines();if(!d.rows.length)throw Error('No Daily Supplier Sheet rows selected.');
 const suppliers=[...new Set(d.rows.map(x=>String(x.supplier||'').trim()).filter(Boolean))];if(suppliers.length>1)throw Error('Select Daily Supplier Sheet records for one supplier per invoice request.');
 const rows=d.rows.map((x,i)=>({row:i+1,folder:String(x.folder||''),amount:E.money(x.amount),sheetGBP:null,invoice:'',service:'',remarks:''}));
 rows.forEach(x=>{E.folder(x.folder);if(x.amount<=0)throw Error('Daily Supplier Sheet contains a non-positive amount.')});
 imported={lines:rows,currency:'',reference:'',warnings:[]};sourceNote='Daily Supplier Sheet selection'+(suppliers.length?' · suppliers: '+suppliers.join(', '):'');renderLines();message('Selected Daily Supplier Sheet rows imported. Choose the paid payment and confirm their currency.','good');
}
function payload(requireConfirm){
 sessionOK();const r=selectedRequest();if(!r)throw Error('Select an existing Paid payment request.');if(!imported)throw Error('Import invoice folder lines first.');if(imported.currency&&imported.currency!==r.currency)throw Error('The Excel currency differs from the selected payment currency.');
 if(requireConfirm&&!$('trmReviewConfirmed').checked)throw Error('Confirm that you reviewed the payment details.');
 return P.validate({version:1,source:'SPMS',paymentId:r.id,company:r.company,vendor:r.vendor,reference:val('trmReference'),supplier:val('trmSupplier'),currency:r.currency,date:val('trmPostDate'),branch:val('trmBranch'),requestedAmount:E.money(String(r.amount)),bankDebit:E.money(val('trmBankDebit')),charges:E.money(val('trmCharges'),{blank:true}),bankDescription:val('trmBankDescription'),chargesDescription:val('trmChargesDescription'),stripTL:$('trmNormalize').checked,lines:imported.lines});
}
function showPreview(p){const plan=E.prepare(p.lines,p);$('trmPreview').innerHTML=`<div><small>Source payment</small><b>${esc(p.currency)} ${E.fmt(p.requestedAmount)}</b></div><div><small>Bank total</small><b>${E.gbp(plan.bankTotal)}</b></div><div><small>Trade invoice target</small><b>${E.gbp(plan.target)}</b></div><div><small>Folder groups</small><b>${plan.folders.length}</b></div><div><small>Reference</small><b>${esc(p.reference)}</b></div><div><small>Supplier</small><b>${esc(p.supplier)}</b></div>`}
function download(p){const blob=new Blob([JSON.stringify(p,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=p.reference.replace(/[^a-z0-9 -]/gi,'_').slice(0,70)+'-TRM-request.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
async function run(fn){if(requestBusy)return;requestBusy=true;const btns=['trmSend','trmDownload','trmValidate'].map($);btns.forEach(b=>{if(b)b.disabled=true});try{await fn()}catch(e){message(e.message||String(e),'error')}finally{requestBusy=false;btns.forEach(b=>{if(b)b.disabled=false})}}
root.SPMSTrade={render,select:id=>{selectedId=id;imported=null;sourceNote=''},hasDraft:userId=>!!draft(userId),reset};
})(globalThis);
