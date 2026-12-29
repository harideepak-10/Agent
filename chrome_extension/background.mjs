import {validatePlan} from './core.mjs';
import {HANDOFF_VERSION,JOB_KEY,UPDATE_REQUIRED,asAppOrigin,hasJobOrigin,jobResponse} from './job-contract.mjs';
const REVIEW = chrome.runtime.getURL('review.html');
const KEY = JOB_KEY;
let queue = Promise.resolve();
async function handle(message, sender) {
  if (message?.type === 'CART_HANDOFF_VERSION' || message?.type === 'QUEUE_PLAN') {
    const sourceOrigin=asAppOrigin(sender.url);
    if (sender.frameId !== 0 || !sender.tab?.id || !sourceOrigin) {
      return {ok:false, message:'Unrecognized property app page.'};
    }
    if(message.type==='CART_HANDOFF_VERSION')return {ok:true,handoffVersion:HANDOFF_VERSION};
    // The previous content script can remain in an already-open web tab
    // during an extension update. Its plan format is unchanged; sender
    // validation still applies. New bridges probe the worker before queueing.
    if(message.handoffVersion!=null&&message.handoffVersion!==HANDOFF_VERSION)
      return {ok:false,message:UPDATE_REQUIRED};
    const plan = validatePlan(message.plan);
    const old = (await chrome.storage.session.get(KEY))[KEY];
    if (old) {
      let tab;
      try { tab = await chrome.tabs.get(old.reviewTabId); } catch { /* closed */ }
      // A legacy pending job did not authorize a click. Supersede it with
      // a fresh verified job instead of blocking a newly refreshed app tab.
      // A RUNNING job must finish or close; never create concurrent adds.
      const stalePending=old.status==='PENDING'&&!hasJobOrigin(old);
      if (tab && old.status !== 'FINISHED' && !stalePending) {
        return {ok:false, message:'A cart review is already open. Finish or close it before starting another.'};
      }
    }
    const id = crypto.randomUUID();
    const review = await chrome.tabs.create({url:'about:blank', active:true,openerTabId:sender.tab.id,
      ...(Number.isInteger(sender.tab.windowId)?{windowId:sender.tab.windowId}:{})});
    try {
      await chrome.storage.session.set({[KEY]:{id, reviewTabId:review.id, plan, sourceOrigin, handoffVersion:HANDOFF_VERSION,status:'PENDING'}});
      await chrome.tabs.update(review.id, {url:`${REVIEW}#${id}`});
    } catch {
      await chrome.storage.session.remove(KEY);
      await chrome.tabs.remove(review.id).catch(()=>{});
      throw new Error('Could not open the extension review tab.');
    }
    return {ok:true,handoffVersion:HANDOFF_VERSION,message:'Shopping list sent to Chrome. Confirm it in the extension review tab.'};
  }
  const job = (await chrome.storage.session.get(KEY))[KEY];
  if (!job || sender.tab?.id !== job.reviewTabId || sender.url?.split("#")[0] !== REVIEW || message?.id !== job.id) {
    return {ok:false,message:'This cart review is no longer active. Return to the property website and open a fresh review.'};
  }
  if(message.type==='FINISH'&&['RUNNING','PENDING'].includes(job.status)){
    await chrome.storage.session.set({[KEY]:{...job,plan:null,status:'FINISHED'}});
    return {ok:true};
  }
  if (!hasJobOrigin(job)||message.handoffVersion!==HANDOFF_VERSION) {
    if(job.status==='PENDING')await chrome.storage.session.set({[KEY]:{...job,plan:null,status:'FINISHED'}});
    return {ok:false,message:UPDATE_REQUIRED};
  }
  if (message.type === 'GET_PLAN' && job.status === 'PENDING') return jobResponse(job);
  if (message.type === 'START' && job.status === 'PENDING') {
    const response = jobResponse(job);
    if(!response.ok)return response;
    await chrome.storage.session.set({[KEY]:{...job,status:'RUNNING'}});
    return response;
  }
  return {ok:false,message:'This cart session has already started or expired. Return to the property website for a fresh review.'};
}
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  queue = queue.then(async () => {
    try { reply(await handle(message, sender)); } catch(err) { reply({ok:false,message:err?.message || 'Cart review could not start.'}); }
  }, () => reply({ok:false,message:'Cart review could not start.'}));
  return true;
});
chrome.tabs.onRemoved.addListener(tabId => {
  queue = queue.then(async () => {
    const job = (await chrome.storage.session.get(KEY))[KEY];
    if (job?.reviewTabId === tabId) await chrome.storage.session.remove(KEY);
  }).catch(()=>{});
});
