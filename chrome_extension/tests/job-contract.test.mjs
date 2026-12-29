import test from 'node:test';
import assert from 'node:assert/strict';
import {HANDOFF_VERSION,asAppOrigin,jobResponse,readJobResponse} from '../job-contract.mjs';
const plan={version:1,request_id:140,expires_at:Date.now()/1000+500,items:[{item_name:'Kettle',asin:'B0HL9HRNDM',product_url:'https://www.amazon.in/dp/B0HL9HRNDM',quantity:1}]};
const job={id:'job-140',handoffVersion:HANDOFF_VERSION,sourceOrigin:'https://property-readiness-web.onrender.com',plan,status:'PENDING'};
test('trusted sender origin resolves correctly for all deployed supported app origins',()=>{
 for(const origin of ['https://demo-agent-1-5p7v.onrender.com','https://property-readiness-web.onrender.com','https://agent-1-gdf0.onrender.com','http://localhost:5173','http://127.0.0.1:5173'])assert.equal(asAppOrigin(origin+'/purchases'),origin);
 for(const url of [undefined,'about:blank','https://property-readiness-web.onrender.com.evil.test','https://evil.test/?url=https://property-readiness-web.onrender.com'])assert.equal(asAppOrigin(url),null);
});
test('GET_PLAN and START use the same job identity and validated origin',()=>{
 const first=readJobResponse(jobResponse(job),job.id);
 assert.deepEqual(readJobResponse(jobResponse({...job,status:'RUNNING'}),job.id,first),first);
});
test('legacy pending job fails before review authorization rather than opening Amazon',()=>{
 const {sourceOrigin,handoffVersion,...legacy}=job;
 const reply=jobResponse(legacy);
 assert.equal(reply.ok,false);assert.match(reply.message,/Reload/);
 assert.throws(()=>readJobResponse({ok:true,plan},job.id),/Reload/);
});
test('START response without origin is rejected with actionable recovery rather than guessed ledger scope',()=>{
 const first=readJobResponse(jobResponse(job),job.id);
 const {sourceOrigin,...missing}=jobResponse(job);
 assert.throws(()=>readJobResponse(missing,job.id,first),/Reload/);
});
test('different job, changed listing or changed origin will not authorize a click',()=>{
 const first=readJobResponse(jobResponse(job),job.id);
 for(const other of [{...job,id:'other'},{...job,sourceOrigin:'http://localhost:5173'},{...job,plan:{...plan,items:[{...plan.items[0],quantity:2}]}}])assert.throws(()=>readJobResponse(jobResponse(other),job.id,first));
});
