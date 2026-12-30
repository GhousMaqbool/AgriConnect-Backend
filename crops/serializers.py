from rest_framework import serializers

from .models import Crop, MAX_CROP_PHOTOS, validate_crop_image
from .images import add_extra_images, image_write, validate_photo_count


class CropImagesField(serializers.Field):
    def to_representation(self, crop):
        request = self.context.get('request')

        def url(image):
            value = image.url
            return request.build_absolute_uri(value) if request else value

        photos = [{'id': None, 'url': url(crop.image), 'is_cover': True}] if crop.image else []
        photos.extend(
            {'id': photo.pk, 'url': url(photo.image), 'is_cover': False}
            for photo in crop.images.all()
        )
        return photos


class ExtraImagesSerializer(serializers.Serializer):
    extra_images = serializers.ListField(
        child=serializers.ImageField(validators=[validate_crop_image]),
        allow_empty=False, max_length=MAX_CROP_PHOTOS,
    )


class CropSerializer(serializers.ModelSerializer):
    avg_rating = serializers.FloatField(read_only=True, default=None)
    rating_count = serializers.IntegerField(read_only=True, default=0)
    farmer_name = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()
    images = CropImagesField(source='*', read_only=True)
    extra_images = serializers.ListField(
        child=serializers.ImageField(validators=[validate_crop_image]),
        required=False, write_only=True, allow_empty=False, max_length=MAX_CROP_PHOTOS,
    )

    class Meta:
        model = Crop

        fields = [
            "id",
            "farmer",
            "farmer_name",
            "avg_rating",
            "rating_count",

            "name",
            "category",
            "description",

            "quantity",
            "unit",
            "price_per_unit",

            "farm_location",
            "estimated_harvest_date",

            "image",
            "image_url",
            "images",
            "extra_images",

            "status",

            "is_organic",
            "is_delivery_available",
            "is_premium_grade",

            "created_at",
            "updated_at",
        ]

        read_only_fields = [
            "id",
            "farmer",
            "farmer_name",
            "image_url",
            "created_at",
            "updated_at",
        ]

    def get_farmer_name(self, obj):
        full_name = obj.farmer.get_full_name().strip()

        if full_name:
            return full_name

        return obj.farmer.username

    def validate(self, attrs):
        if self.instance and 'extra_images' in attrs:
            raise serializers.ValidationError({
                'extra_images': ['Use POST /api/crops/<id>/images/ to add extra photos.'],
            })
        cover = attrs.get('image', self.instance.image if self.instance else None)
        extra_count = self.instance.images.count() if self.instance else len(attrs.get('extra_images', []))
        validate_photo_count(cover, extra_count)
        quantity = attrs.get('quantity', self.instance.quantity if self.instance else None)
        crop_status = attrs.get('status', self.instance.status if self.instance else 'active')
        if quantity is not None:
            if crop_status == 'active' and quantity <= 0:
                raise serializers.ValidationError({'status': 'Active crops must have positive stock.'})
            if crop_status == 'sold_out' and quantity != 0:
                raise serializers.ValidationError({'status': 'Sold-out crops must have zero stock.'})
        return attrs

    def save(self, **kwargs):
        # Views supply a scope covering locking and response serialization.
        # Keep standalone serializer.save() callers working as well.
        if 'image_upload' in self.context:
            return super().save(**kwargs)
        with image_write() as upload:
            self.context['image_upload'] = upload
            try:
                return super().save(**kwargs)
            finally:
                self.context.pop('image_upload')

    def create(self, validated_data):
        files = validated_data.pop('extra_images', [])
        cover = validated_data.pop('image', None)
        crop = Crop(**validated_data)
        upload = self.context['image_upload']
        if cover:
            upload(crop.image, cover)
        crop.save()
        add_extra_images(crop, files, upload)
        return crop

    def update(self, instance, validated_data):
        cover = validated_data.get('image')
        if cover:
            self.context['image_upload'](instance.image, cover)
            validated_data['image'] = instance.image
        return super().update(instance, validated_data)

    def get_image_url(self, obj):
        if not obj.image:
            return None

        try:
            return obj.image.url
        except (ValueError, AttributeError):
            return None
