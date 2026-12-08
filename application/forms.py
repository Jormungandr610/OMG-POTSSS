import json
import re
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import (
    Message,
    Order,
    Pottery,
    PotteryImage,
    PotteryVariant,
    Profile,
    Review,
)


User = get_user_model()
MAX_POTTERY_IMAGES = 6
MAX_REVIEW_IMAGES = 6


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            return []
        files = data if isinstance(data, (list, tuple)) else [data]
        return [super().clean(upload, initial) for upload in files]


class BuyerRegistrationForm(UserCreationForm):
    email = forms.EmailField(required=True)
    shipping_address = forms.CharField(max_length=255, required=True)
    shipping_city = forms.CharField(max_length=100, required=True)
    shipping_state = forms.CharField(max_length=100, required=False)
    shipping_postal_code = forms.CharField(max_length=20, required=True)

    class Meta:
        model = User
        fields = [
            "username",
            "email",
            "password1",
            "password2",
            "shipping_address",
            "shipping_city",
            "shipping_state",
            "shipping_postal_code",
        ]

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            Profile.objects.create(
                user=user,
                shipping_address=self.cleaned_data["shipping_address"],
                shipping_city=self.cleaned_data["shipping_city"],
                shipping_state=self.cleaned_data["shipping_state"],
                shipping_postal_code=self.cleaned_data["shipping_postal_code"],
            )
        return user


class ProfileForm(forms.ModelForm):
    username = forms.CharField(
        max_length=User._meta.get_field(User.USERNAME_FIELD).max_length,
        strip=False,
        label="Username",
        help_text=(
            "Use any characters you like. Usernames can be up to "
            f"{User._meta.get_field(User.USERNAME_FIELD).max_length} characters."
        ),
    )
    site_theme = forms.ChoiceField(
        choices=Profile.SiteTheme.choices,
        required=False,
        widget=forms.HiddenInput(attrs={"data-theme-value": ""}),
    )

    class Meta:
        model = Profile
        fields = [
            "username",
            "site_theme",
            "avatar",
            "bio",
            "shipping_address",
            "shipping_city",
            "shipping_state",
            "shipping_postal_code",
            "commissions_open",
        ]
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.user_id:
            self.fields["username"].initial = self.instance.user.get_username()
        self.fields["site_theme"].label = "Site color theme"
        self.fields["site_theme"].help_text = (
            "Choose a palette for the colors used across the site."
        )
        if not (self.instance.is_seller and self.instance.seller_fee_paid):
            self.fields.pop("commissions_open")
        else:
            self.fields["commissions_open"].label = "Open for commissions"
            self.fields["commissions_open"].help_text = (
                "Show your studio in the commissions directory so buyers can contact you."
            )

    def clean_username(self):
        username = self.cleaned_data["username"]
        existing_user = User._default_manager.filter(
            **{User.USERNAME_FIELD: username}
        ).exclude(pk=self.instance.user_id)
        if existing_user.exists():
            raise ValidationError("That username is already in use.")
        return username

    def clean_site_theme(self):
        return (
            self.cleaned_data.get("site_theme")
            or self.instance.site_theme
            or Profile.SiteTheme.ORIGINAL
        )

    def save(self, commit=True):
        profile = super().save(commit=False)
        setattr(profile.user, User.USERNAME_FIELD, self.cleaned_data["username"])
        if commit:
            with transaction.atomic():
                profile.user.save(update_fields=[User.USERNAME_FIELD])
                profile.save()
                self.save_m2m()
        return profile


class SellerApplicationForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ["store_name", "seller_description", "commissions_open"]
        widgets = {"seller_description": forms.Textarea(attrs={"rows": 5})}


class PotteryForm(forms.ModelForm):
    variants_data = forms.JSONField(
        required=False,
        initial=list,
        label="Buyer choices",
        widget=forms.HiddenInput(attrs={"data-variants-json": ""}),
    )
    follower_message = forms.CharField(
        required=False,
        max_length=500,
        label="Note to your followers",
        help_text="Optional. Sent as a message when you publish this item.",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": 500,
                "placeholder": "Share a short note about this new piece...",
            }
        ),
    )

    images = MultipleImageField(
        required=False,
        label="Photos",
        help_text="At least one photo is required. Select up to 6 photos, or add them one at a time.",
    )

    class Meta:
        model = Pottery
        fields = [
            "name",
            "description",
            "price",
            "stock",
            "border_color",
            "vessel_type",
            "tags",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "border_color": forms.TextInput(
                attrs={
                    "type": "color",
                    "class": "listing-border-color-input",
                    "data-listing-border-color": "",
                }
            ),
            "tags": forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields.pop("follower_message")
        self.fields["border_color"].required = False
        if not self.instance.pk or not self.instance.border_color:
            self.fields["border_color"].initial = Pottery._meta.get_field(
                "border_color"
            ).get_default()
        self.fields["stock"].label = "Available stock"
        self.fields["stock"].help_text = (
            "Number of pieces currently available for new orders. "
            "Units in pending checkouts are already reserved."
        )
        self.fields["stock"].min_value = 0
        self.fields["stock"].widget.attrs.update({"min": 0, "step": 1})
        if self.instance.pk:
            self.fields["variants_data"].initial = [
                {
                    "id": variant["id"],
                    "name": variant["name"],
                    "price": str(variant["price"]) if variant["price"] is not None else None,
                    "stock": variant["stock"],
                }
                for variant in self.instance.variants.values("id", "name", "price", "stock")
            ]
        self.fields["border_color"].label = "Listing border color"
        self.fields["border_color"].help_text = (
            "Choose a color from the picker. Buyers will see it framing your item."
        )
        existing_count = 0
        if self.instance.pk:
            existing_count = int(bool(self.instance.image))
            existing_count += self.instance.additional_images.count()
        self.fields["images"].required = not self.instance.pk
        self.fields["images"].widget.attrs["required"] = (
            "required" if not self.instance.pk else False
        )
        remaining_count = max(0, MAX_POTTERY_IMAGES - existing_count)
        self.remaining_image_count = remaining_count
        self.fields["images"].widget.attrs.update(
            {
                "accept": "image/*",
                "data-max-files": remaining_count,
            }
        )
        photo_requirement = (
            "At least one photo is required. "
            if not self.instance.pk
            else "Keep at least one existing photo or add a new photo. "
        )
        self.fields["images"].help_text = (
            f"{photo_requirement}Select up to {remaining_count} more "
            f"photo{'s' if remaining_count != 1 else ''}. "
            f"You can select several at once or add photos one at a time. "
            f"Existing photos stay on the listing; maximum "
            f"{MAX_POTTERY_IMAGES} total."
        )

    def clean_border_color(self):
        return self.cleaned_data["border_color"] or Pottery._meta.get_field(
            "border_color"
        ).get_default()

    def clean_images(self):
        images = self.cleaned_data["images"]
        existing_count = 0
        if self.instance.pk:
            existing_count = int(bool(self.instance.image))
            existing_count += self.instance.additional_images.count()
        if existing_count == 0 and not images:
            raise ValidationError("Add at least one photo for this listing.")
        if existing_count + len(images) > MAX_POTTERY_IMAGES:
            raise ValidationError(
                f"A listing can have at most {MAX_POTTERY_IMAGES} photos."
            )
        return images

    def clean_variants_data(self):
        variants = self.cleaned_data.get("variants_data") or []
        if not isinstance(variants, list):
            raise ValidationError("Enter choices as a list.")
        if len(variants) > 20:
            raise ValidationError("A listing can have at most 20 choices.")

        existing_variants = {
            variant.pk: variant
            for variant in self.instance.variants.all()
        } if self.instance.pk else {}
        cleaned_variants = []
        names = set()
        seen_ids = set()

        for variant in variants:
            if not isinstance(variant, dict):
                raise ValidationError("Each choice must have a name, price, and stock.")
            name = variant.get("name")
            if not isinstance(name, str) or not name.strip():
                raise ValidationError("Every choice needs a name.")
            name = name.strip()
            if len(name) > 100:
                raise ValidationError("Choice names must be 100 characters or fewer.")
            if name.casefold() in names:
                raise ValidationError("Choice names must be unique within a listing.")
            names.add(name.casefold())

            variant_id = variant.get("id")
            if variant_id in (None, ""):
                variant_id = None
            else:
                if isinstance(variant_id, bool) or not re.fullmatch(
                    r"\d+", str(variant_id)
                ):
                    raise ValidationError("A submitted choice is invalid.")
                variant_id = int(variant_id)
                if variant_id not in existing_variants or variant_id in seen_ids:
                    raise ValidationError("A submitted choice is invalid.")
                seen_ids.add(variant_id)

            raw_price = variant.get("price", "")
            if raw_price in (None, ""):
                price = None
            else:
                try:
                    price = Decimal(str(raw_price))
                except (InvalidOperation, ValueError):
                    raise ValidationError("Enter a valid price for each choice.")
                if not price.is_finite() or price <= 0 or price.as_tuple().exponent < -2:
                    raise ValidationError("Choice prices must be positive, with up to 2 decimals.")
                if len(price.as_tuple().digits) > 10:
                    raise ValidationError("Choice prices are too large.")

            raw_stock = variant.get("stock")
            if isinstance(raw_stock, bool) or not re.fullmatch(
                r"\d+", "" if raw_stock is None else str(raw_stock)
            ):
                raise ValidationError("Enter a whole-number stock amount for each choice.")
            stock = int(raw_stock)
            if stock > 2147483647:
                raise ValidationError("Choice stock is too large.")

            cleaned_variants.append(
                {"id": variant_id, "name": name, "price": price, "stock": stock}
            )

        removed_ids = set(existing_variants) - seen_ids
        if removed_ids and Order.objects.filter(variant_id__in=removed_ids).exists():
            raise ValidationError(
                "Choices with order history cannot be removed. Set their stock to zero instead."
            )
        return cleaned_variants

    def save_variants(self, item):
        variants = self.cleaned_data.get("variants_data", [])
        retained_ids = []
        for variant_data in variants:
            variant_id = variant_data["id"]
            if variant_id:
                variant = item.variants.get(pk=variant_id)
                variant.name = variant_data["name"]
                variant.price = variant_data["price"]
                variant.stock = variant_data["stock"]
                variant.save(update_fields=["name", "price", "stock"])
            else:
                variant = PotteryVariant.objects.create(
                    item=item,
                    name=variant_data["name"],
                    price=variant_data["price"],
                    stock=variant_data["stock"],
                )
            retained_ids.append(variant.pk)
        item.variants.exclude(pk__in=retained_ids).delete()
        if retained_ids:
            item.stock = sum(variant["stock"] for variant in variants)
            item.save(update_fields=["stock", "updated_at"])

    def save_images(self, item):
        for uploaded_image in self.cleaned_data.get("images", []):
            if not item.image:
                item.image = uploaded_image
                item.save(update_fields=["image"])
            else:
                PotteryImage.objects.create(item=item, image=uploaded_image)


class ReviewForm(forms.ModelForm):
    images = MultipleImageField(
        required=False,
        label="Photos of your purchase",
    )

    class StarRatingWidget(forms.RadioSelect):
        def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
            option = super().create_option(
                name,
                value,
                label,
                selected,
                index,
                subindex=subindex,
                attrs=attrs,
            )
            option["attrs"]["aria-label"] = f"{value} out of 5 stars"
            return option

    rating = forms.ChoiceField(
        choices=[(value, "★" * value) for value in range(1, 6)],
        widget=StarRatingWidget,
        label="Your rating",
        help_text="Choose from 1 to 5 stars.",
    )
    body = forms.CharField(
        required=True,
        label="Your written review",
        max_length=1200,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "placeholder": "Tell others what you thought of this piece...",
                "maxlength": 1200,
            }
        ),
    )

    class Meta:
        model = Review
        fields = ["rating", "body"]

    def __init__(self, *args, existing_image_count=0, **kwargs):
        super().__init__(*args, **kwargs)
        remaining_count = max(0, MAX_REVIEW_IMAGES - existing_image_count)
        self.remaining_image_count = remaining_count
        self.fields["images"].widget.attrs.update(
            {
                "accept": "image/*",
                "data-max-files": remaining_count,
            }
        )
        self.fields["images"].help_text = (
            f"Add up to {remaining_count} more "
            f"photo{'s' if remaining_count != 1 else ''}. "
            f"A review can have at most {MAX_REVIEW_IMAGES} photos."
        )

    def clean_images(self):
        images = self.cleaned_data["images"]
        existing_image_count = (
            self.instance.photos.count() if self.instance.pk else 0
        )
        if existing_image_count + len(images) > MAX_REVIEW_IMAGES:
            raise ValidationError(
                f"A review can have at most {MAX_REVIEW_IMAGES} photos."
            )
        return images


class CheckoutQuantityForm(forms.Form):
    quantity = forms.IntegerField(min_value=1, initial=1)
    variant = forms.ModelChoiceField(
        queryset=PotteryVariant.objects.none(),
        required=False,
        label="Choose an option",
        empty_label="Choose an option",
    )

    def __init__(self, *args, max_quantity, item=None, **kwargs):
        super().__init__(*args, **kwargs)
        variants = (
            item.variants.all()
            if item is not None
            else PotteryVariant.objects.none()
        )
        if item is not None and variants.exists():
            self.fields["variant"].queryset = variants
            self.fields["variant"].required = True
            self.fields["variant"].widget = PotteryVariantSelect(variants)
            self.fields["variant"].widget.choices = self.fields["variant"].choices
            self.fields["variant"].widget.attrs["data-variant-select"] = ""
            self.fields["variant"].label_from_instance = (
                lambda variant: (
                    f"{variant.name} — "
                    f"${variant.price if variant.price is not None else item.price} "
                    f"({'Out of stock' if variant.stock == 0 else f'{variant.stock} available'})"
                )
            )
            if self.is_bound:
                variant_id = self.data.get(self.add_prefix("variant"))
                selected = variants.filter(pk=variant_id).first() if variant_id else None
                if selected:
                    max_quantity = selected.stock
        else:
            self.fields.pop("variant")

        self.fields["quantity"].max_value = max_quantity
        self.fields["quantity"].widget.attrs.update(
            {"min": 1, "max": max_quantity, "step": 1}
        )
        self.fields["quantity"].label = "Quantity"


class PotteryVariantSelect(forms.Select):
    def __init__(self, variants, *args, **kwargs):
        self.variants_by_id = {str(variant.pk): variant for variant in variants}
        super().__init__(*args, **kwargs)

    def create_option(
        self,
        name,
        value,
        label,
        selected,
        index,
        subindex=None,
        attrs=None,
    ):
        option = super().create_option(
            name,
            value,
            label,
            selected,
            index,
            subindex=subindex,
            attrs=attrs,
        )
        value_id = getattr(value, "value", value)
        variant = self.variants_by_id.get(str(value_id))
        if variant is not None:
            option["attrs"]["data-price"] = str(variant.effective_price)
            option["attrs"]["data-stock"] = str(variant.stock)
            if variant.stock == 0:
                option["attrs"]["disabled"] = True
        return option


class StockForm(forms.Form):
    stock = forms.IntegerField(
        min_value=0,
        label="Available stock",
        help_text="Units in pending checkouts are already reserved.",
        widget=forms.NumberInput(attrs={"min": 0, "step": 1}),
    )

    def __init__(self, *args, item=None, **kwargs):
        super().__init__(*args, **kwargs)
        if item is None:
            return
        variants = list(item.variants.all())
        if not variants:
            return
        self.fields.pop("stock")
        for variant in variants:
            field_name = f"variant_stock_{variant.pk}"
            self.fields[field_name] = forms.IntegerField(
                min_value=0,
                label=f"{variant.name} stock",
                initial=variant.stock,
                widget=forms.NumberInput(attrs={"min": 0, "step": 1}),
            )


class MessageForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["body"]
        widgets = {
            "body": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Write a message...",
                    "maxlength": 4000,
                }
            )
        }
