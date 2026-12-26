# Property Onboarding Agent – update notes

## Included changes
- Fixed the PostgreSQL reminders sync query by selecting distinct onboarding property IDs instead of applying DISTINCT to full Property rows (which include JSON columns).
- Catalog supplier upload now accepts up to 10 files in one batch, with a 15 MB per-file limit and 50 MB total limit. Supported formats remain CSV, XLSX, DOCX, PDF, JPG, JPEG and PNG. The review table identifies each product's source file, and duplicate detection runs across the combined batch.
- Improved AI JSON response parsing, added one retry for malformed catalog extraction output, and clearer handling for truncated output.
- Restored the Vendors page to the original version from the supplied baseline. No vendor records or purchase history are deleted.
- Added **Add All to Cart** and **Purchase All** actions to the Amazon product selection area. Both create and open one Amazon.in cart handoff for the selected products and quantities. The user must review the cart and complete checkout on Amazon; this app does not place orders or process payments.

## Required environment settings
Keep existing environment values unchanged. Amazon product discovery needs:
- `TAVILY_API_KEY`
- `ANTHROPIC_API_KEY`
- `LLM_PROVIDER=anthropic` for catalog extraction if using Anthropic

`AMAZON_HAIKU_MODEL` may remain at its configured default. AfterShip settings are only needed for shipment tracking. Do not commit real API keys or secrets.

## Validation performed for this bundle
- Python compile check passed.
- Targeted backend tests passed: 28 tests (LLM JSON parsing, onboarding, compare and Amazon discovery).
- Updated JSX files parsed successfully with Babel.
- Full backend test suite did not finish within the available test window. A Vite production build could not be completed in this environment because the installed dependency tree lacked the Linux Rollup optional binary. Run `npm ci` and `npm run build` locally before deployment.
