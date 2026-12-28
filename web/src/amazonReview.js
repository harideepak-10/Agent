// Helpers for the approved Amazon review. These only select candidates;
// the API still validates approved quantities and Chrome requires consent.
export function isAmazonStore(choice) {
  return typeof choice === "string" && /^online:.*amazon/i.test(choice);
}

// Accept only direct Amazon.in product routes, including localized/mobile
// versions; never treat a search query, redirect or checkout URL as a product.
export function amazonProductAsin(value) {
  try {
    if (typeof value !== "string" || !value || value.length > 1000 || /[\s\\]/.test(value)) return null;
    const link = new URL(value);
    if (link.protocol !== "https:" || link.username || link.password || link.port ||
        !["amazon.in", "www.amazon.in"].includes(link.hostname)) return null;
    return link.pathname.match(/^\/(?:-\/[a-z-]+\/)?(?:(?:[^/]+\/)?dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})(?:\/|$)/i)?.[1]?.toUpperCase() || null;
  } catch { return null; }
}

export function cartSelection(row, product) {
  const quantity = Number(row.qty);
  if (!Number.isInteger(quantity) || quantity < 1 || quantity > 50 ||
      !product || !/^[A-Z0-9]{10}$/.test(product.asin || "") ||
      amazonProductAsin(product.url) !== product.asin) return null;
  return { item_name: row.name, asin: product.asin, product_url: product.url, quantity };
}

export function rankAmazonProducts(products) {
  const ranked = (Array.isArray(products) ? products : [])
    .filter(p => p && /^[A-Z0-9]{10}$/.test(p.asin || "") &&
      p.url === `https://www.amazon.in/dp/${p.asin}` &&
      Number.isFinite(Number(p.confidence)) && Number(p.confidence) >= 0.7 &&
      Number(p.confidence) <= 1)
    .sort((a, b) => Number(b.confidence) - Number(a.confidence));
  const seen = new Set();
  return ranked.filter(p => {
    if (seen.has(p.asin)) return false;
    seen.add(p.asin);
    return true;
  });
}

export function topAmazonMatches(rows, results) {
  const next = Object.create(null);
  const seen = new Set();
  const names = rows.map(row => row.name.trim().toLowerCase());
  for (const row of rows) {
    const name = row.name.trim().toLowerCase();
    if (names.filter(value => value === name).length !== 1 || Object.keys(next).length >= 30) continue;
    // If the strongest match is already selected for another line, leave
    // this item for manual review rather than silently substituting a weaker one.
    const top = rankAmazonProducts(results[row.name])[0];
    const item = cartSelection(row, top);
    if (!item || seen.has(item.asin)) continue;
    next[row.name] = item;
    seen.add(item.asin);
  }
  return next;
}

export async function searchAmazonRows(rows, search, onProgress = () => {}) {
  const results = Object.create(null);
  const failed = Object.create(null);
  for (let index = 0; index < rows.length; index++) {
    const row = rows[index];
    onProgress(index + 1, rows.length, row.name);
    try {
      const data = await search(row);
      results[row.name] = rankAmazonProducts(data?.products);
    } catch (e) {
      failed[row.name] = e?.message || "Amazon search failed.";
    }
  }
  return { results, failed, selected: topAmazonMatches(rows, results) };
}

// Keep the approved price comparison URL verbatim, including its listing
// and variant parameters. ASIN is validated independently.
export function approvedAmazonProduct(row) {
  const asin = amazonProductAsin(row.buy_url);
  if (!asin) return null;
  return {
    asin, url: row.buy_url, original_url: row.buy_url,
    title: row.note || row.name, price: row.unit_price_quoted,
  };
}

export function approvedAmazonReview(rows) {
  const results = Object.create(null);
  const selected = Object.create(null);
  const unavailable = Object.create(null);
  const seen = new Set();
  const names = rows.map(row => row.name.trim().toLowerCase());
  for (const row of rows) {
    const product = approvedAmazonProduct(row);
    results[row.name] = product ? [product] : [];
    if (!product) {
      unavailable[row.name] = "No approved Amazon.in product link. Choose another marketplace or review the existing listing manually.";
      continue;
    }
    if (row.available === false) {
      unavailable[row.name] = "This item was marked unavailable. Choose another marketplace.";
      continue;
    }
    const item = cartSelection(row, product);
    if (!item || names.filter(name => name === row.name.trim().toLowerCase()).length !== 1 ||
        seen.has(item.asin) || Object.keys(selected).length >= 30) {
      unavailable[row.name] = "This listing needs manual review (duplicate item, quantity, or cart limit).";
      continue;
    }
    selected[row.name] = item;
    seen.add(item.asin);
  }
  return { results, selected, unavailable };
}

export function missingMarketplaces(available, checked, outOfStock = []) {
  const key = name => String(name || "").trim().toLowerCase();
  const names = new Set(available.map(item => key(item.store)));
  const stock = new Set(outOfStock.map(key));
  return [...new Set([...checked, ...outOfStock])]
    .filter(store => !names.has(key(store)))
    .map(store => ({ store, outOfStock: stock.has(key(store)) }));
}
