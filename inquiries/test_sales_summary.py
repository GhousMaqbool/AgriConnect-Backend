from datetime import datetime, timezone as dt_timezone
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from accounts.models import UserProfile
from crops.models import Crop
from .models import Inquiry, Order, OrderStatusHistory


class FarmerSalesTests(TestCase):
    url = '/api/farmer/sales-summary/'

    def setUp(self):
        self.farmer = self.user('farmer', 'farmer')
        self.buyer = self.user('buyer', 'buyer')
        self.other = self.user('other', 'farmer')
        self.crop = self.make_crop(self.farmer, 'Wheat', 'kg')
        self.client = APIClient()
        self.client.force_authenticate(self.farmer)
        self.clock = patch('inquiries.sales_summary.timezone.now', return_value=datetime(2027, 1, 15, tzinfo=dt_timezone.utc))
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def user(self, name, role):
        user = User.objects.create_user(username=name, email=f'{name}@example.com')
        UserProfile.objects.create(user=user, role=role)
        return user

    def make_crop(self, farmer, name, unit):
        return Crop.objects.create(farmer=farmer, name=name, unit=unit, category='grains', quantity=100, price_per_unit=10, farm_location='Farm')

    def order(self, value=100, status='completed', crop=None, completed='2027-01-05T00:00:00+00:00', quantity=2):
        crop = crop or self.crop
        inquiry = Inquiry.objects.create(crop=crop, farmer=crop.farmer, buyer=self.buyer, message='test', offered_price=10, quantity_requested=quantity, status='completed')
        order = Order.objects.create(inquiry=inquiry, crop=crop, farmer=crop.farmer, buyer=self.buyer, quantity=quantity, price_per_unit=10, total_price=value, status=status)
        if completed:
            self.history(order, completed)
        return order

    def history(self, order, timestamp, status='completed'):
        history = OrderStatusHistory.objects.create(order=order, changed_by=self.buyer, status=status)
        OrderStatusHistory.objects.filter(pk=history.pk).update(timestamp=datetime.fromisoformat(timestamp))

    def result(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()

    def test_empty_contract_and_zero_fill(self):
        result = self.result()
        self.assertEqual(set(result), {'currency', 'totals', 'this_month', 'last_month', 'monthly', 'top_crops'})
        self.assertEqual(result['currency'], 'PKR')
        self.assertEqual(result['totals'], dict(completed_sales_value=0, completed_orders=0, active_orders=0, cancelled_orders=0, average_order_value=0))
        self.assertEqual([m['month'] for m in result['monthly']], ['2026-08', '2026-09', '2026-10', '2026-11', '2026-12', '2027-01'])
        self.assertTrue(all(m['value'] == m['orders'] == 0 for m in result['monthly']))
        self.assertEqual(result['this_month'], {'value': 0, 'orders': 0})
        self.assertEqual(result['last_month'], {'value': 0, 'orders': 0})
        self.assertEqual(result['top_crops'], [])

    def test_totals_statuses_and_lifetime_scope(self):
        self.order(value='100.01')
        self.order(value='200.00', completed='2020-01-01T00:00:00+00:00')
        for state in ('confirmed', 'ready', 'delivered', 'cancelled'):
            self.order(value=9999, status=state)
        result = self.result(months=1)
        self.assertEqual(result['totals'], dict(completed_sales_value=300.01, completed_orders=2, active_orders=3, cancelled_orders=1, average_order_value=150.01))
        self.assertEqual(result['this_month'], {'value': 100.01, 'orders': 1})
        self.assertEqual(result['top_crops'][0]['orders'], 2)
        self.assertEqual(result['top_crops'][0]['value'], 300.01)
        self.assertEqual(result['top_crops'][0]['quantity_by_unit'], {'kg': 4})

    def test_karachi_boundary_uses_history_not_creation_or_update(self):
        self.order(value=10, completed='2026-12-31T18:59:59+00:00')
        self.order(value=20, completed='2026-12-31T19:00:00+00:00')
        self.order(value=1000, completed='2027-01-31T19:00:00+00:00')
        result = self.result(months=1)
        self.assertEqual(result['last_month'], {'value': 10, 'orders': 1})
        self.assertEqual(result['this_month'], {'value': 20, 'orders': 1})
        self.assertEqual(result['monthly'], [{'month': '2027-01', 'value': 20, 'orders': 1}])

    def test_duplicate_and_missing_history(self):
        order = self.order(value=40, completed='2026-12-20T00:00:00+00:00')
        self.history(order, '2027-01-05T00:00:00+00:00')
        self.history(order, '2026-11-05T00:00:00+00:00', status='delivered')
        self.order(value=60, completed=None)
        result = self.result()
        self.assertEqual(result['totals']['completed_sales_value'], 100)
        self.assertEqual(result['totals']['completed_orders'], 2)
        self.assertEqual(result['last_month'], {'value': 40, 'orders': 1})
        self.assertEqual(result['this_month']['orders'], 0)
        self.assertEqual(sum(row['orders'] for row in result['monthly']), 1)

    def test_other_farmer_is_excluded_everywhere(self):
        crop = self.make_crop(self.other, 'Other crop', 'ton')
        self.order(value=9000, crop=crop)
        for state in ('ready', 'cancelled'):
            self.order(crop=crop, status=state)
        result = self.result(farmer=self.other.pk)
        self.assertTrue(all(v == 0 for v in result['totals'].values()))
        self.assertEqual(result['top_crops'], [])
        self.assertEqual(result['this_month']['orders'], 0)
        self.assertTrue(all(row['orders'] == 0 for row in result['monthly']))

    def test_permissions_and_read_only_methods(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        admin = self.user('admin', 'admin')
        missing = User.objects.create_user(username='missing', email='missing@example.com')
        for user in (self.buyer, admin, missing):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_authenticate(self.farmer)
        for method in ('post', 'patch', 'delete', 'put'):
            self.assertEqual(getattr(self.client, method)(self.url).status_code, 405)

    def test_month_validation(self):
        for value in ('', '0', '13', '-1', '1.0', '1.5', 'NaN', 'abc', '100000000', 'true'):
            with self.subTest(months=value):
                response = self.client.get(self.url, {'months': value})
                self.assertEqual(response.status_code, 400)
                self.assertIn('months', response.data)
        for value in (1, 6, 12):
            self.assertEqual(len(self.result(months=value)['monthly']), value)

    def test_top_five_and_units_remain_separate(self):
        crops = [self.make_crop(self.farmer, 'Same name', unit) for unit in ('kg', 'ton', 'box', 'bag', 'bundle', 'kg')]
        for i, crop in enumerate(crops):
            self.order(value=(i + 1) * 100, crop=crop, quantity=i + 1)
        top = self.result()['top_crops']
        self.assertEqual([row['crop_id'] for row in top], [crop.pk for crop in reversed(crops[1:])])
        for row, crop, quantity in zip(top, reversed(crops[1:]), (6, 5, 4, 3, 2)):
            self.assertEqual(set(row), {'crop_id', 'name', 'value', 'orders', 'quantity_by_unit'})
            self.assertEqual(row['quantity_by_unit'], {crop.unit: quantity})

    def test_missing_crop_metadata_falls_back_without_dropping_sales(self):
        self.order(value=25)
        # Simulate unavailable legacy crop metadata without disabling FK integrity.
        with patch('inquiries.sales_summary.Crop.objects.in_bulk', return_value={}):
            row = self.result()['top_crops'][0]
        self.assertEqual(row, dict(crop_id=self.crop.pk, name='Unavailable crop', value=25, orders=1, quantity_by_unit={'unknown': 2}))

    def test_query_count_is_constant_and_request_writes_nothing(self):
        self.order()
        # Populate the profile relation cache before measuring report queries.
        self.farmer.profile
        with CaptureQueriesContext(connection) as first:
            self.result()
        for _ in range(20):
            self.order()
        with CaptureQueriesContext(connection) as second:
            result = self.result()
        self.assertEqual(len(first), 4)
        self.assertEqual(len(second), 4)
        self.assertEqual(result['totals']['completed_orders'], 21)
        self.assertTrue(all(row['sql'].lstrip().startswith('SELECT') for row in second))
