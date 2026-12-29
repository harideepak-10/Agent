# Local Chrome Amazon Cart (demo)

Use the new local-cart option instead of the remote Browserless session. This is an experimental Chrome Manifest V3 extension, not a published Chrome Web Store product. It requires the corresponding backend and web changes in this branch. The old Browserless flow remains an explicit optional fallback.

## Install once on the admin's Windows computer

1. Pull the branch or merged main containing this folder. Keep the complete `chrome_extension` directory together.
2. In desktop Google Chrome, open `chrome://extensions/`, enable **Developer mode**, then choose **Load unpacked** and select the `chrome_extension` folder (not the repository root). Inspect the permissions first: Amazon.in and the configured Property Readiness website(s), plus local development origins.
3. Sign into the intended Amazon.in account in the same Chrome profile. No Amazon password/API key is sent to the extension. Open/refresh the property app (it must be one of the manifest's explicit origins). For updates, replace the files in the same unpacked extension folder, click Reload on `chrome://extensions/`, then refresh the property app. Do not remove/reinstall the extension or clear its storage: that deletes its cart preparation history.

## Use

1. Choose Amazon in **Buy from**, confirm the plan and review the exact Amazon.in product links from the comparison. Items without a valid Amazon.in listing stay unselected. No cart action happens on plan confirmation alone.
2. Click **Prepare cart in my Chrome**. The API checks that the request is approved/online, that each name and quantity is approved, and that Amazon.in product URLs and ASINs match. A temporary list expires ten minutes after preparation; the Chrome extension opens its own review tab. No server or Browserless purchasing session is opened.
3. Check the list in the extension. The current-account option starts selected; click **Prepare cart** to explicitly authorize adding the listed quantities. Keep the review tab open. The extension creates one managed Amazon tab in the background, verifies existing quantities, navigates listings sequentially, opens the exact approved comparison URL (including its listing parameters), checks the displayed ASIN and buy-box variant, uses only the normal Add to Cart button, and waits for the intended Amazon page and stable active cart quantities after each attempted click. Read-only verification tolerates navigation delays; the click itself is never repeated. If explicit/available stock is below the request it attempts only the offered units. Existing quantities are preserved. A new purchase request adds its own approved units on top of the existing total. If a request has already been partially prepared, only its unfulfilled units are attempted again. Stock or seller can change at any moment.
4. Review results in that extension tab. The extension leaves the cart open in its background tab after the batch when safe, including when no products were available; a sign-in or verification challenge remains open instead. Only clicking **View Amazon tab** after preparation switches to that tab. The extension does not mark the purchase request bought, submit any order, enter payment, clear other cart items, or repeat a verified addition for the same purchase request. You must complete payment manually after checking actual prices, seller, shipping and quantities.
5. If sign-in, verification, an unrecognized form, a hidden/custom quantity selector, or an uncertain add stops the batch, inspect the Amazon tab and resolve it manually. Check the actual cart before creating a fresh job. The extension never tries to bypass challenges, and does not repeat an uncertain add. If the cart changed outside the recorded preparation history, older recorded requests need manual review. A genuinely new request uses the current cart quantity as its baseline. The extension never reduces the cart quantity.

The extension has no Amazon credentials and uses Chrome session storage for one active review and local Chrome storage for request-specific preparation history; only the approved names, ASINs, quantities and approved listing URLs are transferred from the app. It does not import cookies, inspect login fields, or send cart contents or private browsing data back to the API. The live cart result is visible in the extension, not recorded automatically in the property API. A local browser user must authorize the batch in the extension. Closing the review tab stops automation; inspect the actual cart before restarting.

## Per-request quantity tracking (v0.1.5)

For example, purchase request A adds one kettle and purchase request B adds one of the same ASIN: the cart total becomes two. Retrying either request in the same Chrome profile, app origin and Amazon account does not add its verified units again. If Amazon offers only some of the requested stock, the extension records only the increase actually confirmed in the active cart. It records the attempt before clicking; interrupted or uncertain adds are flagged for manual review, not repeated. This local journal is not an order record, and does not sync between browsers, devices or Amazon accounts. Do not switch accounts, alter the cart concurrently, clear storage or reinstall the extension. If the cart's quantity changes outside the extension, the extension cannot reliably attribute existing units to prior requests.

Older versions did not track quantities by request. Start with a genuinely new purchase request, or manually reconcile earlier requests before preparing them. Never rerun a previously fulfilled request merely because it was prepared with an older version. Unresolved additions for an ASIN require manual reconciliation; use the Amazon cart to finish reviewing that item.

## Tests (offline)

`node --test chrome_extension/tests/*.test.mjs` exercises validation, batch orchestration, stock shortfall reporting, existing cart protection, cross-property quantities, same-request retries, interrupted additions, and DOM guard behavior with fixtures. These are not live Amazon tests. Chromium integration and the production handoff require testing on the admin's actual Chrome profile after installation. Amazon page layout or controls can change; this extension is a demo prototype, not a promise of automated cart success.


### Cart quantity verification
The extension reads quantity from active, ASIN-matching cart rows, including numeric row quantity metadata, quantity steppers, and labeled controls. Conflicting or missing quantity evidence is never treated as success. If the exact ASIN is already present but quantity is unreadable, the item stays for manual review (no repeat add), and other distinct approved products can be processed. A missing or different ASIN, an unexpected new product, an excessive quantity increase, or a sign-in/security challenge still stops the batch.

### Update recovery (v0.1.6)

The extension validates the originating website, job identity and shopping list
before displaying an actionable review and again when starting. A review from an
older or partially updated extension cannot start a cart operation. Replace all
extension files together in the same folder, click Reload in Chrome Extensions,
close stale review tabs, and refresh the Property Readiness website. Open a new
review from the purchase request. The return-to-app button helps recover from an
invalid review without changing the Amazon cart. A running review must finish or
close before starting another. The existing v0.1.5 quantity journal is retained.

### Demo website (v0.1.7)

This package also authorizes the demo website at https://demo-agent-1-5p7v.onrender.com. Install it in the same unpacked extension folder and reload the extension and demo tab. Cart preparation history remains separated by application origin.
