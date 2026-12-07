from django.contrib import admin

from .models import (
    Message,
    Order,
    Pottery,
    Profile,
    Review,
    ReviewImage,
    SellerFeePayment,
    Tag,
)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
	list_display = ("user", "store_name", "is_seller", "seller_fee_paid", "stripe_transfers_active")
	search_fields = ("user__username", "store_name")
	list_filter = ("is_seller", "seller_fee_paid", "stripe_transfers_active")


@admin.register(Pottery)
class PotteryAdmin(admin.ModelAdmin):
	list_display = ("name", "seller", "vessel_type", "price", "stock", "status", "created_at")
	search_fields = ("name", "seller__user__username", "seller__store_name")
	list_filter = ("vessel_type", "status")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
	list_display = ("id", "item", "buyer", "quantity", "item_amount", "platform_fee", "seller_amount", "status")
	search_fields = ("stripe_checkout_session_id", "stripe_payment_intent_id")
	list_filter = ("status", "created_at")


admin.site.register((Review, ReviewImage, Message, SellerFeePayment, Tag))
