import {CART_URL, isAmazon, productAsin} from './core.mjs';

// Chrome can still report the old, completed document immediately after tabs.update
// or while an Add to Cart submission is navigating. Never act on that document.
export const isCartUrl = url => isAmazon(url) && /^\/(?:gp\/cart\/view\.html|cart(?:\/view\.html)?)(?:\/ref=[^/]+)?\/?$/i.test(new URL(url).pathname);
export const isProductUrl = (url, asin) => /^[A-Z0-9]{10}$/.test(asin || '') && productAsin(url)===asin;
const isBlockedUrl = url => isAmazon(url) &&
  /^(?:\/(?:ap|ax)\/)|captcha|robot-check|checkout|buy-now|\/gp\/buy\//i.test(new URL(url).pathname);
const ready = tab => tab.status === 'complete' && isAmazon(tab.url || '') &&
  (!tab.pendingUrl || tab.pendingUrl === tab.url);
const blocked = message => ({status:'BLOCKED', message});
const unreadable = message => ({status:'UNRECOGNIZED', message});

// The only mutation mode is click. Read-only guards and snapshots can be
// retried when the frame is replaced; a click is never retried.
export function createBrowserFlow({getTab, updateTab, execute, sleep,
  interval=500, navigationPolls=90, guardPolls=90, acknowledgementPolls=50,
  cartPolls=40, expectedCartPolls=40, onItem=()=>{}, cancelled=()=>false}) {
  let initial = true;
  const pause = () => sleep(interval);
  async function tab() {
    try { return await getTab(); }
    catch { return null; }
  }
  function invalid(t) {
    return t && t.url && t.url !== 'about:blank' && !isAmazon(t.url);
  }
  async function navigate(url, matches, expectedAsin=null) {
    if(!isAmazon(url)) return blocked('Invalid Amazon destination.');
    const before=await tab();
    if(!before) return blocked('The managed Amazon tab was closed.');
    if(invalid(before) || (!initial && !isAmazon(before.url||'')))
      return blocked('The managed tab left Amazon.in. No further action was sent.');
    initial=false;
    try { await updateTab(url); }
    catch { return blocked('Chrome could not open the requested Amazon page.'); }
    let consecutive=0, lastTab=null;
    for(let i=0;i<navigationPolls;i++){
      const t=await tab();
      if(!t) return blocked('The managed Amazon tab was closed.');
      lastTab=t;
      if(invalid(t)) return blocked('The managed tab left Amazon.in. No further action was sent.');
      if(ready(t) && isBlockedUrl(t.url)) return blocked('Amazon opened sign-in, verification or checkout. Review the managed tab manually.');
      if(ready(t) && matches(t.url)) {
        if(++consecutive>=2) return {status:'READY'};
      } else consecutive=0;
      await pause();
    }
    if(expectedAsin && lastTab && ready(lastTab)) {
      const observed=productAsin(lastTab.url);
      return unreadable(`Expected ASIN ${expectedAsin}; Amazon opened ${observed || 'a page without a recognized product ASIN'}. No add was sent.`);
    }
    return unreadable('Amazon did not finish opening the expected page. Check the managed tab before retrying.');
  }

  // Wait through transient detached-document errors, including those after
  // an add click. Do not navigate away from a challenge or an in-flight page.
  async function guard({waitForAck=false}={}) {
    let stableUrl=null, consecutive=0, last=null;
    const limit=waitForAck?acknowledgementPolls:guardPolls;
    for(let i=0;i<limit;i++){
      const t=await tab();
      if(!t) return blocked('The managed Amazon tab was closed.');
      if(invalid(t)) return blocked('The managed tab left Amazon.in. No further action was sent.');
      if(ready(t)) {
        if(isBlockedUrl(t.url)) return blocked('Amazon opened sign-in, verification or checkout. Review the managed tab manually.');
        consecutive = stableUrl===t.url ? consecutive+1 : 1;
        stableUrl=t.url;
        if(consecutive>=2) {
          try {
            last=await execute('after');
            if(last?.status==='BLOCKED') return last;
            if(last?.status==='ACKNOWLEDGED' || (!waitForAck && last?.status==='PENDING')) return last;
          } catch { consecutive=0; last=null; }
        }
      } else { consecutive=0; stableUrl=null; last=null; }
      await pause();
    }
    // No acknowledgement is not proof of rejection. Continue only to a
    // read-only cart inspection if a settled, guarded page was actually seen.
    if(waitForAck && consecutive>=2 && last?.status==='PENDING') return last;
    return unreadable('Amazon was still navigating or did not return a readable page. Check the cart before retrying.');
  }

  async function inspectCart(item=null, attempt=null, baseline=0) {
    const current=await tab();
    if(!current) return blocked('The managed Amazon tab was closed.');
    if(!initial || isAmazon(current.url||'')){
      const checked=await guard();
      if(!['PENDING','ACKNOWLEDGED'].includes(checked.status)) return checked;
    }
    const settled=await tab();
    if(!settled) return blocked('The managed Amazon tab was closed.');
    if(!ready(settled) || !isCartUrl(settled.url)) {
      const nav=await navigate(CART_URL,isCartUrl);
      if(nav.status!=='READY') return nav;
    }
    let result=null, previous=null, stableCount=0, lastReason='';
    const limit=item?expectedCartPolls:cartPolls;
    for(let i=0;i<limit;i++){
      const t=await tab();
      if(!t) return blocked('The managed Amazon tab was closed.');
      if(invalid(t)) return blocked('The managed tab left Amazon.in. No further action was sent.');
      if(ready(t) && isBlockedUrl(t.url)) return blocked('Amazon opened sign-in, verification or checkout. Review the managed tab manually.');
      if(ready(t) && isCartUrl(t.url)) {
        try {
          result=await execute('cart');
          if(result?.status==='BLOCKED') return result;
          const snapshot=result?.status==='READY' ? JSON.stringify(result.quantities) : null;
          if(snapshot!==null) {
            stableCount=previous===snapshot ? stableCount+1 : 1;
            previous=snapshot;
            // Do not accept an empty or partial snapshot as final immediately
            // after a click. Amazon may populate its cart asynchronously.
            const actual=item ? result.quantities[item.asin] : null;
            if(stableCount>=2 && (!item || (Number.isInteger(actual) && actual >= baseline + (attempt?.attempted_quantity ?? item.quantity)))) return result;
          } else { previous=null; stableCount=0; lastReason=result?.message||''; }
        } catch {
          result=null; previous=null; stableCount=0;
          lastReason='Chrome lost the Amazon cart document while it was loading.';
        }
      } else {result=null; previous=null; stableCount=0;}
      await pause();
    }
    if(result?.status==='READY' && stableCount>=2) return result;
    return unreadable(lastReason || 'The active Amazon cart could not be read after waiting. Check the managed tab before retrying.');
  }

  async function waitForProduct(item) {
    let last=null;
    for(let i=0;i<guardPolls;i++){
      const t=await tab();
      if(!t) return blocked('The managed Amazon tab was closed.');
      if(invalid(t)) return blocked('The managed tab left Amazon.in. No further action was sent.');
      if(ready(t) && isBlockedUrl(t.url)) return blocked('Amazon opened sign-in, verification or checkout. Review the managed tab manually.');
      if(ready(t) && isProductUrl(t.url,item.asin)){
        try {
          last=await execute('identity',item);
          if(last?.status==='BLOCKED' || last?.status==='PRODUCT_READY') return last;
        } catch { /* Frame was replaced; retry only this read-only check. */ }
      } else if(ready(t)) {
        last=unreadable(`Expected ASIN ${item.asin}; Amazon opened ${productAsin(t.url) || 'a page without a recognized product ASIN'}. No add was sent.`);
      }
      await pause();
    }
    return last?.status==='UNRECOGNIZED' ? last : unreadable(`Could not confirm ASIN ${item.asin} in the displayed product document. No add was sent.`);
  }

  async function add(item, beforeClick=async()=>{}) {
    if(cancelled()) return {status:'NEEDS_REVIEW',message:'Stopped before next add.'};
    onItem(item);
    const nav=await navigate(item.product_url,url=>isProductUrl(url,item.asin),item.asin);
    if(nav.status!=='READY') return nav;
    const check=await guard();
    if(!['PENDING','ACKNOWLEDGED'].includes(check.status)) return check;
    const identity=await waitForProduct(item);
    if(identity.status!=='PRODUCT_READY') return identity;
    // Both prepare and click additionally validate the actual ASIN and buy box.
    let prepared;
    try { prepared=await execute('prepare',item); }
    catch { return unreadable('The selected product page changed before quantity selection. No add was sent.'); }
    if(prepared?.status!=='PREPARED') return prepared||unreadable('The product page could not be read. No add was sent.');
    await sleep(600);
    if(cancelled()) return {status:'NEEDS_REVIEW',message:'Stopped before the add click.'};
    const t=await tab();
    if(!t || !ready(t) || !isProductUrl(t.url,item.asin)) return unreadable(`Expected ASIN ${item.asin}; the product page changed to ${productAsin(t?.url) || 'a different page'} before the add. No click was sent.`);
    // The request journal must durably reserve the exact proposed addition
    // before the single click. If storage fails, stop without mutation.
    try { await beforeClick(prepared); }
    catch { return blocked('Could not save the cart attempt. No add was sent.'); }
    if(cancelled())return {status:'NEEDS_REVIEW',message:'Stopped before the add click.',no_click:true};
    let attempt;
    try { attempt=await execute('click',item,prepared.attempted_quantity); }
    catch {
      // The click may have already happened during frame replacement.
      attempt={status:'ATTEMPTED',attempted_quantity:prepared.attempted_quantity,available_stock:prepared.available_stock};
    }
    if(attempt?.status!=='ATTEMPTED') return attempt||unreadable('Chrome did not confirm the add action. Check the cart before retrying.');
    const ack=await guard({waitForAck:true});
    if(!['PENDING','ACKNOWLEDGED'].includes(ack.status)) return ack;
    return attempt;
  }
  return {inspectCart,add};
}
