from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from rest_framework.test import APIClient

from accounts.models import UserProfile
from accounts.serializers import UserProfileSerializer
from crops.models import Crop
from crops.serializers import CropSerializer
from notifications_app.models import Notification

from .models import Inquiry, Order, Review
from .ratings import with_farmer_ratings


class ReviewFixtures:
    def make_user(self, name, role, **kwargs):
        user = User.objects.create_user(username=name, email=f'{name}@example.com', **kwargs)
        UserProfile.objects.create(user=user, role=role, is_email_verified=True)
        return user

    def setUp(self):
        self.client = APIClient()
        self.farmer = self.make_user('farmer', 'farmer')
        self.buyer = self.make_user('buyer', 'buyer')
        self.other_buyer = self.make_user('other-buyer', 'buyer')
        self.other_farmer = self.make_user('other-farmer', 'farmer')
        self.crop = Crop.objects.create(
            farmer=self.farmer, name='Wheat', category='grains', quantity=10,
            price_per_unit=20, farm_location='Test farm',
        )
        self.order = self.make_order()
        self.url = f'/api/orders/{self.order.pk}/review/'
        self.client.force_authenticate(self.buyer)

    def make_order(self, **kwargs):
        inquiry = Inquiry.objects.create(
            crop=self.crop, buyer=self.buyer, farmer=self.farmer, message='Test',
            offered_price=20, quantity_requested=2, status='completed',
        )
        return Order.objects.create(
            inquiry=inquiry, crop=self.crop, buyer=self.buyer, farmer=self.farmer,
            quantity=2, price_per_unit=20, total_price=40, status=kwargs.get('status', 'completed'),
        )

    def make_review(self, rating=4, **kwargs):
        return Review.objects.create(
            order=kwargs.pop('order', self.order), buyer=self.buyer, farmer=self.farmer,
            rating=rating, **kwargs,
        )


@override_settings(PRIMARY_ADMIN_EMAIL='admin@example.com')
class ReviewAPITests(ReviewFixtures, TestCase):
    def test_create_contract_and_notification_without_order_side_effects(self):
        before = Order.objects.values().get(pk=self.order.pk)
        inquiry_before = Inquiry.objects.values().get(pk=self.order.inquiry_id)
        response = self.client.post(self.url, {'rating': 5, 'comment': 'Great produce'}, format='json')
        self.assertEqual(response.status_code, 201)
        review = Review.objects.get()
        self.assertEqual(set(response.data), {
            'id', 'order', 'buyer', 'farmer', 'rating', 'comment', 'farmer_reply',
            'is_hidden', 'created_at', 'updated_at',
        })
        self.assertEqual((review.order_id, review.buyer_id, review.farmer_id), (self.order.pk, self.buyer.pk, self.farmer.pk))
        self.assertFalse(review.is_hidden)
        notice = Notification.objects.get()
        self.assertEqual((notice.user_id, notice.notification_type, notice.related_id), (self.farmer.pk, 'system', self.order.pk))
        self.assertIn('5/5', notice.message)
        self.assertEqual(before, Order.objects.values().get(pk=self.order.pk))
        self.assertEqual(inquiry_before, Inquiry.objects.values().get(pk=self.order.inquiry_id))

    def test_optional_comment(self):
        self.assertEqual(self.client.post(self.url, {'rating': 1}).status_code, 201)
        self.assertEqual(Review.objects.get().comment, '')

    def test_repeated_review_is_clear_400_and_notifies_once(self):
        self.assertEqual(self.client.post(self.url, {'rating': 4}).status_code, 201)
        result = self.client.post(self.url, {'rating': 2})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.data, {'error': 'This order already has a review.'})
        self.assertEqual(Review.objects.get().rating, 4)
        self.assertEqual(Notification.objects.count(), 1)

    def test_unique_integrity_error_is_caught_after_savepoint(self):
        self.make_review()
        # Simulate a concurrent insert after the preflight existence check.
        from django.db.models.query import QuerySet
        original = QuerySet.exists
        checks = 0

        def exists(queryset):
            nonlocal checks
            if queryset.model is Review:
                checks += 1
                if checks == 1:
                    return False
            return original(queryset)

        with patch.object(QuerySet, 'exists', exists):
            result = self.client.post(self.url, {'rating': 3})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.data['error'], 'This order already has a review.')
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 0)

    def test_notification_failure_rolls_back_review(self):
        with patch('inquiries.review_views.Notification.objects.create', side_effect=RuntimeError('unavailable')):
            with self.assertRaises(RuntimeError):
                self.client.post(self.url, {'rating': 3})
        self.assertFalse(Review.objects.exists())

    def test_rating_and_comment_validation(self):
        for rating in (0, 6, -1, 1.5, 'bad', None, True):
            with self.subTest(rating=rating):
                result = self.client.post(self.url, {'rating': rating}, format='json')
                self.assertEqual(result.status_code, 400)
                self.assertIn('rating', result.data)
        self.assertEqual(self.client.post(self.url, {}).status_code, 400)
        result = self.client.post(self.url, {'rating': 4, 'comment': 'x' * 501})
        self.assertEqual(result.status_code, 400)
        self.assertIn('comment', result.data)
        self.assertFalse(Review.objects.exists())
        self.assertEqual(self.client.post(self.url, {'rating': 5, 'comment': 'x' * 500}).status_code, 201)

    def test_each_noncompleted_status_is_rejected(self):
        for state in ('confirmed', 'ready', 'delivered', 'cancelled'):
            Order.objects.filter(pk=self.order.pk).update(status=state)
            result = self.client.post(self.url, {'rating': 5})
            self.assertEqual(result.status_code, 400, state)
            self.assertIn('completed', result.data['error'])
        self.assertFalse(Review.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_only_order_buyer_can_create(self):
        for user, code in ((self.farmer, 403), (self.other_farmer, 403), (self.other_buyer, 404)):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.post(self.url, {'rating': 5}).status_code, code)
        self.assertFalse(Review.objects.exists())

    def test_ineligible_accounts_cannot_write_reviews(self):
        for field in ('is_staff', 'is_superuser'):
            setattr(self.buyer, field, True)
            self.assertEqual(self.client.post(self.url, {'rating': 5}).status_code, 403)
            setattr(self.buyer, field, False)
        self.buyer.is_active = False
        self.assertEqual(self.client.post(self.url, {'rating': 5}).status_code, 403)
        self.buyer.is_active = True
        self.buyer.profile.is_email_verified = False
        self.assertEqual(self.client.post(self.url, {'rating': 5}).status_code, 403)
        self.buyer.profile.delete()
        self.buyer = User.objects.get(pk=self.buyer.pk)
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.client.post(self.url, {'rating': 5}).status_code, 403)

    def test_protected_fields_are_not_client_controlled(self):
        result = self.client.post(self.url, {
            'rating': 4, 'buyer': self.other_buyer.pk, 'farmer': self.other_farmer.pk,
            'order': self.make_order().pk, 'is_hidden': True, 'farmer_reply': 'forged',
        }, format='json')
        self.assertEqual(result.status_code, 201)
        review = Review.objects.get()
        self.assertEqual((review.order_id, review.buyer_id, review.farmer_id), (self.order.pk, self.buyer.pk, self.farmer.pk))
        self.assertFalse(review.is_hidden)
        self.assertEqual(review.farmer_reply, '')

    def test_order_review_read_is_private_to_participants_and_missing_is_404(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.make_review(is_hidden=True)
        for user, status in ((self.buyer, 200), (self.farmer, 200), (self.other_buyer, 404), (self.other_farmer, 404)):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(self.url).status_code, status)

    def test_edit_own_review_preserves_reply_and_moderation(self):
        review = self.make_review(is_hidden=True, farmer_reply='Thanks')
        url = f'/api/reviews/{review.pk}/'
        result = self.client.patch(url, {
            'rating': 2, 'comment': 'Updated', 'farmer_reply': 'forged', 'is_hidden': False,
            'buyer': self.other_buyer.pk, 'farmer': self.other_farmer.pk, 'order': self.make_order().pk,
        }, format='json')
        self.assertEqual(result.status_code, 200)
        review.refresh_from_db()
        self.assertEqual((review.rating, review.comment), (2, 'Updated'))
        self.assertTrue(review.is_hidden)
        self.assertEqual(review.farmer_reply, 'Thanks')
        self.assertEqual((review.order_id, review.buyer_id, review.farmer_id), (self.order.pk, self.buyer.pk, self.farmer.pk))
        for invalid in ({'rating': 0}, {'comment': 'x' * 501}):
            self.assertEqual(self.client.patch(url, invalid).status_code, 400)
        for user, code in ((self.other_buyer, 404), (self.farmer, 403)):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.patch(url, {'rating': 3}).status_code, code)
        self.assertEqual(Notification.objects.count(), 0)

    def test_reply_only_by_reviewed_farmer(self):
        review = self.make_review()
        url = f'/api/reviews/{review.pk}/reply/'
        self.assertEqual(self.client.post(url, {'farmer_reply': 'No'}).status_code, 403)
        self.client.force_authenticate(self.other_farmer)
        self.assertEqual(self.client.post(url, {'farmer_reply': 'No'}).status_code, 404)
        self.client.force_authenticate(self.farmer)
        self.assertEqual(self.client.post(url, {}).status_code, 400)
        for reply in ('Thank you', 'Updated reply', ''):
            result = self.client.post(url, {'farmer_reply': reply, 'rating': 1, 'is_hidden': True})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data['farmer_reply'], reply)
        review.refresh_from_db()
        self.assertEqual(review.rating, 4)
        self.assertFalse(review.is_hidden)
        self.assertFalse(Notification.objects.exists())

    def test_admin_hide_and_unhide_preserves_other_fields(self):
        review = self.make_review()
        url = f'/api/admin/reviews/{review.pk}/hide/'
        admin = self.make_user('admin', 'admin', is_staff=True)
        self.client.force_authenticate(admin)
        for hidden in (True, False):
            result = self.client.patch(url, {'is_hidden': hidden, 'rating': 1}, format='json')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data['is_hidden'], hidden)
            self.assertEqual(result.data['rating'], 4)
        for data in ({}, {'is_hidden': 'invalid'}, {'is_hidden': None}):
            self.assertEqual(self.client.patch(url, data, format='json').status_code, 400)

    def test_admin_permission_is_not_weakened(self):
        review = self.make_review()
        url = f'/api/admin/reviews/{review.pk}/hide/'
        wrong_admin = self.make_user('wrong-admin', 'admin', is_staff=True, is_superuser=True)
        primary = self.make_user('admin', 'admin', is_staff=True)
        for user in (self.buyer, self.farmer, wrong_admin):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.patch(url, {'is_hidden': True}, format='json').status_code, 403)
        self.client.force_authenticate(primary)
        for field in ('is_active', 'is_staff'):
            setattr(primary, field, False)
            self.assertEqual(self.client.patch(url, {'is_hidden': True}, format='json').status_code, 403)
            setattr(primary, field, True)
        primary.profile.is_email_verified = False
        self.assertEqual(self.client.patch(url, {'is_hidden': True}, format='json').status_code, 403)
        primary.profile.is_email_verified = True
        primary.profile.role = 'buyer'
        self.assertEqual(self.client.patch(url, {'is_hidden': True}, format='json').status_code, 403)
        with override_settings(PRIMARY_ADMIN_EMAIL=''):
            self.assertEqual(self.client.patch(url, {'is_hidden': True}, format='json').status_code, 403)
        review.refresh_from_db()
        self.assertFalse(review.is_hidden)

    def test_anonymous_requests_require_authentication(self):
        review = self.make_review()
        self.client.force_authenticate(None)
        for method, url, data in (
            ('post', self.url, {'rating': 5}), ('get', self.url, {}),
            ('patch', f'/api/reviews/{review.pk}/', {'rating': 3}),
            ('post', f'/api/reviews/{review.pk}/reply/', {'farmer_reply': 'Hi'}),
            ('get', f'/api/farmers/{self.farmer.pk}/reviews/', {}),
            ('patch', f'/api/admin/reviews/{review.pk}/hide/', {'is_hidden': True}),
        ):
            self.assertEqual(getattr(self.client, method)(url, data).status_code, 401)

    def test_pagination_and_hidden_review_averages(self):
        self.make_review(rating=5)
        second = self.make_review(rating=2, order=self.make_order())
        self.make_review(rating=1, order=self.make_order(), is_hidden=True)
        url = f'/api/farmers/{self.farmer.pk}/reviews/'
        result = self.client.get(url, {'page_size': 1})
        self.assertEqual(result.status_code, 200)
        self.assertEqual((result.data['count'], result.data['rating_count'], result.data['avg_rating']), (2, 2, 3.5))
        self.assertEqual(len(result.data['results']), 1)
        self.assertEqual(result.data['results'][0]['id'], second.pk)
        self.assertIsNotNone(result.data['next'])
        self.assertIsNone(result.data['previous'])
        self.assertEqual(len(self.client.get(url, {'page_size': 1, 'page': 2}).data['results']), 1)
        Review.objects.update(is_hidden=True)
        empty = self.client.get(url).data
        self.assertEqual((empty['count'], empty['rating_count'], empty['avg_rating'], empty['results']), (0, 0, None, []))
        self.assertEqual(self.client.get(f'/api/farmers/{self.buyer.pk}/reviews/').status_code, 404)
        self.assertEqual(self.client.get('/api/farmers/999999/reviews/').status_code, 404)

    def test_profile_crop_and_favourites_ratings_track_edits_and_hiding(self):
        review = self.make_review(5)
        self.make_review(3, order=self.make_order())
        self.make_review(1, order=self.make_order(), is_hidden=True)

        def assert_summaries(average, count):
            self.client.force_authenticate(self.farmer)
            profile = self.client.get('/api/profile/').data
            profile_update = self.client.put('/api/profile/', {'phone': '123'}).data['data']
            detail = self.client.get(f'/api/crops/{self.crop.pk}/').data
            marketplace = self.client.get('/api/crops/marketplace/').data['results'][0]
            self.client.force_authenticate(self.buyer)
            added = self.client.post('/api/crops/favourites/', {'crop_id': self.crop.pk}).data['crop']
            favourite = self.client.get('/api/crops/favourites/').data['results'][0]['crop']
            for data in (profile, profile_update, detail, marketplace, added, favourite):
                self.assertEqual((data['avg_rating'], data['rating_count']), (average, count))

        assert_summaries(4.0, 2)
        self.client.patch(f'/api/reviews/{review.pk}/', {'rating': 1})
        assert_summaries(2.0, 2)
        Review.objects.filter(pk=review.pk).update(is_hidden=True)
        assert_summaries(3.0, 1)

    def test_new_and_updated_crop_include_farmer_rating(self):
        self.make_review(5)
        self.client.force_authenticate(self.farmer)
        result = self.client.post('/api/crops/', {
            'name': 'Rice', 'category': 'grains', 'quantity': '10', 'price_per_unit': '20',
            'farm_location': 'Test farm',
        })
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data['data']['avg_rating'], 5.0)
        updated = self.client.patch(f'/api/crops/{self.crop.pk}/', {'name': 'Fresh wheat'})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['data']['rating_count'], 1)

    def test_annotation_serialization_does_not_query_per_row(self):
        self.make_review(4)
        for number in range(5):
            farmer = self.make_user(f'farmer-{number}', 'farmer')
            Crop.objects.create(farmer=farmer, name='Crop', category='grains', quantity=1, price_per_unit=1, farm_location='Farm')
        with self.assertNumQueries(2):
            crops = CropSerializer(with_farmer_ratings(Crop.objects.select_related('farmer').prefetch_related('images'), 'farmer_id'), many=True).data
        self.assertEqual(len(crops), 6)
        with self.assertNumQueries(1):
            profiles = UserProfileSerializer(with_farmer_ratings(UserProfile.objects.select_related('user'), 'user_id'), many=True).data
        self.assertEqual(len(profiles), 9)

    def test_model_and_database_rating_constraints(self):
        for rating in (0, 6):
            review = Review(order=self.order, buyer=self.buyer, farmer=self.farmer, rating=rating)
            with self.assertRaises(ValidationError):
                review.full_clean()
            with self.assertRaises(IntegrityError), transaction.atomic():
                review.save()
        self.make_review()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_review()


class ConcurrentReviewTests(ReviewFixtures, TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_simultaneous_submissions_create_one_review_and_one_notification(self):
        barrier = Barrier(2)

        def submit(rating):
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=self.buyer.pk))
                barrier.wait(timeout=10)
                response = client.post(self.url, {'rating': rating})
                return response.status_code, response.data
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (3, 5)))
        self.assertEqual(sorted(code for code, _ in results), [201, 400])
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual([data for code, data in results if code == 400], [{'error': 'This order already has a review.'}])

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_edit_reply_and_hide_preserve_each_other(self):
        review = self.make_review()
        admin = self.make_user('admin', 'admin', is_staff=True)
        barrier = Barrier(3)

        def update(action):
            user, method, url, payload = action
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=user.pk))
                barrier.wait(timeout=10)
                return getattr(client, method)(url, payload, format='json').status_code
            finally:
                connections.close_all()

        actions = (
            (self.buyer, 'patch', f'/api/reviews/{review.pk}/', {'rating': 2}),
            (self.farmer, 'post', f'/api/reviews/{review.pk}/reply/', {'farmer_reply': 'Thanks'}),
            (admin, 'patch', f'/api/admin/reviews/{review.pk}/hide/', {'is_hidden': True}),
        )
        with override_settings(PRIMARY_ADMIN_EMAIL='admin@example.com'), ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(list(pool.map(update, actions)), [200, 200, 200])
        review.refresh_from_db()
        self.assertEqual((review.rating, review.farmer_reply, review.is_hidden), (2, 'Thanks', True))
