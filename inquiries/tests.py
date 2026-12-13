from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from crops.models import Crop

from .models import Inquiry, Order


class OrderFlowTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.farmer = self._create_user('farmer', 'farmer')
        self.buyer = self._create_user('buyer', 'buyer')
        self.other_buyer = self._create_user('other', 'buyer')
        self.crop = Crop.objects.create(
            farmer=self.farmer,
            name='Wheat',
            category='grains',
            quantity=Decimal('10'),
            unit='kg',
            price_per_unit=Decimal('20'),
            farm_location='Test farm',
            status='active',
        )

    def _create_user(self, username, role):
        user = User.objects.create_user(
            username=username,
            password='test-password',
        )
        profile_relation = next(
            relation
            for relation in User._meta.related_objects
            if relation.get_accessor_name() == 'profile'
        )
        profile_relation.related_model.objects.create(
            user=user,
            role=role,
        )
        return user

    def _create_inquiry(self, quantity=Decimal('2')):
        return Inquiry.objects.create(
            crop=self.crop,
            buyer=self.buyer,
            farmer=self.farmer,
            message='Please accept',
            offered_price=Decimal('20'),
            quantity_requested=quantity,
            status='pending',
        )

    def _create_order(self, quantity=Decimal('2')):
        inquiry = Inquiry.objects.create(
            crop=self.crop,
            buyer=self.buyer,
            farmer=self.farmer,
            message='Accepted inquiry',
            offered_price=Decimal('20'),
            quantity_requested=quantity,
            status='accepted',
        )
        return Order.objects.create(
            inquiry=inquiry,
            crop=self.crop,
            buyer=self.buyer,
            farmer=self.farmer,
            quantity=quantity,
            price_per_unit=Decimal('20'),
            total_price=quantity * Decimal('20'),
        )

    def test_accept_rejects_stock_too_low(self):
        self.crop.quantity = Decimal('1')
        self.crop.save(update_fields=['quantity'])
        inquiry = self._create_inquiry(quantity=Decimal('2'))
        self.client.force_authenticate(user=self.farmer)

        response = self.client.patch(
            f'/api/inquiries/{inquiry.id}/accept/'
        )

        self.assertEqual(response.status_code, 400)
        inquiry.refresh_from_db()
        self.crop.refresh_from_db()
        self.assertEqual(inquiry.status, 'pending')
        self.assertEqual(self.crop.quantity, Decimal('1'))
        self.assertFalse(Order.objects.filter(inquiry=inquiry).exists())

    def test_wrong_role_cannot_advance_order(self):
        order = self._create_order()
        self.client.force_authenticate(user=self.buyer)

        response = self.client.patch(
            f'/api/orders/{order.id}/status/',
            {'status': 'ready'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_invalid_transition_returns_bad_request(self):
        order = self._create_order()
        self.client.force_authenticate(user=self.farmer)

        response = self.client.patch(
            f'/api/orders/{order.id}/status/',
            {'status': 'delivered'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_cancel_restores_stock_and_reactivates_crop(self):
        order = self._create_order(quantity=Decimal('2'))
        self.crop.quantity = Decimal('0')
        self.crop.status = 'sold_out'
        self.crop.save(update_fields=['quantity', 'status'])
        self.client.force_authenticate(user=self.buyer)

        response = self.client.post(
            f'/api/orders/{order.id}/cancel/',
            {'reason': 'No longer needed'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.crop.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')
        self.assertEqual(self.crop.quantity, Decimal('2'))
        self.assertEqual(self.crop.status, 'active')

    def test_user_cannot_see_another_users_order(self):
        order = self._create_order()
        self.client.force_authenticate(user=self.other_buyer)

        response = self.client.get(
            f'/api/orders/{order.id}/'
        )

        self.assertEqual(response.status_code, 404)

    def test_farmer_dashboard_stats(self):
        self._create_inquiry()
        ready_order = self._create_order()
        ready_order.status = 'ready'
        ready_order.save(update_fields=['status'])
        zero_stock_crop = Crop.objects.create(
            farmer=self.farmer,
            name='Empty Wheat',
            category='grains',
            quantity=Decimal('0'),
            unit='kg',
            price_per_unit=Decimal('20'),
            farm_location='Test farm',
            status='active',
        )
        Inquiry.objects.create(
            crop=zero_stock_crop,
            buyer=self.buyer,
            farmer=self.farmer,
            message='Still pending',
            offered_price=Decimal('20'),
            quantity_requested=Decimal('1'),
            status='pending',
        )
        self.client.force_authenticate(user=self.farmer)

        response = self.client.get('/api/farmer/dashboard-stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data,
            {
                'active_crops': 1,
                'pending_inquiries': 2,
                'active_orders': 1,
            },
        )
