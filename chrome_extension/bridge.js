// Runs only on the first-party property app origins listed in manifest.json.
// No account tokens, cookies or credentials cross this bridge.
(() => {
  const handoffVersion=2;
  const updateRequired='Reload the complete Property Readiness Chrome extension in chrome://extensions, refresh this page, and try Prepare cart again.';
  window.addEventListener('message', async event => {
    if (event.source !== window || event.origin !== location.origin) return;
    const msg = event.data;
    if (!msg || msg.type !== 'PROPERTY_READINESS_CART_REQUEST_V1' || typeof msg.id !== 'string' || msg.id.length > 100) return;
    let reply;
    try {
      const version=await chrome.runtime.sendMessage({type:'CART_HANDOFF_VERSION'});
      if(!version?.ok||version.handoffVersion!==handoffVersion)reply={ok:false,message:updateRequired};
      else reply=await chrome.runtime.sendMessage({type:'QUEUE_PLAN',handoffVersion,plan:msg.plan});
    } catch { reply = {ok:false, message:updateRequired}; }
    window.postMessage({type:'PROPERTY_READINESS_CART_REPLY_V1', id:msg.id,
      ok:reply?.ok === true, message:String(reply?.message || 'Extension unavailable.')}, location.origin);
  });
})();
