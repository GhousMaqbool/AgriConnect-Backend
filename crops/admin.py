from django.contrib import admin
from .models import Crop


@admin.register(Crop)
class CropAdmin(admin.ModelAdmin):
    def get_object(self, request, object_id, from_field=None):
        crop = super().get_object(request, object_id, from_field)
        if crop is not None and request.method == 'POST':
            # Django admin wraps change/delete POSTs in a transaction. Use the
            # same row lock as API uploads before ModelForm photo validation.
            return self.get_queryset(request).select_for_update().filter(pk=crop.pk).first()
        return crop

    list_display = (
        'id',
        'name',
        'farmer',
        'category',
        'quantity',
        'unit',
        'price_per_unit',
        'status',
        'created_at',
    )

    list_filter = (
        'category',
        'status',
        'is_organic',
        'is_delivery_available',
        'is_premium_grade',
    )

    search_fields = (
        'name',
        'farmer__username',
        'farmer__email',
        'farm_location',
    )
