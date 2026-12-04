# Stripe Integration Setup

## Values to Replace

The checkout uses sample product details and must be updated to match what you sell before going live.

**Files containing placeholders:**
- [application/views.py](application/views.py)

| Field | Current Value | What to Set |
|-------|--------------|-------------|
| `mode` | `payment` | Keep for one-time payments, or change to `subscription` for recurring billing. Add `payment_method_collection="always"` only when using subscription mode. |
| `line_items[].price_data.currency` | `usd` | Set the lowercase currency code you accept. |
| `line_items[].price_data.product_data.name` | `Example product` | Set the name of the item being purchased. |
| `line_items[].price_data.unit_amount` | `2000` | Set the amount in the currency's smallest unit (for USD, this is cents: `2000` = `$20.00`). |

## Configured Parameters

These parameters were configured in Checkout Studio and are already set in the integration.

**Files containing these parameters:**
- [application/views.py](application/views.py)
- [application/templates/application/checkout.html](application/templates/application/checkout.html)

| Parameter | Value |
|-----------|-------|
| `ui_mode` | `form` |
| `billing_address_collection` | `auto` |
| `phone_number_collection` | `{"enabled": false}` |
| `automatic_tax` | `{"enabled": true}` |
| `customer_update.address` | `auto` |
| `return_url` | The current site's root URL |
| `submit_type` | `auto` |
| `saved_payment_method_options` | `{"payment_method_save": "enabled"}` |
| `integration_identifier` | `custom_embedded_web_0001` |
| `appearance.theme` | `stripe` |
| `appearance.labels` | `auto` |
| `appearance.inputs` | `spaced` |

`payment_method_collection="always"` is intentionally not set for the current one-time payment mode; it is only included if mode is changed to `subscription`.
The server creates a Stripe Customer for each new Checkout Session and supplies it to the session because saving payment methods requires a Customer. This starter project does not yet associate Stripe Customers with local users or orders; add that mapping and reuse existing customers when adding accounts or order tracking.
The session also sets `customer_update.address="auto"` so Stripe can save the billing address collected during Checkout to the Customer, as required for automatic tax calculation.

## Setup and Next Steps

1. Install the project dependencies from the repository root with `myenv\Scripts\pip.exe install -r requirements.txt` (or use your active Python environment). Stripe Python SDK 17.1.0 or later is required for the selected API version and `ui_mode="form"`.
2. **Rotate the test secret key that was pasted into chat.** Revoke it and create a replacement from the Stripe Dashboard before testing; treat the pasted key as compromised. Set `STRIPE_SECRET_KEY` and `STRIPE_PUBLISHABLE_KEY` in the server process environment using the replacement test keys. Never expose the secret key to browser code or commit any keys.
3. Configure a Stripe webhook destination pointing to `https://<your-public-domain>/api/stripe/webhook/` (or use Stripe CLI to forward local events to `http://127.0.0.1:8000/api/stripe/webhook/`). Subscribe it to `checkout.session.completed`, `invoice.paid`, and `invoice.payment_failed`. Copy that endpoint's signing secret into the server environment as `STRIPE_WEBHOOK_SECRET`; do not use an API key in its place.
4. Restart Django after setting the environment variables, then run `myenv\Scripts\python.exe manage.py runserver`.
5. Open the root page. It requests a Checkout Session from `/api/create-checkout-session/`, then mounts Stripe's embedded form and confirms the submitted payment.
6. Replace the sample currency, product name, and amount in [application/views.py](application/views.py). The current sample is a one-time USD $20.00 item; verify `mode` matches the product. For recurring billing, use a recurring Price and set mode to `subscription`.
7. Test in Stripe test mode with card `4242 4242 4242 4242`, any future expiry date, and any three-digit CVC. Use Stripe's other [test card numbers](https://docs.stripe.com/testing) to exercise declines and authentication. Verify webhook delivery and responses in the Stripe Dashboard or Stripe CLI.
8. The webhook endpoint verifies Stripe signatures and acknowledges the three configured event types, but does not yet persist events, update orders, or fulfill purchases. Implement durable, idempotent order handling before relying on webhooks or accepting live payments; this project currently has no payment model or fulfillment pattern.
9. Before going live, use fresh live keys and a live-mode webhook signing secret, and confirm the Stripe account's automatic tax setup and enabled payment methods.

The integration files are [application/views.py](application/views.py), [application/urls.py](application/urls.py), [application/templates/application/checkout.html](application/templates/application/checkout.html), and [config/settings.py](config/settings.py). The required Stripe API version is `2026-03-25.dahlia`.

For assistance, see [Stripe Support](https://support.stripe.com) and the [Stripe documentation MCP](https://docs.stripe.com/mcp).
