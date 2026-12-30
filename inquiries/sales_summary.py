import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from django.db.models import Avg, Count, OuterRef, Q, Subquery, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from crops.models import Crop
from .models import Order, OrderStatusHistory


KARACHI = ZoneInfo('Asia/Karachi')


def month_start(current, offset=0):
    year, month = divmod(current.year * 12 + current.month - 1 + offset, 12)
    return datetime(year, month + 1, 1, tzinfo=KARACHI)


def money(value):
    return float((value or Decimal('0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


class IsFarmer(BasePermission):
    message = 'Only farmers can view sales summaries.'

    def has_permission(self, request, view):
        return bool(request.user.is_active and getattr(getattr(request.user, 'profile', None), 'role', None) == 'farmer')


class FarmerSalesSummaryView(APIView):
    permission_classes = [IsAuthenticated, IsFarmer]

    def get(self, request):
        raw = request.query_params.get('months', '6').strip()
        if not re.fullmatch(r'[0-9]{1,2}', raw) or not 1 <= int(raw) <= 12:
            raise ValidationError({'months': 'Must be an integer between 1 and 12.'})
        months = int(raw)
        orders = Order.objects.filter(farmer=request.user)
        completed = Q(status='completed')
        totals = orders.aggregate(
            completed_sales_value=Sum('total_price', filter=completed),
            completed_orders=Count('pk', filter=completed),
            active_orders=Count('pk', filter=Q(status__in=['confirmed', 'ready', 'delivered'])),
            cancelled_orders=Count('pk', filter=Q(status='cancelled')),
            average_order_value=Avg('total_price', filter=completed),
        )
        for key in ('completed_sales_value', 'average_order_value'):
            totals[key] = money(totals[key])

        current = month_start(timezone.now().astimezone(KARACHI))
        first = month_start(current, -(months - 1))
        previous = month_start(current, -1)
        completion = OrderStatusHistory.objects.filter(
            order_id=OuterRef('pk'), status='completed',
        ).order_by('timestamp', 'pk').values('timestamp')[:1]
        sales = orders.filter(status='completed')
        dated = sales.annotate(completion_time=Subquery(completion)).filter(
            completion_time__gte=min(first, previous), completion_time__lt=month_start(current, 1),
        ).annotate(month=TruncMonth('completion_time', tzinfo=KARACHI)).values('month').annotate(
            value=Sum('total_price'), orders=Count('pk'),
        ).order_by('month')
        by_month = {row['month'].strftime('%Y-%m'): {'value': money(row['value']), 'orders': row['orders']} for row in dated}

        def period(start):
            return dict(by_month.get(start.strftime('%Y-%m'), {'value': 0.0, 'orders': 0}))

        top = list(sales.order_by().values('crop_id').annotate(
            value=Sum('total_price'), orders=Count('pk'), quantity=Sum('quantity'),
        ).order_by('-value', 'crop_id')[:5])
        # Separate bulk lookup avoids dropping legacy orphan orders through an inner join.
        crops = Crop.objects.in_bulk([row['crop_id'] for row in top if row['crop_id'] is not None])
        top_crops = []
        for row in top:
            crop = crops.get(row['crop_id'])
            top_crops.append({
                'crop_id': row['crop_id'], 'name': crop.name if crop else 'Unavailable crop',
                'value': money(row['value']), 'orders': row['orders'],
                'quantity_by_unit': {crop.unit if crop and crop.unit else 'unknown': float(row['quantity'] or 0)},
            })
        return Response({
            'currency': 'PKR', 'totals': totals,
            'this_month': period(current), 'last_month': period(previous),
            'monthly': [dict(month=month_start(first, i).strftime('%Y-%m'), **period(month_start(first, i))) for i in range(months)],
            'top_crops': top_crops,
        })
