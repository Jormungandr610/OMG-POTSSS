from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q


class Profile(models.Model):
    class SiteTheme(models.TextChoices):
        ORIGINAL = "original", "Studio Original"
        BLUE_FUR = "blue_fur", "Blue Fur"
        FAT_CAT = "fat_cat", "Fat Cat"
        SEA_GLASS = "sea_glass", "Sea Glass"
        HONEY_DRIP = "honey_drip", "Honey Drip"
        LAVENDER_MIST = "lavender_mist", "Lavender Mist"
        MOSS_GARDEN = "moss_garden", "Moss Garden"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    avatar = models.ImageField(upload_to="profile_images/", blank=True)
    bio = models.TextField(blank=True)
    shipping_address = models.CharField(max_length=255, blank=True)
    shipping_city = models.CharField(max_length=100, blank=True)
    shipping_state = models.CharField(max_length=100, blank=True)
    shipping_postal_code = models.CharField(max_length=20, blank=True)
    shipping_country = models.CharField(max_length=2, default="US")
    is_seller = models.BooleanField(default=False)
    seller_fee_paid = models.BooleanField(default=False)
    store_name = models.CharField(max_length=120, blank=True)
    seller_description = models.TextField(blank=True)
    commissions_open = models.BooleanField(default=False)
    site_theme = models.CharField(
        max_length=20,
        choices=SiteTheme.choices,
        default=SiteTheme.ORIGINAL,
    )
    stripe_account_id = models.CharField(max_length=255, blank=True)
    stripe_transfers_active = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["store_name"],
                condition=~Q(store_name=""),
                name="unique_nonempty_pottery_store_name",
            )
        ]

    @property
    def average_rating(self):
        result = Review.objects.filter(item__seller=self).aggregate(
            average=models.Avg("rating")
        )["average"]
        return result or 0

    @property
    def review_count(self):
        return Review.objects.filter(item__seller=self).count()

    @property
    def can_sell(self):
        return self.is_seller and self.seller_fee_paid and self.stripe_transfers_active

    @property
    def can_list_items(self):
        return (
            self.is_seller
            and self.seller_fee_paid
            and (
                self.stripe_transfers_active
                or settings.ALLOW_UNVERIFIED_SELLER_LISTINGS
            )
        )

    def __str__(self):
        return self.store_name or self.user.username


class SellerFollow(models.Model):
    follower = models.ForeignKey(
        Profile,
        on_delete=models.CASCADE,
        related_name="seller_follows",
    )
    seller = models.ForeignKey(
        Profile,
        on_delete=models.CASCADE,
        related_name="followers",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["follower", "seller"],
                name="unique_seller_follow",
            ),
            models.CheckConstraint(
                condition=~Q(follower=models.F("seller")),
                name="seller_follow_cannot_follow_self",
            ),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.follower} follows {self.seller}"


class Tag(models.Model):
    name = models.CharField(max_length=40, unique=True)

    def __str__(self):
        return self.name


class Pottery(models.Model):
    class VesselType(models.TextChoices):
        MUG = "mug", "Mugs & cups"
        BOWL = "bowl", "Bowls"
        PLATE = "plate", "Plates"
        VASE = "vase", "Vases"
        PLANTER = "planter", "Planters"
        PITCHER = "pitcher", "Pitchers"
        SERVING = "serving", "Serving ware"
        OTHER = "other", "Other pottery"

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        RESERVED = "reserved", "Reserved"
        SOLD = "sold", "Sold"

    seller = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="items")
    name = models.CharField(max_length=100)
    description = models.TextField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    stock = models.PositiveIntegerField(default=1)
    border_color = models.CharField(
        max_length=7,
        default="#B86F4B",
        validators=[RegexValidator(r"^#[0-9A-Fa-f]{6}$", "Choose a valid color.")],
    )
    image = models.ImageField(upload_to="pottery_images/", blank=True)
    vessel_type = models.CharField(
        max_length=20,
        choices=VesselType.choices,
        default=VesselType.OTHER,
    )
    tags = models.ManyToManyField(Tag, related_name="pottery_items", blank=True)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.AVAILABLE,
    )
    is_removed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def display_price(self):
        variants = list(self.variants.all())
        if not variants:
            return self.price
        return min(
            variant.price if variant.price is not None else self.price
            for variant in variants
        )


class PotteryImage(models.Model):
    item = models.ForeignKey(
        Pottery,
        on_delete=models.CASCADE,
        related_name="additional_images",
    )
    image = models.ImageField(upload_to="pottery_images/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"Photo for {self.item.name}"


class PotteryVariant(models.Model):
    item = models.ForeignKey(
        Pottery,
        on_delete=models.CASCADE,
        related_name="variants",
    )
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    stock = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "name"],
                name="unique_pottery_variant_name",
            )
        ]

    @property
    def effective_price(self):
        return self.price if self.price is not None else self.item.price

    def __str__(self):
        return f"{self.item.name}: {self.name}"


class Review(models.Model):
    item = models.ForeignKey(Pottery, on_delete=models.CASCADE, related_name="reviews")
    buyer = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    body = models.TextField(blank=True, max_length=1200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["item", "buyer"], name="one_review_per_buyer_item")
        ]

    def __str__(self):
        return f"{self.rating}/5 for {self.item}"


class ReviewImage(models.Model):
    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="photos",
    )
    image = models.ImageField(upload_to="review_images/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"Photo for review of {self.review.item.name}"


class Message(models.Model):
    sender = models.ForeignKey(
        Profile,
        on_delete=models.CASCADE,
        related_name="sent_messages",
    )
    recipient = models.ForeignKey(
        Profile,
        on_delete=models.CASCADE,
        related_name="received_messages",
    )
    related_item = models.ForeignKey(
        Pottery,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="announcement_messages",
    )
    body = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Message from {self.sender} to {self.recipient}"


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending payment"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"
        REFUNDED = "refunded", "Refunded"

    item = models.ForeignKey(Pottery, on_delete=models.PROTECT, related_name="orders")
    variant = models.ForeignKey(
        PotteryVariant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    variant_name = models.CharField(max_length=100, blank=True)
    buyer = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name="orders")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    quantity = models.PositiveIntegerField(default=1)
    item_amount = models.DecimalField(max_digits=10, decimal_places=2)
    platform_fee = models.DecimalField(max_digits=10, decimal_places=2)
    seller_amount = models.DecimalField(max_digits=10, decimal_places=2)
    shipping_address = models.CharField(max_length=255)
    shipping_city = models.CharField(max_length=100)
    shipping_state = models.CharField(max_length=100, blank=True)
    shipping_postal_code = models.CharField(max_length=20)
    shipping_country = models.CharField(max_length=2, default="US")
    is_demo = models.BooleanField(default=False)
    stripe_checkout_session_id = models.CharField(
        max_length=255,
        unique=True,
        null=True,
        blank=True,
    )
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True)
    stripe_transfer_id = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Order #{self.pk} - {self.item.name}"


class SellerFeePayment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending payment"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"

    seller = models.ForeignKey(
        Profile,
        on_delete=models.CASCADE,
        related_name="activation_payments",
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    amount = models.DecimalField(max_digits=6, decimal_places=2, default="20.00")
    stripe_checkout_session_id = models.CharField(
        max_length=255,
        unique=True,
        null=True,
        blank=True,
    )
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Seller activation for {self.seller}"