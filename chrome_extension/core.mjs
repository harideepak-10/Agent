export const CART_URL = 'https://www.amazon.in/gp/cart/view.html';
export const APP_ORIGINS = new Set([
  'https://agent-1-gdf0.onrender.com', 'https://property-readiness-web.onrender.com',
  'http://localhost:5173', 'http://127.0.0.1:5173',
]);
export const isAmazon = url => {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && ['www.amazon.in', 'amazon.in'].includes(u.hostname) &&
      !u.port && !u.username && !u.password;
  } catch { return false; }
};
export function productAsin(url) {
  if (typeof url !== 'string' || !url || /[\s\\]/.test(url) || !isAmazon(url)) return null;
  return new URL(url).pathname.match(/^\/(?:-\/[a-z-]+\/)?(?:(?:[^/]+\/)?dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})(?:\/|$)/i)?.[1]?.toUpperCase() || null;
}
export function validatePlan(raw, now = Date.now()) {
  if (!raw || raw.version !== 1 || !Number.isSafeInteger(raw.request_id) || raw.request_id <= 0 ||
      !Number.isFinite(raw.expires_at) || raw.expires_at * 1000 <= now || raw.expires_at * 1000 > now + 660_000 ||
      !Array.isArray(raw.items) || raw.items.length < 1 || raw.items.length > 30) {
    throw new Error('The shopping list is invalid or has expired. Prepare a fresh approved list.');
  }
  const asins = new Set(), names = new Set();
  const items = raw.items.map(item => {
    if (!item || typeof item.item_name !== 'string' || item.item_name.length < 2 || item.item_name.length > 200 ||
        typeof item.asin !== 'string' || !/^[A-Z0-9]{10}$/.test(item.asin) ||
        !Number.isInteger(item.quantity) || item.quantity < 1 || item.quantity > 50 ||
        typeof item.product_url !== 'string' || item.product_url.length > 1000 || productAsin(item.product_url) !== item.asin) {
      throw new Error('The list contains an invalid product, link or quantity.');
    }
    const name = item.item_name.trim().toLowerCase();
    if (asins.has(item.asin) || !name || names.has(name)) throw new Error('Duplicate products are not supported.');
    asins.add(item.asin); names.add(name);
    return {item_name: item.item_name, asin: item.asin, quantity: item.quantity, product_url: item.product_url};
  });
  return {version: 1, request_id: raw.request_id, expires_at: raw.expires_at, items};
}

// All mutation is delegated to a deliberately narrow adapter. Never retry an add
// or modify/delete pre-existing cart items. Uncertain product identity or unsafe quantities halt the batch. A known
// matching ASIN with an unreadable quantity stays pending for manual review.
export async function processBatch(items, adapter, onProgress = () => {}, cancelled = () => false) {
  const out = [];
  let cart, stop = '', safeToOpenCart = true;
  const report = result => { out.push(result); onProgress([...out]); };
  const result = (item, status, message, details = {}) => ({...item, status, message, ...details});
  try { cart = await adapter.inspectCart(); } catch { cart = {status:'UNRECOGNIZED', message:'Could not inspect the current cart.'}; }
  if (cart.status !== 'READY') {
    stop = cart.message || 'Amazon cart could not be verified.';
    safeToOpenCart = false;
  }
  for (const item of items) {
    if (cancelled()) stop ||= 'Stopped by the admin.';
    if (stop) { report(result(item, 'NOT_ATTEMPTED', stop)); continue; }
    const existing = cart.quantities[item.asin];
    if (existing !== undefined) {
      if (!Number.isInteger(existing) || existing <= 0) {
        // The ASIN is already in the active cart. Never add it again merely
        // because Amazon did not expose a readable quantity. Other distinct,
        // approved products may still be safely prepared.
        report(result(item, 'NEEDS_REVIEW',
          'Matching ASIN is already in the cart, but its quantity could not be read. No duplicate was added; other approved products will be checked.',
          {present_in_cart:true}));
      } else if (existing > item.quantity) {
        stop = 'The existing cart contains more units than approved. No quantity was changed.';
        report(result(item, 'NEEDS_REVIEW', stop, {cart_quantity:existing}));
      } else {
        report(result(item, existing === item.quantity ? 'VERIFIED' : 'PARTIAL',
          'Existing cart quantity retained; no duplicate units added.',
          {cart_quantity:existing, remaining_quantity:item.quantity-existing}));
      }
      continue;
    }
    const beforeQuantities = cart.quantities;
    let attempt;
    try { attempt = await adapter.add(item); } catch {
      // A lost browser response may mean the click happened. Never repeat it.
      attempt = {status:'BLOCKED', message:'The browser stopped responding. Check the actual cart before another attempt.'};
    }
    if (attempt.status === 'OUT_OF_STOCK' || attempt.status === 'UNAVAILABLE') {
      report(result(item, attempt.status, attempt.message, {available_stock:attempt.available_stock, remaining_quantity:item.quantity}));
      continue;
    }
    if (attempt.status !== 'ATTEMPTED') {
      stop = attempt.message || 'Amazon needs manual review.';
      safeToOpenCart = !['BLOCKED','UNRECOGNIZED'].includes(attempt.status);
      report(result(item, attempt.status, stop, {available_stock:attempt.available_stock}));
      continue;
    }
    try { cart = await adapter.inspectCart(item, attempt); } catch { cart = {status:'UNRECOGNIZED', message:'Chrome could not read the cart after the add. Check the actual Amazon cart before retrying.'}; }
    if (cart.status !== 'READY') {
      stop = cart.message || 'Cart verification failed. Do not repeat the add without checking the cart.';
      safeToOpenCart = false;
      report(result(item, 'NEEDS_REVIEW', stop, {available_stock:attempt.available_stock}));
      continue;
    }
    const actual = cart.quantities[item.asin];
    const details = {available_stock:attempt.available_stock, attempted_quantity:attempt.attempted_quantity};
    const present = Object.hasOwn(cart.quantities, item.asin);
    const unexpected = Object.keys(cart.quantities).filter(asin => asin !== item.asin && !Object.hasOwn(beforeQuantities, asin));
    if (unexpected.length) {
      stop = `Amazon showed unexpected new cart ASIN(s): ${unexpected.join(', ')}. Expected ${item.asin}. Review the active cart before retrying.`;
      report(result(item, 'NEEDS_REVIEW', stop, details));
      continue;
    }
    if (present && actual == null) {
      report(result(item, 'NEEDS_REVIEW',
        'Matching ASIN is in the active cart. Its quantity could not be read; no repeat add was sent. Other approved products will be checked.',
        {...details, present_in_cart:true}));
      continue;
    }
    if (!present || !Number.isInteger(actual) || actual <= 0 || actual > item.quantity || actual > attempt.attempted_quantity) {
      stop = !present
        ? (Object.keys(cart.quantities).length === 0
          ? 'Amazon still shows an empty cart after the add attempt. Review the selected product in Amazon before retrying.'
          : `Expected ASIN ${item.asin} was not found in the active cart. Check Amazon before retrying.`)
        : `Amazon cart quantity ${actual} does not match the permitted quantity (up to ${Math.min(item.quantity, attempt.attempted_quantity)}). Review before retrying.`;
      report(result(item, 'NEEDS_REVIEW', stop, {...details, cart_quantity:Number.isInteger(actual)?actual:undefined}));
      continue;
    }
    report(result(item, actual === item.quantity ? 'VERIFIED' : 'PARTIAL',
      actual === item.quantity ? 'ASIN and requested quantity verified in active cart.' :
        `Verified ${actual} of ${item.quantity} requested units; ${item.quantity - actual} still needed.`,
      {...details, cart_quantity:actual, remaining_quantity:item.quantity-actual}));
  }
  // Finish on the actual cart even when every listing was unavailable.
  // Never navigate away from a blocked or unrecognized page.
  if (safeToOpenCart) {
    let final;
    try { final = await adapter.inspectCart(); } catch { final = {status:'UNRECOGNIZED'}; }
    for (const row of out) {
      const qty = final.status === 'READY' ? final.quantities[row.asin] : undefined;
      // A later stable cart read may reveal the quantity of a matched row.
      // Still enforce approved/attempted limits and never infer it.
      if (row.status === 'NEEDS_REVIEW' && row.present_in_cart && final.status === 'READY') {
        const allowed = Math.min(row.quantity, row.attempted_quantity ?? row.quantity);
        if (Number.isInteger(qty) && qty > 0 && qty <= allowed) {
          row.status = qty === row.quantity ? 'VERIFIED' : 'PARTIAL';
          row.cart_quantity = qty; row.remaining_quantity = row.quantity - qty;
          row.message = qty === row.quantity ? 'ASIN and requested quantity verified in the final active cart.' :
            `Verified ${qty} of ${row.quantity} requested units; ${row.quantity - qty} still needed.`;
        } else if (!Object.hasOwn(final.quantities,row.asin)) {
          row.message = 'The matching ASIN was no longer visible during the final cart check. Review manually.';
        } else if (Number.isInteger(qty) && qty > allowed) {
          row.cart_quantity = qty;
          row.message = `Cart shows ${qty} units, above the permitted quantity ${allowed}. Review manually.`;
        } else {
          row.message = 'Matching ASIN is present in the final active cart; quantity needs manual review. No duplicate add was sent.';
        }
        continue;
      }
      if (!['VERIFIED','PARTIAL'].includes(row.status)) continue;
      if (qty !== row.cart_quantity) {
        row.status = 'NEEDS_REVIEW'; row.message = 'Final cart check did not confirm the previously seen quantity.';
        delete row.cart_quantity; delete row.remaining_quantity;
      }
    }
    onProgress([...out]);
    if (final.status !== 'READY') safeToOpenCart = false;
  } else if (!safeToOpenCart) {
    for (const row of out) if (['VERIFIED','PARTIAL'].includes(row.status)) {
      row.status = 'NEEDS_REVIEW'; row.message = 'Final cart verification could not be completed.';
      delete row.cart_quantity; delete row.remaining_quantity;
    }
    onProgress([...out]);
  }
  return {rows:out, stopped:stop, safeToOpenCart,
    verifiedUnits:out.reduce((sum, row) => sum + (['VERIFIED','PARTIAL'].includes(row.status) ? row.cart_quantity : 0), 0),
    requestedUnits:items.reduce((sum, item) => sum + item.quantity, 0)};
}
