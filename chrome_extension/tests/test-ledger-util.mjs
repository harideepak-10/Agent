import {openCartLedger} from '../cart-ledger.mjs';
export function memoryStorage(initial=null){
  let value=structuredClone(initial);
  return {
    async load(){return structuredClone(value);},
    async save(next){value=structuredClone(next);},
    value:()=>structuredClone(value),
  };
}
export async function run(items,adapter,opts={}){
  const {processBatch}=await import('../core.mjs');
  const ledger=await openCartLedger(opts.storage||memoryStorage());
  return processBatch({request_id:opts.id||42,items},adapter,ledger,opts.progress,opts.cancelled);
}
