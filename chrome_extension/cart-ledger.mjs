// Local, request-scoped journal. No cookies, account identifiers, or customer
// data leave Chrome. A recorded in-flight click must never be retried blindly.
// Storage failures are fatal before the next mutation.
const integer = n => Number.isSafeInteger(n) && n >= 0;
const review = message => ({status:'NEEDS_REVIEW',message});
const clone = value => structuredClone(value);
const signature = item => JSON.stringify([item.item_name,item.product_url,item.quantity]);

export async function openCartLedger(storage) {
  const loaded=await storage.load();
  if(loaded != null && (loaded.version!==1 || !loaded.products || typeof loaded.products!=='object' || Array.isArray(loaded.products))) {
    throw new Error('Cart preparation history is unreadable. No new add was sent.');
  }
  let state=loaded==null ? {version:1,products:{}} : clone(loaded);
  async function change(asin, mutate) {
    const next=clone(state);
    const value=mutate(next.products, next.products[asin]);
    await storage.save(next); // Must finish before sending any click.
    state=next;
    return value;
  }
  function entry(requestId, item) {
    const product=state.products[item.asin], record=product?.requests?.[String(requestId)];
    if(!product || !record || record.signature!==signature(item) || record.generation!==product.generation ||
        !integer(product.total) || !integer(product.generation) ||
        !integer(record.credited) || record.credited>item.quantity) {
      throw new Error('Saved cart history does not match the approved request. Review manually.');
    }
    return {product,record};
  }
  return {
    // Establish baseline for a NEW request, not as a credit to that request.
    // If quantities change outside our journal, retire earlier accounting
    // rather than infer which property's units remain.
    async resolve(requestId,item,total) {
      if(!integer(total)) return review('The existing cart quantity for this ASIN is unreadable. No new units were added for this item.');
      const key=String(requestId), old=state.products[item.asin], prior=old?.requests?.[key];
      if(old && (!integer(old.total)||!integer(old.generation)||!old.requests||typeof old.requests!=='object')) {
        return review('Saved cart history is incomplete. Review the item manually.');
      }
      if(old?.pending) return review('A previous add for this ASIN is unresolved. Review the Amazon cart; no duplicate add will be sent.');
      if(prior && (prior.signature!==signature(item)||!integer(prior.credited)||prior.credited>item.quantity)) {
        return review('This request listing or quantity changed since preparation. Review existing units manually.');
      }
      if(old && old.total!==total) {
        await change(item.asin,(_products,p)=>{p.generation++;p.total=total;});
        if(prior) return review('The Amazon cart changed outside the recorded request. Review the previously prepared units; no additional units were sent.');
      }
      if(prior && prior.generation!==state.products[item.asin].generation) {
        return review('The previously prepared cart has changed or been checked out. Review this request manually; no duplicate add was sent.');
      }
      if(!prior) {
        await change(item.asin,(products,p)=>{
          if(!p) p=products[item.asin]={generation:0,total,requests:{}};
          p.requests[key]={signature:signature(item),generation:p.generation,credited:0};
        });
      }
      const {product,record}=entry(requestId,item);
      return {status:'READY',credited:record.credited,total:product.total};
    },
    async begin(requestId,item,before,attempted) {
      const {product,record}=entry(requestId,item);
      if(product.pending || product.total!==before || !integer(attempted) || attempted<1 || attempted>item.quantity-record.credited) {
        throw new Error('Cart history or permitted quantity changed before the add. No click was sent.');
      }
      await change(item.asin,(_products,p)=>{
        p.pending={requestId:String(requestId),before,attempted};
      });
    },
    // Can only clear a pending attempt when the adapter positively says no
    // click was sent, never on an uncertain browser or network failure.
    async clearUnsent(requestId,item) {
      const {product}=entry(requestId,item);
      if(product.pending?.requestId!==String(requestId)) throw new Error('No matching pending cart add.');
      await change(item.asin,(_products,p)=>{delete p.pending;});
    },
    async confirm(requestId,item,total) {
      const {product,record}=entry(requestId,item), pending=product.pending;
      if(pending?.requestId!==String(requestId) || !integer(total)) return review('The added quantity could not be verified.');
      const delta=total-pending.before;
      if(delta<1 || delta>pending.attempted || record.credited+delta>item.quantity) {
        return review(`Cart quantity ${total} did not confirm an authorized increase of up to ${pending.attempted} from ${pending.before}. No repeat add will be sent.`);
      }
      return change(item.asin,(_products,p)=>{
        const e=p.requests[String(requestId)];
        e.credited+=delta;p.total=total;delete p.pending;
        return {status:'READY',credited:e.credited,added:delta,total};
      });
    },
    // Re-check verified request contributions against the final actual cart,
    // including subsequent separate requests for this ASIN.
    verify(requestId,item,total) {
      try {
        const {product,record}=entry(requestId,item);
        if(product.pending || !integer(total) || product.total!==total || record.credited<1) return review('The final cart no longer confirms this request’s recorded quantity.');
        return {status:'READY',credited:record.credited,total};
      } catch { return review('The final cart does not match saved request history.'); }
    },
  };
}

export function chromeCartStorage(scope, storage=chrome.storage.local) {
  // Different application environments can reuse numeric request IDs.
  // Keep independent histories scoped to their originating app.
  const key='readiness.cart-ledger.v1:'+scope;
  return {
    async load(){return (await storage.get(key))[key];},
    async save(value){await storage.set({[key]:value});},
  };
}
