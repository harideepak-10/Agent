import test from 'node:test';
import assert from 'node:assert/strict';
import {validatePlan, isAmazon} from '../core.mjs';
import {run,memoryStorage} from './test-ledger-util.mjs';
const item=(asin,quantity=2)=>({item_name:`Approved ${asin}`,asin,quantity,product_url:`https://www.amazon.in/dp/${asin}`});
const a=item('B000000001'), b=item('B000000002',1);
const plan=(items=[a,b])=>({version:1,request_id:42,expires_at:Date.now()/1000+500,items});
const ready=(quantities={})=>({status:'READY',quantities});
function adapter(initial={},responses={}){
  const quantities={...initial}, clicks=[];
  return {clicks,quantities, async inspectCart(){return ready({...quantities})}, async add(i,beforeClick){const r=responses[i.asin]||{status:'ATTEMPTED',attempted_quantity:i.quantity,actual:i.quantity};
    if(r.status==='ATTEMPTED'){await beforeClick({attempted_quantity:r.attempted_quantity});clicks.push(i.asin);if(Object.hasOwn(r,'actual'))quantities[i.asin]=r.actual===null?null:(quantities[i.asin]||0)+r.actual;}
    return r;}};
}
test('plan accepts canonical list and discards extraneous properties',()=>{const p=validatePlan({...plan(),secret:'not carried'});assert.deepEqual(p.items,[a,b]);assert.equal(p.secret,undefined);});
test('expired or malformed plans are rejected',()=>{assert.throws(()=>validatePlan({...plan(),expires_at:1}));assert.throws(()=>validatePlan({...plan(),expires_at:Date.now()/1000+900}));assert.throws(()=>validatePlan(plan([])));});
test('only matching Amazon product URLs and approved bounded integer quantities accepted',()=>{for(const x of [{...a,product_url:'https://amazon.in.evil.test/dp/'+a.asin},{...a,quantity:0},{...a,quantity:51},{...a,quantity:1.5},{...a,product_url:'https://www.amazon.in/s?k=/dp/'+a.asin},{...a,product_url:'https://www.amazon.in/dp/'+b.asin}])assert.throws(()=>validatePlan(plan([x])));assert.equal(isAmazon('https://amazon.in.evil.test/'),false);assert.equal(isAmazon('https://www.amazon.in/'),true);});
test('duplicate ASINs and item names rejected',()=>{assert.throws(()=>validatePlan(plan([a,a])));assert.throws(()=>validatePlan(plan([a,{...b,item_name:a.item_name}])));});
test('12 selected products processed with exactly one add each',async()=>{const items=Array.from({length:12},(_,i)=>item('B'+String(i+1).padStart(9,'0'),2));const ad=adapter();const r=await run(items,ad);assert.equal(ad.clicks.length,12);assert.equal(r.verifiedUnits,24);assert.ok(r.rows.every(x=>x.status==='VERIFIED'));});
test('stock shortfall verifies one of two requested, continues other products',async()=>{const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:1,available_stock:1,actual:1}});const r=await run([a,b],ad);assert.equal(r.rows[0].status,'PARTIAL');assert.equal(r.rows[0].available_stock,1);assert.equal(r.rows[0].remaining_quantity,1);assert.equal(r.verifiedUnits,2);});
test('pre-existing cart quantity is not credit for a new request; add its full approved quantity',async()=>{const ad=adapter({[a.asin]:2});const r=await run([a,b],ad);assert.deepEqual(ad.clicks,[a.asin,b.asin]);assert.equal(ad.quantities[a.asin],4);assert.equal(r.rows[0].request_quantity,2);assert.equal(r.verifiedUnits,3);});
test('existing cart units remain and new request adds all its units',async()=>{const ad=adapter({[a.asin]:1});const r=await run([a,b],ad);assert.deepEqual(ad.clicks,[a.asin,b.asin]);assert.equal(ad.quantities[a.asin],3);assert.equal(r.rows[0].remaining_quantity,0);});
test('unverified click stops next add, no retry',async()=>{const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:2}});const r=await run([a,b],ad);assert.deepEqual(ad.clicks,[a.asin]);assert.equal(r.verifiedUnits,0);assert.equal(r.rows[1].status,'NOT_ATTEMPTED');});
test('stock zero skips item and continues',async()=>{const ad=adapter({}, {[a.asin]:{status:'OUT_OF_STOCK',available_stock:0}});const r=await run([a,b],ad);assert.equal(r.rows[0].status,'OUT_OF_STOCK');assert.equal(r.verifiedUnits,1);});
test('initial security challenge performs no mutations',async()=>{let n=0;const r=await run([a,b],{async inspectCart(){return {status:'BLOCKED',message:'Sign in manually'}},async add(){n++}});assert.equal(n,0);assert.equal(r.verifiedUnits,0);assert.equal(r.safeToOpenCart,false);});
test('existing ASIN with unknown quantity is retained and other approved products can proceed',async()=>{const ad=adapter({[a.asin]:null});const r=await run([a,b],ad);assert.deepEqual(ad.clicks,[b.asin]);assert.equal(r.rows[0].status,'NEEDS_REVIEW');assert.equal(r.rows[1].status,'VERIFIED');assert.equal(r.verifiedUnits,1);});
test('pre-existing quantity above new request is preserved; new request adds approved delta only',async()=>{const ad=adapter({[a.asin]:3});const r=await run([a,b],ad);assert.equal(ad.clicks.length,2);assert.equal(ad.quantities[a.asin],5);assert.equal(r.verifiedUnits,3);});
test('a cancelled batch never adds remaining items',async()=>{const ad=adapter();const r=await run([a,b],ad,{cancelled:()=>ad.clicks.length>0});assert.deepEqual(ad.clicks,[a.asin]);assert.equal(r.rows[1].status,'NOT_ATTEMPTED');});
test('a changed final cart cannot count as verified',async()=>{const ad=adapter();let checks=0;const inspect=ad.inspectCart.bind(ad);ad.inspectCart=async()=>++checks===3?ready():inspect();const r=await run([a],ad);assert.equal(r.verifiedUnits,0);assert.equal(r.rows[0].status,'NEEDS_REVIEW');});
test('unexpected cart quantity does not count as verified',async()=>{const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:1,actual:2}});const r=await run([a,b],ad);assert.equal(r.verifiedUnits,0);assert.deepEqual(ad.clicks,[a.asin]);});

test('all unavailable items still finish at the cart without adding anything', async () => {
  const ad=adapter({}, {[a.asin]:{status:'OUT_OF_STOCK',available_stock:0}, [b.asin]:{status:'UNAVAILABLE'}});
  let checks=0;const inspect=ad.inspectCart.bind(ad);ad.inspectCart=async()=>{checks++;return inspect();};
  const r=await run([a,b],ad);
  assert.equal(checks,2);assert.equal(r.verifiedUnits,0);assert.equal(r.safeToOpenCart,true);
  assert.deepEqual(r.rows.map(x=>x.status),['OUT_OF_STOCK','UNAVAILABLE']);
});
test('blocked product leaves verification page intact, without navigating back to cart', async () => {
  const ad=adapter({}, {[a.asin]:{status:'BLOCKED',message:'Sign in manually'}});
  let checks=0;const inspect=ad.inspectCart.bind(ad);ad.inspectCart=async()=>{checks++;return inspect();};
  const r=await run([a,b],ad);
  assert.equal(checks,1);assert.equal(r.safeToOpenCart,false);assert.deepEqual(ad.clicks,[]);
});

test('the extension keeps the exact confirmed listing URL with variation parameters',()=>{
  const original={...a,product_url:'https://www.amazon.in/Kettle/dp/b000000001/ref=abc?th=1&psc=1'};
  assert.deepEqual(validatePlan(plan([original])).items,[original]);
});


test('matching first ASIN present with unknown quantity continues second distinct product and never repeats add',async()=>{
  const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:2,actual:null}});
  const r=await run([a,b],ad);
  assert.deepEqual(ad.clicks,[a.asin,b.asin]);
  assert.equal(r.rows[0].status,'NEEDS_REVIEW');
  assert.match(r.rows[0].message,/exact ASIN is present/);
  assert.equal(r.rows[1].status,'VERIFIED');
  assert.equal(r.verifiedUnits,1);
});
test('a final read can confirm previously unreadable quantity without adding again',async()=>{
  const ad=adapter({}, {[a.asin]:{status:'ATTEMPTED',attempted_quantity:2,actual:null}});
  let n=0;const inspect=ad.inspectCart.bind(ad);
  ad.inspectCart=async()=>{if(++n===4)ad.quantities[a.asin]=2;return inspect();};
  const r=await run([a,b],ad);
  assert.deepEqual(ad.clicks,[a.asin,b.asin]);
  assert.equal(r.verifiedUnits,3);
  assert.ok(r.rows.every(x=>x.status==='VERIFIED'));
});
test('different ASIN after attempted add still stops before next product',async()=>{
  const wrong='B000000099',ad=adapter();
  ad.add=async (item,beforeClick)=>{await beforeClick({attempted_quantity:item.quantity});ad.clicks.push(item.asin);ad.quantities[wrong]=1;return {status:'ATTEMPTED',attempted_quantity:item.quantity};};
  const r=await run([a,b],ad);
  assert.deepEqual(ad.clicks,[a.asin]);
  assert.match(r.rows[0].message,/B000000099/);
  assert.equal(r.rows[1].status,'NOT_ATTEMPTED');
  assert.equal(r.verifiedUnits,0);
});


test('property A and property B sharing one kettle each result in two units; retries of either request add nothing',async()=>{
  const kettle=item('B0HL9HRNDM',1), ad=adapter(),storage=memoryStorage();
  const first=await run([kettle],ad,{id:101,storage});
  const second=await run([kettle],ad,{id:102,storage});
  assert.equal(ad.quantities[kettle.asin],2);
  assert.equal(first.verifiedUnits,1);
  assert.equal(second.verifiedUnits,1);
  assert.equal(second.rows[0].cart_quantity,2);
  assert.equal(second.rows[0].request_quantity,1);
  assert.equal(second.rows[0].added_quantity,1);
  const retryA=await run([kettle],ad,{id:101,storage});
  const retryB=await run([kettle],ad,{id:102,storage});
  assert.equal(retryA.verifiedUnits,1);
  assert.equal(retryB.verifiedUnits,1);
  assert.deepEqual(ad.clicks,[kettle.asin,kettle.asin]);
});
test('partial request retry adds only outstanding verified units, not full cart total',async()=>{
  const storage=memoryStorage(),ad=adapter({[a.asin]:3},{[a.asin]:{status:'ATTEMPTED',attempted_quantity:1,actual:1}});
  const first=await run([a],ad,{id:9,storage});
  assert.equal(first.verifiedUnits,1);
  assert.equal(ad.quantities[a.asin],4);
  const actual=ad.add;
  ad.add=async (item,beforeClick)=>{assert.equal(item.quantity,1);return actual(item,beforeClick);};
  const second=await run([a],ad,{id:9,storage});
  assert.equal(second.verifiedUnits,2);assert.equal(ad.quantities[a.asin],5);
});
test('interrupted click stays pending after storage reload and cannot be repeated by same or different request',async()=>{
  const storage=memoryStorage(),ad=adapter();
  const add=ad.add.bind(ad);
  ad.add=async (item,beforeClick)=>{await beforeClick({attempted_quantity:item.quantity});ad.quantities[item.asin]=item.quantity;ad.clicks.push(item.asin);throw new Error('review closed');};
  const first=await run([a],ad,{id:3,storage});
  assert.equal(first.verifiedUnits,0);
  ad.add=add;
  const retry=await run([a],ad,{id:3,storage});
  const other=await run([a],ad,{id:4,storage});
  assert.equal(retry.verifiedUnits,0);assert.equal(other.verifiedUnits,0);
  assert.deepEqual(ad.clicks,[a.asin]);
});
test('external cart removal invalidates older request credit; a new request can start from new baseline',async()=>{
  const storage=memoryStorage(),ad=adapter();
  await run([a],ad,{id:11,storage});
  delete ad.quantities[a.asin];
  const retry=await run([a],ad,{id:11,storage});
  assert.equal(retry.verifiedUnits,0);assert.equal(ad.clicks.length,1);
  const next=await run([a],ad,{id:12,storage});
  assert.equal(next.verifiedUnits,2);assert.equal(ad.clicks.length,2);
  const old=await run([a],ad,{id:11,storage});
  assert.equal(old.verifiedUnits,0);assert.equal(ad.clicks.length,2);
});
test('failed storage write before click prevents any Amazon mutation',async()=>{
  const storage=memoryStorage(),ad=adapter();
  const save=storage.save.bind(storage);let writes=0;
  storage.save=async value=>{if(++writes===2)throw new Error('storage full');return save(value);};
  const r=await run([a],ad,{storage});
  assert.equal(r.verifiedUnits,0);assert.equal(ad.clicks.length,0);
  assert.equal(ad.quantities[a.asin],undefined);
});
test('definitive no-click after reservation clears only that pending attempt',async()=>{
  const storage=memoryStorage(),ad=adapter();
  const normal=ad.add.bind(ad);
  ad.add=async (item,beforeClick)=>{await beforeClick({attempted_quantity:item.quantity});return {status:'OUT_OF_STOCK',no_click:true,available_stock:0};};
  const first=await run([a],ad,{storage});
  assert.equal(first.verifiedUnits,0);
  ad.add=normal;const retry=await run([a],ad,{storage});
  assert.equal(retry.verifiedUnits,2);assert.equal(ad.clicks.length,1);
});
