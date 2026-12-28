// Runs only on the first-party property app origins listed in manifest.json.
// No account tokens, cookies or credentials cross this bridge.
window.addEventListener('message', async event => {
  if (event.source !== window || event.origin !== location.origin) return;
  const msg = event.data;
  if (!msg || msg.type !== 'PROPERTY_READINESS_CART_REQUEST_V1' || typeof msg.id !== 'string' || msg.id.length > 100) return;
  let reply;
  try { reply = await chrome.runtime.sendMessage({type:'QUEUE_PLAN', plan:msg.plan}); }
  catch { reply = {ok:false, message:'Extension could not open the cart review. Reload this page and try again.'}; }
  window.postMessage({type:'PROPERTY_READINESS_CART_REPLY_V1', id:msg.id,
    ok:reply?.ok === true, message:String(reply?.message || 'Extension unavailable.')}, location.origin);
});
