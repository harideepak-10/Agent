import test from 'node:test';
import assert from 'node:assert/strict';
import {amazonPage} from '../amazon-page.mjs';
const selected={asin:'B000000001',quantity:2};
function el(attrs={}, properties={}, children={}){
  return {tagName:'DIV',innerText:'',value:'',disabled:false,visible:true,
    getClientRects(){return this.visible?[{}]:[]},getAttribute(k){return attrs[k]??null},
    querySelectorAll(s){return children[s]||[]},getBoundingClientRect(){return {left:0,top:0,width:30,height:20}},
    scrollIntoView(){},contains(x){return x===this},click(){this.clicks=(this.clicks||0)+1},dispatchEvent(){}, ...properties};
}
const greeting='#nav-link-accountList-nav-line-1, #nav-logobar-greeting';
const challenges='#captchacharacters, form[action*="validateCaptcha"], input[name="cvf_captcha_input"], #ap_email, #ap_password, #auth-mfa-otpcode, input[autocomplete="one-time-code"]';
const activeRows='.sc-list-item[data-asin], [data-itemtype="active"][data-asin], [data-item-index][data-asin], [data-itemid][data-asin], [data-item-id][data-asin]';
const quantityControl='select[name="quantity"], input[name="quantity"], input[data-a-id="quantity"], input[data-a-selector="quantity"]';
const empty='#sc-empty-cart, #sc-empty-cart-body, #sc-active-cart .sc-empty-cart, #sc-active-cart .sc-your-amazon-cart-is-empty';
function setup({path='/dp/B000000001',entries={},named=true,active=null,top=null,hostname='www.amazon.in'}={}){
  globalThis.location={pathname:path,hostname,protocol:'https:',port:''};
  globalThis.getComputedStyle=e=>({visibility:e.visible?'visible':'hidden',display:e.visible?'block':'none'});
  globalThis.document={querySelectorAll:s=>entries[s]|| (s===greeting?[el({}, {innerText:named?'Hello, Demo':'Hello, sign in'})]:[]),querySelector:s=>s==='#sc-active-cart'?active:null,elementFromPoint:()=>top};
}
function product({stock='In stock',variant=selected.asin,control=null,button=el({}, {tagName:'INPUT'}),extra={},top=button}={}){
  const entries={'#availability, #availabilityInsideBuyBox_feature_div':[el({}, {innerText:stock})], '#add-to-cart-button':[button],
    'input#ASIN, #addToCart input[name="ASIN"]':[el({}, {value:variant})], '#quantity':control?[control]:[],...extra};
  setup({entries,top});return button;
}
test('manual sign-in or captcha stops before any add',()=>{setup({named:false});assert.equal(amazonPage('prepare',selected).status,'BLOCKED');setup({entries:{[challenges]:[el()]}});assert.equal(amazonPage('click',selected,2).status,'BLOCKED');});
test('foreign origin rejected',()=>{setup({hostname:'amazon.in.evil.test'});assert.equal(amazonPage('prepare',selected).status,'BLOCKED');});
test('one explicit in-stock unit with no selector can be added once',()=>{const button=product({stock:'Only 1 left in stock'});const r=amazonPage('prepare',selected);assert.equal(r.attempted_quantity,1);assert.equal(r.available_stock,1);assert.equal(amazonPage('click',selected,1).status,'ATTEMPTED');assert.equal(button.clicks,1);});
test('stock unavailable stops without click',()=>{const button=product({stock:'Currently unavailable.'});assert.equal(amazonPage('prepare',selected).status,'OUT_OF_STOCK');assert.equal(button.clicks,undefined);});
test('variant mismatch rejected',()=>{const button=product({variant:'B000000002'});assert.equal(amazonPage('prepare',selected).status,'UNRECOGNIZED');assert.equal(button.clicks,undefined);});
test('visible native quantity selector sets offered quantity, then validates again',()=>{const control=el({}, {tagName:'SELECT',value:'1',options:[{value:'1'},{value:'2'}]});const button=product({control});assert.equal(amazonPage('prepare',selected).attempted_quantity,2);assert.equal(control.value,'2');assert.equal(amazonPage('click',selected,2).status,'ATTEMPTED');assert.equal(button.clicks,1);});
test('hidden quantity control is not changed',()=>{const control=el({}, {tagName:'SELECT',visible:false,value:'1',options:[{value:'1'},{value:'2'}]});const button=product({control});assert.equal(amazonPage('prepare',selected).status,'NEEDS_REVIEW');assert.equal(control.value,'1');assert.equal(button.clicks,undefined);});
test('overlaid Add to Cart button is not clicked',()=>{const button=product({stock:'Only 1 left in stock',top:el()});assert.equal(amazonPage('click',selected,1).status,'NEEDS_REVIEW');assert.equal(button.clicks,undefined);});
test('active cart reads quantity, ignores unrelated recommendation',()=>{const row=el({'data-asin':selected.asin},{},{[quantityControl]:[el({}, {value:'2'})]});setup({path:'/gp/cart/view.html', active:el({}, {},{[activeRows]:[row]})});assert.deepEqual(amazonPage('cart'),{status:'READY',quantities:{[selected.asin]:2}});});
test('empty cart is explicit, incomplete cart not treated as empty',()=>{setup({path:'/gp/cart/view.html'});assert.equal(amazonPage('cart').status,'UNRECOGNIZED');setup({path:'/gp/cart/view.html',entries:{[empty]:[el()]}});assert.deepEqual(amazonPage('cart'),{status:'READY',quantities:{}});});
test('duplicate matching active rows do not give a confirmed quantity',()=>{const row=()=>el({'data-asin':selected.asin},{},{[quantityControl]:[el({}, {value:'1'})]});setup({path:'/gp/cart/view.html',active:el({}, {},{[activeRows]:[row(),row()]})});assert.equal(amazonPage('cart').quantities[selected.asin],null);});
test('unexpected checkout is blocked rather than followed',()=>{setup({path:'/gp/buy/checkout'});assert.equal(amazonPage('after').status,'BLOCKED');});
test('cart with Amazon navigation ref still verifies the active cart',()=>{
  const row=el({'data-asin':selected.asin},{},{[quantityControl]:[el({}, {value:'2'})]});
  setup({path:'/gp/cart/view.html/ref=nav_cart',active:el({}, {},{[activeRows]:[row]})});
  assert.deepEqual(amazonPage('cart'),{status:'READY',quantities:{[selected.asin]:2}});
});
test('checkout guard takes priority over an add confirmation marker',()=>{
  setup({path:'/checkout/pipeline',entries:{'#attachDisplayAddBaseAlert, #sw-atc-details-single-container, #NATC_SMART_WAGON_CONF_MSG_SUCCESS, #huc-v2-order-row-confirm-text, #add-to-cart-confirmation':[el()]}});
  assert.equal(amazonPage('after').status,'BLOCKED');
});

test('actual content document accepts same ASIN in a mobile or localized product route',()=>{
  for(const path of ['/gp/aw/d/b000000001','/-/en/Kettle/dp/b000000001','/Kettle/dp/B000000001/ref=abc']){
    setup({path});
    assert.deepEqual(amazonPage('identity',selected),{status:'PRODUCT_READY',observed_asin:selected.asin});
  }
});
test('actual content document reports expected and observed ASIN and refuses a mismatch',()=>{
  setup({path:'/dp/B000000002'});
  const result=amazonPage('click',selected,2);
  assert.equal(result.status,'UNRECOGNIZED');
  assert.match(result.message,/B000000001.*B000000002/);
});

test('active cart row data-quantity verifies the matched ASIN even without a native quantity control',()=>{
  const row=el({'data-asin':selected.asin,'data-quantity':'2'});
  setup({path:'/gp/cart/view.html',active:el({}, {},{[activeRows]:[row]})});
  assert.deepEqual(amazonPage('cart'),{status:'READY',quantities:{[selected.asin]:2}});
});
test('conflicting active row quantity evidence remains unverified',()=>{
  const row=el({'data-asin':selected.asin,'data-quantity':'2'},{},{[quantityControl]:[el({}, {value:'1'})]});
  setup({path:'/gp/cart/view.html',active:el({}, {},{[activeRows]:[row]})});
  assert.equal(amazonPage('cart').quantities[selected.asin],null);
});
test('nested cart rows with the same ASIN are counted once, distinct rows not combined',()=>{
  const child=el({'data-asin':selected.asin});
  const parent=el({'data-asin':selected.asin,'data-quantity':'2'},{contains(x){return x===this||x===child}});
  setup({path:'/gp/cart/view.html',active:el({}, {},{[activeRows]:[parent,child]})});
  assert.equal(amazonPage('cart').quantities[selected.asin],2);
});
test('newer quantity stepper accessible label is read from the relevant active row only',()=>{
  const selector='.a-stepper [data-a-selector="value"], .sc-quantity-stepper [data-a-selector="value"], .sc-action-quantity [aria-valuenow], .sc-quantity [aria-valuenow], [data-a-selector="quantity-stepper"] [aria-valuenow], [data-a-selector="quantity"] [aria-valuenow], .sc-action-quantity button[aria-label], .sc-quantity button[aria-label], .sc-quantity-stepper button[aria-label], .sc-action-quantity .a-button-text, .sc-quantity .a-button-text, .sc-quantity-stepper .a-button-text';
  const row=el({'data-asin':selected.asin},{},{[selector]:[el({'aria-label':'Quantity: 2'}),el({'aria-label':'Increase quantity by 1'})]});
  setup({path:'/gp/cart/view.html',active:el({}, {},{[activeRows]:[row]})});
  assert.equal(amazonPage('cart').quantities[selected.asin],2);
});
