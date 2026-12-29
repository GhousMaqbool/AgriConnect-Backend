from django.db.models import Avg, Count, FloatField, IntegerField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from .models import Review


def with_farmer_ratings(queryset, farmer_field):
    """Keep one SQL query and avoid multiplying rows or changing lock queries."""
    visible = Review.objects.filter(
        farmer_id=OuterRef(farmer_field), is_hidden=False,
    ).order_by().values('farmer_id').annotate(average=Avg('rating'), total=Count('id'))
    return queryset.annotate(
        avg_rating=Subquery(visible.values('average')[:1], output_field=FloatField()),
        rating_count=Coalesce(
            Subquery(visible.values('total')[:1], output_field=IntegerField()), Value(0),
        ),
    )
