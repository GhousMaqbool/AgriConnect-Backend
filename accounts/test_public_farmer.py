from datetime import datetime, timezone

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from accounts.models import UserProfile
from accounts.public_farmer import FarmerPublicProfileSerializer
from crops.models import Crop
from crops.serializers import CropSerializer
from inquiries.models import Inquiry, Order, Review
from inquiries.ratings import with_farmer_ratings


@override_settings(PRIMARY_ADMIN_EMAIL='admin@example.com', STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class FarmerPublicProfileTests(TestCase):
    @classmethod
    def make_user(cls, name, role='farmer', **kwargs):
        user = User.objects.create_user(username=name, email=f'{name}@example.com', **kwargs)
        UserProfile.objects.create(user=user, role=role, is_email_verified=True,
                                   phone='03001234567', address='House 42, Private Street, Multan')
        return user

    @classmethod
    def make_crop(cls, farmer, **kwargs):
        return Crop.objects.create(farmer=farmer, name='Wheat', category='grains',
                                   quantity=kwargs.pop('quantity', 10), price_per_unit=25,
                                   farm_location='Multan', **kwargs)

    @classmethod
    def make_order(cls, farmer, crop, status='completed', rating=None, hidden=False):
        inquiry = Inquiry.objects.create(buyer=cls.buyer, farmer=farmer, crop=crop,
            message='Test only', quantity_requested=1, offered_price=25, status='completed')
        order = Order.objects.create(buyer=cls.buyer, farmer=farmer, crop=crop, inquiry=inquiry,
            quantity=1, price_per_unit=25, total_price=25, status=status)
        if rating is not None:
            Review.objects.create(order=order, buyer=cls.buyer, farmer=farmer, rating=rating, is_hidden=hidden)
        return order

    @classmethod
    def setUpTestData(cls):
        # Keep profile PK different from user PK to catch accidental ID substitution.
        User.objects.create_user(username='no-profile')
        cls.farmer = cls.make_user('farmer', first_name='Ayesha', last_name='Khan',
            date_joined=datetime(2020, 1, 2, 3, 4, tzinfo=timezone.utc))
        cls.buyer = cls.make_user('buyer', role='buyer')
        cls.admin = cls.make_user('admin', role='admin', is_staff=True)
        cls.other = cls.make_user('other')
        cls.active = cls.make_crop(cls.farmer)
        cls.make_crop(cls.farmer, status='draft')
        cls.make_crop(cls.farmer, status='draft', quantity=0)
        cls.sold = cls.make_crop(cls.farmer, status='sold_out', quantity=0)
        cls.make_crop(cls.other)
        cls.make_order(cls.farmer, cls.active, rating=5)
        cls.make_order(cls.farmer, cls.sold, rating=3)
        cls.make_order(cls.farmer, cls.active, rating=1, hidden=True)
        cls.make_order(cls.farmer, cls.active)  # Completed but not reviewed.
        for status in ('confirmed', 'ready', 'delivered', 'cancelled'):
            cls.make_order(cls.farmer, cls.active, status=status)
        cls.make_order(cls.other, cls.active, rating=1)

    def setUp(self):
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(self.buyer)}')
        self.url = f'/api/farmers/{self.farmer.pk}/'
        self.crops_url = self.url + 'crops/'

    def test_only_explicit_public_fields_and_correct_account_id(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        expected = {'id', 'display_name', 'profile_photo_url', 'location', 'member_since',
                    'avg_rating', 'rating_count', 'active_listings_count', 'completed_orders_count'}
        self.assertEqual(set(response.data), expected)
        self.assertEqual(set(FarmerPublicProfileSerializer().fields), expected)
        self.assertNotEqual(self.farmer.pk, self.farmer.profile.pk)
        self.assertEqual(response.data['id'], self.farmer.pk)
        self.assertEqual(response.data['display_name'], 'Ayesha Khan')
        self.assertEqual(response.data['member_since'], '2020-01-02T03:04:00Z')
        for private in ('email', 'phone', 'address', 'password', 'username', 'role', 'email_otp', 'reset_otp', 'token'):
            self.assertNotIn(private, response.data)
        for private in (self.farmer.email, self.farmer.profile.phone, self.farmer.profile.address):
            self.assertNotIn(private, response.content.decode())
        self.assertIsNone(response.data['location'])
        self.assertIsNone(response.data['profile_photo_url'])

    def test_public_location_uses_only_canonical_whole_city_matches(self):
        for address, expected in (
            ('  multan  ', 'Multan'), ('LAHORE', 'Lahore'), ('', None), (None, None),
            ('House 42, Private Street, Multan', None), ('Multan Road, Lahore', None),
            ('farmer@example.com', None), ('03001234567', None), ('Unknown location', None),
        ):
            with self.subTest(address=address):
                UserProfile.objects.filter(user=self.farmer).update(address=address)
                self.assertEqual(self.client.get(self.url).data['location'], expected)

    def test_photo_is_a_url_and_email_username_is_not_a_name_fallback(self):
        self.farmer.profile.profile_image = 'profile_images/public-photo.jpg'
        self.farmer.profile.save(update_fields=['profile_image'])
        self.assertEqual(self.client.get(self.url).data['profile_photo_url'],
                         'http://testserver/media/profile_images/public-photo.jpg')
        User.objects.filter(pk=self.farmer.pk).update(first_name='', last_name='', username=self.farmer.email)
        self.assertEqual(self.client.get(self.url).data['display_name'], 'Farmer')

    def test_counts_do_not_multiply_rows_and_exclude_hidden_reviews(self):
        data = self.client.get(self.url).data
        self.assertEqual((data['avg_rating'], data['rating_count']), (4.0, 2))
        self.assertEqual(data['active_listings_count'], 1)
        self.assertEqual(data['completed_orders_count'], 4)
        self.make_crop(self.farmer)
        self.assertEqual(self.client.get(self.url).data['completed_orders_count'], 4)
        reviews = self.client.get(self.url + 'reviews/').data
        self.assertEqual((reviews['avg_rating'], reviews['rating_count']), (4.0, 2))
        self.assertEqual(reviews['count'], 2)
        Review.objects.filter(farmer=self.farmer).update(is_hidden=True)
        data = self.client.get(self.url).data
        self.assertIsNone(data['avg_rating'])
        self.assertEqual(data['rating_count'], 0)

    def test_empty_farmer_has_zero_counts_and_empty_first_page(self):
        farmer = self.make_user('empty')
        url = f'/api/farmers/{farmer.pk}/'
        data = self.client.get(url).data
        self.assertIsNone(data['avg_rating'])
        self.assertEqual([data[k] for k in ('rating_count', 'active_listings_count', 'completed_orders_count')], [0, 0, 0])
        self.assertEqual(self.client.get(url + 'crops/').data,
                         {'count': 0, 'next': None, 'previous': None, 'results': []})

    def test_all_authenticated_roles_can_read_both_endpoints(self):
        for actor in (self.buyer, self.farmer, self.admin):
            self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(actor)}')
            for url in (self.url, self.crops_url):
                with self.subTest(role=actor.profile.role, url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_unauthenticated_invalid_and_suspended_caller_tokens_are_rejected(self):
        for credentials in ('', 'Bearer invalid'):
            self.client.credentials(HTTP_AUTHORIZATION=credentials)
            for url in (self.url, self.crops_url):
                self.assertEqual(self.client.get(url).status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(self.buyer)}')
        User.objects.filter(pk=self.buyer.pk).update(is_active=False)
        for url in (self.url, self.crops_url):
            self.assertEqual(self.client.get(url).status_code, 401)

    def test_invalid_target_roles_inactive_missing_and_staff_farmers_are_404(self):
        inactive = self.make_user('inactive', is_active=False)
        staff = self.make_user('staff-farmer', is_staff=True)
        superuser = self.make_user('super-farmer', is_superuser=True)
        missing_profile = User.objects.get(username='no-profile')
        for target in (self.buyer.pk, self.admin.pk, inactive.pk, staff.pk, superuser.pk, missing_profile.pk, 999999):
            for suffix in ('', 'crops/'):
                with self.subTest(target=target, suffix=suffix):
                    response = self.client.get(f'/api/farmers/{target}/{suffix}')
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(set(response.data), {'detail'})

    def test_crops_use_shared_serializer_and_only_visible_owned_listings(self):
        for params in ({}, {'status': 'draft', 'farmer': self.other.pk, 'in_stock': 'false'}):
            response = self.client.get(self.crops_url, params)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.data), {'count', 'next', 'previous', 'results'})
            self.assertEqual(response.data['count'], 1)
            row = response.data['results'][0]
            expected = CropSerializer(with_farmer_ratings(Crop.objects.select_related('farmer'), 'farmer_id').get(pk=self.active.pk)).data
            self.assertEqual(row, expected)
            self.assertEqual((row['avg_rating'], row['rating_count']), (4.0, 2))

    def test_pagination_default_cap_links_and_stable_ties(self):
        for _ in range(51):
            self.make_crop(self.farmer)
        Crop.objects.filter(farmer=self.farmer).update(created_at=self.farmer.date_joined)
        first = self.client.get(self.crops_url).data
        self.assertEqual(first['count'], 52)
        self.assertEqual(len(first['results']), 20)
        self.assertIsNone(first['previous'])
        second = self.client.get(first['next']).data
        self.assertEqual(self.client.get(second['previous']).data, first)
        third = self.client.get(second['next']).data
        self.assertIsNone(third['next'])
        ids = [row['id'] for page in (first, second, third) for row in page['results']]
        self.assertEqual(ids, sorted(set(ids), reverse=True))
        self.assertEqual(len(ids), 52)
        self.assertEqual(len(self.client.get(self.crops_url, {'page_size': 500}).data['results']), 50)
        self.assertEqual(self.client.get(self.crops_url, {'page': 99}).status_code, 404)

    def test_pagination_validation_uses_marketplace_field_errors(self):
        for field in ('page', 'page_size'):
            for value in ('0', '-1', '1.5', 'bad', ''):
                response = self.client.get(self.crops_url, {field: value})
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)

    def test_read_only_methods(self):
        for method in ('post', 'put', 'patch', 'delete'):
            for url in (self.url, self.crops_url):
                self.assertEqual(getattr(self.client, method)(url, {'email': 'changed@example.com'}, format='json').status_code, 405)
        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.email, 'farmer@example.com')

    def test_queries_remain_constant_as_listings_orders_and_reviews_grow(self):
        # Exclude JWT's fixed authentication queries to assert endpoint SQL exactly.
        self.client.force_authenticate(self.buyer)
        with CaptureQueriesContext(connection) as profile_before:
            self.assertEqual(self.client.get(self.url).status_code, 200)
        with CaptureQueriesContext(connection) as crops_before:
            self.assertEqual(self.client.get(self.crops_url, {'page_size': 50}).status_code, 200)
        for _ in range(10):
            crop = self.make_crop(self.farmer)
            self.make_order(self.farmer, crop, rating=4)
        with CaptureQueriesContext(connection) as profile_after:
            self.assertEqual(self.client.get(self.url).data['active_listings_count'], 11)
        with CaptureQueriesContext(connection) as crops_after:
            self.assertEqual(len(self.client.get(self.crops_url, {'page_size': 50}).data['results']), 11)
        self.assertEqual((len(profile_before), len(profile_after)), (1, 1))
        self.assertEqual((len(crops_before), len(crops_after)), (4, 4))
