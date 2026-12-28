# Local Chrome Amazon Cart (demo)

Use the new local-cart option instead of the remote Browserless session. This is an experimental Chrome Manifest V3 extension, not a published Chrome Web Store product. It requires the corresponding backend and web changes in this branch. The old Browserless flow remains an explicit optional fallback.

## Install once on the admin's Windows computer

1. Pull the branch or merged main containing this folder. Keep the complete `chrome_extension` directory together.
2. In desktop Google Chrome, open `chrome://extensions/`, enable **Developer mode**, then choose **Load unpacked** and select the `chrome_extension` folder (not the repository root). Inspect the permissions first: Amazon.in and the configured Property Readiness website(s), plus local development origins.
3. Sign into the intended Amazon.in account in the same Chrome profile. No Amazon password/API key is sent to the extension. Open/refresh the property app (it must be one of the manifest's explicit origins). After updating the extension code, click Reload on `chrome://extensions/` and refresh the property app.

## Use

1. Choose Amazon in **Buy from**, confirm the plan and review the exact Amazon.in product links from the comparison. Items without a valid Amazon.in listing stay unselected. No cart action happens on plan confirmation alone.
2. Click **Prepare cart in my Chrome**. The API checks that the request is approved/online, that each name and quantity is approved, and that Amazon.in product URLs and ASINs match. A temporary list expires ten minutes after preparation; the Chrome extension opens its own review tab. No server or Browserless purchasing session is opened.
3. Check the list in the extension. The current-account option starts selected; click **Prepare cart** to explicitly authorize adding the listed quantities. Keep the review tab open. The extension creates one managed Amazon tab, verifies existing quantities, navigates listings sequentially, opens the exact approved comparison URL (including its listing parameters), checks the displayed ASIN and buy-box variant, uses only the normal Add to Cart button, and waits for the intended Amazon page and stable active cart quantities after each attempted click. Read-only verification tolerates navigation delays; the click itself is never repeated. If explicit/available stock is below the request it attempts only the offered units. A partial existing quantity is left alone and reported, not modified. Stock or seller can change at any moment.
4. Review results in that extension tab. The extension opens the Amazon cart for review automatically after the batch when safe, including when no products were available; a sign-in or verification challenge remains open instead. The extension does not mark the purchase request bought, submit any order, enter payment, clear other cart items, or duplicate existing quantities. You must complete payment manually after checking actual prices, seller, shipping and quantities.
5. If sign-in, verification, an unrecognized form, a hidden/custom quantity selector, or an uncertain add stops the batch, inspect the Amazon tab and resolve it manually. Check the actual cart before creating a fresh job. The extension never tries to bypass challenges, and does not repeat an uncertain add. If an existing cart quantity exceeds the request, it stops for review rather than reducing quantity.

The extension has no Amazon credentials and uses in-memory Chrome session storage for one active review; only the approved names, ASINs, quantities and approved listing URLs are transferred from the app. It does not import cookies, inspect login fields, or send cart contents or private browsing data back to the API. The live cart result is visible in the extension, not recorded automatically in the property API. A local browser user must authorize the batch in the extension. Closing the review tab stops automation; inspect the actual cart before restarting.

## Tests (offline)

`node --test chrome_extension/tests/*.test.mjs` exercises validation, batch orchestration, stock shortfall reporting, existing cart protection, and DOM guard behavior with fixtures. These are not live Amazon tests. Chromium integration and the production handoff require testing on the admin's actual Chrome profile after installation. Amazon page layout or controls can change; this extension is a demo prototype, not a promise of automated cart success.


### Cart quantity verification
The extension reads quantity from active, ASIN-matching cart rows, including numeric row quantity metadata, quantity steppers, and labeled controls. Conflicting or missing quantity evidence is never treated as success. If the exact ASIN is already present but quantity is unreadable, the item stays for manual review (no repeat add), and other distinct approved products can be processed. A missing or different ASIN, an unexpected new product, an excessive quantity, or a sign-in/security challenge still stops the batch.
