import test from 'node:test';
import assert from 'node:assert/strict';
import {validatePlan, processBatch, isAmazon} from '../core.mjs';
const item=(asin,quantity=2)=>({item_name:`Approved ${asin}`,asin,quantity,product_url:`https://www.amazon.in/dp/${asin}`});
const a=item('B000000001'), b=item('B000000002',1);
const plan=(items=[a,b])=>({version:1,request_id:42,expires_at:Date.now()/1000+500,items});
const ready=(quantities={})=>({status:'READY',quantities});
function adapter(initial={},responses={}){
  const quantities={...initial}, clicks=[];
  return {clicks,quantities, async inspectCart(){return ready({...quantities})}, async add(i){clicks.push(i.asin);const r=responses[i.asin]||{status:'ATTEMPTED',attempted_quantity:i.quantity,actual:i.quantity};if(Object.hasOwn(r,"actual"))quantities[i.asin]=r.actual;return r;}};
}
test('plan accepts canonical list and discards extraneous properties',()=>{const p=validatePlan({...plan(),secret:'not carried'});assert.deepEqual(p.items,[a,b]);assert.equal(p.secret,undefined);});
test('expired or malformed plans are rejected',()=>{assert.throws(()=>validatePlan({...plan(),expires_at:1}));assert.throws(()=>validatePlan({...plan(),expires_at:Date.now()/1000+900}));assert.throws(()=>validatePlan(plan([])));});
test('only matching Amazon product URLs and approved bounded integer quantities accepted',()=>{for(const x of [{...a,product_url:'https://amazon.in.evil.test/dp/'+a.asin},{...a,quantity:0},{...a,quantity:51},{...a,quantity:1.5},{...a,product_url:'https://www.amazon.in/s?k=/dp/'+a.asin},{...a,product_url:'https://www.amazon.in/dp/'+b.asin}])assert.throws(()=>validatePlan(plan([x])));assert.equal(isAmazon('https://amazon.in.evil.test/'),false);assert.equal(isAmazon('https://www.amazon.in/'),true);});
test('duplicate ASINs and item names rejected',()=>{assert.throws(()=>validatePlan(plan([a,a])));assert.throws(()=>validatePlan(plan([a,{...b,item_name:a.item_name}])));});
test('12 selected products processed with exactly one add each',async()=>{const items=Array.from({length:12},(_,i)=>item('B'+String(i+1).padStart(9,'0'),2));const ad=adapter();const r=await processBatch(items,ad);assert.equal(ad.clicks.length,12);assert.equal(r.verifiedUnits,24);assert.ok(r.rows.every(x=>x.status==='VERIFIED'));});
test('stock shortfall verifies one of two requested, continues other products',async()=>{const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:1,available_stock:1,actual:1}});const r=await processBatch([a,b],ad);assert.equal(r.rows[0].status,'PARTIAL');assert.equal(r.rows[0].available_stock,1);assert.equal(r.rows[0].remaining_quantity,1);assert.equal(r.verifiedUnits,2);});
test('existing quantity retained, no duplicate add',async()=>{const ad=adapter({[a.asin]:2});const r=await processBatch([a,b],ad);assert.deepEqual(ad.clicks,[b.asin]);assert.equal(r.verifiedUnits,3);});
test('partial existing quantity retained, report missing unit',async()=>{const ad=adapter({[a.asin]:1});const r=await processBatch([a,b],ad);assert.deepEqual(ad.clicks,[b.asin]);assert.equal(r.rows[0].remaining_quantity,1);});
test('unverified click stops next add, no retry',async()=>{const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:2}});const r=await processBatch([a,b],ad);assert.deepEqual(ad.clicks,[a.asin]);assert.equal(r.verifiedUnits,0);assert.equal(r.rows[1].status,'NOT_ATTEMPTED');});
test('stock zero skips item and continues',async()=>{const ad=adapter({}, {[a.asin]:{status:'OUT_OF_STOCK',available_stock:0}});const r=await processBatch([a,b],ad);assert.equal(r.rows[0].status,'OUT_OF_STOCK');assert.equal(r.verifiedUnits,1);});
test('initial security challenge performs no mutations',async()=>{let n=0;const r=await processBatch([a,b],{async inspectCart(){return {status:'BLOCKED',message:'Sign in manually'}},async add(){n++}});assert.equal(n,0);assert.equal(r.verifiedUnits,0);assert.equal(r.safeToOpenCart,false);});
test('existing ASIN with unknown quantity is retained and other approved products can proceed',async()=>{const ad=adapter({[a.asin]:null});const r=await processBatch([a,b],ad);assert.deepEqual(ad.clicks,[b.asin]);assert.equal(r.rows[0].status,'NEEDS_REVIEW');assert.equal(r.rows[1].status,'VERIFIED');assert.equal(r.verifiedUnits,1);});
test('existing above-approved quantity stops without changing it',async()=>{const ad=adapter({[a.asin]:3});const r=await processBatch([a,b],ad);assert.equal(ad.clicks.length,0);assert.equal(ad.quantities[a.asin],3);assert.equal(r.verifiedUnits,0);});
test('a cancelled batch never adds remaining items',async()=>{const ad=adapter();const r=await processBatch([a,b],ad,()=>{},()=>ad.clicks.length>0);assert.deepEqual(ad.clicks,[a.asin]);assert.equal(r.rows[1].status,'NOT_ATTEMPTED');});
test('a changed final cart cannot count as verified',async()=>{const ad=adapter();let checks=0;const inspect=ad.inspectCart.bind(ad);ad.inspectCart=async()=>++checks===3?ready():inspect();const r=await processBatch([a],ad);assert.equal(r.verifiedUnits,0);assert.equal(r.rows[0].status,'NEEDS_REVIEW');});
test('unexpected cart quantity does not count as verified',async()=>{const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:1,actual:2}});const r=await processBatch([a,b],ad);assert.equal(r.verifiedUnits,0);assert.deepEqual(ad.clicks,[a.asin]);});

test('all unavailable items still finish at the cart without adding anything', async () => {
  const ad=adapter({}, {[a.asin]:{status:'OUT_OF_STOCK',available_stock:0}, [b.asin]:{status:'UNAVAILABLE'}});
  let checks=0;const inspect=ad.inspectCart.bind(ad);ad.inspectCart=async()=>{checks++;return inspect();};
  const r=await processBatch([a,b],ad);
  assert.equal(checks,2);assert.equal(r.verifiedUnits,0);assert.equal(r.safeToOpenCart,true);
  assert.deepEqual(r.rows.map(x=>x.status),['OUT_OF_STOCK','UNAVAILABLE']);
});
test('blocked product leaves verification page intact, without navigating back to cart', async () => {
  const ad=adapter({}, {[a.asin]:{status:'BLOCKED',message:'Sign in manually'}});
  let checks=0;const inspect=ad.inspectCart.bind(ad);ad.inspectCart=async()=>{checks++;return inspect();};
  const r=await processBatch([a,b],ad);
  assert.equal(checks,1);assert.equal(r.safeToOpenCart,false);assert.deepEqual(ad.clicks,[a.asin]);
});

test('the extension keeps the exact confirmed listing URL with variation parameters',()=>{
  const original={...a,product_url:'https://www.amazon.in/Kettle/dp/b000000001/ref=abc?th=1&psc=1'};
  assert.deepEqual(validatePlan(plan([original])).items,[original]);
});


test('matching first ASIN present with unknown quantity continues second distinct product and never repeats add',async()=>{
  const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:2,actual:null}});
  const r=await processBatch([a,b],ad);
  assert.deepEqual(ad.clicks,[a.asin,b.asin]);
  assert.equal(r.rows[0].status,'NEEDS_REVIEW');
  assert.match(r.rows[0].message,/Matching ASIN is present/);
  assert.equal(r.rows[1].status,'VERIFIED');
  assert.equal(r.verifiedUnits,1);
});
test('a final read can confirm previously unreadable quantity without adding again',async()=>{
  const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:2,actual:null}});
  let n=0;const inspect=ad.inspectCart.bind(ad);
  ad.inspectCart=async()=>{if(++n===4)ad.quantities[a.asin]=2;return inspect();};
  const r=await processBatch([a,b],ad);
  assert.deepEqual(ad.clicks,[a.asin,b.asin]);
  assert.equal(r.verifiedUnits,3);
  assert.ok(r.rows.every(x=>x.status==='VERIFIED'));
});
test('different ASIN after attempted add still stops before next product',async()=>{
  const wrong='B000000099',ad=adapter();
  ad.add=async item=>{ad.clicks.push(item.asin);ad.quantities[wrong]=1;return {status:'ATTEMPTED',attempted_quantity:item.quantity};};
  const r=await processBatch([a,b],ad);
  assert.deepEqual(ad.clicks,[a.asin]);
  assert.match(r.rows[0].message,/B000000099/);
  assert.equal(r.rows[1].status,'NOT_ATTEMPTED');
  assert.equal(r.verifiedUnits,0);
});
