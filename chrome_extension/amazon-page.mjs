// Executed only in the managed Amazon.in tab. Self-contained for executeScript.
// It never reads cookies, credentials, addresses or payment data. Only normal,
// visible cart/product controls are inspected; challenges stop the operation.
export function amazonPage(mode, item = null, expected = null) {
  const path = location.pathname;
  const allowed = location.protocol === 'https:' && ['www.amazon.in','amazon.in'].includes(location.hostname) && !location.port;
  if (!allowed) return {status:'BLOCKED',message:'Unexpected browser destination. No further action.'};
  const visible = el => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility === 'visible' && getComputedStyle(el).display !== 'none';
  const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const firstVisible = (selector, root=document) => all(selector, root).find(visible);
  const blocked = /^\/(ap|ax)\//i.test(path) || /captcha|robot-check|validatecaptcha/i.test(path) ||
    firstVisible('#captchacharacters, form[action*="validateCaptcha"], input[name="cvf_captcha_input"], #ap_email, #ap_password, #auth-mfa-otpcode, input[autocomplete="one-time-code"]');
  if (blocked) return {status:'BLOCKED',message:'Amazon requires sign-in or verification. Complete it manually, then start a fresh review.'};
  const greeting = firstVisible('#nav-link-accountList-nav-line-1, #nav-logobar-greeting')?.innerText || '';
  const normalized = greeting.trim().toLowerCase();
  const namedAccount = /^hello[, ]+\S/.test(normalized) && !/sign[ -]?in|^hello[, ]+(guest|customer|there)$/.test(normalized);
  if (/sign[ -]?in/.test(normalized)) return {status:'BLOCKED',message:'Amazon is signed out. Sign in to Amazon yourself and prepare a fresh list.'};
  const number = value => /^[1-9]\d*$/.test(String(value??'').trim()) && Number.isSafeInteger(Number(value)) ? Number(value) : null;
  const cartPath = /^\/(?:gp\/cart\/view\.html|cart(?:\/view\.html)?)(?:\/ref=[^/]+)?\/?$/i.test(path);
  if (/checkout|buy-now|\/gp\/buy\//i.test(path)) return {status:'BLOCKED',message:'Unexpected checkout page. No further action was attempted.'};
  if (mode === 'after') {
    if (cartPath || firstVisible('#attachDisplayAddBaseAlert, #sw-atc-details-single-container, #NATC_SMART_WAGON_CONF_MSG_SUCCESS, #huc-v2-order-row-confirm-text, #add-to-cart-confirmation')) {
      return {status:'ACKNOWLEDGED'};
    }
    return {status:'PENDING'};
  }
  // No mutation unless the page positively identifies a signed-in account.
  if (!namedAccount) return {status:'UNRECOGNIZED',message:'Could not confirm an authenticated Amazon account. Check the Amazon tab.'};
  if (mode === 'cart') {
    if (!cartPath) return {status:'UNRECOGNIZED',message:'Expected the Amazon cart but found a different page.'};
    const active = document.querySelector('#sc-active-cart');
    const empty = firstVisible('#sc-empty-cart, #sc-empty-cart-body, #sc-active-cart .sc-empty-cart, #sc-active-cart .sc-your-amazon-cart-is-empty') ||
      all('h1,h2').find(el=>visible(el)&&el.innerText.trim()==='Your Amazon Cart is empty');
    const rows = active ? all('.sc-list-item[data-asin], [data-itemtype="active"][data-asin], [data-item-index][data-asin], [data-itemid][data-asin], [data-item-id][data-asin]', active).filter(visible) : [];
    if ((!active || !rows.length) && !empty) return {status:'UNRECOGNIZED',message:'The active cart layout was not ready or recognizable.'};
    if (empty && rows.length) return {status:'UNRECOGNIZED',message:'Cart contents are inconsistent; review manually.'};
    const quantities = {};
    for (const row of rows) {
      const asin = row.getAttribute('data-asin')?.toUpperCase();
      if (!/^[A-Z0-9]{10}$/.test(asin || '')) return {status:'UNRECOGNIZED',message:'An active cart row lacks a valid ASIN; review manually.'};
      const values = new Set();
      for (const input of all('select[name="quantity"], input[name="quantity"], input[data-a-id="quantity"], input[data-a-selector="quantity"]',row)) {
        const n=number(input.value); if(n) values.add(n);
      }
      for (const el of all('[data-a-selector="quantity"] [data-a-selector="value"], [data-a-selector="quantity-stepper"] [data-a-selector="value"], .sc-action-quantity [data-a-selector="value"], .sc-quantity [data-a-selector="value"], .sc-action-quantity .a-dropdown-prompt, .sc-quantity .a-dropdown-prompt',row).filter(visible)) {
        const n=number(el.innerText); if(n) values.add(n);
      }
      quantities[asin] = Object.hasOwn(quantities,asin) || values.size!==1 ? null : [...values][0];
    }
    return {status:'READY',quantities};
  }
  const actualAsin = path.match(/^\/(?:-\/[a-z-]+\/)?(?:(?:[^/]+\/)?dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})(?:\/|$)/i)?.[1]?.toUpperCase() || null;
  if (!item || !/^[A-Z0-9]{10}$/.test(item.asin)) {
    return {status:'UNRECOGNIZED',message:'Invalid approved product identity. No product was added.'};
  }
  if (actualAsin !== item.asin) {
    return {status:'UNRECOGNIZED',observed_asin:actualAsin,
      message:`Expected ASIN ${item.asin}; Amazon opened ${actualAsin || 'a page without a recognized product ASIN'}. No add was sent.`};
  }
  if (mode === 'identity') return {status:'PRODUCT_READY',observed_asin:actualAsin};
  const availability = all('#availability, #availabilityInsideBuyBox_feature_div').filter(visible).map(x=>x.innerText).join(' ');
  const stockMatch = availability.match(/(?:only\s+)?(\d+)\s+(?:units?\s+)?(?:left|available)\s+in\s+stock/i);
  const stock = /currently unavailable|out of stock/i.test(availability) ? 0 : stockMatch ? Number(stockMatch[1]) : undefined;
  if (stock === 0) return {status:'OUT_OF_STOCK',available_stock:0,message:'Amazon reports out of stock.'};
  const buttons = all('#add-to-cart-button').filter(visible);
  const button = buttons.length === 1 ? buttons[0] : null;
  if (!button || !['INPUT','BUTTON'].includes(button.tagName) || button.disabled || button.getAttribute('aria-disabled')==='true') {
    return {status:'UNAVAILABLE',available_stock:stock,message:'No unique enabled Add to Cart button. Review the listing manually.'};
  }
  const variantControls = all('input#ASIN, #addToCart input[name="ASIN"]');
  if (button.form) variantControls.push(...all('input[name="ASIN"]',button.form));
  const variants = new Set(variantControls.map(el=>String(el.value || '').toUpperCase()).filter(x=>/^[A-Z0-9]{10}$/.test(x)));
  if (variants.size!==1 || !variants.has(item.asin)) return {status:'UNRECOGNIZED',message:`Expected ASIN ${item.asin}; the Amazon buy box ${variants.size===1 ? 'shows '+[...variants][0] : 'does not identify a unique selected variant'}. No item was added.`};
  const controls = all('#quantity');
  if (controls.length > 1) return {status:'NEEDS_REVIEW',message:'Multiple quantity selectors found. No item was added.'};
  const control = controls[0];
  const target = Math.min(item.quantity, stock ?? item.quantity);
  let chosen = target;
  if (control?.tagName === 'SELECT' && !control.disabled) {
    const options = [...control.options].filter(o => !o.disabled && !o.parentElement?.disabled).map(o=>number(o.value)).filter(n=>n && n<=target);
    if (!options.length) return {status:'NEEDS_REVIEW',message:'No approved quantity is offered.'};
    chosen = Math.max(...options);
    if (!visible(control) && Number(control.value)!==chosen) return {status:'NEEDS_REVIEW',message:'Amazon uses a quantity control that requires manual selection.'};
  } else if (target !== 1 || (control && Number(control.value)!==1)) {
    return {status:'NEEDS_REVIEW',message:'Amazon did not expose a usable quantity control.'};
  }
  if (mode==='prepare') {
    if (control?.tagName==='SELECT' && Number(control.value)!==chosen) {
      control.value=String(chosen);
      control.dispatchEvent(new Event('input',{bubbles:true}));
      control.dispatchEvent(new Event('change',{bubbles:true}));
      if (Number(control.value)!==chosen) return {status:'NEEDS_REVIEW',message:'Amazon did not confirm the selected quantity.'};
    }
    return {status:'PREPARED',available_stock:stock,attempted_quantity:chosen};
  }
  if (mode==='click') {
    if (expected!==chosen || (control && Number(control.value)!==chosen)) return {status:'NEEDS_REVIEW',message:'The quantity changed after selection. No click was sent.'};
    // No force-click; check the exact ordinary control has no page overlay.
    button.scrollIntoView({block:'center',inline:'nearest'});
    const box=button.getBoundingClientRect();
    const top=document.elementFromPoint(box.left+box.width/2,box.top+box.height/2);
    if (!top || !(top===button || button.contains(top))) return {status:'NEEDS_REVIEW',message:'Amazon Add to Cart is covered by another control; review manually.'};
    button.click();
    return {status:'ATTEMPTED',available_stock:stock,attempted_quantity:chosen};
  }
  return {status:'NEEDS_REVIEW',message:'Unsupported action.'};
}
