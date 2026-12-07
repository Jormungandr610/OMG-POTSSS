# Marketplace launch checklist

## Implemented in this starter

- One-time $20 seller activation through Stripe Checkout; sellers become active only after a verified paid webhook.
- Stripe Connect Accounts v2 recipient accounts with Stripe-hosted onboarding.
- Single-listing destination charges: 8% application fee, 92% seller transfer.
- Seller capability checks before listing purchases.
- Signed Checkout webhooks for paid, asynchronous, expired, and failed sessions.
- Full refunds reverse the seller transfer and refund the application fee.
- Dispute webhook attempts to reverse the related destination transfer.
- Order records, payment-intent references, review eligibility, and inventory status are stored locally.

## Configure in a Stripe sandbox

- Enable Connect and Accounts v2 for the platform; confirm the platform country and seller onboarding requirements.
- Add `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, and `STRIPE_WEBHOOK_SECRET` to the ignored root `.env` file.
- Configure a webhook endpoint at `/api/stripe/webhook/` for `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.succeeded`, `charge.refunded`, and `charge.dispute.created`.
- Test seller activation, recipient onboarding, capability gating, buyer checkout, seller transfer, cancellation, refund, and dispute recovery using test accounts.
- Verify platform fee calculations against Stripe's sandbox balance transactions and confirm that processing fees reduce the platform's 8% net.

## Before accepting live orders

- Complete Stripe's platform onboarding and country-specific Connect activation; the code currently assumes a US platform and USD pricing.
- Confirm tax registrations and configure tax collection if required; automatic tax is intentionally not enabled by default.
- Decide shipping charges and policies. Checkout collects an address, but shipping prices are not added to the item price.
- Move uploaded photos from local disk to durable object storage and configure production media delivery.
- Configure production `DJANGO_SECRET_KEY`, `DEBUG=False`, allowed hosts, HTTPS, secure cookies, logging, backups, and monitoring.
- Review refund, dispute, shipping, privacy, and seller terms with appropriate business and legal advisors.
- Run the full workflow tests and a live-mode checklist before switching to live Stripe credentials.