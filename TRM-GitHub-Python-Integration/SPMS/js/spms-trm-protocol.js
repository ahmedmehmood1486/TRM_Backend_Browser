/* Shared, strict invoice request schema. Contains no credentials and cannot post invoices. */
(function(root){
'use strict';
const e=root.InvoiceEngine||(typeof require==='function'?require('./engine.js'):null);
const currencies=['GBP','SAR','USD','EUR','AED','PKR','CAD','AUD','QAR','OMR','KWD','BHD','CHF','JPY','INR','TRY','THB','IDR'];
function str(v,name,max,required=false){if(typeof v!=='string')throw Error(name+' must be text.');v=v.trim();if((required&&!v)||v.length>max||v.includes('\u0000'))throw Error('Invalid '+name+'.');return v}
function penny(v,name,positive=false){if(!Number.isSafeInteger(v)||v<0||v>1e11||(positive&&v===0))throw Error('Invalid '+name+'.');return v}
function originInfo(url){try{const u=new URL(url);if(u.username||u.password||!['https:','http:'].includes(u.protocol))return null;if(u.protocol==='http:'&&!['localhost','127.0.0.1'].includes(u.hostname))return null;if(['travelresourcemanager.com','www.travelresourcemanager.com'].includes(u.hostname))return null;return {origin:u.origin,pattern:u.protocol+'//'+u.hostname+'/*'}}catch{return null}}
function validate(input){
 if(!input||input.version!==1||input.source!=='SPMS')throw Error('Unsupported SPMS request format.');
 const paymentId=str(input.paymentId,'payment ID',100,true);
 if(!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(paymentId))throw Error('Invalid SPMS payment ID.');
 const reference=str(input.reference,'reference',180,true),supplier=str(input.supplier,'TRM supplier',200,true),company=str(input.company,'company',200,true),vendor=str(input.vendor,'vendor',200,true),currency=input.currency;
 if(!currencies.includes(currency))throw Error('Unsupported currency.');
 const date=str(input.date,'post date',10,true);if(!/^\d{4}-\d{2}-\d{2}$/.test(date)||!Number.isFinite(Date.parse(date+'T00:00:00Z'))||new Date(date+'T00:00:00Z').toISOString().slice(0,10)!==date)throw Error('Invalid post date.');
 const requestedAmount=penny(input.requestedAmount,'requested amount',true),bankDebit=penny(input.bankDebit,'GBP debit',true),charges=penny(input.charges,'GBP charges'),bankDescription=str(input.bankDescription,'bank description',5000,true),chargesDescription=str(input.chargesDescription,'charges description',5000),branch=str(input.branch,'branch',200);
 if(charges&&!chargesDescription)throw Error('Enter the bank charge statement description.');
 if(!Array.isArray(input.lines)||input.lines.length===0||input.lines.length>1000)throw Error('Request requires 1–1,000 payment lines.');
 const lines=input.lines.map((x,i)=>{if(!x||typeof x!=='object')throw Error('Invalid payment line.');const folder=str(x.folder,'folder',60,true);e.folder(folder,input.stripTL!==false);return {row:i+1,folder,amount:penny(x.amount,'line amount',true),sheetGBP:x.sheetGBP==null?null:penny(x.sheetGBP,'sheet GBP'),invoice:str(x.invoice||'','supplier invoice',200),service:str(x.service||'','service',200),remarks:str(x.remarks||'','remarks',200)}});
 if(lines.reduce((s,x)=>s+x.amount,0)!==requestedAmount)throw Error('Payment rows must equal the original SPMS requested amount exactly.');
 const stripTL=input.stripTL!==false,plan=e.prepare(lines,{currency,bankDebit,charges,stripTL});
 return {version:1,source:'SPMS',paymentId,company,vendor,reference,supplier,currency,date,branch,requestedAmount,bankDebit,charges,bankDescription,chargesDescription,stripTL,lines};
}
const api={validate,originInfo,currencies};if(typeof module!=='undefined'&&module.exports)module.exports=api;root.SPMSProtocol=api;
})(typeof globalThis!=='undefined'?globalThis:this);
