import {APP_ORIGINS, validatePlan} from './core.mjs';
const REVIEW = chrome.runtime.getURL('review.html');
const KEY = 'pendingCartJob';
let queue = Promise.resolve();
async function handle(message, sender) {
  if (message?.type === 'QUEUE_PLAN') {
    if (sender.frameId !== 0 || !sender.tab?.id || !sender.url || !APP_ORIGINS.has(new URL(sender.url).origin)) {
      return {ok:false, message:'Unrecognized property app page.'};
    }
    const plan = validatePlan(message.plan);
    const old = (await chrome.storage.session.get(KEY))[KEY];
    if (old) {
      let tab;
      try { tab = await chrome.tabs.get(old.reviewTabId); } catch { /* closed */ }
      if (tab && old.status !== 'FINISHED') {
        return {ok:false, message:'A cart review is already open. Finish or close it before starting another.'};
      }
    }
    const id = crypto.randomUUID();
    // Create blank first so the job is stored before review.html can request it.
    const review = await chrome.tabs.create({url:'about:blank', active:true});
    try {
      await chrome.storage.session.set({[KEY]:{id, reviewTabId:review.id, plan, sourceOrigin:new URL(sender.url).origin, status:'PENDING'}});
      await chrome.tabs.update(review.id, {url:`${REVIEW}#${id}`});
    } catch {
      await chrome.storage.session.remove(KEY);
      await chrome.tabs.remove(review.id).catch(()=>{});
      throw new Error('Could not open the extension review tab.');
    }
    return {ok:true, message:'Shopping list sent to Chrome. Confirm it in the extension review tab.'};
  }
  const job = (await chrome.storage.session.get(KEY))[KEY];
  if (!job || sender.tab?.id !== job.reviewTabId || sender.url?.split("#")[0] !== REVIEW || message?.id !== job.id) {
    return {ok:false,message:'This cart review is not active.'};
  }
  if (message.type === 'GET_PLAN' && job.status === 'PENDING') return {ok:true,plan:validatePlan(job.plan)};
  if (message.type === 'START' && job.status === 'PENDING') {
    const plan = validatePlan(job.plan);
    await chrome.storage.session.set({[KEY]:{...job,status:'RUNNING'}});
    return {ok:true,plan,sourceOrigin:job.sourceOrigin};
  }
  if (message.type === 'FINISH' && ['RUNNING','PENDING'].includes(job.status)) {
    await chrome.storage.session.set({[KEY]:{...job,plan:null,status:'FINISHED'}});
    return {ok:true};
  }
  return {ok:false,message:'This cart session has already started or expired.'};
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
