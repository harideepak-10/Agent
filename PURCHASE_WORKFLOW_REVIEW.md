# Purchase workflow review (Dec 2026)

## Admin path

1. Open **Purchases** and select **Need Approvals**.
2. Open the buying plan. It shows item, quantity, catalog estimate, online prices, and the selected supplier/marketplace.
3. Choose the supplier or marketplace for each item.
4. Click **Confirm selections**.
5. The backend validates the plan against the property checklist before saving the decision. If `BLOCK_APPROVAL_ON_GAPS` is enabled, a plan cannot be confirmed while checklist items would be left without an order.
6. The backend creates confirmed vendor requests and/or an approved online purchase request. The online request retains the original checklist finding IDs.
7. For lines assigned to Amazon, Tavily searches the Amazon site configured for the property's country. Claude Haiku ranks only ASINs sourced from those Amazon product URLs and must return confidence >= 0.70. The search retries with up to three shorter/reordered queries when no acceptable match is found.
8. If all Amazon-assigned lines have an acceptable match, the app creates one country-specific Amazon cart handoff URL with the requested quantities and opens it in a new tab. The Amazon page is a cart handoff; the user must verify the cart, seller, price, delivery and complete checkout manually.
9. If matching fails, the plan remains confirmed (it is not rolled back). The app shows the manual Amazon product search for the Amazon-assigned lines. The user can select matching products and prepare the cart manually. The same item remains linked to the checklist.
10. Items assigned to other marketplaces are not sent to Amazon. Their selected product links remain on the online purchase request for the user to open and add manually. Automated add-to-cart is currently implemented for Amazon only.

## Checklist and status progression

- Drafting the buying plan changes the linked finding to `requested`.
- Confirming a marketplace selection keeps it `requested`; opening a cart does not mean the item was bought.
- After checkout, the team returns to **Purchases** and clicks **Mark bought**. This changes the request to `confirmed` and the finding to `ordered`.
- Dispatch / delivery updates progress the finding to `delivered`.
- **Mark installed** changes the finding to `resolved`, completing the checklist item.
- The checklist gap report is refreshed after the buying decision. `BLOCK_APPROVAL_ON_GAPS` also protects the decision from leaving selected checklist items unassigned.

## Important limits

- Amazon cart preparation does not place an order or process payment.
- Amazon matching depends on Tavily returning direct product URLs with ASINs and on the listing title/snippet containing evidence for essential attributes such as material and finish. If Amazon/Tavily does not expose that evidence, the system deliberately asks for manual review instead of guessing.
- A search failure after the buying decision does not undo the decision. The purchase request remains visible so the admin can retry using manual product search.
- Only Amazon add-to-cart is automated. Other marketplaces retain their product links; their carts are not automated by this change.


## Browserless Amazon cart execution update (Dec 26, 2026)

The admin-selected Amazon cart action now calls the Browserless cart automation service instead of returning an Amazon `gp/aws/cart/add.html` URL. The service opens each verified product page using the saved authenticated profile, selects the requested quantity where Amazon exposes a quantity selector, clicks Add to Cart, opens the cart, and checks the ASIN and quantity. The UI only opens the cart link when the backend reports at least one verified cart item; otherwise it displays the per-item outcome and an error/review message. Checkout and payment remain manual.

The legacy `/amazon/cart-link` route name remains for frontend compatibility, but its behavior is now browser automation plus cart verification, not URL generation.
