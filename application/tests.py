import stripe
from django.test import TestCase
from django.test import override_settings
from types import SimpleNamespace
from unittest.mock import patch


@override_settings(
    STRIPE_SECRET_KEY="sk_test_example",
    STRIPE_PUBLISHABLE_KEY="pk_test_example",
)
class StripeCheckoutTests(TestCase):
    def test_checkout_page_renders_stripe_form(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "https://js.stripe.com/dahlia/stripe.js")
        self.assertContains(response, 'id="checkout-form"')

    @patch(
        "application.views.stripe.checkout.Session.create",
        return_value=SimpleNamespace(client_secret="cs_test_secret"),
    )
    @patch(
        "application.views.stripe.Customer.create",
        return_value=SimpleNamespace(id="cus_test_customer"),
    )
    def test_create_checkout_session_returns_client_secret(
        self, create_customer, create_session
    ):
        response = self.client.post("/api/create-checkout-session/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"client_secret": "cs_test_secret"})
        create_customer.assert_called_once_with()
        create_session.assert_called_once_with(
            customer="cus_test_customer",
            customer_update={"address": "auto"},
            return_url="http://testserver/",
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

    @override_settings(STRIPE_SECRET_KEY="")
    def test_create_checkout_session_reports_missing_secret_key(self):
        response = self.client.post("/api/create-checkout-session/")

        self.assertEqual(response.status_code, 503)
        self.assertIn("STRIPE_SECRET_KEY", response.json()["error"])

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_example")
    @patch(
        "application.views.stripe.Webhook.construct_event",
        return_value=SimpleNamespace(
            id="evt_test",
            type="checkout.session.completed",
        ),
    )
    def test_stripe_webhook_accepts_verified_events(self, construct_event):
        response = self.client.post(
            "/api/stripe/webhook/",
            data=b'{"id":"evt_test"}',
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="signature",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"received": True})
        construct_event.assert_called_once_with(
            b'{"id":"evt_test"}',
            "signature",
            "whsec_test_example",
        )

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_example")
    @patch(
        "application.views.stripe.Webhook.construct_event",
        side_effect=stripe.SignatureVerificationError(
            "Invalid signature",
            "signature",
        ),
    )
    def test_stripe_webhook_rejects_invalid_signatures(self, construct_event):
        response = self.client.post(
            "/api/stripe/webhook/",
            data=b'{"id":"evt_test"}',
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="invalid",
        )

        self.assertEqual(response.status_code, 400)
        construct_event.assert_called_once()

    @override_settings(STRIPE_WEBHOOK_SECRET="")
    def test_stripe_webhook_reports_missing_secret(self):
        response = self.client.post(
            "/api/stripe/webhook/",
            data=b'{}',
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="signature",
        )

        self.assertEqual(response.status_code, 503)
