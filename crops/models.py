from django.db import models
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db.models.functions import Upper
from decimal import Decimal
from PIL import Image, UnidentifiedImageError

MAX_CROP_PHOTOS = 5


def validate_crop_image(image):
    if not image.size:
        raise ValidationError('Image must not be empty.')
    if image.size > 5 * 1024 * 1024:
        raise ValidationError('Image must be at most 5 MB.')
    try:
        image.seek(0)
        with Image.open(image) as content:
            if content.format not in {'JPEG', 'PNG', 'WEBP'}:
                raise ValidationError('Upload a JPEG, PNG, or WebP image.')
            content.verify()
        # verify() checks structure; decoding also catches truncated pixel data.
        image.seek(0)
        with Image.open(image) as content:
            content.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ValidationError('Upload a valid JPEG, PNG, or WebP image.')
    finally:
        image.seek(0)


class Crop(models.Model):
    STATUS_CHOICES = (
        ('active', 'Active'),
        ('sold_out', 'Sold Out'),
        ('draft', 'Draft'),
    )

    CATEGORY_CHOICES = (
        ('vegetables', 'Vegetables'),
        ('fruits', 'Fruits'),
        ('grains', 'Grains'),
        ('pulses', 'Pulses'),
        ('cotton', 'Cotton'),
        ('sugarcane', 'Sugarcane'),
        ('other', 'Other'),
    )

    UNIT_CHOICES = (
        ('kg', 'Kg'),
        ('ton', 'Ton'),
        ('box', 'Box'),
        ('bundle', 'Bundle'),
        ('bag', 'Bag'),
    )

    farmer = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='crops'
    )

    name = models.CharField(max_length=120)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES)
    description = models.TextField(blank=True, null=True)

    quantity = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0'))])
    unit = models.CharField(max_length=20, choices=UNIT_CHOICES, default='kg')
    price_per_unit = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])

    farm_location = models.CharField(max_length=255)
    estimated_harvest_date = models.DateField(blank=True, null=True)

    image = models.ImageField(upload_to='crops/', blank=True, null=True, validators=[validate_crop_image])

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')

    is_organic = models.BooleanField(default=False)
    is_delivery_available = models.BooleanField(default=False)
    is_premium_grade = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(Upper('category'), name='crop_market_category_idx', condition=models.Q(status='active', quantity__gt=0)),
            models.Index(Upper('farm_location'), name='crop_market_city_idx', condition=models.Q(status='active', quantity__gt=0)),
            models.Index(fields=['price_per_unit', 'id'], name='crop_market_price_idx', condition=models.Q(status='active', quantity__gt=0)),
            models.Index(fields=['-created_at', '-id'], name='crop_market_created_idx', condition=models.Q(status='active', quantity__gt=0)),
            models.Index(fields=['estimated_harvest_date'], name='crop_market_harvest_idx', condition=models.Q(status='active', quantity__gt=0)),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(price_per_unit__gt=0, price_per_unit__lte=Decimal('99999999.99')), name='crop_price_positive'),
            models.CheckConstraint(condition=models.Q(quantity__gte=0, quantity__lte=Decimal('99999999.99')), name='crop_quantity_nonnegative'),
            models.CheckConstraint(
                condition=(models.Q(status='active', quantity__gt=0) | models.Q(status='sold_out', quantity=0) | models.Q(status='draft', quantity__gte=0)),
                name='crop_status_matches_stock',
            ),
        ]

    def clean(self):
        super().clean()
        if self.pk and self.image and self.images.count() >= MAX_CROP_PHOTOS:
            raise ValidationError({'image': 'A crop can have at most 5 photos, including the cover.'})
        if self.quantity is not None:
            if self.status == 'active' and self.quantity <= 0:
                raise ValidationError({'status': 'Active crops must have positive stock.'})
            if self.status == 'sold_out' and self.quantity != 0:
                raise ValidationError({'status': 'Sold-out crops must have zero stock.'})

    def __str__(self):
        return f"{self.name} - {self.farmer.username}"


class CropImage(models.Model):
    crop = models.ForeignKey(Crop, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='crops/', validators=[validate_crop_image])
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position', 'id']


class FavouriteCrop(models.Model):
    buyer = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favourite_crops')
    crop = models.ForeignKey(Crop, on_delete=models.CASCADE, related_name='favourites')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.UniqueConstraint(fields=['buyer', 'crop'], name='unique_buyer_favourite_crop'),
        ]
