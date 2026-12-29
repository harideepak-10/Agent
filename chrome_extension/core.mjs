export const CART_URL = 'https://www.amazon.in/gp/cart/view.html';
export const APP_ORIGINS = new Set([
  'https://demo-agent-1-5p7v.onrender.com',
  'https://agent-1-gdf0.onrender.com', 'https://property-readiness-web.onrender.com',
  'http://localhost:5173', 'http://127.0.0.1:5173',
]);
export const isAmazon = url => {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && ['www.amazon.in', 'amazon.in'].includes(u.hostname) &&
      !u.port && !u.username && !u.password;
  } catch { return false; }
};
export function productAsin(url) {
  if (typeof url !== 'string' || !url || /[\s\\]/.test(url) || !isAmazon(url)) return null;
  return new URL(url).pathname.match(/^\/(?:-\/[a-z-]+\/)?(?:(?:[^/]+\/)?dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})(?:\/|$)/i)?.[1]?.toUpperCase() || null;
}
export function validatePlan(raw, now = Date.now()) {
  if (!raw || raw.version !== 1 || !Number.isSafeInteger(raw.request_id) || raw.request_id <= 0 ||
      !Number.isFinite(raw.expires_at) || raw.expires_at * 1000 <= now || raw.expires_at * 1000 > now + 660_000 ||
      !Array.isArray(raw.items) || raw.items.length < 1 || raw.items.length > 30) {
    throw new Error('The shopping list is invalid or has expired. Prepare a fresh approved list.');
  }
  const asins = new Set(), names = new Set();
  const items = raw.items.map(item => {
    if (!item || typeof item.item_name !== 'string' || item.item_name.length < 2 || item.item_name.length > 200 ||
        typeof item.asin !== 'string' || !/^[A-Z0-9]{10}$/.test(item.asin) ||
        !Number.isInteger(item.quantity) || item.quantity < 1 || item.quantity > 50 ||
        typeof item.product_url !== 'string' || item.product_url.length > 1000 || productAsin(item.product_url) !== item.asin) {
      throw new Error('The list contains an invalid product, link or quantity.');
    }
    const name = item.item_name.trim().toLowerCase();
    if (asins.has(item.asin) || !name || names.has(name)) throw new Error('Duplicate products are not supported.');
    asins.add(item.asin); names.add(name);
    return {item_name: item.item_name, asin: item.asin, quantity: item.quantity, product_url: item.product_url};
  });
  return {version: 1, request_id: raw.request_id, expires_at: raw.expires_at, items};
}

// Cart quantities are shared across properties. Only verified increases
// recorded against this purchasing request count toward its requested units.
export async function processBatch(plan, adapter, ledger, onProgress = () => {}, cancelled = () => false) {
  const {request_id:requestId,items}=plan;
  const out=[], awaitingFinal=new Map();
  let cart, stop='', safeToOpenCart=true;
  const report = row => { out.push(row); onProgress([...out]); };
  const result = (item,status,message,details={})=>({...item,status,message,...details});
  const totalOf=(snapshot,asin)=>Object.hasOwn(snapshot.quantities,asin)?snapshot.quantities[asin]:0;
  const creditedResult=(item,r,details={})=>result(item,r.credited===item.quantity?'VERIFIED':'PARTIAL',
    r.credited===item.quantity ? 'Requested units verified for this purchase request.' :
      `Verified ${r.credited} of ${item.quantity} units for this request; ${item.quantity-r.credited} still needed.`,
    {...details,request_quantity:r.credited,cart_quantity:r.total,remaining_quantity:item.quantity-r.credited});
  try { cart=await adapter.inspectCart(); } catch { cart={status:'UNRECOGNIZED',message:'Could not inspect the current cart.'}; }
  if(cart.status!=='READY'){stop=cart.message||'Amazon cart could not be verified.';safeToOpenCart=false;}
  for(const item of items){
    if(cancelled())stop||='Stopped by the admin.';
    if(stop){report(result(item,'NOT_ATTEMPTED',stop));continue;}
    const before=totalOf(cart,item.asin);
    let resolved;
    try { resolved=await ledger.resolve(requestId,item,before); }
    catch { stop='Could not save cart preparation history. No further add was sent.';report(result(item,'NEEDS_REVIEW',stop));continue; }
    if(resolved.status!=='READY'){
      report(result(item,'NEEDS_REVIEW',resolved.message,{cart_quantity:Number.isInteger(before)?before:undefined}));
      continue; // distinct approved ASINs can still be prepared
    }
    const previous=resolved.credited;
    const details={existing_cart_quantity:before,previous_request_quantity:previous};
    if(previous===item.quantity){
      const row=creditedResult(item,resolved,{...details,added_quantity:0});
      row.message='These units were already prepared for this purchase request; no duplicate add was sent.';
      report(row);continue;
    }
    const remaining=item.quantity-previous;
    const beforeQuantities=cart.quantities;
    let attempt, began=false, expected=null;
    try {
      attempt=await adapter.add({...item,quantity:remaining},async prepared=>{
        if(cancelled())throw new Error('Stopped before the add.');
        expected=prepared.attempted_quantity;
        await ledger.begin(requestId,item,before,expected);
        began=true;
      });
    } catch {
      attempt={status:'BLOCKED',message:began?'An add may have been sent. Review the active cart; it will not be repeated.':'The browser or cart journal stopped responding before the add.'};
    }
    if(!attempt||typeof attempt.status!=='string')attempt={status:'BLOCKED',message:'The browser did not confirm the cart action. Review the cart before retrying.'};
    if(began && attempt.no_click===true){
      try {await ledger.clearUnsent(requestId,item);began=false;}
      catch {stop='Could not update the saved cart history. Review before retrying.';report(result(item,'NEEDS_REVIEW',stop,details));continue;}
    }
    if(!began && ['OUT_OF_STOCK','UNAVAILABLE'].includes(attempt.status)){
      if(previous>0)report(creditedResult(item,resolved,{...details,available_stock:attempt.available_stock,added_quantity:0}));
      else report(result(item,attempt.status,attempt.message,{...details,available_stock:attempt.available_stock,remaining_quantity:remaining}));
      continue;
    }
    if(attempt.status!=='ATTEMPTED'||!began||attempt.attempted_quantity!==expected){
      stop=attempt.message||'Amazon needs manual review. No uncertain add will be repeated.';
      safeToOpenCart=!['BLOCKED','UNRECOGNIZED'].includes(attempt.status);
      report(result(item,attempt.status==='ATTEMPTED'?'NEEDS_REVIEW':attempt.status,stop,{...details,available_stock:attempt.available_stock}));
      continue;
    }
    try {cart=await adapter.inspectCart(item,attempt,before);}catch{cart={status:'UNRECOGNIZED',message:'Chrome could not read the cart after the add.'};}
    if(cart.status!=='READY'){
      stop=cart.message||'Cart verification failed. The pending add will not be repeated.';
      safeToOpenCart=false;report(result(item,'NEEDS_REVIEW',stop,details));continue;
    }
    const actual=totalOf(cart,item.asin);
    const extra={...details,available_stock:attempt.available_stock,attempted_quantity:expected};
    const unexpected=Object.keys(cart.quantities).filter(asin=>asin!==item.asin && !Object.hasOwn(beforeQuantities,asin));
    if(unexpected.length){
      stop=`Unexpected new cart ASIN(s): ${unexpected.join(', ')}. Expected ${item.asin}. Review before retrying.`;
      report(result(item,'NEEDS_REVIEW',stop,extra));continue;
    }
    if(Object.hasOwn(cart.quantities,item.asin)&&actual==null){
      const row=result(item,'NEEDS_REVIEW','The exact ASIN is present, but the increase for this request could not be verified. No repeat add will be sent.',extra);
      awaitingFinal.set(item.asin,{row,item,before});report(row);continue;
    }
    let verified;
    try{verified=await ledger.confirm(requestId,item,actual);}catch{verified={status:'NEEDS_REVIEW',message:'Could not record the cart increase. No repeat add will be sent.'};}
    if(verified.status!=='READY'){
      stop=actual===0&&before===0?'Amazon still shows an empty cart after the add attempt. Review before retrying.':verified.message;
      report(result(item,'NEEDS_REVIEW',stop,{...extra,cart_quantity:Number.isInteger(actual)?actual:undefined}));continue;
    }
    report(creditedResult(item,verified,{...extra,added_quantity:verified.added}));
  }
  let final=null;
  if(safeToOpenCart){
    try{final=await adapter.inspectCart();}catch{}
    if(final?.status!=='READY')safeToOpenCart=false;
  }
  if(safeToOpenCart){
    // Recover from a temporary unreadable quantity only during the same
    // running attempt. Across sessions an unresolved click requires review.
    for(const {row,item} of awaitingFinal.values()){
      const actual=totalOf(final,item.asin);
      try {
        const r=await ledger.confirm(requestId,item,actual);
        if(r.status==='READY')Object.assign(row,creditedResult(item,r,{existing_cart_quantity:row.existing_cart_quantity,previous_request_quantity:row.previous_request_quantity,attempted_quantity:row.attempted_quantity,available_stock:row.available_stock,added_quantity:r.added}));
        else if(Number.isInteger(actual))row.message=r.message;
      } catch {row.message='The final cart increase could not be recorded. Review manually.';}
    }
    for(const row of out){
      if(!['VERIFIED','PARTIAL'].includes(row.status))continue;
      const r=ledger.verify(requestId,row,totalOf(final,row.asin));
      if(r.status!=='READY'){
        row.status='NEEDS_REVIEW';row.message=r.message;delete row.request_quantity;delete row.remaining_quantity;
      }else{row.request_quantity=r.credited;row.cart_quantity=r.total;}
    }
  }else{
    for(const row of out)if(['VERIFIED','PARTIAL'].includes(row.status)){
      row.status='NEEDS_REVIEW';row.message='Final cart verification could not be completed. The request history was retained.';delete row.request_quantity;delete row.remaining_quantity;
    }
  }
  onProgress([...out]);
  return {rows:out,stopped:stop,safeToOpenCart,
    verifiedUnits:out.reduce((sum,row)=>sum+(['VERIFIED','PARTIAL'].includes(row.status)?row.request_quantity:0),0),
    requestedUnits:items.reduce((sum,item)=>sum+item.quantity,0)};
}
