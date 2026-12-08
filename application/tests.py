import json
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import stripe
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from . import views
from .forms import PotteryForm
from .models import (
    Message,
    Order,
    Pottery,
    PotteryImage,
    PotteryVariant,
    Profile,
    Review,
    ReviewImage,
    SellerFollow,
    SellerFeePayment,
)

User = get_user_model()


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class MarketplaceTests(TestCase):
    def make_user(self, username, **profile_fields):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.com",
            password="GoodPotteryPassword123!",
        )
        profile = Profile.objects.create(user=user, **profile_fields)
        return user, profile

    def make_seller(self):
        return self.make_user(
            "potter",
            is_seller=True,
            seller_fee_paid=True,
            store_name="Riverbend Ceramics",
            seller_description="Quiet forms for everyday rituals.",
            stripe_account_id="acct_seller_test",
            stripe_transfers_active=True,
        )

    def make_buyer(self):
        return self.make_user(
            "buyer",
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_state="OR",
            shipping_postal_code="97201",
        )

    def make_item(self, seller_profile, **overrides):
        values = {
            "seller": seller_profile,
            "name": "Evening Mug",
            "description": "A hand-thrown stoneware mug.",
            "price": Decimal("50.00"),
            "vessel_type": Pottery.VesselType.MUG,
        }
        values.update(overrides)
        return Pottery.objects.create(**values)

    def make_image(self, name):
        image_buffer = BytesIO()
        Image.new("RGB", (1, 1), color="red").save(image_buffer, format="PNG")
        return SimpleUploadedFile(
            name,
            image_buffer.getvalue(),
            content_type="image/png",
        )

    def test_homepage_shows_catalog_and_vessel_filters(self):
        seller, seller_profile = self.make_seller()
        self.make_item(seller_profile)

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Made by hand, ready for home")
        self.assertContains(response, "Evening Mug")
        self.assertContains(response, "Mugs &amp; cups")
        self.assertContains(response, "application/omg-potsss-logo.png")

    def test_homepage_top_rated_strip_shows_top_twenty_in_rating_order(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        items = []
        for index in range(21):
            item = self.make_item(
                seller_profile,
                name=f"Rated Piece {index:02}",
            )
            items.append(item)
            Review.objects.create(
                item=item,
                buyer=buyer_profile,
                rating=1 if index == 0 else 5,
                body="A lovely piece.",
            )
        unrated_item = self.make_item(
            seller_profile,
            name="Unrated Piece",
        )

        response = self.client.get(reverse("home"))

        self.assertEqual(response.status_code, 200)
        featured = list(response.context["top_rated_items"])
        self.assertEqual(len(featured), 20)
        self.assertNotIn(items[0], featured)
        self.assertNotIn(unrated_item, featured)
        self.assertEqual(featured[0].average_rating, 5)
        self.assertContains(response, "Top-rated pieces")
        self.assertContains(response, "Rated Piece 20")

    def test_buyer_registration_saves_shipping_profile(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "newbuyer",
                "email": "newbuyer@example.com",
                "password1": "GoodPotteryPassword123!",
                "password2": "GoodPotteryPassword123!",
                "shipping_address": "44 Garden Lane",
                "shipping_city": "Seattle",
                "shipping_state": "WA",
                "shipping_postal_code": "98101",
            },
        )

        self.assertRedirects(response, reverse("home"))
        profile = Profile.objects.get(user__username="newbuyer")
        self.assertEqual(profile.shipping_address, "44 Garden Lane")
        self.assertFalse(profile.is_seller)

    def test_login_redirects_to_home_by_default(self):
        user, profile = self.make_buyer()

        response = self.client.post(
            reverse("login"),
            {"username": user.username, "password": "GoodPotteryPassword123!"},
        )

        self.assertRedirects(response, reverse("home"))

    def test_login_preserves_requested_next_page(self):
        user, profile = self.make_buyer()
        item = self.make_item(self.make_seller()[1])
        destination = reverse("item_detail", args=[item.pk])

        response = self.client.post(
            f"{reverse('login')}?next={destination}",
            {
                "username": user.username,
                "password": "GoodPotteryPassword123!",
                "next": destination,
            },
        )

        self.assertRedirects(response, destination)

    def test_seller_navigation_changes_after_activation_payment(self):
        user, profile = self.make_buyer()
        self.client.force_login(user)

        response = self.client.get(reverse("home"))
        self.assertContains(response, "Sell your pieces")
        self.assertNotContains(response, ">Studio</a>")

        profile.is_seller = True
        profile.seller_fee_paid = True
        profile.save(update_fields=["is_seller", "seller_fee_paid"])
        response = self.client.get(reverse("home"))
        self.assertContains(response, ">Studio</a>")
        self.assertNotContains(response, "Sell your pieces")

    def test_seller_can_toggle_commissions_from_profile_settings(self):
        user, profile = self.make_seller()
        self.client.force_login(user)

        response = self.client.get(reverse("edit_profile"))
        self.assertContains(response, "Open for commissions")
        self.assertContains(response, "Show your studio in the commissions directory")

        response = self.client.post(
            reverse("edit_profile"),
            {"username": user.username, "commissions_open": "on"},
        )
        self.assertRedirects(response, reverse("public_profile", args=[user.username]))
        profile.refresh_from_db()
        self.assertTrue(profile.commissions_open)
        self.assertContains(self.client.get(reverse("commissions")), profile.store_name)

        self.client.post(
            reverse("edit_profile"),
            {"username": user.username, "bio": ""},
        )
        profile.refresh_from_db()
        self.assertFalse(profile.commissions_open)
        self.assertNotContains(self.client.get(reverse("commissions")), profile.store_name)

    def test_profile_settings_can_change_username(self):
        user, profile = self.make_buyer()
        self.client.force_login(user)

        response = self.client.post(
            reverse("edit_profile"),
            {
                "username": "new_buyer_name",
                "bio": "A pottery fan.",
                "shipping_address": profile.shipping_address,
                "shipping_city": profile.shipping_city,
                "shipping_state": profile.shipping_state,
                "shipping_postal_code": profile.shipping_postal_code,
            },
        )

        self.assertRedirects(
            response,
            reverse("public_profile", args=["new_buyer_name"]),
        )
        user.refresh_from_db()
        self.assertEqual(user.username, "new_buyer_name")
        self.assertEqual(self.client.get(
            reverse("public_profile", args=["new_buyer_name"])
        ).status_code, 200)

    def test_profile_settings_can_choose_and_persist_a_site_theme(self):
        user, profile = self.make_buyer()
        self.client.force_login(user)

        response = self.client.get(reverse("edit_profile"))
        self.assertContains(response, "Blue Fur")
        self.assertContains(response, "Fat Cat")
        self.assertContains(response, "Sea Glass")
        self.assertContains(response, "Honey Drip")
        self.assertContains(response, "Lavender Mist")
        self.assertContains(response, "Moss Garden")
        self.assertContains(response, "data-theme-home-preview")
        self.assertContains(response, 'role="listbox"')
        self.assertContains(response, 'data-theme-value=""')
        self.assertNotContains(response, 'name="site_theme" type="radio"')
        response_html = response.content.decode()
        self.assertLess(
            response_html.index('class="form-page-topbar"'),
            response_html.index('class="form-panel"'),
        )

        response = self.client.post(
            reverse("edit_profile"),
            {"username": user.username, "site_theme": Profile.SiteTheme.SEA_GLASS},
        )

        self.assertRedirects(
            response,
            reverse("public_profile", args=[user.username]),
        )
        profile.refresh_from_db()
        self.assertEqual(profile.site_theme, Profile.SiteTheme.SEA_GLASS)
        self.assertContains(
            self.client.get(reverse("home")),
            'data-site-theme="sea_glass"',
        )

    def test_new_profiles_keep_the_original_theme_by_default(self):
        user, profile = self.make_buyer()

        self.assertEqual(profile.site_theme, Profile.SiteTheme.ORIGINAL)

    def test_profile_username_accepts_arbitrary_characters_and_routes(self):
        user, profile = self.make_buyer()
        self.client.force_login(user)
        username = "陶艺 lover / #1?"

        response = self.client.post(
            reverse("edit_profile"),
            {
                "username": username,
                "bio": "",
                "shipping_address": profile.shipping_address,
                "shipping_city": profile.shipping_city,
                "shipping_state": profile.shipping_state,
                "shipping_postal_code": profile.shipping_postal_code,
            },
        )

        self.assertRedirects(
            response,
            reverse("public_profile", args=[username]),
        )
        user.refresh_from_db()
        self.assertEqual(user.username, username)
        self.assertEqual(
            self.client.get(reverse("public_profile", args=[username])).status_code,
            200,
        )
        seller, seller_profile = self.make_seller()
        seller_username = "陶艺 seller / #1?"
        seller.username = seller_username
        seller.save(update_fields=["username"])
        thread_url = reverse("message_thread", args=[seller_username])
        self.assertEqual(self.client.get(thread_url).status_code, 200)

    def test_profile_username_still_rejects_duplicate_values(self):
        user, profile = self.make_buyer()
        other_user, other_profile = self.make_user("already_taken")
        self.client.force_login(user)

        response = self.client.post(
            reverse("edit_profile"),
            {
                "username": other_user.username,
                "bio": "",
                "shipping_address": profile.shipping_address,
                "shipping_city": profile.shipping_city,
                "shipping_state": profile.shipping_state,
                "shipping_postal_code": profile.shipping_postal_code,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "That username is already in use.")
        user.refresh_from_db()
        self.assertEqual(user.username, "buyer")

    def test_profile_settings_reject_duplicate_username(self):
        user, profile = self.make_buyer()
        other_user, other_profile = self.make_user("already_taken")
        self.client.force_login(user)

        response = self.client.post(
            reverse("edit_profile"),
            {
                "username": other_user.username,
                "bio": "",
                "shipping_address": profile.shipping_address,
                "shipping_city": profile.shipping_city,
                "shipping_state": profile.shipping_state,
                "shipping_postal_code": profile.shipping_postal_code,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "That username is already in use.")
        user.refresh_from_db()
        self.assertEqual(user.username, "buyer")

    def test_non_seller_cannot_change_commission_visibility(self):
        user, _profile = self.make_buyer()
        self.client.force_login(user)

        response = self.client.get(reverse("edit_profile"))
        self.assertNotContains(response, "Open for commissions")
        self.client.post(
            reverse("edit_profile"),
            {"username": user.username, "commissions_open": "on"},
        )
        self.assertFalse(Profile.objects.get(user=user).commissions_open)

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_seller_activation_creates_twenty_dollar_checkout(self):
        user, profile = self.make_buyer()
        self.client.force_login(user)
        create_session = Mock(return_value=SimpleNamespace(id="cs_fee", url="https://checkout.test/fee"))
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(sessions=SimpleNamespace(create=create_session))
            )
        )

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.post(
                reverse("seller_apply"),
                {
                    "store_name": "Moss & Clay",
                    "seller_description": "A small pottery studio.",
                    "commissions_open": "on",
                },
            )

        self.assertRedirects(response, "https://checkout.test/fee", fetch_redirect_response=False)
        activation = SellerFeePayment.objects.get(seller=profile)
        self.assertEqual(activation.amount, Decimal("20.00"))
        self.assertEqual(activation.stripe_checkout_session_id, "cs_fee")
        params = create_session.call_args.args[0]
        self.assertEqual(params["line_items"][0]["price_data"]["unit_amount"], 2000)
        self.assertTrue(profile.__class__.objects.get(pk=profile.pk).is_seller)
        self.assertFalse(profile.__class__.objects.get(pk=profile.pk).seller_fee_paid)

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_seller_application_reuses_pending_activation_checkout(self):
        user, profile = self.make_buyer()
        profile.is_seller = True
        profile.store_name = "Moss & Clay"
        profile.save(update_fields=["is_seller", "store_name"])
        activation = SellerFeePayment.objects.create(
            seller=profile,
            stripe_checkout_session_id="cs_pending_activation",
        )
        retrieve_session = Mock(
            return_value=SimpleNamespace(status="open", url="https://checkout.test/existing")
        )
        create_session = Mock()
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(
                    sessions=SimpleNamespace(
                        retrieve=retrieve_session,
                        create=create_session,
                    )
                )
            )
        )
        self.client.force_login(user)

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.post(
                reverse("seller_apply"),
                {
                    "store_name": profile.store_name,
                    "seller_description": profile.seller_description,
                },
            )

        self.assertRedirects(
            response,
            "https://checkout.test/existing",
            fetch_redirect_response=False,
        )
        retrieve_session.assert_called_once_with("cs_pending_activation")
        create_session.assert_not_called()
        self.assertEqual(profile.activation_payments.count(), 1)
        activation.refresh_from_db()
        self.assertEqual(activation.status, SellerFeePayment.Status.PENDING)

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_seller_dashboard_reconciles_paid_activation_if_webhook_was_missed(self):
        user, profile = self.make_buyer()
        profile.is_seller = True
        profile.save(update_fields=["is_seller"])
        activation = SellerFeePayment.objects.create(
            seller=profile,
            stripe_checkout_session_id="cs_paid_activation",
        )
        session = {
            "id": "cs_paid_activation",
            "status": "complete",
            "payment_status": "paid",
            "payment_intent": "pi_paid_activation",
            "metadata": {
                "kind": "seller_activation",
                "activation_id": str(activation.pk),
                "profile_id": str(profile.pk),
            },
        }
        retrieve_session = Mock(return_value=session)
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(
                    sessions=SimpleNamespace(retrieve=retrieve_session)
                )
            )
        )
        self.client.force_login(user)

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.get(reverse("seller_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Complete activation")
        self.assertContains(response, "Your studio is open for listings")
        self.assertContains(response, "Checkout stays unavailable")
        profile.refresh_from_db()
        activation.refresh_from_db()
        self.assertTrue(profile.seller_fee_paid)
        self.assertEqual(activation.status, SellerFeePayment.Status.PAID)
        self.assertEqual(activation.stripe_payment_intent_id, "pi_paid_activation")

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_checkout_applies_eight_percent_fee_and_transfers_ninety_two_percent(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile)
        self.client.force_login(buyer)
        create_session = Mock(return_value=SimpleNamespace(id="cs_order", url="https://checkout.test/order"))
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(sessions=SimpleNamespace(create=create_session))
            )
        )

        with (
            patch("application.views._stripe_client", return_value=client),
            patch("application.views._refresh_transfer_status", return_value=True),
        ):
            response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "1"},
            )

        self.assertRedirects(response, "https://checkout.test/order", fetch_redirect_response=False)
        order = Order.objects.get(item=item, buyer=buyer_profile)
        self.assertEqual(order.platform_fee, Decimal("4.00"))
        self.assertEqual(order.seller_amount, Decimal("46.00"))
        self.assertEqual(order.quantity, 1)
        self.assertEqual(item.__class__.objects.get(pk=item.pk).stock, 0)
        self.assertEqual(item.__class__.objects.get(pk=item.pk).status, Pottery.Status.RESERVED)
        params = create_session.call_args.args[0]
        self.assertEqual(params["payment_intent_data"]["application_fee_amount"], 400)
        self.assertEqual(
            params["payment_intent_data"]["transfer_data"]["destination"],
            "acct_seller_test",
        )
        self.assertNotIn("payment_method_types", params)

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_checkout_quantity_uses_total_price_fee_and_reserves_requested_stock(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, price=Decimal("25.00"), stock=5)
        self.client.force_login(buyer)
        create_session = Mock(
            return_value=SimpleNamespace(id="cs_multi_order", url="https://checkout.test/multi")
        )
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(sessions=SimpleNamespace(create=create_session))
            )
        )

        with (
            patch("application.views._stripe_client", return_value=client),
            patch("application.views._refresh_transfer_status", return_value=True),
        ):
            response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "3"},
            )

        self.assertRedirects(
            response,
            "https://checkout.test/multi",
            fetch_redirect_response=False,
        )
        order = Order.objects.get(item=item, buyer=buyer_profile)
        self.assertEqual(order.quantity, 3)
        self.assertEqual(order.item_amount, Decimal("75.00"))
        self.assertEqual(order.platform_fee, Decimal("6.00"))
        self.assertEqual(order.seller_amount, Decimal("69.00"))
        self.assertEqual(Pottery.objects.get(pk=item.pk).stock, 2)
        params = create_session.call_args.args[0]
        self.assertEqual(params["line_items"][0]["price_data"]["unit_amount"], 2500)
        self.assertEqual(params["line_items"][0]["quantity"], 3)
        self.assertEqual(params["payment_intent_data"]["application_fee_amount"], 600)

    def test_checkout_rejects_quantity_above_stock(self):
        seller, seller_profile = self.make_seller()
        buyer, _ = self.make_buyer()
        item = self.make_item(seller_profile, stock=2)
        self.client.force_login(buyer)

        with patch("application.views._refresh_transfer_status", return_value=True):
            response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "3"},
            )

        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        self.assertFalse(Order.objects.filter(item=item).exists())
        self.assertEqual(Pottery.objects.get(pk=item.pk).stock, 2)

    def test_seller_can_restore_stock_on_sold_out_listing(self):
        seller, seller_profile = self.make_seller()
        buyer, _ = self.make_buyer()
        item = self.make_item(
            seller_profile,
            stock=0,
            status=Pottery.Status.SOLD,
        )
        self.client.force_login(seller)

        dashboard_response = self.client.get(reverse("seller_dashboard"))
        self.assertContains(dashboard_response, item.name)
        self.assertContains(dashboard_response, "Out of stock")
        self.assertContains(dashboard_response, "Remove")

        catalog_response = self.client.get(reverse("home"))
        self.assertContains(catalog_response, item.name)
        self.assertContains(catalog_response, "Out of stock")
        self.assertContains(
            self.client.get(reverse("item_detail", args=[item.pk])),
            "This item is out of stock.",
        )

        self.client.force_login(buyer)
        checkout_response = self.client.post(
            reverse("start_checkout", args=[item.pk]),
            {"quantity": "1"},
        )
        self.assertEqual(checkout_response.status_code, 302)
        self.assertFalse(Order.objects.filter(item=item).exists())
        self.client.force_login(seller)

        response = self.client.post(
            reverse("adjust_listing_stock", args=[item.pk]),
            {"stock": "4"},
        )

        self.assertRedirects(response, reverse("seller_dashboard"))
        item.refresh_from_db()
        self.assertEqual(item.stock, 4)
        self.assertEqual(item.status, Pottery.Status.AVAILABLE)
        self.assertContains(self.client.get(reverse("home")), item.name)

    def test_seller_can_remove_sold_out_listing_with_order_history(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(
            seller_profile,
            stock=0,
            status=Pottery.Status.SOLD,
        )
        Order.objects.create(
            item=item,
            buyer=buyer_profile,
            item_amount=item.price,
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address=buyer_profile.shipping_address,
            shipping_city=buyer_profile.shipping_city,
            shipping_postal_code=buyer_profile.shipping_postal_code,
        )
        self.client.force_login(seller)

        response = self.client.post(reverse("delete_listing", args=[item.pk]))

        self.assertRedirects(response, f'{reverse("seller_dashboard")}#listings')
        item.refresh_from_db()
        self.assertTrue(item.is_removed)
        self.assertEqual(item.status, Pottery.Status.SOLD)
        self.assertEqual(item.orders.count(), 1)
        self.assertNotContains(self.client.get(reverse("home")), item.name)

    def test_seller_cannot_remove_in_stock_listing_with_order_history(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, stock=2)
        Order.objects.create(
            item=item,
            buyer=buyer_profile,
            item_amount=item.price,
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address=buyer_profile.shipping_address,
            shipping_city=buyer_profile.shipping_city,
            shipping_postal_code=buyer_profile.shipping_postal_code,
        )
        self.client.force_login(seller)

        response = self.client.post(reverse("delete_listing", args=[item.pk]))

        self.assertRedirects(response, f'{reverse("seller_dashboard")}#listings')
        self.assertTrue(Pottery.objects.filter(pk=item.pk).exists())

    def test_seller_can_remove_zero_stock_listing_without_order_history(self):
        seller, seller_profile = self.make_seller()
        item = self.make_item(seller_profile, stock=0, status=Pottery.Status.SOLD)
        self.client.force_login(seller)

        response = self.client.post(reverse("delete_listing", args=[item.pk]))

        self.assertRedirects(response, f'{reverse("seller_dashboard")}#listings')
        self.assertFalse(Pottery.objects.filter(pk=item.pk).exists())

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_seller_onboarding_creates_v2_recipient_account(self):
        seller, profile = self.make_seller()
        profile.stripe_account_id = ""
        profile.stripe_transfers_active = False
        profile.save(update_fields=["stripe_account_id", "stripe_transfers_active"])
        self.client.force_login(seller)
        create_account = Mock(return_value=SimpleNamespace(id="acct_created"))
        create_link = Mock(return_value=SimpleNamespace(url="https://connect.test/onboard"))
        client = SimpleNamespace(
            v2=SimpleNamespace(
                core=SimpleNamespace(
                    accounts=SimpleNamespace(create=create_account),
                    account_links=SimpleNamespace(create=create_link),
                )
            )
        )

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.get(reverse("connect_onboarding"))

        self.assertRedirects(response, "https://connect.test/onboard", fetch_redirect_response=False)
        params = create_account.call_args.args[0]
        self.assertEqual(params["dashboard"], "express")
        self.assertIn("recipient", params["configuration"])
        self.assertNotIn("merchant", params["configuration"])
        self.assertEqual(
            params["defaults"]["responsibilities"]["fees_collector"], "application"
        )
        self.assertEqual(
            params["defaults"]["responsibilities"]["losses_collector"], "application"
        )
        link_params = create_link.call_args.args[0]
        self.assertEqual(link_params["account"], "acct_created")
        profile.refresh_from_db()
        self.assertEqual(profile.stripe_account_id, "acct_created")

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_seller_onboarding_displays_stripe_platform_setup_error(self):
        seller, profile = self.make_seller()
        profile.stripe_account_id = ""
        profile.save(update_fields=["stripe_account_id"])
        self.client.force_login(seller)
        create_account = Mock(
            side_effect=stripe.InvalidRequestError(
                "The platform profile has not been submitted.",
                param=None,
                json_body={
                    "error": {
                        "message": "The platform profile has not been submitted.",
                        "code": "connect_profile_not_submitted",
                    }
                },
            )
        )
        client = SimpleNamespace(
            v2=SimpleNamespace(
                core=SimpleNamespace(
                    accounts=SimpleNamespace(create=create_account),
                )
            )
        )

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.get(reverse("connect_onboarding"), follow=True)

        self.assertContains(
            response,
            "Complete the platform&#x27;s Connect profile in Stripe",
        )
        self.assertContains(response, "connect_profile_not_submitted")
        profile.refresh_from_db()
        self.assertEqual(profile.stripe_account_id, "")

    def test_seller_onboarding_explains_unavailable_platform_loss_liability(self):
        error = stripe.InvalidRequestError(
            "Losses collector unavailable.",
            param=None,
            json_body={
                "error": {
                    "message": "Losses collector unavailable.",
                    "code": "account_creation_losses_collector_unavailable",
                }
            },
        )

        message = views._connect_error_message(error)

        self.assertIn(
            "does not currently allow this platform to take responsibility",
            message,
        )
        self.assertIn("contact Stripe Support", message)
    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_example")
    def test_paid_checkout_webhook_marks_order_paid_and_listing_sold(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, stock=0, status=Pottery.Status.RESERVED)
        order = Order.objects.create(
            item=item,
            buyer=buyer_profile,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_postal_code="97201",
        )
        session = {
            "id": "cs_paid",
            "payment_status": "paid",
            "payment_intent": "pi_paid",
            "metadata": {"kind": "item_order", "order_id": str(order.pk)},
        }
        event = SimpleNamespace(
            type="checkout.session.completed",
            data=SimpleNamespace(object=session),
        )

        with patch("application.views.stripe.Webhook.construct_event", return_value=event):
            response = self.client.post(
                reverse("stripe_webhook"),
                data=b"{}",
                content_type="application/json",
                HTTP_STRIPE_SIGNATURE="valid-signature",
            )

        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.stripe_payment_intent_id, "pi_paid")
        self.assertEqual(item.status, Pottery.Status.SOLD)

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_example")
    def test_seller_fee_webhook_activates_seller_after_payment(self):
        user, profile = self.make_buyer()
        profile.is_seller = True
        profile.save(update_fields=["is_seller"])
        activation = SellerFeePayment.objects.create(
            seller=profile,
            stripe_checkout_session_id="cs_activation",
        )
        event = SimpleNamespace(
            type="checkout.session.completed",
            data=SimpleNamespace(
                object={
                    "id": "cs_activation",
                    "payment_status": "paid",
                    "payment_intent": "pi_activation",
                    "metadata": {
                        "kind": "seller_activation",
                        "activation_id": str(activation.pk),
                    },
                }
            ),
        )

        with patch("application.views.stripe.Webhook.construct_event", return_value=event):
            response = self.client.post(
                reverse("stripe_webhook"),
                data=b"{}",
                content_type="application/json",
                HTTP_STRIPE_SIGNATURE="valid-signature",
            )

        self.assertEqual(response.status_code, 200)
        profile.refresh_from_db()
        activation.refresh_from_db()
        self.assertTrue(profile.seller_fee_paid)
        self.assertEqual(activation.status, SellerFeePayment.Status.PAID)
        self.assertEqual(activation.stripe_payment_intent_id, "pi_activation")

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_example")
    def test_paid_activation_expires_another_open_activation_checkout(self):
        user, profile = self.make_buyer()
        profile.is_seller = True
        profile.save(update_fields=["is_seller"])
        activation = SellerFeePayment.objects.create(
            seller=profile,
            stripe_checkout_session_id="cs_paid_activation",
        )
        duplicate = SellerFeePayment.objects.create(
            seller=profile,
            stripe_checkout_session_id="cs_duplicate_activation",
        )
        event = SimpleNamespace(
            type="checkout.session.completed",
            data=SimpleNamespace(
                object={
                    "id": "cs_paid_activation",
                    "payment_status": "paid",
                    "payment_intent": "pi_paid_activation",
                    "metadata": {
                        "kind": "seller_activation",
                        "activation_id": str(activation.pk),
                    },
                }
            ),
        )
        retrieve_session = Mock(return_value=SimpleNamespace(status="open"))
        expire_session = Mock()
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(
                    sessions=SimpleNamespace(
                        retrieve=retrieve_session,
                        expire=expire_session,
                    )
                )
            )
        )

        with (
            patch("application.views.stripe.Webhook.construct_event", return_value=event),
            patch("application.views._stripe_client", return_value=client),
        ):
            response = self.client.post(
                reverse("stripe_webhook"),
                data=b"{}",
                content_type="application/json",
                HTTP_STRIPE_SIGNATURE="valid-signature",
            )

        self.assertEqual(response.status_code, 200)
        retrieve_session.assert_called_once_with("cs_duplicate_activation")
        expire_session.assert_called_once_with("cs_duplicate_activation")
        activation.refresh_from_db()
        duplicate.refresh_from_db()
        self.assertEqual(activation.status, SellerFeePayment.Status.PAID)
        self.assertEqual(duplicate.status, SellerFeePayment.Status.FAILED)
        profile.refresh_from_db()
        self.assertTrue(profile.seller_fee_paid)

    def test_only_a_buyer_with_a_paid_order_can_review(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile)
        self.client.force_login(buyer)
        response = self.client.post(
            reverse("item_detail", args=[item.pk]),
            {"rating": "5", "body": "Beautiful glaze."},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Review.objects.filter(item=item, buyer=buyer_profile).exists())

        Order.objects.create(
            item=item,
            buyer=buyer_profile,
            status=Order.Status.PAID,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_postal_code="97201",
        )
        response = self.client.get(reverse("item_detail", args=[item.pk]))
        self.assertContains(response, "rating-stars")
        self.assertContains(response, "5 out of 5 stars")
        response = self.client.post(
            reverse("item_detail", args=[item.pk]),
            {"rating": "5", "body": ""},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")
        self.assertFalse(Review.objects.filter(item=item, buyer=buyer_profile).exists())

        response = self.client.post(
            reverse("item_detail", args=[item.pk]),
            {"rating": "5", "body": "Beautiful glaze."},
        )
        self.assertRedirects(response, f"{reverse('item_detail', args=[item.pk])}#reviews")
        self.assertEqual(Review.objects.get(item=item, buyer=buyer_profile).rating, 5)
        self.assertEqual(seller_profile.average_rating, 5)

    def test_buyer_can_review_with_multiple_photos(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile)
        Order.objects.create(
            item=item,
            buyer=buyer_profile,
            status=Order.Status.PAID,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_postal_code="97201",
        )
        self.client.force_login(buyer)

        response = self.client.post(
            reverse("item_detail", args=[item.pk]),
            {
                "rating": "5",
                "body": "Beautiful glaze.",
                "images": [
                    self.make_image("review-one.png"),
                    self.make_image("review-two.png"),
                ],
            },
        )

        self.assertRedirects(response, f"{reverse('item_detail', args=[item.pk])}#reviews")
        review = Review.objects.get(item=item, buyer=buyer_profile)
        self.assertEqual(review.photos.count(), 2)
        self.assertContains(self.client.get(reverse("item_detail", args=[item.pk])), "review_images/")

    def test_buyer_can_review_after_stripe_confirms_before_webhook(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile)
        order = Order.objects.create(
            item=item,
            buyer=buyer_profile,
            status=Order.Status.PENDING,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_postal_code="97201",
            stripe_checkout_session_id="cs_paid_now",
        )
        session = SimpleNamespace(
            id="cs_paid_now",
            payment_status="paid",
            metadata={"kind": "item_order", "order_id": str(order.pk)},
        )
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(
                    sessions=SimpleNamespace(retrieve=Mock(return_value=session))
                )
            )
        )
        self.client.force_login(buyer)

        with patch("application.views._stripe_client", return_value=client):
            complete_response = self.client.get(
                reverse("order_complete", args=[order.pk]),
                {"session_id": "cs_paid_now"},
            )
            self.assertContains(complete_response, "Write a review")
            detail_response = self.client.get(
                reverse("item_detail", args=[item.pk]),
                {"checkout_session_id": "cs_paid_now"},
            )
            self.assertContains(detail_response, "Leave a review")
            review_response = self.client.post(
                reverse("item_detail", args=[item.pk]),
                {
                    "checkout_session_id": "cs_paid_now",
                    "rating": "5",
                    "body": "Wonderful piece.",
                },
            )

        self.assertRedirects(
            review_response,
            f"{reverse('item_detail', args=[item.pk])}#reviews",
        )
        self.assertTrue(Review.objects.filter(item=item, buyer=buyer_profile).exists())
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)

    def test_messages_are_sent_between_profiles(self):
        buyer, buyer_profile = self.make_buyer()
        seller, seller_profile = self.make_seller()
        self.client.force_login(buyer)

        response = self.client.post(
            reverse("message_thread", args=[seller.username]),
            {"body": "Could you make this in blue?"},
        )

        self.assertRedirects(response, reverse("message_thread", args=[seller.username]))
        message = Message.objects.get(sender=buyer_profile, recipient=seller_profile)
        self.assertEqual(message.body, "Could you make this in blue?")

    def test_message_thread_shows_each_sender_name_and_profile_image(self):
        buyer, buyer_profile = self.make_buyer()
        seller, seller_profile = self.make_seller()
        buyer_profile.avatar = self.make_image("buyer-avatar.png")
        buyer_profile.save(update_fields=["avatar"])
        seller_profile.avatar = self.make_image("seller-avatar.png")
        seller_profile.save(update_fields=["avatar"])
        Message.objects.create(
            sender=buyer_profile,
            recipient=seller_profile,
            body="Hello from buyer.",
        )
        Message.objects.create(
            sender=seller_profile,
            recipient=buyer_profile,
            body="Hello from seller.",
        )
        self.client.force_login(buyer)

        response = self.client.get(reverse("message_thread", args=[seller.username]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "buyer profile photo")
        self.assertContains(response, "potter profile photo")
        self.assertContains(response, "buyer")
        self.assertContains(response, "Riverbend Ceramics")
        self.assertContains(response, "message-mine")
        self.assertContains(response, "message-theirs")

    @override_settings(STRIPE_WEBHOOK_SECRET="whsec_test_example")
    @patch(
        "application.views.stripe.Webhook.construct_event",
        side_effect=stripe.SignatureVerificationError("Invalid signature", "bad-signature"),
    )
    def test_webhook_rejects_invalid_signatures(self, construct_event):
        response = self.client.post(
            reverse("stripe_webhook"),
            data=b"{}",
            content_type="application/json",
            HTTP_STRIPE_SIGNATURE="bad-signature",
        )

        self.assertEqual(response.status_code, 400)
        construct_event.assert_called_once()

    def test_member_and_seller_screens_render(self):
        seller, seller_profile = self.make_seller()
        seller_profile.commissions_open = True
        seller_profile.save(update_fields=["commissions_open"])
        self.client.force_login(seller)
        urls = [
            reverse("seller_dashboard"),
            reverse("public_profile", args=[seller.username]),
            reverse("edit_profile"),
            reverse("create_listing"),
            reverse("commissions"),
            reverse("my_orders"),
            reverse("message_inbox"),
        ]

        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    @override_settings(ALLOW_UNVERIFIED_SELLER_LISTINGS=True)
    def test_listing_form_previews_seller_selected_border_color(self):
        seller, seller_profile = self.make_seller()
        self.client.force_login(seller)

        response = self.client.get(reverse("create_listing"))

        self.assertContains(response, 'type="color"')
        self.assertContains(response, 'data-listing-border-preview')
        self.assertContains(response, "Listing border color")

    @override_settings(ALLOW_UNVERIFIED_SELLER_LISTINGS=True)
    def test_listing_saves_valid_seller_selected_border_color(self):
        seller, seller_profile = self.make_seller()
        self.client.force_login(seller)

        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "Blue Rimmed Cup",
                "description": "A test listing.",
                "price": "32.00",
                "stock": "1",
                "border_color": "#336699",
                "vessel_type": Pottery.VesselType.MUG,
            },
        )

        item = Pottery.objects.get(name="Blue Rimmed Cup")
        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        self.assertEqual(item.border_color, "#336699")
        self.assertContains(
            self.client.get(reverse("item_detail", args=[item.pk])),
            "#336699",
        )

    @override_settings(ALLOW_UNVERIFIED_SELLER_LISTINGS=True)
    def test_seller_can_create_named_options_with_inherited_or_custom_prices(self):
        seller, seller_profile = self.make_seller()
        self.client.force_login(seller)

        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "Glazed Bowl",
                "description": "A test listing with options.",
                "price": "32.00",
                "stock": "1",
                "border_color": "#336699",
                "vessel_type": Pottery.VesselType.BOWL,
                "variants_data": json.dumps(
                    [
                        {"name": "Sea blue", "price": "", "stock": "3"},
                        {"name": "Moss green", "price": "40.00", "stock": "0"},
                    ]
                ),
            },
        )

        item = Pottery.objects.get(name="Glazed Bowl")
        variants = list(item.variants.order_by("name"))
        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        self.assertEqual(item.stock, 3)
        self.assertEqual(item.status, Pottery.Status.AVAILABLE)
        self.assertEqual(variants[0].name, "Moss green")
        self.assertEqual(variants[0].effective_price, Decimal("40.00"))
        self.assertEqual(variants[0].stock, 0)
        self.assertEqual(variants[1].name, "Sea blue")
        self.assertEqual(variants[1].price, None)
        self.assertEqual(variants[1].effective_price, Decimal("32.00"))
        detail = self.client.get(reverse("item_detail", args=[item.pk]))
        self.assertContains(detail, "Moss green")
        self.assertContains(detail, "Sea blue")
        self.assertContains(detail, "Choose an option")
        self.assertContains(self.client.get(reverse("create_listing")), "data-variants-editor")
        buyer, _ = self.make_buyer()
        self.client.force_login(buyer)
        purchase_detail = self.client.get(reverse("item_detail", args=[item.pk]))
        self.assertContains(purchase_detail, 'data-stock="0"')
        self.assertContains(purchase_detail, "disabled")

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_checkout_uses_selected_variant_price_and_stock(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, price=Decimal("25.00"), stock=6)
        inherited = PotteryVariant.objects.create(
            item=item,
            name="Ocean glaze",
            price=None,
            stock=4,
        )
        premium = PotteryVariant.objects.create(
            item=item,
            name="Gold glaze",
            price=Decimal("35.00"),
            stock=2,
        )
        self.client.force_login(buyer)
        create_session = Mock(
            return_value=SimpleNamespace(
                id="cs_variant",
                url="https://checkout.test/variant",
            )
        )
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(sessions=SimpleNamespace(create=create_session))
            )
        )
        detail = self.client.get(reverse("item_detail", args=[item.pk]))
        self.assertContains(detail, "data-variant-select")
        self.assertContains(detail, 'data-price="25.00"')
        self.assertContains(detail, 'data-stock="4"')

        with (
            patch("application.views._stripe_client", return_value=client),
            patch("application.views._refresh_transfer_status", return_value=True),
        ):
            response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"variant": str(inherited.pk), "quantity": "3"},
            )

        self.assertRedirects(
            response,
            "https://checkout.test/variant",
            fetch_redirect_response=False,
        )
        order = Order.objects.get(item=item, buyer=buyer_profile)
        self.assertEqual(order.variant, inherited)
        self.assertEqual(order.variant_name, "Ocean glaze")
        self.assertEqual(order.item_amount, Decimal("75.00"))
        self.assertEqual(order.platform_fee, Decimal("6.00"))
        self.assertEqual(order.seller_amount, Decimal("69.00"))
        inherited.refresh_from_db()
        premium.refresh_from_db()
        self.assertEqual(inherited.stock, 1)
        self.assertEqual(premium.stock, 2)
        self.assertEqual(Pottery.objects.get(pk=item.pk).stock, 3)
        params = create_session.call_args.args[0]
        self.assertEqual(params["line_items"][0]["price_data"]["unit_amount"], 2500)
        self.assertEqual(
            params["line_items"][0]["price_data"]["product_data"]["name"],
            "Evening Mug — Ocean glaze",
        )

    def test_variant_checkout_requires_selection_and_rejects_excess_quantity(self):
        seller, seller_profile = self.make_seller()
        buyer, _ = self.make_buyer()
        item = self.make_item(seller_profile, stock=2)
        variant = PotteryVariant.objects.create(item=item, name="White", stock=2)
        self.client.force_login(buyer)

        with patch("application.views._refresh_transfer_status", return_value=True):
            missing_choice = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "1"},
            )
            over_stock = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"variant": str(variant.pk), "quantity": "3"},
            )

        self.assertRedirects(missing_choice, reverse("item_detail", args=[item.pk]))
        self.assertRedirects(over_stock, reverse("item_detail", args=[item.pk]))
        self.assertFalse(Order.objects.filter(item=item).exists())
        self.assertEqual(PotteryVariant.objects.get(pk=variant.pk).stock, 2)

    @override_settings(ENABLE_DEMO_CHECKOUT=True)
    def test_cancelling_variant_demo_checkout_restores_that_variant_stock(self):
        seller, seller_profile = self.make_seller()
        seller_profile.stripe_account_id = ""
        seller_profile.stripe_transfers_active = False
        seller_profile.save(update_fields=["stripe_account_id", "stripe_transfers_active"])
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, stock=5)
        variant = PotteryVariant.objects.create(item=item, name="Lavender", stock=5)
        self.client.force_login(buyer)

        with (
            patch("application.views._stripe_client", return_value=None),
            patch("application.views._refresh_transfer_status", return_value=False),
        ):
            response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"variant": str(variant.pk), "quantity": "2"},
            )

        order = Order.objects.get(item=item, buyer=buyer_profile)
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 3)
        self.assertEqual(Pottery.objects.get(pk=item.pk).stock, 3)
        self.assertRedirects(response, reverse("demo_checkout", args=[order.pk]))

        self.client.get(reverse("cancel_checkout", args=[order.pk]))
        variant.refresh_from_db()
        self.assertEqual(variant.stock, 5)
        self.assertEqual(Pottery.objects.get(pk=item.pk).stock, 5)

    def test_seller_can_update_stock_for_each_variant(self):
        seller, seller_profile = self.make_seller()
        item = self.make_item(seller_profile, stock=5)
        blue = PotteryVariant.objects.create(item=item, name="Blue", stock=3)
        cream = PotteryVariant.objects.create(item=item, name="Cream", stock=2)
        self.client.force_login(seller)

        response = self.client.post(
            reverse("adjust_listing_stock", args=[item.pk]),
            {
                f"variant_stock_{blue.pk}": "6",
                f"variant_stock_{cream.pk}": "4",
            },
        )

        self.assertRedirects(response, reverse("seller_dashboard"))
        blue.refresh_from_db()
        cream.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual((blue.stock, cream.stock, item.stock), (6, 4, 10))

    def test_seller_cannot_remove_variant_with_order_history(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, stock=2)
        variant = PotteryVariant.objects.create(item=item, name="White", stock=2)
        Order.objects.create(
            item=item,
            variant=variant,
            variant_name=variant.name,
            buyer=buyer_profile,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address=buyer_profile.shipping_address,
            shipping_city=buyer_profile.shipping_city,
            shipping_postal_code=buyer_profile.shipping_postal_code,
        )
        self.client.force_login(seller)

        response = self.client.post(
            reverse("edit_listing", args=[item.pk]),
            {
                "name": item.name,
                "description": item.description,
                "price": str(item.price),
                "stock": str(item.stock),
                "border_color": item.border_color,
                "vessel_type": item.vessel_type,
                "variants_data": "[]",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Choices with order history cannot be removed")
        self.assertTrue(PotteryVariant.objects.filter(pk=variant.pk).exists())

    def test_buyer_can_follow_and_unfollow_seller(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        self.client.force_login(buyer)

        profile_response = self.client.get(reverse("public_profile", args=[seller.username]))
        self.assertContains(profile_response, "Follow")
        follow_response = self.client.post(
            reverse("toggle_seller_follow", args=[seller.username]),
            {"next": reverse("public_profile", args=[seller.username])},
        )

        self.assertRedirects(follow_response, reverse("public_profile", args=[seller.username]))
        self.assertTrue(
            SellerFollow.objects.filter(follower=buyer_profile, seller=seller_profile).exists()
        )
        self.assertContains(
            self.client.get(reverse("public_profile", args=[seller.username])),
            "Following",
        )

        self.client.post(
            reverse("toggle_seller_follow", args=[seller.username]),
            {"next": reverse("public_profile", args=[seller.username])},
        )
        self.assertFalse(SellerFollow.objects.filter(follower=buyer_profile).exists())

    @override_settings(ALLOW_UNVERIFIED_SELLER_LISTINGS=True)
    def test_new_listing_messages_followers_with_seller_note(self):
        seller, seller_profile = self.make_seller()
        follower, follower_profile = self.make_buyer()
        other_buyer, other_profile = self.make_user("other_buyer")
        SellerFollow.objects.create(follower=follower_profile, seller=seller_profile)
        self.client.force_login(seller)

        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "New Blue Vase",
                "description": "A tall blue vase.",
                "price": "45.00",
                "stock": "2",
                "vessel_type": Pottery.VesselType.VASE,
                "follower_message": "Fresh from my kiln this morning!",
            },
        )

        item = Pottery.objects.get(name="New Blue Vase")
        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        message = Message.objects.get(sender=seller_profile, recipient=follower_profile)
        self.assertEqual(message.related_item, item)
        self.assertIn("Fresh from my kiln this morning!", message.body)
        self.assertFalse(Message.objects.filter(recipient=other_profile).exists())

        self.client.force_login(follower)
        inbox_response = self.client.get(reverse("message_inbox"))
        self.assertContains(inbox_response, "New message")
        thread_response = self.client.get(reverse("message_thread", args=[seller.username]))
        self.assertContains(thread_response, "View New Blue Vase")

    def test_item_detail_shows_other_items_from_same_seller(self):
        seller, seller_profile = self.make_seller()
        current_item = self.make_item(seller_profile)
        other_item = self.make_item(seller_profile, name="Matching Serving Bowl")

        response = self.client.get(reverse("item_detail", args=[current_item.pk]))

        self.assertContains(response, "From the same studio")
        self.assertContains(response, other_item.name)
        related_items = list(response.context["seller_items"])
        self.assertEqual([item.pk for item in related_items], [other_item.pk])

    @override_settings(
        DEBUG=True,
        ALLOW_UNVERIFIED_SELLER_LISTINGS=True,
        STRIPE_SECRET_KEY="sk_test_example",
    )
    def test_unverified_seller_can_list_publicly_and_open_demo_checkout(self):
        seller, seller_profile = self.make_seller()
        seller_profile.stripe_account_id = ""
        seller_profile.stripe_transfers_active = False
        seller_profile.save(update_fields=["stripe_account_id", "stripe_transfers_active"])
        self.client.force_login(seller)

        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "Test Studio Cup",
                "description": "A test listing.",
                "price": "32.00",
                "stock": "1",
                "vessel_type": Pottery.VesselType.MUG,
            },
        )

        item = Pottery.objects.get(name="Test Studio Cup")
        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        self.assertContains(self.client.get(reverse("home")), "Test Studio Cup")
        buyer, _ = self.make_buyer()
        self.client.force_login(buyer)
        detail_response = self.client.get(reverse("item_detail", args=[item.pk]))
        self.assertContains(detail_response, "Local demo only")
        self.assertContains(detail_response, "Continue to secure checkout")

        with (
            patch("application.views._stripe_client", return_value=Mock()),
            patch("application.views._refresh_transfer_status", return_value=False),
        ):
            checkout_response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "1"},
            )

        order = Order.objects.get(item=item)
        self.assertTrue(order.is_demo)
        self.assertRedirects(
            checkout_response,
            reverse("demo_checkout", args=[order.pk]),
        )
        self.assertEqual(
            Pottery.objects.get(pk=item.pk).status,
            Pottery.Status.RESERVED,
        )

    @override_settings(ENABLE_DEMO_CHECKOUT=True)
    def test_unverified_seller_allows_clear_local_demo_purchase_without_stripe(self):
        seller, seller_profile = self.make_seller()
        seller_profile.stripe_account_id = ""
        seller_profile.stripe_transfers_active = False
        seller_profile.save(update_fields=["stripe_account_id", "stripe_transfers_active"])
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile)
        self.client.force_login(buyer)

        with patch("application.views._stripe_client", return_value=None):
            checkout_response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "1"},
            )

        order = Order.objects.get(item=item, buyer=buyer_profile)
        self.assertTrue(order.is_demo)
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertRedirects(checkout_response, reverse("demo_checkout", args=[order.pk]))
        self.assertEqual(Pottery.objects.get(pk=item.pk).status, Pottery.Status.RESERVED)

        demo_page = self.client.get(reverse("demo_checkout", args=[order.pk]))
        self.assertContains(demo_page, "does not charge a card")
        self.assertContains(demo_page, "Complete demo purchase")

        complete_response = self.client.post(reverse("demo_checkout", args=[order.pk]))
        self.assertRedirects(complete_response, reverse("order_complete", args=[order.pk]))
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertFalse(order.stripe_checkout_session_id)
        self.assertFalse(order.stripe_payment_intent_id)
        self.assertEqual(Pottery.objects.get(pk=item.pk).status, Pottery.Status.SOLD)
        self.assertContains(
            self.client.get(reverse("order_complete", args=[order.pk])),
            "DEMO PURCHASE",
        )
        self.assertContains(self.client.get(reverse("my_orders")), "DEMO — no payment collected")
        self.assertContains(
            self.client.get(reverse("item_detail", args=[item.pk])),
            "Leave a review",
        )

    @override_settings(ENABLE_DEMO_CHECKOUT=True)
    def test_cancelling_demo_checkout_restores_reserved_quantity(self):
        seller, seller_profile = self.make_seller()
        seller_profile.stripe_account_id = ""
        seller_profile.stripe_transfers_active = False
        seller_profile.save(update_fields=["stripe_account_id", "stripe_transfers_active"])
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, stock=5)
        self.client.force_login(buyer)

        with patch("application.views._stripe_client", return_value=None):
            response = self.client.post(
                reverse("start_checkout", args=[item.pk]),
                {"quantity": "3"},
            )

        order = Order.objects.get(item=item, buyer=buyer_profile)
        self.assertRedirects(response, reverse("demo_checkout", args=[order.pk]))
        self.assertEqual(Pottery.objects.get(pk=item.pk).stock, 2)

        cancel_response = self.client.get(reverse("cancel_checkout", args=[order.pk]))

        self.assertRedirects(cancel_response, reverse("item_detail", args=[item.pk]))
        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(item.stock, 5)
        self.assertEqual(item.status, Pottery.Status.AVAILABLE)

    @override_settings(ENABLE_DEMO_CHECKOUT=True)
    def test_demo_checkout_cannot_be_completed_by_another_buyer(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        other_buyer, _ = self.make_user("otherbuyer")
        item = self.make_item(seller_profile)
        order = Order.objects.create(
            item=item,
            buyer=buyer_profile,
            is_demo=True,
            item_amount=item.price,
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address=buyer_profile.shipping_address,
            shipping_city=buyer_profile.shipping_city,
            shipping_postal_code=buyer_profile.shipping_postal_code,
        )
        self.client.force_login(other_buyer)

        response = self.client.post(reverse("demo_checkout", args=[order.pk]))

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Order.objects.get(pk=order.pk).status, Order.Status.PENDING)
        self.assertEqual(Pottery.objects.get(pk=item.pk).status, Pottery.Status.AVAILABLE)

    def test_listing_requires_at_least_one_image(self):
        seller, seller_profile = self.make_seller()
        self.client.force_login(seller)

        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "No Photo Vase",
                "description": "This listing should not be published without an image.",
                "price": "80.00",
                "stock": "1",
                "vessel_type": Pottery.VesselType.VASE,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add at least one photo for this listing.")
        self.assertFalse(Pottery.objects.filter(name="No Photo Vase").exists())

    def test_edit_listing_requires_at_least_one_existing_or_uploaded_image(self):
        seller, seller_profile = self.make_seller()
        item = self.make_item(seller_profile)
        self.client.force_login(seller)

        response = self.client.post(
            reverse("edit_listing", args=[item.pk]),
            {
                "name": item.name,
                "description": item.description,
                "price": item.price,
                "stock": str(item.stock),
                "vessel_type": item.vessel_type,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Add at least one photo for this listing.")

    def test_listing_accepts_six_images_and_shows_additional_photos(self):
        seller, seller_profile = self.make_seller()
        self.client.force_login(seller)
        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "Six Photo Vase",
                "description": "A vase shown from every angle.",
                "price": "80.00",
                "stock": "1",
                "vessel_type": Pottery.VesselType.VASE,
                "images": [
                    self.make_image(f"vase-{index}.png")
                    for index in range(1, 7)
                ],
            },
        )

        item = Pottery.objects.get(name="Six Photo Vase")
        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        self.assertTrue(item.image)
        self.assertEqual(item.additional_images.count(), 5)
        detail_response = self.client.get(reverse("item_detail", args=[item.pk]))
        self.assertContains(detail_response, "photo 6")

    def test_edit_listing_renders_existing_priced_variant(self):
        seller, seller_profile = self.make_seller()
        item = self.make_item(seller_profile)
        PotteryVariant.objects.create(
            item=item,
            name="Gold glaze",
            price=Decimal("35.00"),
            stock=2,
        )
        self.client.force_login(seller)

        response = self.client.get(reverse("edit_listing", args=[item.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Gold glaze")

    def test_edit_listing_adds_multiple_images_without_replacing_existing_photo(self):
        seller, seller_profile = self.make_seller()
        item = self.make_item(seller_profile)
        item.image = self.make_image("original.png")
        item.save(update_fields=["image"])
        original_image_name = item.image.name
        self.client.force_login(seller)

        edit_page = self.client.get(reverse("edit_listing", args=[item.pk]))
        self.assertContains(edit_page, 'multiple')
        self.assertContains(edit_page, "Current cover photo")

        response = self.client.post(
            reverse("edit_listing", args=[item.pk]),
            {
                "name": item.name,
                "description": item.description,
                "price": item.price,
                "stock": str(item.stock),
                "vessel_type": item.vessel_type,
                "images": [
                    self.make_image("side.png"),
                    self.make_image("detail.png"),
                ],
            },
        )

        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        item.refresh_from_db()
        self.assertEqual(item.image.name, original_image_name)
        self.assertEqual(item.additional_images.count(), 2)

    def test_listing_rejects_more_than_six_images(self):
        seller, _ = self.make_seller()
        self.client.force_login(seller)
        response = self.client.post(
            reverse("create_listing"),
            {
                "name": "Too Many Photos",
                "description": "This listing should not be saved.",
                "price": "80.00",
                "stock": "1",
                "vessel_type": Pottery.VesselType.VASE,
                "images": [
                    self.make_image(f"vase-{index}.png")
                    for index in range(1, 8)
                ],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A listing can have at most 6 photos.")
        self.assertFalse(Pottery.objects.filter(name="Too Many Photos").exists())

    def test_edit_listing_cannot_exceed_six_images(self):
        seller, seller_profile = self.make_seller()
        item = self.make_item(seller_profile)
        item.image = self.make_image("existing.png")
        item.save(update_fields=["image"])
        for index in range(5):
            PotteryImage.objects.create(
                item=item,
                image=self.make_image(f"existing-{index}.png"),
            )
        self.client.force_login(seller)

        response = self.client.post(
            reverse("edit_listing", args=[item.pk]),
            {
                "name": item.name,
                "description": item.description,
                "price": item.price,
                "stock": str(item.stock),
                "vessel_type": item.vessel_type,
                "images": [self.make_image("seventh.png")],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A listing can have at most 6 photos.")
        self.assertEqual(item.additional_images.count(), 5)

    def test_checkout_cancel_expires_session_and_releases_piece(self):
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, stock=0, status=Pottery.Status.RESERVED)
        order = Order.objects.create(
            item=item,
            buyer=buyer_profile,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_postal_code="97201",
            stripe_checkout_session_id="cs_to_expire",
        )
        self.client.force_login(buyer)
        expire_session = Mock()
        client = SimpleNamespace(
            v1=SimpleNamespace(
                checkout=SimpleNamespace(sessions=SimpleNamespace(expire=expire_session))
            )
        )

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.get(reverse("cancel_checkout", args=[order.pk]))

        self.assertRedirects(response, reverse("item_detail", args=[item.pk]))
        expire_session.assert_called_once_with("cs_to_expire")
        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(item.status, Pottery.Status.AVAILABLE)
        self.assertEqual(item.stock, 1)

    def test_staff_order_screen_is_restricted_and_renders(self):
        staff, _ = self.make_user("marketstaff")
        staff.is_staff = True
        staff.save(update_fields=["is_staff"])
        self.client.force_login(staff)

        response = self.client.get(reverse("staff_orders"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "All orders")

        buyer, _ = self.make_buyer()
        self.client.force_login(buyer)
        self.assertEqual(self.client.get(reverse("staff_orders")).status_code, 403)

    @override_settings(STRIPE_SECRET_KEY="sk_test_example")
    def test_staff_refund_reverses_transfer_and_application_fee(self):
        staff, _ = self.make_user("refundstaff")
        staff.is_staff = True
        staff.save(update_fields=["is_staff"])
        seller, seller_profile = self.make_seller()
        buyer, buyer_profile = self.make_buyer()
        item = self.make_item(seller_profile, status=Pottery.Status.SOLD)
        order = Order.objects.create(
            item=item,
            buyer=buyer_profile,
            status=Order.Status.PAID,
            item_amount=Decimal("50.00"),
            platform_fee=Decimal("4.00"),
            seller_amount=Decimal("46.00"),
            shipping_address="12 Clay Street",
            shipping_city="Portland",
            shipping_postal_code="97201",
            stripe_payment_intent_id="pi_refund_test",
        )
        self.client.force_login(staff)
        create_refund = Mock()
        client = SimpleNamespace(
            v1=SimpleNamespace(refunds=SimpleNamespace(create=create_refund))
        )

        with patch("application.views._stripe_client", return_value=client):
            response = self.client.post(reverse("refund_order", args=[order.pk]))

        self.assertRedirects(response, reverse("staff_orders"))
        params = create_refund.call_args.args[0]
        self.assertTrue(params["reverse_transfer"])
        self.assertTrue(params["refund_application_fee"])