import test from 'node:test';
import assert from 'node:assert/strict';
import { cartSelection, isAmazonStore, amazonProductAsin, rankAmazonProducts, searchAmazonRows, topAmazonMatches } from '../src/amazonReview.js';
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

import { approvedAmazonProduct, approvedAmazonReview, missingMarketplaces } from '../src/amazonReview.js';
test('the approved comparison URL, title, price and quantity survive confirmation without a new search',()=>{
  const url='https://www.amazon.in/Kettle-Listing/dp/B000000015/ref=abc?tag=test';
  const approved={name:'Kettle',qty:2,buy_url:url,note:'Original kettle 1.7L',unit_price_quoted:1299,available:true};
  const review=approvedAmazonReview([approved]);
  assert.equal(review.results.Kettle[0].original_url,url);
  assert.equal(review.results.Kettle[0].title,'Original kettle 1.7L');
  assert.equal(review.results.Kettle[0].price,1299);
  assert.deepEqual(review.selected.Kettle,{item_name:'Kettle',asin:'B000000015',product_url:url,quantity:2});
});
test('unavailable, missing, wrong-country, and deceptive listings are not auto-selected',()=>{
  const good={qty:2,buy_url:'https://www.amazon.in/dp/B000000001'};
  const review=approvedAmazonReview([
    {...good,name:'In stock'}, {...good,name:'Out of stock',available:false,buy_url:'https://www.amazon.in/dp/B000000002'},
    {...good,name:'No match',buy_url:null}, {...good,name:'Wrong region',buy_url:'https://amazon.ca/dp/B000000003'},
    {...good,name:'Deceptive link',buy_url:'https://www.amazon.in.attacker.test/dp/B000000004'},
  ]);
  assert.deepEqual(Object.keys(review.selected),['In stock']);
  for(const item of ['Out of stock','No match','Wrong region','Deceptive link']) assert.ok(review.unavailable[item]);
  assert.equal(approvedAmazonProduct({buy_url:'https://www.amazon.in/s?k=/dp/B000000001'}),null);
  assert.equal(approvedAmazonProduct({buy_url:'https://www.amazon.in:1234/dp/B000000001'}),null);
});
test('missing marketplaces are distinguished from explicit out-of-stock results',()=>{
  assert.deepEqual(missingMarketplaces([{store:'Flipkart'}],['Amazon','Flipkart','IKEA'],['Amazon']),[
    {store:'Amazon',outOfStock:true},{store:'IKEA',outOfStock:false},
  ]);
  assert.deepEqual(missingMarketplaces([{store:'amazon'}],['Amazon'],['Amazon']),[]);
});

test('front end accepts exact localized/mobile listing links but not unrelated paths',()=>{
  for (const path of ['/Kettle/dp/b0abc12345','/gp/product/B0ABC12345','/gp/aw/d/b0abc12345','/-/en/Kettle/dp/B0ABC12345']) {
    const url='https://www.amazon.in'+path+'?th=1';
    assert.equal(amazonProductAsin(url),'B0ABC12345');
    assert.equal(approvedAmazonProduct({buy_url:url}).url,url);
  }
  for (const path of ['/s?k=/dp/B0ABC12345','/gp/cart/view.html/dp/B0ABC12345','/dp/B0ABC12345X']) assert.equal(amazonProductAsin('https://www.amazon.in'+path),null);
});
