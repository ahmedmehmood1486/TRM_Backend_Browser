/* Safe URL classification, shared by the dashboard and bridge. */
(function(root){
'use strict';
const PURCHASE_URL='https://travelresourcemanager.com/purchase-order';
function classify(url){
 try{
  const u=new URL(url);
  if(u.protocol!=='https:'||!['travelresourcemanager.com','www.travelresourcemanager.com'].includes(u.hostname)||u.port!==''||u.username||u.password)return 'other';
  const path=u.pathname.replace(/\/+$/,'').toLowerCase();
  if(path==='/purchase-order')return 'purchase';
  if(/(^|\/)(login|sign-in|signin)(\/|$)/.test(path))return 'login';
  return 'trm';
 }catch{return 'other'}
}
function findTabs(tabs){
 return tabs.map(t=>({...t,kind:classify(t.url||t.pendingUrl)})).filter(t=>t.kind!=='other');
}
const api={PURCHASE_URL,classify,findTabs};
if(typeof module!=='undefined'&&module.exports)module.exports=api;root.TRMConnection=api;
})(typeof globalThis!=='undefined'?globalThis:this);
