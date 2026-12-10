<div align="center">
  <img src="application/static/application/omg-potsss-logo.png" alt="OMG POTSSS pottery badge" width="220">

  # OMG POTSSS

  **A handmade marketplace for independent potters and collectors.**

  Browse one-of-a-kind work, follow makers, request commissions, and shop with Stripe Checkout.

  OMG POTSSS in action!
  <video src="Untitled design (3).mp4" controls preload="metadata">
    Your browser does not support embedded videos.
  </video>
</div>


## About the project

OMG POTSSS is a Django marketplace where pottery sellers publish listings, manage inventory, receive buyer messages, and sell directly to collectors. Buyers can create profiles with shipping details, review completed purchases, and follow individual studios.

The application uses SQLite for local development and Stripe Connect for marketplace payments. Its visual direction is warm and pottery-focused, using terracotta, forest green, cream, olive, and soft botanical details.

## Default color palette

The **Studio Original** theme uses these six palette colors:

| Swatch | Name | Hex |
| :---: | --- | --- |
| ![#31483e](https://placehold.co/24x24/31483e/31483e.png) | Forest Deep | `#31483e` |
| ![#526e5f](https://placehold.co/24x24/526e5f/526e5f.png) | Forest | `#526e5f` |
| ![#b55f45](https://placehold.co/24x24/b55f45/b55f45.png) | Terracotta | `#b55f45` |
| ![#d7ad64](https://placehold.co/24x24/d7ad64/d7ad64.png) | Gold | `#d7ad64` |
| ![#dce5da](https://placehold.co/24x24/dce5da/dce5da.png) | Sage | `#dce5da` |
| ![#f6f4ee](https://placehold.co/24x24/f6f4ee/f6f4ee.png) | Cream | `#f6f4ee` |

Supporting neutrals include **paper `#f6f4ee`**, **white `#fffefa`**, **ink `#293630`**, **muted text `#727970`**, and **line `#dedfd6`**.

## Features

- Buyer registration with a shipping address and editable public profile.
- Seller application with a one-time $20 activation checkout, followed by Stripe-hosted Connect onboarding.
- Handmade pottery listings with image uploads, vessel filters, seller profiles, and commission availability.
- Sellers can add up to 20 named options per listing, with optional per-option prices and separately managed stock. Leaving an option price blank uses the listing's base price.
- Sellers can publish pieces from their studio and switch commission availability from their profile settings.
- Direct seller-to-buyer messages and reviews from buyers with completed purchases.
- Single-listing Stripe Checkout with an 8% platform application fee and a 92% seller transfer.
- Signed webhooks for order fulfillment, seller activation, refunds, and destination-transfer dispute recovery.

## Tech stack

- Python 3.13 and Django 6.1
- SQLite
- Stripe Checkout and Stripe Connect
- Pillow for uploaded image handling
- Vanilla JavaScript and responsive CSS

## Run locally on Windows

From the project directory, create and populate the local environment:

```powershell
py -m venv myenv
myenv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Add your test-mode credentials to `.env`, then initialize the database and start Django:

```powershell
myenv\Scripts\python.exe manage.py migrate
myenv\Scripts\python.exe manage.py runserver
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). The first buyer can register normally; seller tools are available from the `Studio` link. Uploaded photos are stored locally under `media/` during development.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Django signing key. Use a unique secret outside local development. |
| `STRIPE_SECRET_KEY` | Stripe test secret key. |
| `STRIPE_PUBLISHABLE_KEY` | Stripe test publishable key. |
| `STRIPE_WEBHOOK_SECRET` | Signing secret for the local or hosted webhook endpoint. |
| `STHAN_API_KEY` | Optional address-validation service key. |
| `ALLOW_UNVERIFIED_SELLER_LISTINGS` | Allows activated local sellers to publish before payout verification. Enabled automatically in DEBUG. |
| `ENABLE_DEMO_CHECKOUT` | Enables clearly labeled simulated checkout locally. Enabled automatically in DEBUG. |

Never commit `.env` or real API keys.

## Stripe setup

Use a Stripe sandbox for development. Configure `STRIPE_SECRET_KEY`, `STRIPE_PUBLISHABLE_KEY`, and `STRIPE_WEBHOOK_SECRET` in `.env`; never commit that file. In the same sandbox as the API key, complete Stripe's Connect platform profile and verification, and enable Connect Accounts v2 and destination charges. New sellers are created as recipient accounts with a lightweight Express dashboard and Stripe-hosted onboarding. The application currently assumes a US platform and USD prices.

For local testing only, `ALLOW_UNVERIFIED_SELLER_LISTINGS=true` lets activated sellers publish listings before Connect payouts are verified. Those listings are visible on the site, but checkout remains disabled until transfers are active. This option is forced off when `DEBUG` is false; turn it off locally by setting it to `false` when you want to test the normal payout gate.

For local buyer-flow testing, `ENABLE_DEMO_CHECKOUT=true` enables an explicitly labeled simulated checkout for listings whose seller transfers are not yet active. Demo purchases do not charge cards or send payouts; they only mark the local order as a demo and the listing as sold. This setting is forced off when `DEBUG` is false. When a seller's Stripe transfers are active, normal Stripe Checkout is used instead.

Forward these events to `http://127.0.0.1:8000/api/stripe/webhook/` with the Stripe CLI, or configure a public HTTPS endpoint:

- `checkout.session.completed`
- `checkout.session.async_payment_succeeded`
- `checkout.session.async_payment_failed`
- `checkout.session.expired`
- `charge.succeeded`
- `charge.refunded`
- `charge.dispute.created`

The seller receives 92% of the item price and the platform receives an 8% application fee. Stripe processing fees are charged to the platform, so the platform's net is less than 8%. Seller activation payment and item payment status are finalized by verified webhooks, not by success-page redirects.

## Current scope

Checkout is one pottery listing per order, which keeps each destination charge associated with one seller. Shipping addresses are collected, but shipping prices, tax registration, email notifications, and production media storage still need business-specific configuration before launch. The dispute webhook attempts to reverse the related seller transfer; staff can issue full refunds from the staff order screen for real Stripe payments, while Django admin is available for record review.

Each pottery listing supports up to six photos. The first uploaded photo is used as the cover image, and the remaining photos appear in the listing gallery. Editing a listing can add photos until the six-photo limit is reached; existing photos remain attached. Sellers manage stock from their Studio, including for sold-out listings. Listings with options track stock separately per option; buyers choose an option and quantity, and checkout reserves only that option's stock. Inventory is returned to the selected option if checkout is cancelled or fails. Listings without options continue to use their existing listing-level stock.

## Tests

Run the Django application tests:

```powershell
myenv\Scripts\python.exe manage.py test application
```

## Project structure

```text
application/
  models.py       Marketplace, order, message, review, and profile models
  views.py        Buyer, seller, checkout, webhook, and page flows
  forms.py        Registration and listing form definitions
  urls.py         Application routes
  templates/      Django HTML templates
  static/         CSS, JavaScript, and site images
  migrations/     Database migrations
config/
  settings.py     Django configuration and environment variables
  urls.py         Project-level routes
media/             Local uploaded media
myenv/             Windows virtual environment
```

## Before production

The app is a development marketplace with several launch dependencies still to be supplied:

- Choose and configure a production database and media storage provider
- Set `DEBUG=false` and add trusted `ALLOWED_HOSTS`
- Generate and protect a persistent Django secret key
- Complete Stripe business, tax, and Connect verification
- Configure real shipping, tax, refund, email, and support policies
- Replace demo behavior with production-safe payment and fulfillment settings

## Brand assets

The handmade badge above lives in `application/Logo/`. It reflects the project's terracotta, cream, olive, and forest-green visual palette. Use the existing logo consistently in the header and branded project materials.