import logging
import secrets
import string
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlencode

import stripe
from django.conf import settings
from django.contrib import messages as flash
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Avg, Count, OuterRef, Q, Subquery, Sum
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST
from stripe import StripeClient

from .forms import (
    BuyerRegistrationForm,
    CheckoutQuantityForm,
    MessageForm,
    PotteryForm,
    ProfileForm,
    ReviewForm,
    SellerApplicationForm,
    StockForm,
)
from .models import (
    Message,
    Order,
    Pottery,
    PotteryVariant,
    Profile,
    Review,
    ReviewImage,
    SellerFollow,
    SellerFeePayment,
)

logger = logging.getLogger(__name__)
STRIPE_API_VERSION = "2026-11-18.endive"
SELLER_FEE = Decimal("20.00")
PLATFORM_FEE_RATE = Decimal("0.08")
User = get_user_model()


def _stripe_client():
    if not settings.STRIPE_SECRET_KEY:
        return None
    return StripeClient(
        settings.STRIPE_SECRET_KEY,
        stripe_version=STRIPE_API_VERSION,
        max_network_retries=2,
    )


def _profile_for(user):
    return Profile.objects.get_or_create(user=user)[0]


def _value(obj, key, default=None):
    if obj is None:
        return default
    try:
        return obj.get(key, default)
    except AttributeError:
        return getattr(obj, key, default)


def _nested(obj, *keys):
    for key in keys:
        obj = _value(obj, key)
    return obj


def _object_id(value):
    return _value(value, "id", value if isinstance(value, str) else "")


def _connect_error_message(error):
    response = getattr(error, "json_body", None)
    stripe_error = response.get("error", {}) if isinstance(response, dict) else {}
    code = stripe_error.get("code")
    param = stripe_error.get("param")
    known_errors = {
        "connect_identity_not_verified": (
            "Stripe requires the platform account to complete identity verification."
        ),
        "connect_profile_not_submitted": (
            "Complete the platform's Connect profile in Stripe before onboarding sellers."
        ),
        "platform_registration_required": (
            "Complete Connect platform registration in Stripe before onboarding sellers."
        ),
        "account_creation_losses_collector_unavailable": (
            "Stripe does not currently allow this platform to take responsibility for connected-account negative balances. "
            "Complete the platform's Connect setup and contact Stripe Support if the setting remains unavailable."
        ),
        "account_creation_liability_unacknowledged_and_identity_verification_incomplete": (
            "Complete the platform's identity verification and acknowledge its Connect loss-liability responsibilities in Stripe."
        ),
        "non_connect_platform_accounts_v2_access_blocked": (
            "Enable or complete Connect setup for this Stripe platform before onboarding sellers."
        ),
    }
    if code in known_errors:
        return f"{known_errors[code]} (Stripe error: {code})"
    if code:
        detail = f"Stripe error: {code}"
        if param:
            detail += f" ({param})"
        return f"Stripe could not start seller verification. {detail}. Check the Django terminal for details."
    return (
        "Stripe could not start seller verification because of an API or connection error. "
        "Check the Django terminal for details."
    )


def _amount_in_cents(amount):
    return int((Decimal(amount) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _refresh_transfer_status(profile):
    client = _stripe_client()
    if not client or not profile.stripe_account_id:
        return False
    try:
        account = client.v2.core.accounts.retrieve(
            profile.stripe_account_id,
            {"include": ["configuration.recipient"]},
        )
        status = _nested(
            account,
            "configuration",
            "recipient",
            "capabilities",
            "stripe_balance",
            "stripe_transfers",
            "status",
        )
        profile.stripe_transfers_active = status == "active"
        profile.save(update_fields=["stripe_transfers_active"])
    except stripe.StripeError:
        logger.exception("Unable to refresh seller transfer capability")
        profile.stripe_transfers_active = False
    return profile.stripe_transfers_active


def _sync_item_status(item):
    if item.variants.exists():
        item.stock = item.variants.aggregate(total=Sum("stock"))["total"] or 0
    if item.stock > 0:
        item.status = Pottery.Status.AVAILABLE
    elif item.orders.filter(status=Order.Status.PENDING).exists():
        item.status = Pottery.Status.RESERVED
    else:
        item.status = Pottery.Status.SOLD
    item.save(update_fields=["stock", "status", "updated_at"])


def _release_order_stock(order):
    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.status != Order.Status.PENDING:
            return False
        item = Pottery.objects.select_for_update().get(pk=locked_order.item_id)
        locked_order.status = Order.Status.CANCELLED
        locked_order.save(update_fields=["status"])
        if locked_order.variant_id:
            variant = PotteryVariant.objects.select_for_update().get(
                pk=locked_order.variant_id
            )
            variant.stock += locked_order.quantity
            variant.save(update_fields=["stock"])
        else:
            item.stock += locked_order.quantity
        _sync_item_status(item)
        order.status = locked_order.status
        return True


def _checkout_session_confirms_paid_order(order, session_id):
    if (
        order.is_demo
        or order.status != Order.Status.PENDING
        or not session_id
        or session_id != order.stripe_checkout_session_id
    ):
        return False
    client = _stripe_client()
    if not client:
        return False
    try:
        session = client.v1.checkout.sessions.retrieve(session_id)
    except stripe.StripeError:
        logger.exception("Unable to verify paid Checkout Session for review access")
        return False
    metadata = _value(session, "metadata", {})
    return (
        _value(session, "id") == order.stripe_checkout_session_id
        and _value(session, "payment_status") == "paid"
        and _value(metadata, "kind") == "item_order"
        and str(_value(metadata, "order_id")) == str(order.pk)
    )


def home(request):
    top_rated_items = (
        Pottery.objects.filter(reviews__isnull=False, is_removed=False)
        .select_related("seller__user")
        .prefetch_related("variants")
        .annotate(
            average_rating=Avg("reviews__rating"),
            review_count=Count("reviews"),
        )
        .order_by("-average_rating", "-review_count", "-created_at")[:20]
    )
    items = (
        Pottery.objects.filter(is_removed=False).select_related("seller__user")
        .prefetch_related("variants")
        .annotate(average_rating=Avg("reviews__rating"))
    )
    vessel_type = request.GET.get("vessel", "")
    search = request.GET.get("q", "").strip()
    if vessel_type in Pottery.VesselType.values:
        items = items.filter(vessel_type=vessel_type)
    if search:
        items = items.filter(Q(name__icontains=search) | Q(description__icontains=search))
    return render(
        request,
        "application/home.html",
        {
            "items": items,
            "top_rated_items": top_rated_items,
            "vessel_types": Pottery.VesselType.choices,
            "selected_vessel": vessel_type,
            "search_query": search,
        },
    )


def register(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = BuyerRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        flash.success(request, "Your buyer profile is ready. Welcome in.")
        return redirect("home")
    return render(request, "registration/register.html", {"form": form})


@login_required
def edit_profile(request):
    profile = _profile_for(request.user)
    form = ProfileForm(request.POST or None, request.FILES or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        profile = form.save()
        flash.success(request, "Your profile has been updated.")
        return redirect("public_profile", username=profile.user.get_username())
    return render(
        request,
        "application/form_page.html",
        {
            "form": form,
            "page_title": "Edit your profile",
            "page_intro": "Update your photo, studio notes, and delivery address.",
            "submit_label": "Save profile",
        },
    )


def public_profile(request, username):
    user = get_object_or_404(User, username=username)
    profile = _profile_for(user)
    items = (
        profile.items.filter(is_removed=False).select_related("seller__user")
        .prefetch_related("variants")
        .annotate(average_rating=Avg("reviews__rating"))
    )
    reviews = Review.objects.filter(item__seller=profile).select_related(
        "item", "buyer__user"
    )
    is_following = (
        request.user.is_authenticated
        and profile.followers.filter(follower__user=request.user).exists()
    )
    return render(
        request,
        "application/profile.html",
        {
            "profile": profile,
            "items": items,
            "reviews": reviews,
            "follower_count": profile.followers.count(),
            "is_following": is_following,
        },
    )


@login_required
@require_POST
def toggle_seller_follow(request, username):
    seller = get_object_or_404(Profile, user__username=username, is_seller=True)
    follower = _profile_for(request.user)
    if seller.pk == follower.pk:
        flash.error(request, "You cannot follow your own studio.")
    else:
        follow, created = SellerFollow.objects.get_or_create(
            follower=follower,
            seller=seller,
        )
        if not created:
            follow.delete()
            flash.success(request, f"You unfollowed {seller}.")
        else:
            flash.success(request, f"You are now following {seller}.")

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        is_following = seller.followers.filter(follower=follower).exists()
        return JsonResponse({
            "is_following": is_following,
            "follower_count": seller.followers.count(),
        })

    next_url = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect("public_profile", username=username)


def commission_directory(request):
    sellers = (
        Profile.objects.filter(
            is_seller=True,
            seller_fee_paid=True,
            commissions_open=True,
        )
        .select_related("user")
        .order_by("store_name", "user__username")
    )
    return render(request, "application/commissions.html", {"sellers": sellers})


@login_required
def apply_as_seller(request):
    profile = _profile_for(request.user)
    if profile.seller_fee_paid:
        return redirect("seller_dashboard")
    form = SellerApplicationForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        profile = form.save(commit=False)
        profile.is_seller = True
        profile.save()
        client = _stripe_client()
        if not client:
            return render(
                request,
                "application/form_page.html",
                {
                    "form": form,
                    "page_title": "Open your pottery studio",
                    "page_eyebrow": "Become a seller",
                    "page_intro": "Share your work, meet collectors, and make room for commissions.",
                    "submit_label": "Continue to secure payment",
                    "seller_fee": True,
                    "payment_error": "Seller activation payments are not configured yet.",
                },
                status=503,
            )
        pending_activations = profile.activation_payments.filter(
            status=SellerFeePayment.Status.PENDING,
        )
        for pending_activation in pending_activations:
            if not pending_activation.stripe_checkout_session_id:
                flash.info(request, "Your seller activation checkout is still being prepared.")
                return redirect("seller_dashboard")
            try:
                session = client.v1.checkout.sessions.retrieve(
                    pending_activation.stripe_checkout_session_id
                )
            except stripe.StripeError:
                logger.exception("Unable to retrieve pending seller activation Checkout Session")
                flash.error(request, "Unable to check your existing activation payment. Please try again.")
                return redirect("seller_dashboard")
            if _value(session, "status") == "open":
                return redirect(_value(session, "url"))
            if (
                _value(session, "status") == "complete"
                and _value(session, "payment_status") == "paid"
            ):
                if not _complete_checkout_session(session):
                    flash.warning(
                        request,
                        "Your activation is paid, but we couldn't close another pending checkout. Please contact support before trying another payment.",
                    )
                return redirect("seller_dashboard")
            if _value(session, "status") == "expired":
                pending_activation.status = SellerFeePayment.Status.FAILED
                pending_activation.save(update_fields=["status"])
            else:
                flash.info(
                    request,
                    "Your existing activation payment is still processing. Please wait for confirmation before trying again.",
                )
                return redirect("seller_dashboard")
        activation = SellerFeePayment.objects.create(seller=profile, amount=SELLER_FEE)
        try:
            session = client.v1.checkout.sessions.create(
                {
                    "mode": "payment",
                    "customer_email": request.user.email,
                    "client_reference_id": str(profile.pk),
                    "success_url": request.build_absolute_uri(
                        reverse("seller_dashboard")
                        + "?activation=complete&session_id={CHECKOUT_SESSION_ID}"
                    ),
                    "cancel_url": request.build_absolute_uri(reverse("seller_apply")),
                    "line_items": [
                        {
                            "price_data": {
                                "currency": "usd",
                                "product_data": {"name": "Pottery seller account activation"},
                                "unit_amount": _amount_in_cents(SELLER_FEE),
                            },
                            "quantity": 1,
                        }
                    ],
                    "metadata": {
                        "kind": "seller_activation",
                        "activation_id": str(activation.pk),
                        "profile_id": str(profile.pk),
                    },
                    "integration_identifier": "pottery_seller_activation_" + "".join(
                        secrets.choice(string.ascii_lowercase) for _ in range(8)
                    ),
                },
                {"idempotency_key": f"seller-activation-{activation.pk}"},
            )
            activation.stripe_checkout_session_id = session.id
            activation.save(update_fields=["stripe_checkout_session_id"])
            return redirect(session.url)
        except stripe.StripeError:
            activation.status = SellerFeePayment.Status.FAILED
            activation.save(update_fields=["status"])
            logger.exception("Unable to create seller activation Checkout Session")
            return render(
                request,
                "application/form_page.html",
                {
                    "form": form,
                    "page_title": "Open your pottery studio",
                    "page_eyebrow": "Become a seller",
                    "page_intro": "Share your work, meet collectors, and make room for commissions.",
                    "submit_label": "Continue to secure payment",
                    "seller_fee": True,
                    "payment_error": "Unable to start secure checkout. Please try again.",
                },
                status=502,
            )
    return render(
        request,
        "application/form_page.html",
        {
            "form": form,
            "page_title": "Open your pottery studio",
            "page_eyebrow": "Become a seller",
            "page_intro": "Share your work, meet collectors, and make room for commissions.",
            "submit_label": "Continue to secure payment",
            "seller_fee": True,
        },
    )


@login_required
def seller_dashboard(request):
    profile = _profile_for(request.user)
    activation_cleanup_attempted = False
    if profile.stripe_account_id:
        _refresh_transfer_status(profile)
    if not profile.seller_fee_paid:
        client = _stripe_client()
        if client:
            for pending_activation in profile.activation_payments.filter(
                status__in=[
                    SellerFeePayment.Status.PENDING,
                    SellerFeePayment.Status.FAILED,
                ],
            ).exclude(stripe_checkout_session_id="").exclude(
                stripe_checkout_session_id__isnull=True,
            ):
                try:
                    session = client.v1.checkout.sessions.retrieve(
                        pending_activation.stripe_checkout_session_id
                    )
                except stripe.StripeError:
                    logger.exception(
                        "Unable to reconcile pending seller activation Checkout Session"
                    )
                    continue
                metadata = _value(session, "metadata", {})
                if (
                    _value(session, "status") == "complete"
                    and _value(session, "payment_status") == "paid"
                    and _value(metadata, "kind") == "seller_activation"
                    and str(_value(metadata, "activation_id")) == str(pending_activation.pk)
                    and str(_value(metadata, "profile_id")) == str(profile.pk)
                ):
                    activation_cleanup_attempted = True
                    if not _complete_checkout_session(session):
                        flash.warning(
                            request,
                            "Your activation is paid, but we couldn't close another pending checkout. Please contact support before trying another payment.",
                        )
                    profile.refresh_from_db()
                    break
                if _value(session, "status") == "expired":
                    pending_activation.status = SellerFeePayment.Status.FAILED
                    pending_activation.save(update_fields=["status"])
    if request.GET.get("activation") == "complete":
        session_id = request.GET.get("session_id")
        client = _stripe_client()
        if session_id and client:
            activation = profile.activation_payments.filter(
                stripe_checkout_session_id=session_id,
            ).first()
            if activation:
                try:
                    session = client.v1.checkout.sessions.retrieve(session_id)
                except stripe.StripeError:
                    logger.exception("Unable to verify seller activation after Checkout return")
                    flash.error(
                        request,
                        "We couldn't verify your activation yet. Your payment is safe; please refresh in a moment.",
                    )
                else:
                    metadata = _value(session, "metadata", {})
                    if (
                        _value(metadata, "kind") == "seller_activation"
                        and str(_value(metadata, "activation_id")) == str(activation.pk)
                        and str(_value(metadata, "profile_id")) == str(profile.pk)
                    ):
                        activation_cleanup_attempted = True
                        if not _complete_checkout_session(session):
                            flash.warning(
                                request,
                                "Your activation is paid, but we couldn't close another pending checkout. Please contact support before trying another payment.",
                            )
                    else:
                        logger.warning("Checkout return did not match the seller activation")
                        flash.error(request, "We couldn't match that checkout to your seller activation.")
    items = profile.items.filter(is_removed=False).prefetch_related("variants")
    orders = Order.objects.filter(item__seller=profile).select_related(
        "item", "buyer__user"
    )
    activation = (
        profile.activation_payments.filter(status=SellerFeePayment.Status.PAID).first()
        or profile.activation_payments.filter(status=SellerFeePayment.Status.PENDING).first()
        or profile.activation_payments.first()
    )
    if (
        activation
        and activation.status == SellerFeePayment.Status.PAID
        and not activation_cleanup_attempted
    ):
        if not _close_duplicate_seller_activations(activation):
            flash.warning(
                request,
                "Your activation is paid, but we couldn't close another pending checkout. Please contact support before trying another payment.",
            )
        if not profile.seller_fee_paid or not profile.is_seller:
            profile.is_seller = True
            profile.seller_fee_paid = True
            profile.save(update_fields=["is_seller", "seller_fee_paid"])
    return render(
        request,
        "application/seller_dashboard.html",
        {
            "profile": profile,
            "items": items,
            "orders": orders,
            "activation": activation,
        },
    )


@login_required
def connect_onboarding(request):
    profile = _profile_for(request.user)
    if not profile.is_seller or not profile.seller_fee_paid:
        flash.info(request, "Complete seller activation before connecting payouts.")
        return redirect("seller_apply")
    client = _stripe_client()
    if not client:
        flash.error(request, "Seller payout onboarding is not configured yet.")
        return redirect("seller_dashboard")
    try:
        if not profile.stripe_account_id:
            account = client.v2.core.accounts.create(
                {
                    "contact_email": request.user.email,
                    "display_name": profile.store_name or request.user.username,
                    "dashboard": "express",
                    "identity": {"country": "us", "entity_type": "individual"},
                    "configuration": {
                        "recipient": {
                            "capabilities": {
                                "stripe_balance": {
                                    "stripe_transfers": {"requested": True}
                                }
                            }
                        }
                    },
                    "defaults": {
                        "currency": "usd",
                        "responsibilities": {
                            "fees_collector": "application",
                            "losses_collector": "application",
                        },
                    },
                },
                {"idempotency_key": f"seller-connect-account-{profile.pk}"},
            )
            profile.stripe_account_id = account.id
            profile.save(update_fields=["stripe_account_id"])
        link = client.v2.core.account_links.create(
            {
                "account": profile.stripe_account_id,
                "use_case": {
                    "type": "account_onboarding",
                    "account_onboarding": {
                        "return_url": request.build_absolute_uri(
                            reverse("connect_return")
                        ),
                        "refresh_url": request.build_absolute_uri(
                            reverse("connect_onboarding")
                        ),
                    },
                },
            }
        )
        return redirect(link.url)
    except stripe.StripeError as exc:
        response = getattr(exc, "json_body", None)
        stripe_error = response.get("error", {}) if isinstance(response, dict) else {}
        logger.exception(
            "Unable to create Connect onboarding link (Stripe code: %s, parameter: %s)",
            stripe_error.get("code"),
            getattr(exc, "param", None),
        )
        flash.error(request, _connect_error_message(exc))
        return redirect("seller_dashboard")


@login_required
def connect_return(request):
    profile = _profile_for(request.user)
    if profile.stripe_account_id:
        _refresh_transfer_status(profile)
    flash.info(request, "Stripe onboarding status refreshed.")
    return redirect("seller_dashboard")


@login_required
def create_listing(request):
    profile = _profile_for(request.user)
    if not profile.can_list_items:
        flash.warning(request, "Finish seller activation and payout verification before listing pottery.")
        return redirect("seller_dashboard" if profile.is_seller else "seller_apply")
    form = PotteryForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.seller = profile
        item.save()
        form.save_m2m()
        form.save_variants(item)
        _sync_item_status(item)
        form.save_images(item)
        follower_message = form.cleaned_data["follower_message"].strip()
        announcement = (
            f"{follower_message}\n\n"
            if follower_message
            else "I just added a new item to my studio.\n\n"
        )
        announcement += f"Take a look at {item.name}."
        followers = SellerFollow.objects.filter(seller=profile).select_related(
            "follower",
        )
        Message.objects.bulk_create(
            [
                Message(
                    sender=profile,
                    recipient=follow.follower,
                    related_item=item,
                    body=announcement[:4000],
                )
                for follow in followers
            ]
        )
        flash.success(request, "Your pottery is now listed in the marketplace.")
        return redirect("item_detail", item_id=item.pk)
    return render(
        request,
        "application/form_page.html",
        {
            "form": form,
            "page_title": "Add a handmade piece",
            "page_eyebrow": "New listing",
            "page_intro": "A clear photo and a few thoughtful details help the right person find your work.",
            "submit_label": "Publish listing",
        },
    )


@login_required
def edit_listing(request, item_id):
    profile = _profile_for(request.user)
    item = get_object_or_404(Pottery, pk=item_id, seller=profile)
    if item.status != Pottery.Status.AVAILABLE:
        flash.warning(request, "Reserved or sold listings cannot be edited.")
        return redirect("item_detail", item_id=item.pk)
    form = PotteryForm(request.POST or None, request.FILES or None, instance=item)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            item = form.save()
            form.save_variants(item)
            _sync_item_status(item)
        form.save_images(item)
        flash.success(request, "Your listing has been updated.")
        return redirect("item_detail", item_id=item.pk)
    return render(
        request,
        "application/form_page.html",
        {
            "form": form,
            "item": item,
            "page_title": "Edit your listing",
            "page_eyebrow": "Your studio",
            "page_intro": "Refresh the details for this piece.",
            "submit_label": "Save listing",
        },
    )


@login_required
def adjust_listing_stock(request, item_id):
    profile = _profile_for(request.user)
    item = get_object_or_404(Pottery, pk=item_id, seller=profile)
    form = StockForm(
        request.POST or None,
        initial={"stock": item.stock},
        item=item,
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            item = Pottery.objects.select_for_update().get(pk=item.pk, seller=profile)
            variants = list(item.variants.select_for_update())
            if variants:
                for variant in variants:
                    variant.stock = form.cleaned_data[f"variant_stock_{variant.pk}"]
                    variant.save(update_fields=["stock"])
            else:
                item.stock = form.cleaned_data["stock"]
            _sync_item_status(item)
        flash.success(request, f"Available stock for {item.name} has been updated.")
        return redirect("seller_dashboard")
    return render(
        request,
        "application/form_page.html",
        {
            "form": form,
            "item": item,
            "page_title": f"Update stock: {item.name}",
            "page_eyebrow": "Inventory",
            "page_intro": (
                "Adjust the quantity available to new buyers. Units already held "
                "in pending checkouts remain reserved."
            ),
            "submit_label": "Save stock",
        },
    )


@login_required
@require_POST
def delete_listing(request, item_id):
    profile = _profile_for(request.user)
    item = get_object_or_404(Pottery, pk=item_id, seller=profile)
    if item.orders.exists() and item.stock > 0:
        flash.error(request, "In-stock listings with order history cannot be removed.")
    elif item.orders.exists() and item.stock == 0:
        item.is_removed = True
        item.status = Pottery.Status.SOLD
        item.save(update_fields=["is_removed", "status", "updated_at"])
        flash.success(request, "The listing has been removed.")
    else:
        item.delete()
        flash.success(request, "The listing has been removed.")
    return redirect(f'{reverse("seller_dashboard")}#listings')


def item_detail(request, item_id):
    item = get_object_or_404(
        Pottery.objects.filter(is_removed=False).select_related("seller__user")
        .prefetch_related("tags", "additional_images", "variants")
        .annotate(average_rating=Avg("reviews__rating")),
        pk=item_id,
    )
    reviews = item.reviews.select_related("buyer__user").prefetch_related("photos")
    seller_items = (
        Pottery.objects.filter(seller=item.seller, is_removed=False)
        .exclude(pk=item.pk)
        .select_related("seller__user")
        .prefetch_related("variants")
        .annotate(average_rating=Avg("reviews__rating"))
    )
    gallery_images = []
    if item.image:
        gallery_images.append(
            {"url": item.image.url, "alt": f"{item.name} handmade by {item.seller}"}
        )
    for photo in item.additional_images.all():
        gallery_images.append(
            {
                "url": photo.image.url,
                "alt": f"{item.name} handmade by {item.seller}, photo {len(gallery_images) + 1}",
            }
        )
    can_review = False
    review_form = ReviewForm()
    checkout_review_pending = False
    review_checkout_session_id = (
        request.POST.get("checkout_session_id")
        or request.GET.get("checkout_session_id")
        or ""
    )
    if request.user.is_authenticated:
        profile = _profile_for(request.user)
        existing_review = Review.objects.filter(item=item, buyer=profile).first()
        paid_order_exists = Order.objects.filter(
            item=item,
            buyer=profile,
            status=Order.Status.PAID,
        ).exists()
        pending_order = None
        if review_checkout_session_id:
            pending_order = Order.objects.filter(
                item=item,
                buyer=profile,
                status=Order.Status.PENDING,
                is_demo=False,
                stripe_checkout_session_id=review_checkout_session_id,
            ).first()
        checkout_review_pending = pending_order is not None
        checkout_confirms_paid = bool(
            pending_order
            and _checkout_session_confirms_paid_order(
                pending_order,
                review_checkout_session_id,
            )
        )
        can_review = profile != item.seller and (
            paid_order_exists or checkout_confirms_paid
        )
        review_form = ReviewForm(
            instance=existing_review,
            existing_image_count=existing_review.photos.count()
            if existing_review
            else 0,
        )
        if request.method == "POST" and can_review:
            review_form = ReviewForm(
                request.POST,
                request.FILES,
                instance=existing_review,
                existing_image_count=existing_review.photos.count()
                if existing_review
                else 0,
            )
            if review_form.is_valid():
                review = existing_review or Review(item=item, buyer=profile)
                review.rating = review_form.cleaned_data["rating"]
                review.body = review_form.cleaned_data["body"]
                review.save()
                for image in review_form.cleaned_data["images"]:
                    ReviewImage.objects.create(review=review, image=image)
                flash.success(request, "Your review has been saved.")
                return redirect(f"{reverse('item_detail', args=[item.pk])}#reviews")
        elif request.method == "POST":
            flash.error(request, "A completed purchase is required to review this item.")
    return render(
        request,
        "application/item_detail.html",
        {
            "item": item,
            "reviews": reviews,
            "can_review": can_review,
            "review_form": review_form,
            "checkout_review_pending": checkout_review_pending,
            "review_checkout_session_id": review_checkout_session_id,
            "seller_items": seller_items,
            "is_following_seller": (
                request.user.is_authenticated
                and item.seller.followers.filter(follower__user=request.user).exists()
            ),
            "average_rating": item.average_rating,
            "gallery_images": gallery_images,
            "demo_checkout_enabled": settings.ENABLE_DEMO_CHECKOUT,
            "quantity_form": CheckoutQuantityForm(max_quantity=item.stock, item=item),
        },
    )


@login_required
@require_POST
def start_checkout(request, item_id):
    buyer = _profile_for(request.user)
    if not buyer.shipping_address or not buyer.shipping_city or not buyer.shipping_postal_code:
        flash.info(request, "Add your shipping address to your profile before checkout.")
        return redirect("edit_profile")
    item = get_object_or_404(Pottery.objects.filter(is_removed=False).select_related("seller__user"), pk=item_id)
    if item.seller_id == buyer.pk:
        flash.error(request, "You cannot purchase your own listing.")
        return redirect("item_detail", item_id=item.pk)
    quantity_form = CheckoutQuantityForm(
        request.POST,
        max_quantity=item.stock,
        item=item,
    )
    if not quantity_form.is_valid():
        if "quantity" in quantity_form.errors:
            flash.error(request, "Choose a whole number between 1 and the available stock.")
        else:
            flash.error(request, "Enter a valid quantity.")
        return redirect("item_detail", item_id=item.pk)
    quantity = quantity_form.cleaned_data["quantity"]
    selected_variant = quantity_form.cleaned_data.get("variant")
    demo_checkout = settings.ENABLE_DEMO_CHECKOUT and not _refresh_transfer_status(item.seller)
    if not demo_checkout and not item.seller.stripe_transfers_active:
        flash.error(request, "This seller is not yet ready to receive payments.")
        return redirect("item_detail", item_id=item.pk)
    client = None if demo_checkout else _stripe_client()
    if not demo_checkout and not client:
        flash.error(request, "Payments are not configured yet.")
        return redirect("item_detail", item_id=item.pk)

    try:
        with transaction.atomic():
            item = Pottery.objects.select_for_update().get(pk=item_id)
            variant = None
            if selected_variant:
                variant = PotteryVariant.objects.select_for_update().get(
                    pk=selected_variant.pk,
                    item=item,
                )
                available_stock = variant.stock
                unit_price = (
                    variant.price if variant.price is not None else item.price
                )
            else:
                available_stock = item.stock
                unit_price = item.price
            if (
                item.status != Pottery.Status.AVAILABLE
                or available_stock < quantity
                or item.stock < quantity
            ):
                flash.warning(
                    request,
                    f"Only {available_stock} unit{'s' if available_stock != 1 else ''} "
                    "currently available for that choice.",
                )
                return redirect("item_detail", item_id=item.pk)
            unit_amount_cents = _amount_in_cents(unit_price)
            amount_cents = unit_amount_cents * quantity
            fee_cents = int(
                (Decimal(amount_cents) * PLATFORM_FEE_RATE).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            )
            fee_amount = Decimal(fee_cents) / 100
            order = Order.objects.create(
                item=item,
                variant=variant,
                variant_name=variant.name if variant else "",
                buyer=buyer,
                quantity=quantity,
                item_amount=unit_price * quantity,
                platform_fee=fee_amount,
                seller_amount=unit_price * quantity - fee_amount,
                shipping_address=buyer.shipping_address,
                shipping_city=buyer.shipping_city,
                shipping_state=buyer.shipping_state,
                shipping_postal_code=buyer.shipping_postal_code,
                shipping_country=buyer.shipping_country,
                is_demo=demo_checkout,
            )
            if variant:
                variant.stock -= quantity
                variant.save(update_fields=["stock"])
            else:
                item.stock -= quantity
            _sync_item_status(item)
    except (Pottery.DoesNotExist, PotteryVariant.DoesNotExist):
        flash.error(request, "This listing is no longer available.")
        return redirect("home")

    if demo_checkout:
        return redirect("demo_checkout", order_id=order.pk)

    try:
        session = client.v1.checkout.sessions.create(
            {
                "mode": "payment",
                "customer_email": request.user.email,
                "client_reference_id": str(order.pk),
                "success_url": request.build_absolute_uri(
                    reverse("order_complete", args=[order.pk])
                    + "?session_id={CHECKOUT_SESSION_ID}"
                ),
                "cancel_url": request.build_absolute_uri(
                    reverse("cancel_checkout", args=[order.pk])
                ),
                "shipping_address_collection": {
                    "allowed_countries": [buyer.shipping_country.upper()]
                },
                "line_items": [
                    {
                        "price_data": {
                            "currency": "usd",
                            "product_data": {
                                "name": (
                                    f"{item.name} — {variant.name}"
                                    if variant
                                    else item.name
                                ),
                                "description": item.description[:500],
                            },
                            "unit_amount": unit_amount_cents,
                        },
                        "quantity": quantity,
                    }
                ],
                "payment_intent_data": {
                    "application_fee_amount": fee_cents,
                    "transfer_data": {"destination": item.seller.stripe_account_id},
                    "metadata": {"order_id": str(order.pk)},
                },
                "metadata": {"kind": "item_order", "order_id": str(order.pk)},
                "integration_identifier": "pottery_item_checkout_" + "".join(
                    secrets.choice(string.ascii_lowercase) for _ in range(8)
                ),
            },
            {"idempotency_key": f"marketplace-order-{order.pk}"},
        )
        order.stripe_checkout_session_id = session.id
        order.save(update_fields=["stripe_checkout_session_id"])
        return redirect(session.url)
    except stripe.StripeError:
        logger.exception("Unable to create item Checkout Session")
        _release_order_stock(order)
        flash.error(request, "Secure checkout could not start. Please try again.")
        return redirect("item_detail", item_id=item.pk)


@login_required
@require_http_methods(["GET", "POST"])
def demo_checkout(request, order_id):
    order = get_object_or_404(
        Order.objects.select_related("item", "item__seller", "buyer"),
        pk=order_id,
        buyer__user=request.user,
        is_demo=True,
    )
    if order.status == Order.Status.PAID:
        return redirect("order_complete", order_id=order.pk)
    if order.status != Order.Status.PENDING:
        flash.warning(request, "This demo checkout is no longer active.")
        return redirect("item_detail", item_id=order.item_id)

    if request.method == "POST":
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order.pk)
            item = Pottery.objects.select_for_update().get(pk=order.item_id)
            if order.status == Order.Status.PAID:
                return redirect("order_complete", order_id=order.pk)
            if (
                order.status != Order.Status.PENDING
                or item.status not in (Pottery.Status.RESERVED, Pottery.Status.AVAILABLE)
            ):
                flash.warning(request, "This demo checkout is no longer active.")
                return redirect("item_detail", item_id=item.pk)
            order.status = Order.Status.PAID
            order.paid_at = timezone.now()
            order.save(update_fields=["status", "paid_at"])
            _sync_item_status(item)
        return redirect("order_complete", order_id=order.pk)

    return render(request, "application/demo_checkout.html", {"order": order})


@login_required
def order_complete(request, order_id):
    order = get_object_or_404(
        Order.objects.select_related("item", "item__seller", "buyer"),
        pk=order_id,
        buyer__user=request.user,
    )
    review_url = ""
    if order.status == Order.Status.PAID:
        review_url = f"{reverse('item_detail', args=[order.item_id])}#reviews"
    else:
        session_id = request.GET.get("session_id", "")
        if _checkout_session_confirms_paid_order(order, session_id):
            query = urlencode({"checkout_session_id": session_id})
            review_url = (
                f"{reverse('item_detail', args=[order.item_id])}?{query}#reviews"
            )
    return render(
        request,
        "application/order_complete.html",
        {"order": order, "review_url": review_url},
    )


@login_required
def my_orders(request):
    profile = _profile_for(request.user)
    orders = Order.objects.filter(buyer=profile).select_related("item", "item__seller")
    return render(request, "application/my_orders.html", {"orders": orders})


@login_required
def message_inbox(request):
    profile = _profile_for(request.user)
    latest_message = Message.objects.filter(
        Q(sender=OuterRef("pk"), recipient=profile)
        | Q(sender=profile, recipient=OuterRef("pk"))
    ).order_by("-created_at")
    partners = Profile.objects.filter(
        Q(sent_messages__recipient=profile) | Q(received_messages__sender=profile)
    ).exclude(pk=profile.pk).distinct().select_related("user").annotate(
        latest_message_body=Subquery(latest_message.values("body")[:1]),
        unread_message_count=Count(
            "sent_messages",
            filter=Q(
                sent_messages__recipient=profile,
                sent_messages__read_at__isnull=True,
            ),
            distinct=True,
        ),
    )
    return render(request, "application/message_inbox.html", {"partners": partners})


@login_required
def message_thread(request, username):
    sender = _profile_for(request.user)
    recipient_user = get_object_or_404(User, username=username)
    recipient = _profile_for(recipient_user)
    if sender.pk == recipient.pk:
        return redirect("message_inbox")
    thread = Message.objects.filter(
        Q(sender=sender, recipient=recipient)
        | Q(sender=recipient, recipient=sender)
    ).select_related("sender__user", "recipient__user", "related_item")
    if request.method == "POST":
        form = MessageForm(request.POST)
        if form.is_valid():
            message = form.save(commit=False)
            message.sender = sender
            message.recipient = recipient
            message.save()
            return redirect("message_thread", username=username)
    else:
        form = MessageForm()
    Message.objects.filter(sender=recipient, recipient=sender, read_at__isnull=True).update(
        read_at=timezone.now()
    )
    return render(
        request,
        "application/message_thread.html",
        {"recipient": recipient, "thread": thread, "form": form},
    )


def _close_duplicate_seller_activations(activation):
    pending = activation.seller.activation_payments.filter(
        status=SellerFeePayment.Status.PENDING,
    ).exclude(pk=activation.pk)
    if not pending.exists():
        return True
    client = _stripe_client()
    if not client:
        logger.error(
            "Cannot close duplicate pending seller activations for profile %s: Stripe is not configured",
            activation.seller_id,
        )
        return False
    succeeded = True
    for duplicate in pending:
        if not duplicate.stripe_checkout_session_id:
            duplicate.status = SellerFeePayment.Status.FAILED
            duplicate.save(update_fields=["status"])
            continue
        try:
            session = client.v1.checkout.sessions.retrieve(
                duplicate.stripe_checkout_session_id
            )
            status = _value(session, "status")
            if status == "open":
                client.v1.checkout.sessions.expire(
                    duplicate.stripe_checkout_session_id
                )
                duplicate.status = SellerFeePayment.Status.FAILED
                duplicate.save(update_fields=["status"])
            elif status == "expired":
                duplicate.status = SellerFeePayment.Status.FAILED
                duplicate.save(update_fields=["status"])
            elif (
                status == "complete"
                and _value(session, "payment_status") == "paid"
            ):
                duplicate.status = SellerFeePayment.Status.PAID
                duplicate.stripe_payment_intent_id = _object_id(
                    _value(session, "payment_intent")
                )
                duplicate.paid_at = timezone.now()
                duplicate.save(
                    update_fields=[
                        "status",
                        "stripe_payment_intent_id",
                        "paid_at",
                    ]
                )
                logger.error(
                    "Duplicate seller activation payment detected for profile %s; review and refund the extra charge in Stripe",
                    activation.seller_id,
                )
        except stripe.StripeError:
            logger.exception(
                "Unable to close duplicate seller activation %s",
                duplicate.pk,
            )
            succeeded = False
    return succeeded


def _complete_checkout_session(session):
    if _value(session, "payment_status") != "paid":
        return True
    metadata = _value(session, "metadata", {})
    kind = _value(metadata, "kind")
    if kind == "seller_activation":
        activation = SellerFeePayment.objects.filter(
            pk=_value(metadata, "activation_id")
        ).select_related("seller").first()
        if activation:
            if activation.status != SellerFeePayment.Status.PAID:
                activation.status = SellerFeePayment.Status.PAID
                activation.stripe_checkout_session_id = _value(session, "id", "")
                activation.stripe_payment_intent_id = _object_id(
                    _value(session, "payment_intent")
                )
                activation.paid_at = timezone.now()
                activation.save()
            activation.seller.is_seller = True
            activation.seller.seller_fee_paid = True
            activation.seller.save(update_fields=["is_seller", "seller_fee_paid"])
            return _close_duplicate_seller_activations(activation)
        return True
    order = Order.objects.filter(pk=_value(metadata, "order_id")).first()
    if not order or order.status == Order.Status.PAID:
        return True
    shipping = _value(session, "shipping_details") or _nested(
        session, "collected_information", "shipping_details"
    )
    address = _value(shipping, "address")
    if address:
        lines = [_value(address, "line1", ""), _value(address, "line2", "")]
        order.shipping_address = ", ".join(line for line in lines if line)
        order.shipping_city = _value(address, "city", order.shipping_city) or order.shipping_city
        order.shipping_state = _value(address, "state", order.shipping_state) or order.shipping_state
        order.shipping_postal_code = _value(
            address, "postal_code", order.shipping_postal_code
        ) or order.shipping_postal_code
        order.shipping_country = _value(
            address, "country", order.shipping_country
        ) or order.shipping_country
    order.status = Order.Status.PAID
    order.stripe_checkout_session_id = _value(session, "id", "")
    order.stripe_payment_intent_id = _object_id(_value(session, "payment_intent"))
    order.paid_at = timezone.now()
    order.save()
    item = Pottery.objects.get(pk=order.item_id)
    _sync_item_status(item)
    return True


def _cancel_checkout_session(session):
    metadata = _value(session, "metadata", {})
    if _value(metadata, "kind") == "seller_activation":
        SellerFeePayment.objects.filter(
            pk=_value(metadata, "activation_id"),
            status=SellerFeePayment.Status.PENDING,
        ).update(status=SellerFeePayment.Status.FAILED)
        return
    order = Order.objects.filter(pk=_value(metadata, "order_id")).first()
    if order and order.status == Order.Status.PENDING:
        _release_order_stock(order)


def _save_charge_transfer(charge):
    payment_intent_id = _object_id(_value(charge, "payment_intent"))
    transfer_id = _object_id(_value(charge, "transfer"))
    if payment_intent_id and transfer_id:
        Order.objects.filter(stripe_payment_intent_id=payment_intent_id).update(
            stripe_transfer_id=transfer_id
        )


def _reverse_disputed_transfer(dispute, client):
    charge_id = _object_id(_value(dispute, "charge"))
    if not charge_id:
        return
    charge = client.v1.charges.retrieve(charge_id)
    payment_intent_id = _object_id(_value(charge, "payment_intent"))
    order = Order.objects.filter(stripe_payment_intent_id=payment_intent_id).first()
    transfer_id = _object_id(_value(charge, "transfer"))
    if order and transfer_id:
        order.stripe_transfer_id = transfer_id
        order.save(update_fields=["stripe_transfer_id"])
    if not transfer_id:
        logger.error("No destination transfer found for disputed charge %s", charge_id)
        return
    dispute_id = _object_id(dispute)
    client.v1.transfers.reversals.create(
        transfer_id,
        {"description": f"Recovery for dispute {dispute_id}"},
        {"idempotency_key": f"dispute-transfer-reversal-{dispute_id}"},
    )


@csrf_exempt
@require_POST
def stripe_webhook(request):
    if not settings.STRIPE_WEBHOOK_SECRET:
        return JsonResponse({"error": "Stripe webhooks are not configured."}, status=503)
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

    event_type = _value(event, "type")
    event_object = _value(_value(event, "data"), "object")
    if event_type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
        if not _complete_checkout_session(event_object):
            return JsonResponse(
                {"error": "Unable to close duplicate seller activation checkouts."},
                status=500,
            )
    elif event_type in {"checkout.session.expired", "checkout.session.async_payment_failed"}:
        _cancel_checkout_session(event_object)
    elif event_type == "charge.succeeded":
        _save_charge_transfer(event_object)
    elif event_type == "charge.refunded":
        payment_intent_id = _object_id(_value(event_object, "payment_intent"))
        Order.objects.filter(stripe_payment_intent_id=payment_intent_id).update(
            status=Order.Status.REFUNDED
        )
    elif event_type == "charge.dispute.created":
        client = _stripe_client()
        if client:
            try:
                _reverse_disputed_transfer(event_object, client)
            except stripe.StripeError:
                logger.exception("Unable to reverse the seller transfer for a dispute")
                return JsonResponse({"error": "Dispute recovery failed."}, status=500)
    return JsonResponse({"received": True})


@login_required
@require_POST
def refund_order(request, order_id):
    if not request.user.is_staff:
        return HttpResponseForbidden("Only marketplace staff can issue refunds.")
    order = get_object_or_404(Order, pk=order_id, status=Order.Status.PAID)
    if order.is_demo:
        flash.error(request, "Demo purchases do not have a Stripe payment to refund.")
        return redirect("staff_orders")
    client = _stripe_client()
    if not client or not order.stripe_payment_intent_id:
        flash.error(request, "The payment cannot be refunded until Stripe is configured.")
        return redirect("seller_dashboard")
    try:
        client.v1.refunds.create(
            {
                "payment_intent": order.stripe_payment_intent_id,
                "reverse_transfer": True,
                "refund_application_fee": True,
            },
            {"idempotency_key": f"marketplace-order-refund-{order.pk}"},
        )
        flash.success(request, "The refund was submitted to Stripe.")
    except stripe.StripeError:
        logger.exception("Unable to refund marketplace order %s", order.pk)
        flash.error(request, "Stripe could not process the refund. Please review the payment.")
    return redirect("staff_orders")


@login_required
def cancel_checkout(request, order_id):
    order = get_object_or_404(
        Order.objects.select_related("item"),
        pk=order_id,
        buyer__user=request.user,
    )
    if order.status == Order.Status.PENDING and order.is_demo:
        _release_order_stock(order)
        return redirect("item_detail", item_id=order.item_id)
    client = _stripe_client()
    if order.status == Order.Status.PENDING and client and order.stripe_checkout_session_id:
        try:
            client.v1.checkout.sessions.expire(order.stripe_checkout_session_id)
            _release_order_stock(order)
        except stripe.StripeError:
            logger.info("Checkout session %s could not be expired", order.stripe_checkout_session_id)
    return redirect("item_detail", item_id=order.item_id)


@login_required
def staff_orders(request):
    if not request.user.is_staff:
        return HttpResponseForbidden("Only marketplace staff can view all orders.")
    orders = Order.objects.select_related("item", "buyer__user", "item__seller__user")
    return render(request, "application/staff_orders.html", {"orders": orders})