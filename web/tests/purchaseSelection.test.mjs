import test from "node:test";
import assert from "node:assert/strict";
import { marketplaceChoices, selectedMarketplace, decisionPayload } from "../src/purchaseSelection.js";

const amazon = { store: "Amazon", title: "Exact mat", url: "https://www.amazon.in/dp/B000000012", price: 350, selection_token: "signed-mat" };
const flipkart = { store: "Flipkart", title: "Another mat", url: "https://www.flipkart.com/mat/p/987", price: 200, selection_token: "signed-flipkart" };
const row = { key: "f5", name: "Door Mat", qty: 2, online_all: [flipkart, amazon, { ...amazon, url: "https://www.amazon.in/dp/B000000099", selection_token: "different" }] };

test("explicit Buy from selection uses its own exact URL and token, not the cheapest marketplace", () => {
  assert.deepEqual(marketplaceChoices(row, true), [flipkart, amazon]);
  assert.equal(selectedMarketplace(row, "online:Amazon", true), amazon);
  assert.deepEqual(decisionPayload([row], () => "online:Amazon", true), {
    choices: { f5: "online:Amazon" }, marketplace_urls: { f5: amazon.url }, marketplace_tokens: { f5: amazon.selection_token },
  });
});

test("vendor and deferred selections cannot enter an online marketplace payload", () => {
  const output = decisionPayload([row, { ...row, key: "f6" }], r => r.key === "f5" ? "100" : "none", true);
  assert.deepEqual(output, { choices: { f5: "100", f6: "none" }, marketplace_urls: {}, marketplace_tokens: {} });
});

test("unavailable or unsigned selected listing cannot silently fall back to a different product", () => {
  assert.throws(() => decisionPayload([row], () => "online:IKEA", true), /select an available marketplace/);
  assert.throws(() => decisionPayload([{ ...row, online_all: [{ ...amazon, selection_token: undefined }] }], () => "online:Amazon", true));
});

test("older backends can still receive exact links while rolling out", () => {
  assert.deepEqual(decisionPayload([row], () => "online:Amazon", false), {
    choices: { f5: "online:Amazon" }, marketplace_urls: { f5: amazon.url },
  });
});
