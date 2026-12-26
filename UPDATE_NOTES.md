# Property Onboarding Agent – Update Notes

## Included changes
- Fixed the PostgreSQL reminders sync query by selecting distinct onboarding property IDs instead of applying DISTINCT to full Property rows containing JSON columns.
- Catalog supplier upload now supports up to 10 files per batch, with a 15 MB per-file limit and 50 MB total limit.
- Supported formats include CSV, XLSX, DOCX, PDF, JPG, JPEG and PNG.
- The catalog review table identifies each product's source file, and duplicate detection runs across the combined batch.
- Improved AI JSON response parsing, added retries for malformed catalog extraction output, and clearer handling for truncated responses.
- Restored the Vendors page to its original version. No vendor records or purchase history are deleted.
- Added **Add All to Cart** and **Purchase All** actions to the Amazon product selection area. Both create one Amazon.in cart handoff for selected products and quantities. Users must review the cart and complete checkout on Amazon. The app does not place orders or process payments.

## Required environment settings
Keep existing environment values unchanged.

Amazon product discovery requires:
- `TAVILY_API_KEY`
- `ANTHROPIC_API_KEY`
- `LLM_PROVIDER=anthropic` for catalog extraction when using Anthropic.

`AMAZON_HAIKU_MODEL` may remain at its configured default. AfterShip settings are only needed for shipment tracking.

Do not commit real API keys or secrets.

## Validation performed
- Full backend test suite: **101 passed, 1 warning**.
- Frontend dependency installation using `npm.cmd ci`: successful.
- Frontend production build using `npm.cmd run build`: successful.
- `git diff --check`: no whitespace errors.
