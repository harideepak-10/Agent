// Exercise the real service-worker message listener with Chrome API doubles,
// not live Amazon or the production property website.
import test from 'node:test';
import assert from 'node:assert/strict';
import {JOB_KEY,HANDOFF_VERSION,readJobResponse} from '../job-contract.mjs';
const origin='https://property-readiness-web.onrender.com',reviewUrl='chrome-extension://test/review.html';
const plan={version:1,request_id:140,expires_at:Date.now()/1000+500,items:[{item_name:'Kettle',asin:'B0HL9HRNDM',product_url:'https://www.amazon.in/dp/B0HL9HRNDM',quantity:1}]};
const app={frameId:0,tab:{id:1,windowId:7},url:origin+'/purchases'};
const other={...app,url:'https://evil.test/'};
let listener,removed,session={},nextId=2,tabs=new Map(),created=[];
const copy=structuredClone;
globalThis.chrome={
  runtime:{getURL:()=>reviewUrl,onMessage:{addListener:fn=>{listener=fn;}}},
  tabs:{
    onRemoved:{addListener:fn=>{removed=fn;}},
    async get(id){if(!tabs.has(id))throw new Error('tab missing');return copy(tabs.get(id));},
    async create(options){const tab={id:nextId++,...options};tabs.set(tab.id,tab);created.push(tab.id);return copy(tab);},
    async update(id,options){Object.assign(tabs.get(id),options);return copy(tabs.get(id));},
    async remove(id){tabs.delete(id);removed(id);},
  },
  storage:{session:{
    async get(key){return {[key]:copy(session[key])};},
    async set(values){Object.assign(session,copy(values));},
    async remove(key){delete session[key];},
  }},
};
await import('../background.mjs');
const send=(message,sender=app)=>new Promise(resolve=>{assert.equal(listener(message,sender,resolve),true);});
const reset=()=>{session={};tabs=new Map([[1,{id:1,url:app.url}]]);created=[];nextId=2;};
const review=job=>({tab:{id:job.reviewTabId},url:reviewUrl+'#'+job.id});
const action=(type,job)=>({type,id:job.id,handoffVersion:HANDOFF_VERSION});
const queue=()=>send({type:'QUEUE_PLAN',plan,handoffVersion:HANDOFF_VERSION});
test('fresh property tab queues a review, and the actual worker returns identical trusted job scope for GET_PLAN and START',async()=>{
 reset();
 assert.deepEqual(await send({type:'CART_HANDOFF_VERSION'}),{ok:true,handoffVersion:HANDOFF_VERSION});
 assert.equal((await queue()).ok,true);
 const job=session[JOB_KEY];
 assert.equal(job.sourceOrigin,origin);assert.equal(job.handoffVersion,HANDOFF_VERSION);
 assert.equal(tabs.get(job.reviewTabId).openerTabId,1);assert.equal(tabs.get(job.reviewTabId).windowId,7);
 const initial=readJobResponse(await send(action('GET_PLAN',job),review(job)),job.id);
 const started=readJobResponse(await send(action('START',job),review(job)),job.id,initial);
 assert.equal(started.sourceOrigin,origin);assert.deepEqual(started.plan,plan);
 assert.equal(session[JOB_KEY].status,'RUNNING');
 assert.equal((await send(action('START',job),review(job))).ok,false);
 assert.equal((await queue()).ok,false);
 assert.equal((await send(action('FINISH',job),review(job))).ok,true);
 assert.equal((await queue()).ok,true);
});
test('legacy PENDING job without its source origin is explicitly retired, and a fresh app review starts without touching cart history',async()=>{
 reset();
 const old={id:'legacy',reviewTabId:2,plan,status:'PENDING'};
 session[JOB_KEY]=old;tabs.set(2,{id:2,url:reviewUrl+'#legacy'});nextId=3;
 const reply=await send(action('GET_PLAN',old),review(old));
 assert.equal(reply.ok,false);assert.match(reply.message,/Reload/);
 assert.equal(session[JOB_KEY].status,'FINISHED');
 assert.equal((await queue()).ok,true);
 const job=session[JOB_KEY];assert.equal(job.sourceOrigin,origin);assert.notEqual(job.id,old.id);
 assert.equal((await send(action('START',old),review(old))).ok,false);
 assert.equal((await send(action('START',job),review(job))).ok,true);
});
test('stale legacy pending review can be superseded even before it requests data, while running reviews stay protected',async()=>{
 reset();
 const old={id:'legacy',reviewTabId:2,plan,status:'PENDING'};
 session[JOB_KEY]=old;tabs.set(2,{id:2,url:reviewUrl+'#legacy'});nextId=3;
 assert.equal((await queue()).ok,true);
 assert.equal((await send(action('START',old),review(old))).ok,false);
 const fresh=session[JOB_KEY];
 assert.equal((await send(action('START',fresh),review(fresh))).ok,true);
 assert.equal((await queue()).ok,false);
});
test('queued plan uses Chrome sender origin, not arbitrary origin from message; wrong tab and foreign website are rejected',async()=>{
 reset();
 assert.equal((await send({type:'QUEUE_PLAN',plan},other)).ok,false);
 assert.equal(created.length,0);
 assert.equal((await send({type:'QUEUE_PLAN',plan,sourceOrigin:'http://localhost:5173'})).ok,true);
 const job=session[JOB_KEY];
 assert.equal(job.sourceOrigin,origin);
 assert.equal((await send(action('START',job),{...review(job),tab:{id:999}})).ok,false);
 assert.equal(session[JOB_KEY].status,'PENDING');
});
test('old review protocol is retired before START and never enters running state',async()=>{
 reset();await queue();
 const job=session[JOB_KEY];
 const reply=await send({type:'START',id:job.id},review(job));
 assert.equal(reply.ok,false);assert.match(reply.message,/Reload/);
 assert.equal(session[JOB_KEY].status,'FINISHED');
 assert.equal((await queue()).ok,true);
});
