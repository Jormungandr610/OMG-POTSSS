import logging

import stripe
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger(__name__)

STRIPE_API_VERSION = "2026-03-25.dahlia"


def checkout(request):
    return render(
        request,
        "application/checkout.html",
        {"stripe_publishable_key": settings.STRIPE_PUBLISHABLE_KEY},
    )


@require_POST
def create_checkout_session(request):
    if not settings.STRIPE_SECRET_KEY:
        return JsonResponse(
            {"error": "Stripe is not configured. Set STRIPE_SECRET_KEY."},
            status=503,
        )

    stripe.api_key = settings.STRIPE_SECRET_KEY
    stripe.api_version = STRIPE_API_VERSION

    try:
        customer = stripe.Customer.create()
        session = stripe.checkout.Session.create(
            customer=customer.id,
            customer_update={"address": "auto"},
            return_url=request.build_absolute_uri("/"),
            ui_mode="form",
            mode="payment",
            line_items=[
                {
                    "price_data": {
                        "currency": "usd",
                        "product_data": {"name": "Example product"},
                        "unit_amount": 2000,
                    },
                    "quantity": 1,
                }
            ],
            billing_address_collection="auto",
            phone_number_collection={"enabled": False},
            automatic_tax={"enabled": True},
            submit_type="auto",
            saved_payment_method_options={"payment_method_save": "enabled"},
            integration_identifier="custom_embedded_web_0001",
        )
    except stripe.StripeError:
        logger.exception("Unable to create Stripe Checkout Session")
        return JsonResponse(
            {"error": "Unable to initialize checkout. Check the Stripe setup and try again."},
            status=502,
        )

    return JsonResponse({"client_secret": session.client_secret})


@csrf_exempt
@require_POST
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return JsonResponse(
            {"error": "Stripe webhooks are not configured. Set STRIPE_WEBHOOK_SECRET."},
            status=503,
        )

    signature = request.headers.get("Stripe-Signature")
    if not signature:
        return JsonResponse({"error": "Missing Stripe-Signature header."}, status=400)

    try:
        event = stripe.Webhook.construct_event(
            request.body,
            signature,
            settings.STRIPE_WEBHOOK_SECRET,
        )
    except (ValueError, stripe.SignatureVerificationError):
        logger.warning("Rejected Stripe webhook with an invalid payload or signature")
        return JsonResponse({"error": "Invalid webhook signature or payload."}, status=400)

    if event.type in {
        "checkout.session.completed",
        "invoice.paid",
        "invoice.payment_failed",
    }:
        logger.info("Received Stripe event %s (%s)", event.type, event.id)
    else:
        logger.debug("Ignoring unhandled Stripe event %s (%s)", event.type, event.id)

    return JsonResponse({"received": True})
