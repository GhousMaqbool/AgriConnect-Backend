from decimal import Decimal
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from rest_framework.test import APIClient

from accounts.models import UserProfile
from chat.models import Conversation, Message
from crops.models import Crop
from notifications_app.models import Notification

from .models import Inquiry, Order, OrderStatusHistory
from .views import InquiryViewSet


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

    def test_buyer_history_survives_a_new_client_and_is_scoped_to_the_buyer(self):
        url = '/api/inquiries/'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_authenticate(user=self.buyer)
        self.assertEqual(self.client.get(url).json(), [])
        accepted = self._create_order()
        created = self.client.post(url, {
            'crop': self.crop.pk, 'message': 'Interested',
            'quantity_requested': '2', 'offered_price': '20',
        }, format='json')
        self.assertEqual(created.status_code, 201)
        pending = created.json()['data']

        reopened = APIClient()
        reopened.force_authenticate(user=self.other_buyer)
        self.assertEqual(reopened.get(url).json(), [])
        self.assertEqual(reopened.get(f"{url}{pending['id']}/").status_code, 404)
        reopened.force_authenticate(user=self.buyer)
        response = reopened.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0], pending)
        self.assertEqual(
            [(item['id'], item['status'], item['order_id']) for item in response.json()],
            [(pending['id'], 'pending', None), (accepted.inquiry_id, 'accepted', accepted.pk)],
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
        self.assertFalse(Message.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_repeated_acceptance_creates_side_effects_once(self):
        inquiry = self._create_inquiry()
        self.client.force_authenticate(user=self.farmer)
        url = f'/api/inquiries/{inquiry.id}/accept/'
        self.assertEqual(self.client.patch(url).status_code, 200)
        self.assertEqual(self.client.patch(url).status_code, 400)
        self.crop.refresh_from_db()
        self.assertEqual(self.crop.quantity, Decimal('8'))
        self.assertEqual(Order.objects.filter(inquiry=inquiry).count(), 1)
        self.assertEqual(OrderStatusHistory.objects.count(), 1)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_buyer_and_other_farmer_cannot_accept(self):
        inquiry = self._create_inquiry()
        other_farmer = self._create_user('other_farmer', 'farmer')
        for user, expected in ((self.buyer, 403), (other_farmer, 404)):
            self.client.force_authenticate(user=user)
            self.assertEqual(
                self.client.patch(f'/api/inquiries/{inquiry.id}/accept/').status_code,
                expected,
            )
        inquiry.refresh_from_db()
        self.crop.refresh_from_db()
        self.assertEqual(inquiry.status, 'pending')
        self.assertEqual(self.crop.quantity, Decimal('10'))
        self.assertFalse(Order.objects.exists())
        self.assertFalse(Message.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_pending_inquiry_with_existing_order_is_rejected(self):
        order = self._create_order()
        inquiry = order.inquiry
        inquiry.status = 'pending'
        inquiry.save(update_fields=['status'])
        self.client.force_authenticate(user=self.farmer)
        response = self.client.patch(f'/api/inquiries/{inquiry.pk}/accept/')
        self.assertEqual(response.status_code, 400)
        self.crop.refresh_from_db()
        self.assertEqual(self.crop.quantity, Decimal('10'))
        self.assertEqual(Order.objects.filter(inquiry=inquiry).count(), 1)
        self.assertFalse(Message.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_inquiry_amounts_and_pending_uniqueness(self):
        self.client.force_authenticate(user=self.buyer)
        payload = {'crop': self.crop.pk, 'message': 'Interested',
                   'quantity_requested': '2', 'offered_price': '20'}
        for field in ('quantity_requested', 'offered_price'):
            with self.subTest(field=field):
                response = self.client.post('/api/inquiries/', {**payload, field: '0'}, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)
        self.assertEqual(self.client.post('/api/inquiries/', payload, format='json').status_code, 201)
        response = self.client.post('/api/inquiries/', payload, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('crop', response.data)
        inquiry = Inquiry.objects.get(crop=self.crop, buyer=self.buyer)
        for field in ('quantity_requested', 'offered_price'):
            with self.subTest(field=field), self.assertRaises(IntegrityError), transaction.atomic():
                Inquiry.objects.filter(pk=inquiry.pk).update(**{field: 0})
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._create_inquiry()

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

    def test_acceptance_copies_delivery_date_and_returns_it(self):
        inquiry = self._create_inquiry()
        inquiry.delivery_date = date(2027, 1, 15)
        inquiry.save(update_fields=['delivery_date'])
        self.client.force_authenticate(user=self.farmer)
        response = self.client.patch(f'/api/inquiries/{inquiry.pk}/accept/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['delivery_date'], '2027-01-15')
        order = Order.objects.get(inquiry=inquiry)
        self.assertEqual(order.delivery_date, inquiry.delivery_date)
        detail = self.client.get(f'/api/orders/{order.pk}/')
        self.assertEqual(detail.data['delivery_date'], '2027-01-15')
        self.assertEqual(detail.data['inquiry_status'], 'accepted')

    def test_completion_updates_inquiry_history_and_response_once(self):
        inquiry = self._create_inquiry()
        inquiry.delivery_date = date(2027, 1, 15)
        inquiry.save(update_fields=['delivery_date'])
        self.client.force_authenticate(user=self.farmer)
        accepted = self.client.patch(f'/api/inquiries/{inquiry.pk}/accept/')
        self.assertEqual(accepted.status_code, 200)
        order = Order.objects.get(pk=accepted.data['order_id'])
        path = f'/api/orders/{order.pk}/status/'
        for step in ('ready', 'delivered'):
            result = self.client.patch(path, {'status': step}, format='json')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data['status'], step)
            self.assertEqual(result.data['inquiry_status'], 'accepted')

        self.client.force_authenticate(user=self.buyer)
        response = self.client.patch(path, {'status': 'completed', 'note': 'Received'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'completed')
        self.assertEqual(response.data['inquiry_status'], 'completed')
        self.assertEqual(response.data['inquiry_id'], order.inquiry_id)
        self.assertEqual(response.data['delivery_date'], '2027-01-15')
        self.assertEqual(
            [entry['status'] for entry in response.data['history']],
            ['confirmed', 'ready', 'delivered', 'completed'],
        )
        self.assertEqual(response.data['history'][-1]['note'], 'Received')
        self.assertEqual(self.client.patch(path, {'status': 'completed'}, format='json').status_code, 400)
        order.inquiry.refresh_from_db()
        self.assertEqual(order.inquiry.status, 'completed')
        inquiry_response = self.client.get(f'/api/inquiries/{order.inquiry_id}/')
        self.assertEqual(inquiry_response.data['status'], 'completed')
        self.assertEqual(inquiry_response.data['order_id'], order.pk)
        self.assertTrue(inquiry_response.data['can_chat'])
        self.assertEqual(inquiry_response.data['conversation_id'], accepted.data['conversation_id'])
        self.assertEqual(self.client.get('/api/orders/?status=completed').data, [response.data])
        self.assertEqual(self.client.get(f'/api/orders/{order.pk}/').data, response.data)
        self.crop.refresh_from_db()
        self.assertEqual(self.crop.quantity, Decimal('8'))
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(OrderStatusHistory.objects.filter(order=order, status='completed').count(), 1)
        self.assertEqual(Notification.objects.filter(
            related_id=order.pk, notification_type='system', user=self.farmer,
        ).count(), 1)

    def test_completion_does_not_overwrite_inconsistent_inquiry(self):
        order = self._create_order()
        order.status = 'delivered'
        order.save(update_fields=['status'])
        order.inquiry.status = 'rejected'
        order.inquiry.save(update_fields=['status'])
        self.client.force_authenticate(user=self.buyer)
        response = self.client.patch(
            f'/api/orders/{order.pk}/status/', {'status': 'completed'}, format='json',
        )
        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, 'delivered')
        self.assertEqual(order.inquiry.status, 'rejected')
        self.assertFalse(order.history.exists())
        self.assertFalse(Notification.objects.exists())

    def test_completion_failure_rolls_back_order_and_inquiry(self):
        order = self._create_order()
        order.status = 'delivered'
        order.save(update_fields=['status'])
        self.client.force_authenticate(user=self.buyer)
        with patch('inquiries.views._notify_order_status', side_effect=RuntimeError('failure')):
            with self.assertRaises(RuntimeError):
                self.client.patch(f'/api/orders/{order.pk}/status/', {'status': 'completed'}, format='json')
        order.refresh_from_db()
        order.inquiry.refresh_from_db()
        self.assertEqual(order.status, 'delivered')
        self.assertEqual(order.inquiry.status, 'accepted')
        self.assertFalse(OrderStatusHistory.objects.filter(order=order).exists())

    def test_completion_unauthorized_and_cancel_after_completion(self):
        order = self._create_order()
        order.status = 'delivered'
        order.save(update_fields=['status'])
        for user, code in ((self.farmer, 403), (self.other_buyer, 404)):
            self.client.force_authenticate(user=user)
            response = self.client.patch(f'/api/orders/{order.pk}/status/', {'status': 'completed'}, format='json')
            self.assertEqual(response.status_code, code)
        self.client.force_authenticate(user=self.buyer)
        self.assertEqual(self.client.patch(f'/api/orders/{order.pk}/status/', {'status': 'completed'}, format='json').status_code, 200)
        response = self.client.post(f'/api/orders/{order.pk}/cancel/', {'reason': 'Changed mind'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.crop.refresh_from_db()
        self.assertEqual(self.crop.quantity, Decimal('10'))

    def test_repeated_cancellation_does_not_restore_stock_twice(self):
        order = self._create_order()
        self.crop.quantity = 0
        self.crop.status = 'sold_out'
        self.crop.save(update_fields=['quantity', 'status'])
        self.client.force_authenticate(user=self.buyer)
        path = f'/api/orders/{order.pk}/cancel/'
        response = self.client.post(path, {'reason': 'Changed mind'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'cancelled')
        self.assertEqual(response.data['inquiry_status'], 'accepted')
        self.assertIsNone(response.data['delivery_date'])
        self.assertEqual(self.client.post(path, {'reason': 'Changed mind'}, format='json').status_code, 400)
        self.crop.refresh_from_db()
        self.assertEqual(self.crop.quantity, Decimal('2'))
        self.assertEqual(OrderStatusHistory.objects.filter(order=order, status='cancelled').count(), 1)
        self.assertEqual(Notification.objects.filter(related_id=order.pk, notification_type='system').count(), 1)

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
            status='sold_out',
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


@skipUnlessDBFeature('has_select_for_update')
class InquiryAcceptanceConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.farmer = User.objects.create_user(username='farmer')
        self.buyer = User.objects.create_user(username='buyer')
        UserProfile.objects.create(user=self.farmer, role='farmer')
        UserProfile.objects.create(user=self.buyer, role='buyer')
        self.crop = Crop.objects.create(
            farmer=self.farmer, name='Wheat', category='grains',
            quantity=Decimal('3'), unit='kg', price_per_unit=Decimal('20'),
            farm_location='Test farm',
        )

    def make_inquiry(self, buyer=None):
        return Inquiry.objects.create(
            crop=self.crop, buyer=buyer or self.buyer, farmer=self.farmer,
            message='Interested', offered_price=Decimal('20'),
            quantity_requested=Decimal('2'),
        )

    def run_concurrently(self, paths):
        barrier = Barrier(2, timeout=10)
        original_get_object = InquiryViewSet.get_object

        def synchronized_get_object(view):
            result = original_get_object(view)
            barrier.wait()
            return result

        def send(path):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(user=User.objects.get(pk=self.farmer.pk))
                return client.patch(path).status_code
            finally:
                close_old_connections()

        with patch.object(InquiryViewSet, 'get_object', synchronized_get_object):
            with ThreadPoolExecutor(max_workers=2) as executor:
                return list(executor.map(send, paths))

    def test_simultaneous_acceptance_of_same_inquiry(self):
        inquiry = self.make_inquiry()
        path = f'/api/inquiries/{inquiry.id}/accept/'
        self.assertEqual(sorted(self.run_concurrently([path, path])), [200, 400])
        inquiry.refresh_from_db()
        self.crop.refresh_from_db()
        self.assertEqual(inquiry.status, 'accepted')
        self.assertEqual(self.crop.quantity, Decimal('1'))
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderStatusHistory.objects.count(), 1)
        self.assertEqual(Conversation.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def race_order_updates(self, initial_status, actions):
        inquiry = self.make_inquiry()
        client = APIClient()
        client.force_authenticate(user=self.farmer)
        accepted = client.patch(f'/api/inquiries/{inquiry.pk}/accept/')
        self.assertEqual(accepted.status_code, 200)
        order = Order.objects.get(pk=accepted.data['order_id'])
        self.assertIsNone(order.delivery_date)
        order.status = initial_status
        order.save(update_fields=['status'])
        barrier = Barrier(2, timeout=10)

        def send(action):
            try:
                client = APIClient()
                actor = self.farmer if action == 'delivered' else self.buyer
                client.force_authenticate(user=User.objects.get(pk=actor.pk))
                barrier.wait()
                if action == 'cancelled':
                    return client.post(
                        f'/api/orders/{order.pk}/cancel/', {'reason': 'Changed plans'}, format='json',
                    )
                return client.patch(
                    f'/api/orders/{order.pk}/status/', {'status': action}, format='json',
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(send, actions))
        self.assertCountEqual([r.status_code for r in responses], [200, 400])
        success = next(r for r in responses if r.status_code == 200)
        order.refresh_from_db()
        self.crop.refresh_from_db()
        self.assertIn(order.status, actions)
        self.assertEqual(success.data['status'], order.status)
        self.assertEqual(success.data['inquiry_status'], order.inquiry.status)
        self.assertEqual(self.crop.quantity, 3 if order.status == 'cancelled' else 1)
        self.assertEqual(order.inquiry.status, 'completed' if order.status == 'completed' else 'accepted')
        self.assertEqual(list(order.history.values_list('status', flat=True)), ['confirmed', order.status])
        notice = Notification.objects.get(related_id=order.pk, notification_type='system')
        self.assertEqual(notice.user, self.buyer if order.status == 'delivered' else self.farmer)
        self.assertIn(order.status, notice.message)
        self.assertEqual(Message.objects.count(), 1)

    def test_concurrent_completion_only_updates_once(self):
        self.race_order_updates('delivered', ('completed', 'completed'))

    def test_concurrent_cancellation_only_restores_stock_once(self):
        self.race_order_updates('ready', ('cancelled', 'cancelled'))

    def test_delivery_and_cancellation_are_mutually_exclusive(self):
        self.race_order_updates('ready', ('delivered', 'cancelled'))

    def test_simultaneous_duplicate_inquiry_creation(self):
        barrier = Barrier(2, timeout=10)

        def send(_):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(user=User.objects.get(pk=self.buyer.pk))
                barrier.wait()
                return client.post('/api/inquiries/', {
                    'crop': self.crop.pk, 'message': 'Interested',
                    'quantity_requested': '2', 'offered_price': '20',
                }, format='json').status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(send, range(2))), [201, 400])
        self.assertEqual(Inquiry.objects.filter(status='pending').count(), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_simultaneous_acceptances_cannot_oversell(self):
        other_buyer = User.objects.create_user(username='other-buyer')
        first, second = self.make_inquiry(), self.make_inquiry(buyer=other_buyer)
        paths = [f'/api/inquiries/{item.pk}/accept/' for item in (first, second)]
        self.assertEqual(sorted(self.run_concurrently(paths)), [200, 400])
        self.crop.refresh_from_db()
        self.assertEqual(self.crop.quantity, Decimal('1'))
        self.assertEqual(Inquiry.objects.filter(status='accepted').count(), 1)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderStatusHistory.objects.count(), 1)
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_acceptance_and_rejection_cannot_both_succeed(self):
        inquiry = self.make_inquiry()
        paths = [f'/api/inquiries/{inquiry.pk}/{action}/' for action in ('accept', 'reject')]
        self.assertEqual(sorted(self.run_concurrently(paths)), [200, 400])
        inquiry.refresh_from_db()
        self.crop.refresh_from_db()
        self.assertEqual(Notification.objects.count(), 1)
        if inquiry.status == 'accepted':
            self.assertEqual(self.crop.quantity, Decimal('1'))
            self.assertEqual(Order.objects.count(), 1)
            self.assertEqual(Message.objects.count(), 1)
        else:
            self.assertEqual(inquiry.status, 'rejected')
            self.assertEqual(self.crop.quantity, Decimal('3'))
            self.assertFalse(Order.objects.exists())
            self.assertFalse(Message.objects.exists())
