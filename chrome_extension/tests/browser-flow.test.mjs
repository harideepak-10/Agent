import test from 'node:test';
import assert from 'node:assert/strict';
import {createBrowserFlow,isCartUrl,isProductUrl} from '../browser-flow.mjs';
import {CART_URL} from '../core.mjs';
import {run} from './test-ledger-util.mjs';
import {readFile} from 'node:fs/promises';

const kettle={asin:'B0HL9HRNDM',item_name:'Electric kettle',quantity:1,product_url:'https://www.amazon.in/dp/B0HL9HRNDM'};
const mat={asin:'B091L18YKB',item_name:'Door mat',quantity:2,product_url:'https://www.amazon.in/dp/B091L18YKB'};
const complete=url=>({url,status:'complete'});
const cart=(quantities={})=>({status:'READY',quantities});
const pending={status:'PENDING'};
function fixture({initial=complete('about:blank'), navigation, execute}={}) {
  let current=initial, requested=[], tabs=[], calls=[];
  const flow=createBrowserFlow({
    getTab:async()=>{if(tabs.length)current=tabs.shift(); return current;},
    updateTab:async url=>{requested.push(url);tabs=navigation?.(url,current)||[complete(url)];},
    execute:async(mode,item,expected)=>{calls.push({mode,item,expected,url:current.url});
      return execute?.(mode,item,expected,{current,set:next=>{current=next},queue:next=>{tabs=next}}) ??
        (mode==='after'?pending:mode==='cart'?cart():mode==='identity'?{status:'PRODUCT_READY',observed_asin:item.asin}:mode==='prepare'?{status:'PREPARED',attempted_quantity:item.quantity}:{status:'ATTEMPTED',attempted_quantity:expected});},
    sleep:async()=>{},navigationPolls:8,guardPolls:8,acknowledgementPolls:8,cartPolls:8,expectedCartPolls:8,
  });
  return {flow,requested,calls};
}
test('recognizes canonical cart URLs and exact product ASIN on Amazon India only',()=>{
  assert(isCartUrl(CART_URL+'/ref=nav_cart'));
  assert(isCartUrl('https://www.amazon.in/cart'));
  assert(!isCartUrl('https://amazon.in.evil.test/gp/cart/view.html'));
  assert(!isCartUrl('https://www.amazon.in/gp/cart/view.html.fake'));
  assert(isProductUrl(kettle.product_url+'/ref=abc',kettle.asin));
  assert(!isProductUrl(mat.product_url,kettle.asin));
});
test('stale completed product document is never read as the requested cart',async()=>{
  const f=fixture({initial:complete(kettle.product_url),
    navigation:(url,old)=>[old,old,{...old,pendingUrl:url},{url,status:'loading'},complete(url)],
    execute:(mode)=>mode==='cart'?cart():undefined});
  assert.deepEqual(await f.flow.inspectCart(),cart());
  assert(f.calls.filter(x=>x.mode==='cart').every(x=>x.url===CART_URL));
});
test('delayed cart verification tolerates detached frame and empty snapshots, confirms exact selected quantities',async()=>{
  let clicked=0, postReads=0, added={};
  const f=fixture({execute:(mode,item,expected,ctx)=>{
    if(mode==='click'){
      clicked++;
      // Submission replaced the document; Chrome can reject executeScript even
      // though Amazon received the click. Never send it a second time.
      ctx.queue([{url:item.product_url,status:'loading',pendingUrl:CART_URL},complete(CART_URL)]);
      added={...added,[item.asin]:expected};
      postReads=0;
      throw new Error('Frame removed');
    }
    if(mode==='after' && isCartUrl(ctx.current.url))return {status:'ACKNOWLEDGED'};
    if(mode==='cart' && clicked){
      postReads++;
      if(postReads===1)throw new Error('Frame removed');
      if(postReads<=3)return cart(Object.fromEntries(Object.entries(added).slice(0,-1)));
      return cart(added);
    }
  }});
  const result=await run([kettle,mat],f.flow);
  assert.equal(result.verifiedUnits,3);
  assert.equal(clicked,2);
  assert.equal(result.rows.every(row=>row.status==='VERIFIED'),true);
});
test('a verified empty cart after a click is reported clearly and no second product is attempted',async()=>{
  let clicked=0;
  const f=fixture({execute:(mode,item,expected,ctx)=>{
    if(mode==='click'){ clicked++;ctx.queue([complete(CART_URL)]);return {status:'ATTEMPTED',attempted_quantity:expected};}
    if(mode==='after' && isCartUrl(ctx.current.url))return {status:'ACKNOWLEDGED'};
  }});
  const result=await run([kettle,mat],f.flow);
  assert.equal(result.verifiedUnits,0);
  assert.equal(clicked,1);
  assert.match(result.rows[0].message,/empty cart/);
  assert.equal(result.rows[1].status,'NOT_ATTEMPTED');
});
test('sign-in redirect after click stops and preserves the challenge tab',async()=>{
  const f=fixture({execute:(mode,item,expected,ctx)=>{
    if(mode==='click'){
      ctx.queue([complete('https://www.amazon.in/ap/signin')]);
      return {status:'ATTEMPTED',attempted_quantity:expected};
    }
  }});
  const result=await run([kettle,mat],f.flow);
  assert.equal(result.verifiedUnits,0);
  assert.equal(result.safeToOpenCart,false);
  assert.equal(f.calls.filter(x=>x.mode==='click').length,1);
  assert.equal(f.requested.at(-1),kettle.product_url);
});
test('redirect to a different ASIN does not prepare or click the wrong item',async()=>{
  const f=fixture({navigation:url=>[complete(url===kettle.product_url?mat.product_url:url)]});
  const result=await run([kettle],f.flow);
  assert.equal(result.verifiedUnits,0);
  assert(!f.calls.some(x=>x.mode==='prepare'||x.mode==='click'));
});
test('review account option is prechecked while a deliberate Prepare cart click remains required',async()=>{
  const html=await readFile(new URL('../review.html',import.meta.url),'utf8');
  const js=await readFile(new URL('../review.mjs',import.meta.url),'utf8');
  assert.match(html,/<input id="confirmed" type="checkbox" checked>/);
  assert.match(html,/<button id="start" disabled>Prepare cart<\/button>/);
  assert.match(js,/\$\('start'\)\.disabled=!\$\('confirmed'\)\.checked/);
  assert.match(js,/\$\('start'\)\.addEventListener\('click'/);
});

test('exact compared URL is used for navigation, then same ASIN can redirect to the mobile path',async()=>{
  const approved={...kettle,product_url:'https://www.amazon.in/Kettle/dp/B0HL9HRNDM/ref=abc?th=1&psc=1'};
  const f=fixture({
    navigation:url=>[complete(url===approved.product_url?'https://www.amazon.in/gp/aw/d/b0hl9hrndm':url)],
    execute:(mode,item,expected,ctx)=>{
      if(mode==='click'){
        ctx.queue([complete(CART_URL)]);
        return {status:'ATTEMPTED',attempted_quantity:expected};
      }
      if(mode==='after' && isCartUrl(ctx.current.url))return {status:'ACKNOWLEDGED'};
    }
  });
  const result=await f.flow.add(approved);
  assert.equal(result.status,'ATTEMPTED');
  assert.deepEqual(f.requested,[approved.product_url]);
  assert.equal(f.calls.filter(x=>x.mode==='click').length,1);
});
test('tab URL may be correct before the main frame is replaced; retry identity only before preparing',async()=>{
  let reads=0;
  const f=fixture({execute:(mode,item,expected,ctx)=>{
    if(mode==='identity' && ++reads<=2)return {status:'UNRECOGNIZED',message:'Still reading previous document.'};
    if(mode==='click'){ctx.queue([complete(CART_URL)]);return {status:'ATTEMPTED',attempted_quantity:expected};}
    if(mode==='after' && isCartUrl(ctx.current.url))return {status:'ACKNOWLEDGED'};
  }});
  assert.equal((await f.flow.add(kettle)).status,'ATTEMPTED');
  assert.equal(reads,3);
  assert.equal(f.calls.filter(x=>x.mode==='prepare').length,1);
  assert.equal(f.calls.filter(x=>x.mode==='click').length,1);
});
test('different ASIN redirect is reported and left visible instead of returning to empty cart',async()=>{
  const f=fixture({navigation:url=>[complete(url===kettle.product_url?mat.product_url:url)]});
  const result=await run([kettle],f.flow);
  assert.match(result.rows[0].message,/B0HL9HRNDM.*B091L18YKB/);
  assert.equal(result.safeToOpenCart,false);
  assert.equal(f.requested.at(-1),kettle.product_url);
});


test('post-add polling waits for the combined baseline plus the requested increment',async()=>{
  let reads=0;
  const f=fixture({initial:complete(CART_URL),execute:(mode)=>{
    if(mode==='after')return {status:'ACKNOWLEDGED'};
    if(mode==='cart')return cart({[kettle.asin]:++reads>=4?2:1});
  }});
  const result=await f.flow.inspectCart(kettle,{attempted_quantity:1},1);
  assert.equal(result.quantities[kettle.asin],2);
  assert.ok(reads>=4);
});
test('browser never clicks when durable attempt reservation fails',async()=>{
  const f=fixture();
  const r=await f.flow.add(kettle,async()=>{throw new Error('storage denied');});
  assert.equal(r.status,'BLOCKED');assert(!f.calls.some(x=>x.mode==='click'));
});
