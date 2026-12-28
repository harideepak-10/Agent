import test from 'node:test';
import assert from 'node:assert/strict';
import { cartSelection, isAmazonStore, rankAmazonProducts, searchAmazonRows, topAmazonMatches } from '../src/amazonReview.js';
const row=(name,qty=2)=>({name,qty});
const product=(i,confidence=.95)=>({asin:'B'+String(i).padStart(9,'0'),url:'https://www.amazon.in/dp/B'+String(i).padStart(9,'0'),confidence});
test('Amazon button appears only for selected Amazon marketplace',()=>{
  assert.equal(isAmazonStore('online:Amazon.in'),true);
  assert.equal(isAmazonStore('online:Flipkart'),false);
  assert.equal(isAmazonStore('12'),false);
});
test('rank by confidence rather than API result order; keep unique valid matching listings',()=>{
  assert.deepEqual(rankAmazonProducts([product(1,.75),product(2,.98),product(2,.9),product(3,.5),{...product(4),url:'https://example.com'}]),[product(2,.98),product(1,.75)]);
});
test('one search automatically selects the strongest match for each of 12 requested items',async()=>{
  const rows=Array.from({length:12},(_,i)=>row('Item '+i,i+1));
  const calls=[],progress=[];
  const r=await searchAmazonRows(rows,async item=>{
    const n=calls.length+1;calls.push(item.name);
    return {products:[product(n+30,.8),product(n,.99)]};
  },(n,total)=>progress.push([n,total]));
  assert.equal(calls.length,12);assert.equal(Object.keys(r.selected).length,12);
  assert.equal(r.selected['Item 11'].quantity,12);
  assert.equal(r.selected['Item 0'].asin,product(1).asin);
  assert.deepEqual(progress.at(-1),[12,12]);
});
test('failed and unmatched items do not prevent other items being searched and selected',async()=>{
  const r=await searchAmazonRows([row('Towel'),row('Chair'),row('Lamp')],async x=>{
    if(x.name==='Chair')throw Error('Search timeout');
    return {products:x.name==='Lamp'?[]:[product(1)]};
  });
  assert.deepEqual(Object.keys(r.selected),['Towel']);
  assert.equal(r.failed.Chair,'Search timeout');assert.deepEqual(r.results.Lamp,[]);
});
test('duplicate strongest ASIN is left for manual review; invalid quantities not rounded',()=>{
  const rows=[row('Towel'),row('Chair'),row('Lamp',1.5)];
  const results={Towel:[product(1)],Chair:[product(1),product(2,.8)],Lamp:[product(3)]};
  assert.deepEqual(Object.keys(topAmazonMatches(rows,results)),['Towel']);
  assert.equal(cartSelection(row('Invalid',51),product(1)),null);
});
test('duplicate item names and more than 30 selections are not auto-selected',()=>{
  const rows=Array.from({length:32},(_,i)=>row('Item '+i));
  const results=Object.fromEntries(rows.map((x,i)=>[x.name,[product(i+1)]]));
  assert.equal(Object.keys(topAmazonMatches(rows,results)).length,30);
  assert.equal(Object.keys(topAmazonMatches([row('Towel'),row('TOWEL')],{Towel:[product(1)],TOWEL:[product(2)]})).length,0);
});
