from django.urls import path
from django.contrib.auth import views as auth_views

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("accounts/register/", views.register, name="register"),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(template_name="registration/login.html"),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(next_page="home"), name="logout"),
    path("profile/edit/", views.edit_profile, name="edit_profile"),
    path(
        "members/<str:username>/follow/",
        views.toggle_seller_follow,
        name="toggle_seller_follow",
    ),
    path("members/<path:username>/", views.public_profile, name="public_profile"),
    path("commissions/", views.commission_directory, name="commissions"),
    path("seller/apply/", views.apply_as_seller, name="seller_apply"),
    path("seller/dashboard/", views.seller_dashboard, name="seller_dashboard"),
    path("seller/onboarding/", views.connect_onboarding, name="connect_onboarding"),
    path("seller/onboarding/return/", views.connect_return, name="connect_return"),
    path("listings/new/", views.create_listing, name="create_listing"),
    path("listings/<int:item_id>/", views.item_detail, name="item_detail"),
    path("listings/<int:item_id>/edit/", views.edit_listing, name="edit_listing"),
    path("listings/<int:item_id>/stock/", views.adjust_listing_stock, name="adjust_listing_stock"),
    path("listings/<int:item_id>/delete/", views.delete_listing, name="delete_listing"),
    path("listings/<int:item_id>/buy/", views.start_checkout, name="start_checkout"),
    path("orders/<int:order_id>/demo-checkout/", views.demo_checkout, name="demo_checkout"),
    path("orders/<int:order_id>/cancel-checkout/", views.cancel_checkout, name="cancel_checkout"),
    path("orders/", views.my_orders, name="my_orders"),
    path("orders/<int:order_id>/complete/", views.order_complete, name="order_complete"),
    path("messages/", views.message_inbox, name="message_inbox"),
    path("messages/<path:username>/", views.message_thread, name="message_thread"),
    path("staff/orders/", views.staff_orders, name="staff_orders"),
    path("staff/orders/<int:order_id>/refund/", views.refund_order, name="refund_order"),
    path("api/stripe/webhook/", views.stripe_webhook, name="stripe_webhook"),
]