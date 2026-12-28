import {CART_URL, isAmazon, processBatch} from './core.mjs';
import {amazonPage} from './amazon-page.mjs';
const $=id=>document.getElementById(id), id=location.hash.slice(1);
const send=type=>chrome.runtime.sendMessage({type,id});
let plan=null, tabId=null, cancelled=false, initialNavigation=true;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function render(results=[]) {
  const byAsin=new Map(results.map(x=>[x.asin,x]));
  $('rows').replaceChildren();
  for(const item of plan.items){
    const row=document.createElement('tr'), info=document.createElement('td'), qty=document.createElement('td'), status=document.createElement('td');
    const name=document.createElement('strong'), asin=document.createElement('small');
    name.textContent=item.item_name; asin.textContent=item.asin; info.append(name,asin); qty.textContent=String(item.quantity);
    const r=byAsin.get(item.asin);
    row.dataset.status=r?.status || 'PENDING';
    const label=document.createElement('strong'), detail=document.createElement('small');
    label.textContent=r? r.status.replaceAll('_',' ') : 'Pending';
    detail.textContent=r?[r.available_stock!=null?`Stock: ${r.available_stock}`:'',r.cart_quantity!=null?`Cart: ${r.cart_quantity}`:'',r.message].filter(Boolean).join(' · '):'';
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
async function navigate(url){
  if(!isAmazon(url))throw new Error('Invalid navigation');
  const prior=await currentTab();
  if(!isAmazon(prior.url||'') && !(initialNavigation && (!prior.url || prior.url==='about:blank')))throw new Error('Managed tab changed');
  initialNavigation=false;
  await chrome.tabs.update(tabId,{url});
  for(let i=0;i<80;i++){
    const tab=await currentTab();
    if(tab.status==='complete'&&isAmazon(tab.url||'')&&tab.url!=='about:blank'){
      await sleep(650);return;
    }
    if(tab.status==='complete' && tab.url && tab.url!=='about:blank' && !isAmazon(tab.url)) throw new Error('Unexpected destination');
    await sleep(250);
  }
  throw new Error('Amazon navigation timed out');
}
const adapter={
  async inspectCart(){
    // Stop before any further navigation if the previous page is a challenge, checkout or other unsafe state.
    const current=await currentTab();
    if(isAmazon(current.url||'')){
      const guard=await exec('after');
      if(guard.status==='BLOCKED')return guard;
    }
    await navigate(CART_URL);
    let result, previous=null;
    for(let i=0;i<10;i++){
      result=await exec('cart');
      if(result.status==='BLOCKED')return result;
      const state = result.status==='READY' ? JSON.stringify(result.quantities) : null;
      if(state!==null && previous===state)return result;
      previous=state;
      await sleep(450);
    }
    return {status:'UNRECOGNIZED',message:'The cart did not stabilize. Review before retrying.'};
  },
  async add(item){
    if(cancelled)return {status:'NEEDS_REVIEW',message:'Stopped before next add.'};
    $('note').textContent=`Checking ${item.item_name}…`;
    await navigate(item.product_url);
    const prepared=await exec('prepare',item);
    if(prepared.status!=='PREPARED')return prepared;
    if(cancelled)return {status:'NEEDS_REVIEW',message:'Stopped before the add click.'};
    await sleep(600);
    let attempt;
    try { attempt=await exec('click', item, prepared.attempted_quantity); } catch {
      // Execution can be interrupted by navigation after the one click. Treat it as uncertain.
      attempt={status:'ATTEMPTED',attempted_quantity:prepared.attempted_quantity,available_stock:prepared.available_stock};
    }
    if(attempt.status!=='ATTEMPTED')return attempt;
    for(let i=0;i<12;i++){
      let status;
      try{ status=await exec('after'); }catch{await sleep(500);continue;}
      if(status.status==='BLOCKED')return status;
      if(status.status==='ACKNOWLEDGED')break;
      await sleep(500);
    }
    // A positive acknowledgement is not proof; actual cart row and quantity must match.
    return attempt;
  }
};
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
    $('note').textContent='Checking your existing Amazon cart…';
    const tab=await chrome.tabs.create({url:'about:blank',active:false});tabId=tab.id;
    $('stop').hidden=false;$('openCart').hidden=false;
    const result=await processBatch(plan.items,adapter,render,()=>cancelled);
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
  $('note').textContent=`${plan.items.length} selected products. Confirm before adding. Review actual Amazon prices and delivery before checkout.`;render();
}catch(e){$('note').textContent=e.message;$('consent').hidden=true;}
