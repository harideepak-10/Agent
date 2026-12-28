import {isAmazon, processBatch, APP_ORIGINS} from './core.mjs';
import {openCartLedger, chromeCartStorage} from './cart-ledger.mjs';
import {createBrowserFlow} from './browser-flow.mjs';
import {amazonPage} from './amazon-page.mjs';
const $=id=>document.getElementById(id), id=location.hash.slice(1);
const send=type=>chrome.runtime.sendMessage({type,id});
let plan=null, tabId=null, cancelled=false;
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
$('confirmed').addEventListener('change',()=>{$('start').disabled=!plan||!$('confirmed').checked;});
$('stop').addEventListener('click',()=>{cancelled=true;$('stop').disabled=true;$('note').textContent='Stopping after current cart action is checked…';});
$('openCart').addEventListener('click',async()=>{if(tabId!=null)await chrome.tabs.update(tabId,{active:true}).catch(()=>{});});
$('start').addEventListener('click',async()=>{
  if(!$('confirmed').checked||!plan)return;
  $('start').disabled=true;$('consent').hidden=true;
  try{
    const started=await send('START');
    if(!started?.ok)throw new Error(started?.message||'Could not start cart review.');
    plan=started.plan;
    if(!APP_ORIGINS.has(started.sourceOrigin))throw new Error('Open a fresh cart review from the Property Readiness website.');
    const ledger=await openCartLedger(chromeCartStorage(started.sourceOrigin));
    $('note').textContent='Checking your existing Amazon cart…';
    const tab=await chrome.tabs.create({url:'about:blank',active:true});tabId=tab.id;
    $('stop').hidden=false;$('openCart').hidden=false;
    const result=await processBatch(plan,adapter,ledger,render,()=>cancelled);
    $('note').textContent=`Verified ${result.verifiedUnits} of ${result.requestedUnits} requested units. ${result.verifiedUnits < result.requestedUnits || result.stopped ? 'Some items still need review. ' : ''}${result.safeToOpenCart ? 'The Amazon cart is open.' : 'Amazon needs manual review in the managed tab.'} No order or payment was made.`;
    // Review the same Amazon tab, including any visible challenge or error. Do not open checkout.
    await chrome.tabs.update(tabId,{active:true}).catch(()=>{});
  }catch(e){$('note').textContent=e?.message||'Cart preparation stopped. Check the Amazon tab before retrying.';}
  finally{$('start').hidden=true;$('stop').hidden=true;await send('FINISH').catch(()=>{});}
});
try{
  const initial=await send('GET_PLAN');
  if(!initial?.ok)throw new Error(initial?.message||'Open a fresh approved shopping list in Property Readiness.');
  plan=initial.plan;$('request').textContent=`Purchase request #${plan.request_id}`;
  $('note').textContent=`${plan.items.length} selected products. Review the quantities and click Prepare cart. Review actual Amazon prices and delivery before checkout.`;render();
  $('start').disabled=!$('confirmed').checked;
}catch(e){$('note').textContent=e.message;$('consent').hidden=true;}
