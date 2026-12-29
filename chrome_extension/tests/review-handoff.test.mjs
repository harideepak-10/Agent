import test from 'node:test';
import assert from 'node:assert/strict';
import {HANDOFF_VERSION,jobResponse} from '../job-contract.mjs';
const realTimeout=globalThis.setTimeout;
const origin='https://property-readiness-web.onrender.com';
const asin='B0HL9HRNDM',mat='B0CWHGGML7';
const items=[{item_name:'Kettle',asin,product_url:'https://www.amazon.in/dp/'+asin,quantity:1},{item_name:'Door mat',asin:mat,product_url:'https://www.amazon.in/dp/'+mat,quantity:2}];
const plan={version:1,request_id:140,expires_at:Date.now()/1000+500,items};
const job={id:'test-review',sourceOrigin:origin,handoffVersion:HANDOFF_VERSION,plan,status:'PENDING'};
let sequence=0;
function element(){
 return {hidden:false,disabled:false,checked:true,textContent:'',dataset:{},children:[],events:{},
   addEventListener(name,fn){this.events[name]=fn;},
   replaceChildren(){this.children=[];},append(...children){this.children.push(...children);}};
}
async function initialize({first=jobResponse(job),start=jobResponse(job),block=false}={}){
 const nodes=Object.fromEntries(['request','note','rows','consent','confirmed','start','stop','openCart','returnApp'].map(k=>[k,element()]));
 for(const key of ['stop','openCart','returnApp'])nodes[key].hidden=true;
 nodes.start.disabled=true;
 globalThis.document={getElementById:id=>nodes[id],createElement:()=>element()};
 globalThis.location={hash:'#'+job.id};
 const messages=[],actions=[],quantities={},saved={};
 let tab={id:8,url:'about:blank',status:'complete'};
 globalThis.chrome={
   runtime:{async sendMessage(msg){messages.push(msg);if(msg.type==='GET_PLAN')return first;if(msg.type==='START')return start;return {ok:true};}},
   storage:{local:{async get(key){return {[key]:structuredClone(saved[key])};},async set(values){Object.assign(saved,structuredClone(values));}}},
   tabs:{
     async getCurrent(){return {id:7,windowId:3};},
     async create(opts){actions.push(['create',opts]);return tab;},
     async get(){return {...tab};},
     async update(id,opts){Object.assign(tab,opts);if(opts.url)actions.push(['navigate',opts.url]);if(opts.active===true)actions.push(['activate',id]);return tab;},
   },
   scripting:{async executeScript({args:[mode,item,expected]}){
     let result;
     if(mode==='cart')result=block?{status:'BLOCKED',message:'Manual sign-in required.'}:{status:'READY',quantities:{...quantities}};
     if(mode==='after')result={status:'ACKNOWLEDGED'};
     if(mode==='identity')result={status:'PRODUCT_READY'};
     if(mode==='prepare')result={status:'PREPARED',attempted_quantity:item.quantity};
     if(mode==='click'){actions.push(['add',item.asin,expected]);quantities[item.asin]=(quantities[item.asin]||0)+expected;result={status:'ATTEMPTED',attempted_quantity:expected};}
     return [{result}];
   }},
 };
 await import('../review.mjs?test='+ ++sequence);
 return {nodes,actions,messages,quantities};
}
test('real review script prepares both products in the background and focuses Amazon only after View Amazon tab',async()=>{
 globalThis.setTimeout=(fn)=>{queueMicrotask(fn);};
 try{
   const {nodes,actions,quantities,messages}=await initialize();
   assert.equal(nodes.start.disabled,false);
   assert.equal(nodes.rows.children.length,2);
   assert.equal(nodes.openCart.hidden,true);
   await nodes.start.events.click();
   assert.deepEqual(actions.filter(a=>a[0]==='create'),[['create',{url:'about:blank',active:false,windowId:3}]]);
   assert.equal(nodes.openCart.hidden,false);
   assert.deepEqual(actions.filter(a=>a[0]==='activate'),[]);
   assert.deepEqual(actions.filter(a=>a[0]==='add'),[['add',asin,1],['add',mat,2]]);
   assert.deepEqual(quantities,{[asin]:1,[mat]:2});
   assert.match(nodes.note.textContent,/Verified 3 of 3 requested units.*Amazon cart is ready in the background.*Click View Amazon tab/);
   assert.equal(messages.find(m=>m.type==='START').handoffVersion,HANDOFF_VERSION);
   assert.equal(actions.filter(a=>a[0]==='navigate').at(-1)[1],'https://www.amazon.in/gp/cart/view.html');
   await nodes.openCart.events.click();
   assert.deepEqual(actions.filter(a=>a[0]==='activate'),[['activate',8]]);
 }finally{globalThis.setTimeout=realTimeout;}
});
test('old background response with no source cannot show an actionable Prepare cart button',async()=>{
 const {nodes,actions,messages}=await initialize({first:{ok:true,plan}});
 assert.equal(nodes.start.hidden,true);assert.equal(nodes.returnApp.hidden,false);
 assert.match(nodes.note.textContent,/Reload.*No Amazon cart action was sent/);
 assert.equal(actions.length,0);assert.equal(messages.some(m=>m.type==='START'),false);
});
test('START losing the origin shows not attempted and a recovery action; no Amazon tab is opened',async()=>{
 const {nodes,actions,messages}=await initialize({start:{ok:true,plan}});
 await nodes.start.events.click();
 assert.equal(nodes.start.hidden,true);
 assert.equal(nodes.returnApp.hidden,false);
 assert.equal(nodes.rows.children.length,2);
 assert.ok(nodes.rows.children.every(row=>row.dataset.status==='NOT_ATTEMPTED'));
 assert.equal(actions.length,0);
 assert.match(nodes.note.textContent,/No Amazon cart action was sent/);
 assert.equal(messages.at(-1).type,'FINISH');
});

test('manual sign-in challenge stays in background until explicitly viewed',async()=>{
 globalThis.setTimeout=(fn)=>{queueMicrotask(fn);};
 try{
   const {nodes,actions}=await initialize({block:true});
   await nodes.start.events.click();
   assert.equal(nodes.openCart.hidden,false);
   assert.match(nodes.note.textContent,/Amazon needs manual review.*Click View Amazon tab/);
   assert.deepEqual(actions.filter(a=>a[0]==='activate'||a[0]==='add'),[]);
   await nodes.openCart.events.click();
   assert.deepEqual(actions.filter(a=>a[0]==='activate'),[['activate',8]]);
 }finally{globalThis.setTimeout=realTimeout;}
});
