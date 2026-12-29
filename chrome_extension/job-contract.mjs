// Separate the extension handoff version from the web shopping-plan schema.
// Origin comes only from Chrome's authenticated content-script sender.
import {APP_ORIGINS,validatePlan} from './core.mjs';
export const HANDOFF_VERSION=2;
export const JOB_KEY='pendingCartJob';
export const UPDATE_REQUIRED='The Chrome extension handoff is out of date. Reload the Property Readiness extension in chrome://extensions, refresh the property website, and open a new cart review.';
export const hasJobOrigin=job=>job?.handoffVersion===HANDOFF_VERSION&&APP_ORIGINS.has(job.sourceOrigin);
export const asAppOrigin=url=>{
  try{const origin=new URL(url).origin;return APP_ORIGINS.has(origin)?origin:null;}catch{return null;}
};
export function jobResponse(job){
  if(!hasJobOrigin(job))return {ok:false,message:UPDATE_REQUIRED};
  return {ok:true, handoffVersion:HANDOFF_VERSION, jobId:job.id, sourceOrigin:job.sourceOrigin, plan:validatePlan(job.plan)};
}
export function readJobResponse(reply,id,prior=null){
  if(!reply?.ok)throw new Error(reply?.message||'The extension could not load the cart review. Return to the property website and open a new review.');
  if(!hasJobOrigin(reply)||reply.jobId!==id)throw new Error(UPDATE_REQUIRED);
  const plan=validatePlan(reply.plan);
  if(prior&&(prior.sourceOrigin!==reply.sourceOrigin||JSON.stringify(prior.plan)!==JSON.stringify(plan)))
    throw new Error('The approved shopping list changed or belongs to another website. Return to the property website and open a new review.');
  return {sourceOrigin:reply.sourceOrigin,plan};
}
