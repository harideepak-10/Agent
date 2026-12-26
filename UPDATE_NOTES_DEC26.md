# Property Onboarding Agent – December 26 update

## Catalog PDF extraction
- PDF extraction now processes readable pages in small batches instead of sending the entire document in one AI request.
- Large single pages are split into bounded text sections.
- Pages without extractable text are sent to Anthropic individually as single-page PDFs, so one scanned page does not force the entire document into a single large request.
- Extracted product rows are combined and passed through the existing cross-file duplicate detection flow.

## Vendors
- Removed the Active checkbox and Inactive badge/styling from the Vendors interface.
- Vendor list now requests active vendors only.
- Removed the vendor deactivate API endpoint and disallowed changing the active flag through vendor PATCH updates. Existing active/inactive database records are retained.

## Purchase / Amazon
- Amazon search and cart handoff now validate the specific online purchase request.
- The request must be an approved online request and contain products.
- Cancelled or rejected vendor sibling requests no longer block an otherwise approved online request.
- Cart items must belong to that online request, and Amazon.in URL/ASIN validation remains in place.
- Checkout and payment still happen manually on Amazon.

## Validation
- Python compile check passed.
- Targeted backend tests: 36 passed (catalog PDF batching, Amazon discovery, comparison and flow tests).
- Full backend suite did not complete within the available execution window.
- Frontend production build could not be verified in this environment because dependency installation did not finish and Vite was unavailable. Run `npm.cmd ci` then `npm.cmd run build` locally before deployment.
