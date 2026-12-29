import {isAmazon, processBatch} from './core.mjs';
import {HANDOFF_VERSION,asAppOrigin,readJobResponse} from './job-contract.mjs';
import {openCartLedger, chromeCartStorage} from './cart-ledger.mjs';
import {createBrowserFlow} from './browser-flow.mjs';
import {amazonPage} from './amazon-page.mjs';
const $=id=>document.getElementById(id), id=location.hash.slice(1);
const send=type=>chrome.runtime.sendMessage({type,id,handoffVersion:HANDOFF_VERSION});
let plan=null, reviewJob=null, tabId=null, cancelled=false;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function render(results=[]) {
  const byAsin=new Map(results.map(x=>[x.asin,x]));
  $('rows').replaceChildren();
  for(const item of plan.items){
    const row=document.createElement('tr'), info=document.createElement('td'), qty=document.createElement('td'), status=document.createElement('td');
    const name=document.createElement('strong'), asin=document.createElement('small');
    name.textContent=item.item_name; asin.textContent=item.asin;
    const link=document.createElement('a');
    link.href=item.product_url; link.textContent='View approved listing'; link.target='_blank';link.rel='noopener noreferrer';
    info.append(name,asin,link); qty.textContent=String(item.quantity);
    const r=byAsin.get(item.asin);
    row.dataset.status=r?.status || 'PENDING';
    const label=document.createElement('strong'), detail=document.createElement('small');
    label.textContent=r? r.status.replaceAll('_',' ') : 'Pending';
    detail.textContent=r?[r.available_stock!=null?`Stock: ${r.available_stock}`:'',r.request_quantity!=null?`This request: ${r.request_quantity}/${item.quantity}`:'',r.added_quantity!=null?`Added now: ${r.added_quantity}`:'',r.cart_quantity!=null?`Cart total: ${r.cart_quantity}`:'',r.message].filter(Boolean).join(' · '):'';
    status.append(label,detail);row.append(info,qty,status);$('rows').append(row);
  }
}
async function currentTab(){return await chrome.tabs.get(tabId);}
async function exec(mode,item=null,expected=null){
  const t=await currentTab();
  if(!isAmazon(t.url||'')) return {status:'BLOCKED',message:'The managed Amazon tab left Amazon.in.'};
  const [data]=await chrome.scripting.executeScript({target:{tabId,frameIds:[0]},func:amazonPage,args:[mode,item,expected]});
  return data?.result || {status:'BLOCKED',message:'Amazon page did not return a result.'};
}
const adapter=createBrowserFlow({
  getTab:currentTab,
  updateTab:url=>chrome.tabs.update(tabId,{url}),
  execute:exec,
  sleep,
  cancelled:()=>cancelled,
  onItem:item=>{$('note').textContent=`Checking ${item.item_name}…`;},
});
async function showFailure(error){
  $('note').textContent=String(error?.message||'Cart preparation could not start.')+(tabId==null?' No Amazon cart action was sent.':' Check the Amazon tab before trying again.');
  if(plan&&tabId==null)render(plan.items.map(item=>({...item,status:'NOT_ATTEMPTED',message:'Cart preparation did not start.'})));
  $('consent').hidden=true;$('start').hidden=true;$('returnApp').hidden=false;
}
$('returnApp').addEventListener('click',async()=>{
  // Returning to a trusted originating tab is navigation only, never cart
  // authorization. A stale review without it cannot guess a ledger origin.
  try{
    const tab=await chrome.tabs.getCurrent();
    if(tab?.openerTabId!=null){
      const opener=await chrome.tabs.get(tab.openerTabId);
      if(asAppOrigin(opener.url)){await chrome.tabs.update(opener.id,{active:true});await chrome.tabs.remove(tab.id);return;}
    }
  }catch{}
  await chrome.tabs.create({url:reviewJob?.sourceOrigin||'https://property-readiness-web.onrender.com/',active:true});
});
$('confirmed').addEventListener('change',()=>{$('start').disabled=!plan||!$('confirmed').checked;});
$('stop').addEventListener('click',()=>{cancelled=true;$('stop').disabled=true;$('note').textContent='Stopping after current cart action is checked…';});
$('openCart').addEventListener('click',async()=>{
  if(tabId==null)return;
  try{await chrome.tabs.update(tabId,{active:true});}
  catch{$('note').textContent='The prepared Amazon tab is no longer available. Check your Amazon cart manually before retrying.';}
});
$('start').addEventListener('click',async()=>{
  if(!$('confirmed').checked||!plan||!reviewJob)return;
  $('start').disabled=true;$('consent').hidden=true;
  try{
    const started=await send('START');
    const checked=readJobResponse(started,id,reviewJob);
    plan=checked.plan;
    const ledger=await openCartLedger(chromeCartStorage(checked.sourceOrigin));
    $('note').textContent='Checking your existing Amazon cart…';
    // Prepare in the background, keeping the review and progress in view.
    const reviewTab=await chrome.tabs.getCurrent();
    const tab=await chrome.tabs.create({url:'about:blank',active:false,
      ...(Number.isInteger(reviewTab?.windowId)?{windowId:reviewTab.windowId}:{})});tabId=tab.id;
    $('stop').hidden=false;
    const result=await processBatch(plan,adapter,ledger,render,()=>cancelled);
    $('note').textContent=`Verified ${result.verifiedUnits} of ${result.requestedUnits} requested units. ${result.verifiedUnits < result.requestedUnits || result.stopped ? 'Some items still need review. ' : ''}${result.safeToOpenCart ? 'The Amazon cart is ready in the background.' : 'Amazon needs manual review in the managed tab.'} Click View Amazon tab to review. No order or payment was made.`;
  }catch(e){await showFailure(e);}
  finally{$('start').hidden=true;$('stop').hidden=true;$('openCart').hidden=tabId==null;await send('FINISH').catch(()=>{});}
});
try{
  const initial=await send('GET_PLAN');
  reviewJob=readJobResponse(initial,id);
  plan=reviewJob.plan;$('request').textContent=`Purchase request #${plan.request_id}`;
  $('note').textContent=`${plan.items.length} selected products. Review the quantities and click Prepare cart. Review actual Amazon prices and delivery before checkout.`;render();
  $('start').disabled=!$('confirmed').checked;
}catch(e){await showFailure(e);}
