/* Pure exact-penny calculation engine, also usable in Node tests. */
(function(root){
'use strict';
const fail=m=>{throw new Error(m)};
const tidy=v=>String(v??'').replace(/\u00a0/g,' ').trim();
const head=v=>tidy(v).toUpperCase().replace(/\s+/g,' ');
function money(v,{allowNegative=false,blank=false}={}){
 let s=tidy(v); if(!s&&blank)return 0; let neg=false;
 if(/^\(.*\)$/.test(s)){neg=true;s=s.slice(1,-1).trim()}
 s=s.replace(/^(GBP|SAR|USD|EUR|AED|PKR|CAD|AUD|QAR|OMR|KWD|BHD|CHF|JPY|INR|TRY|THB|IDR)\s*/i,'').replace(/\s*(GBP|SAR|USD|EUR|AED|PKR|CAD|AUD|QAR|OMR|KWD|BHD|CHF|JPY|INR|TRY|THB|IDR)$/i,'').replace(/^[£$€]\s*/,'').trim();
 if(s.startsWith('-')){if(neg)fail('Invalid negative amount');neg=true;s=s.slice(1).trim().replace(/^[£$€]\s*/,'')}
 if(!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?$/.test(s))fail('Invalid money: '+tidy(v));
 const [a,b='']=s.replace(/,/g,'').split('.');const val=Number(a)*100+Number(b.padEnd(2,'0'));
 if(!Number.isSafeInteger(val)||val>1e11)fail('Amount exceeds supported range');
 if(neg&&!allowNegative)fail('Negative amount not allowed: '+v);return neg?-val:val;
}
const fmt=p=> (p<0?'-':'')+(Math.abs(p)/100).toFixed(2);
const gbp=p=>'£'+fmt(p);
function folder(v,strip=true){const s=tidy(v).toUpperCase().replace(/\s+/g,''); if(!/^[A-Z0-9-]+$/.test(s))fail('Invalid folder: '+v);return strip&&/^TL\d+$/.test(s)?s.slice(2):s}
function parseDelimited(raw){
 const str=raw.replace(/^\uFEFF/,'');const delimiter=str.includes('\t')?'\t':',';let rows=[],row=[],field='',quoted=false;
 for(let i=0;i<str.length;i++){let c=str[i];if(c==='"'){if(quoted&&str[i+1]==='"'){field+='"';i++}else if(quoted||!field)quoted=!quoted;else field+=c}else if(!quoted&&c===delimiter){row.push(field);field=''}else if(!quoted&&(c==='\n'||c==='\r')){if(c==='\r'&&str[i+1]==='\n')i++;row.push(field);rows.push(row);row=[];field=''}else field+=c}
 if(quoted)fail('Unclosed quote in data');if(field||row.length){row.push(field);rows.push(row)}return rows;
}
function paymentBlocks(rows){
 const folders=['FOLDER','FOLDER #','FOLDER NO','FOLDER NUMBER','PROFILE #','PROFILE','PROFILE NO','PROFILE NUMBER'];
 const costs=['TOTAL COST','TOTAL AMOUNT','AMOUNT','COST'];
 const headers=[];rows.forEach((r,i)=>{if(r.some(c=>folders.includes(head(c)))&&r.some(c=>costs.includes(head(c))))headers.push(i)});
 return headers.map((i,j)=>{let start=i;let heading='Payment header at row '+(i+1);for(let k=i-1;k>=Math.max(0,i-8);k--){const cells=rows[k].map(tidy).filter(Boolean);if(cells.length===1&&/[A-Za-z]/.test(cells[0])&&/PMT|PAYMENT|INVOICE/i.test(cells[0])){start=k;heading=cells[0];break}if(cells.length>1)break}return {start,header:i,heading,end:headers[j+1]??rows.length}}).map((b,j,all)=>({...b,end:all[j+1]?.start??rows.length}));
}
function parseSheet(rows){
 const folders=['FOLDER','FOLDER #','FOLDER NO','FOLDER NUMBER','PROFILE #','PROFILE','PROFILE NO','PROFILE NUMBER'];
 const costs=['TOTAL COST','TOTAL AMOUNT','AMOUNT','COST'];
 let hi=rows.findIndex(r=>r.some(c=>folders.includes(head(c)))&&r.some(c=>costs.includes(head(c))));
 if(hi<0)fail('No FOLDER / PROFILE # and TOTAL COST / AMOUNT header found');
 const h=rows[hi].map(head), fi=h.findIndex(x=>folders.includes(x)),ai=h.findIndex(x=>costs.includes(x)),gi=h.indexOf('GBP'),si=h.findIndex(x=>['SUPPLIER INV.','SUPPLIER INV','SUPPLIER INVOICE','INVOICE'].includes(x)),ri=h.findIndex(x=>x==='REMARKS'),ci=h.findIndex(x=>x==='CURRENCY'),pi=h.findIndex(x=>['PMT. FOR','PMT FOR','SERVICE'].includes(x));
 let lines=[],reference='',currencies=new Set(),warnings=[];
 for(let i=hi-1;i>=0;i--){const cells=rows[i].map(tidy).filter(Boolean);if(cells.length===1){reference=cells[0];break;}}
 const explicitCurrency=v=>{const t=tidy(v).toUpperCase();if(t.includes('£'))return 'GBP';if(t.includes('€'))return 'EUR';const match=t.match(/\b(GBP|SAR|USD|EUR|AED|PKR|CAD|AUD|QAR|OMR|KWD|BHD|CHF|JPY|INR|TRY|THB|IDR)\b/);return match?.[1]||''};
 for(let i=hi+1;i<rows.length;i++){
 const r=rows[i], f=tidy(r[fi]); if(!f){if(r.some(c=>folders.includes(head(c)))&&r.some(c=>costs.includes(head(c))))break;continue;} if(/^TOTALS?$|^GRAND TOTAL$|^SUBTOTAL$/i.test(f))break;
 // Stop at the next payment heading, not silently combine unrelated batches.
 if(!/^[A-Z0-9-]+$/i.test(f.replace(/\s+/g,''))||!(/\d/.test(f))){if(r.map(tidy).filter(Boolean).length===1&&/PMT|PAYMENT/i.test(f))break;fail('Row '+(i+1)+': invalid folder '+f)}
 let av=tidy(r[ai]),cur=explicitCurrency(ci>=0?r[ci]:av); if(/^(GBP|SAR|USD|EUR|AED|PKR|CAD|AUD|QAR|OMR|KWD|BHD|CHF|JPY|INR|TRY|THB|IDR|£|\$|€)$/i.test(av)||(!av&&tidy(r[ai+1])&&h[ai+1]==='')){cur=explicitCurrency(av)||cur;av=tidy(r[ai+1]);}
 const amount=money(av);if(amount<=0)fail('Row '+(i+1)+': payment amount must be positive');if(cur)currencies.add(cur);
 let sheetGBP=null;if(gi>=0&&tidy(r[gi]))sheetGBP=money(r[gi]);
 const remarks=ri>=0?tidy(r[ri]):'';if(remarks&&!/^closed$/i.test(remarks))warnings.push('Row '+(i+1)+': remarks are '+remarks+' (not Closed).');
 lines.push({row:i+1,folder:f,amount,sheetGBP,invoice:si>=0?tidy(r[si]):'',service:pi>=0?tidy(r[pi]):'',remarks});
 }
 if(!lines.length)fail('No payment rows found');if(currencies.size>1)fail('Mixed currencies detected. Import one currency per payment.');
 return {lines,reference,currency:[...currencies][0]||'',warnings};
}
function allocate(weights,total){
 if(!Number.isSafeInteger(total)||total<0||weights.some(w=>!Number.isSafeInteger(w)||w<=0))fail('Invalid allocation');const sum=weights.reduce((a,b)=>a+BigInt(b),0n);if(!sum)fail('Empty allocation');let a=weights.map((x,i)=>{const n=BigInt(x)*BigInt(total);return {i,p:Number(n/sum),r:n%sum}});let left=total-a.reduce((s,x)=>s+x.p,0);a.sort((x,y)=>x.r===y.r?x.i-y.i:x.r>y.r?-1:1);for(let i=0;i<left;i++)a[i].p++;return a.sort((x,y)=>x.i-y.i).map(x=>x.p);
}
function prepare(lines,{currency,bankDebit,charges=0,stripTL=true}){
 if(!lines.length)fail('Import payment rows first');if(!currency)fail('Choose the payment currency');
 let total=lines.reduce((s,x)=>s+x.amount,0);if(!Number.isSafeInteger(total)||total>1e11)fail('Payment exceeds supported range');
 if(!Number.isSafeInteger(bankDebit)||bankDebit<=0||!Number.isSafeInteger(charges)||charges<0)fail('Enter a positive bank debit and non-negative charges');
 if(currency==='GBP'&&bankDebit!==total)fail('GBP bank payment debit must equal the sheet total. Enter separate charges in the charges field.');
 const debit=bankDebit+charges, target=currency==='GBP'?total:debit;if(target>1e11)fail('Target exceeds supported range');
 const groups=new Map();lines.forEach((x,i)=>{const key=folder(x.folder,stripTL);if(!groups.has(key))groups.set(key,{folder:key,originalFolders:new Set(),source:0,rows:[],sheetGBP:0,hasSheetGBP:true});const g=groups.get(key);g.originalFolders.add(x.folder);g.source+=x.amount;g.rows.push(i);if(x.sheetGBP===null||x.sheetGBP===undefined)g.hasSheetGBP=false;else g.sheetGBP+=x.sheetGBP;});
 const folders=[...groups.values()];const alloc=currency==='GBP'?folders.map(x=>x.source):allocate(folders.map(x=>x.source),target);
 const outLines=lines.map(x=>({...x,gbp:0}));folders.forEach((g,i)=>{g.target=alloc[i];g.originalFolders=[...g.originalFolders];const lineAlloc=currency==='GBP'?g.rows.map(j=>lines[j].amount):allocate(g.rows.map(j=>lines[j].amount),g.target);g.rows.forEach((j,k)=>outLines[j].gbp=lineAlloc[k]);if(g.target<=0)fail('Allocation for folder '+g.folder+' is less than one penny; review the payment.');});
 const duplicates=lines.filter((x,i)=>lines.findIndex(y=>folder(y.folder,stripTL)===folder(x.folder,stripTL)&&y.amount===x.amount&&y.invoice===x.invoice&&y.service===x.service)!==i).length;
 return {stripTL,currency,sourceTotal:total,bankDebit,charges,bankTotal:debit,target,rate:currency==='GBP'?1:total/target,folders,lines:outLines,duplicates};
}
// Exact subset sum, including negative refunds, bounded and ambiguity-aware.
function subset(entries,target,limit=150000){
 if(!Number.isSafeInteger(target)||entries.some(e=>!Number.isSafeInteger(e.amount)))fail('Invalid closing amounts');if(entries.length>120)return {status:'complex',options:[]};
 const abs=entries.reduce((s,e)=>s+Math.abs(e.amount),0);if(!Number.isSafeInteger(abs))return {status:'complex',options:[]};
 let dp=new Map([[0,[[]]]]);const neg=Array(entries.length+1).fill(0),pos=neg.slice();for(let i=entries.length-1;i>=0;i--){neg[i]=neg[i+1]+Math.min(0,entries[i].amount);pos[i]=pos[i+1]+Math.max(0,entries[i].amount)}
 for(let i=0;i<entries.length;i++){
 const next=new Map();const add=(sum,paths)=>{if(sum+neg[i+1]>target||sum+pos[i+1]<target)return;let q=next.get(sum)||[];for(const p of paths){if(q.length>=2)break;q.push(p)}next.set(sum,q)};
 for(const [sum,paths] of dp){add(sum,paths);add(sum+entries[i].amount,paths.map(p=>[...p,entries[i].id]));if(next.size>limit)return {status:'complex',options:[]};}dp=next;
 }
 let options=(dp.get(target)||[]).filter(p=>p.length);return {status:options.length===0?'unmatched':options.length===1?'matched':'ambiguous',options};
}
function match(plan,closings){
 const ids=new Set();for(const c of closings){if(ids.has(c.id))fail('Duplicate closing ID: '+c.id);ids.add(c.id)}
 return plan.folders.map(f=>{const candidates=closings.filter(c=>folder(c.folder, plan.stripTL)===f.folder&&c.eligible!==false);return {...f,candidates,...subset(candidates,f.target)};});
}
const api={money,fmt,gbp,folder,parseDelimited,paymentBlocks,parseSheet,allocate,prepare,subset,match,tidy};if(typeof module!=='undefined'&&module.exports)module.exports=api;root.InvoiceEngine=api;
})(typeof globalThis!=='undefined'?globalThis:this);
