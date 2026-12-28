// Helpers for the approved Amazon review. These only select candidates;
// the API still validates approved quantities and Chrome requires consent.
export function isAmazonStore(choice) {
  return typeof choice === "string" && /^online:.*amazon/i.test(choice);
}

export function cartSelection(row, product) {
  const quantity = Number(row.qty);
  if (!Number.isInteger(quantity) || quantity < 1 || quantity > 50 ||
      !product || !/^[A-Z0-9]{10}$/.test(product.asin || "") ||
      product.url !== `https://www.amazon.in/dp/${product.asin}`) return null;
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
