// One displayed listing per marketplace: use the same object for the dropdown,
// confirmation dialog, and signed confirmation payload.
export function marketplaceChoices(row, requireToken = false) {
  const all = row.online_all?.length ? row.online_all : row.online ? [row.online] : [];
  const seen = new Set();
  return all.filter(listing => {
    const store = String(listing.store || "").trim().toLowerCase();
    if (!store || !listing.url || seen.has(store) || (requireToken && !listing.selection_token)) return false;
    seen.add(store);
    return true;
  });
}

export function selectedMarketplace(row, choice, requireToken = false) {
  return marketplaceChoices(row, requireToken).find(listing => choice === `online:${listing.store}`);
}

export function decisionPayload(offers, pick, requireToken = false) {
  const choices = {}, marketplace_urls = {}, marketplace_tokens = {};
  for (const row of offers) {
    const choice = pick(row);
    choices[row.key] = choice;
    if (!choice.startsWith("online:")) continue;
    const listing = selectedMarketplace(row, choice, requireToken);
    if (!listing) throw new Error(`${row.name}: select an available marketplace listing before confirming.`);
    marketplace_urls[row.key] = listing.url;
    if (requireToken) marketplace_tokens[row.key] = listing.selection_token;
  }
  return { choices, marketplace_urls, ...(requireToken ? { marketplace_tokens } : {}) };
}
