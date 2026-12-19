/* Local .xlsx reader using standard Web APIs. No external dependency or upload. */
(function(root){
'use strict';
const dec=new TextDecoder();
function xml(bytes){const doc=new DOMParser().parseFromString(dec.decode(bytes),'application/xml');if(doc.querySelector('parsererror'))throw Error('Invalid workbook XML');return doc}
const tags=(el,name)=>Array.from(el.getElementsByTagNameNS('*',name));
async function unzip(buffer){
 const u=new Uint8Array(buffer);const v=new DataView(buffer);let e=-1;for(let i=u.length-22;i>=Math.max(0,u.length-65557);i--)if(v.getUint32(i,true)===0x06054b50){e=i;break}if(e<0)throw Error('Not a valid XLSX ZIP file');
 const count=v.getUint16(e+10,true);let p=v.getUint32(e+16,true), entries=new Map(),expanded=0;if(count>30000)throw Error('Too many workbook entries');
 for(let i=0;i<count;i++){if(p+46>u.length||v.getUint32(p,true)!==0x02014b50)throw Error('Invalid workbook directory');const method=v.getUint16(p+10,true), compressed=v.getUint32(p+20,true),size=v.getUint32(p+24,true),nl=v.getUint16(p+28,true),xl=v.getUint16(p+30,true),cl=v.getUint16(p+32,true),offset=v.getUint32(p+42,true);const name=dec.decode(u.slice(p+46,p+46+nl));p+=46+nl+xl+cl; if(!name.endsWith('.xml')&&!name.endsWith('.rels'))continue;expanded+=size;if(expanded>80*1024*1024)throw Error('Workbook XML exceeds 80 MB');entries.set(name,{method,compressed,size,offset});}
 return async name=>{const e=entries.get(name);if(!e)return null;const o=e.offset;if(o+30>u.length||v.getUint32(o,true)!==0x04034b50)throw Error('Invalid workbook entry');const start=o+30+v.getUint16(o+26,true)+v.getUint16(o+28,true);if(start+e.compressed>u.length)throw Error('Truncated workbook');const bytes=u.slice(start,start+e.compressed);if(e.method===0)return bytes;if(e.method!==8)throw Error('Unsupported workbook ZIP compression');const s=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'));const reader=s.getReader();let chunks=[],total=0;while(true){const {done,value}=await reader.read();if(done)break;total+=value.length;if(total>e.size||total>80*1024*1024){await reader.cancel();throw Error('Workbook entry too large')}chunks.push(value)}if(total!==e.size)throw Error('Corrupt workbook entry');let out=new Uint8Array(total),at=0;for(const c of chunks){out.set(c,at);at+=c.length}return out;};
}
function col(ref){const s=ref.match(/^[A-Z]+/i)?.[0]||'';let i=0;for(const c of s.toUpperCase())i=i*26+(c.charCodeAt(0)-64);return i-1}
async function open(file){
 if(file.size>20*1024*1024)throw Error('Workbook exceeds 20 MB');const read=await unzip(await file.arrayBuffer());const w=xml(await read('xl/workbook.xml')),rels=xml(await read('xl/_rels/workbook.xml.rels'));let shared=[];const ss=await read('xl/sharedStrings.xml');if(ss)shared=tags(xml(ss),'si').map(si=>tags(si,'t').map(t=>t.textContent).join(''));
 const paths=Object.fromEntries(tags(rels,'Relationship').map(x=>[x.getAttribute('Id'),x.getAttribute('Target')]));
 const sheets=tags(w,'sheet').map(x=>({name:x.getAttribute('name'),path:paths[x.getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships','id')||x.getAttribute('r:id')]})).filter(x=>x.path);
 return {sheets:sheets.map(x=>x.name),readSheet:async(index)=>{
 const s=sheets[index];if(!s)throw Error('Invalid worksheet');const path=s.path.startsWith('/')?s.path.slice(1):'xl/'+s.path.replace(/^\.\//,'');const bytes=await read(path);if(!bytes)throw Error('Worksheet not found');const doc=xml(bytes);let rows=[];
 for(const row of tags(doc,'row')){let r=[];for(const c of tags(row,'c')){let j=col(c.getAttribute('r')||'');if(j<0||j>3000)continue;const type=c.getAttribute('t'),value=tags(c,'v')[0]?.textContent??'';if(type==='s')r[j]=shared[Number(value)]??'';else if(type==='inlineStr')r[j]=tags(c,'t').map(t=>t.textContent).join('');else if(type==='e')r[j]='[Excel error]';else if(type==='b')r[j]=value==='1'?'TRUE':'FALSE';else if(type!=='str'&&value!==''&&Number.isFinite(Number(value))){const number=Number(value);r[j]=Math.abs(number)<1e12&&Math.abs(number*100-Math.round(number*100))<1e-7?String(Math.round(number*100)/100):value;}else r[j]=value;}rows.push(Array.from(r,x=>x??''));if(rows.length>100000)throw Error('Worksheet exceeds 100,000 rows');}return rows;
 }};
}
root.XlsxReader={open};
})(globalThis);
