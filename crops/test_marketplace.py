from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from accounts.models import UserProfile
from inquiries.models import Inquiry, Order, Review
from inquiries.ratings import with_farmer_ratings

from .models import Crop
from .serializers import CropSerializer


class MarketplaceTests(TestCase):
    url = '/api/crops/marketplace/'

    @classmethod
    def setUpTestData(cls):
        cls.buyer = cls.make_user('buyer', 'buyer')
        cls.high = cls.make_user('high', 'farmer', first_name='Ayesha', last_name='Khan')
        cls.low = cls.make_user('low', 'farmer')
        cls.unrated = cls.make_user('unrated', 'farmer')
        cls.hidden = cls.make_user('hidden', 'farmer')
        cls.carrot = cls.make_crop(cls.high, 'Carrot', 'vegetables', 30, 'Lahore', date(2027, 6, 1), description='Fresh organic roots')
        cls.wheat = cls.make_crop(cls.high, 'Wheat', 'grains', 20, 'Faisalabad', date(2027, 5, 1))
        cls.tomato = cls.make_crop(cls.low, 'Tomato', 'vegetables', 10, 'lahore', date(2027, 6, 15))
        cls.rice = cls.make_crop(cls.unrated, 'Rice', 'grains', 50, 'Lahore', None)
        cls.corn = cls.make_crop(cls.hidden, 'Corn', 'grains', 40, 'Karachi', date(2027, 7, 1))
        cls.draft = cls.make_crop(cls.high, 'Draft', 'grains', 1, 'Lahore', None, status='draft')
        cls.sold = cls.make_crop(cls.high, 'Sold', 'grains', 1, 'Lahore', None, status='sold_out', quantity=0)
        cls.empty_draft = cls.make_crop(cls.high, 'Empty draft', 'grains', 1, 'Lahore', None, status='draft', quantity=0)
        cls.review(cls.carrot, 5)
        cls.review(cls.wheat, 4)
        cls.review(cls.carrot, 1, hidden=True)
        cls.review(cls.tomato, 2)
        cls.review(cls.tomato, 5, hidden=True)
        cls.review(cls.corn, 5, hidden=True)

    @classmethod
    def make_user(cls, username, role, **kwargs):
        user = User.objects.create_user(username=username, email=f'{username}@example.com', **kwargs)
        UserProfile.objects.create(user=user, role=role, is_email_verified=True)
        return user

    @classmethod
    def make_crop(cls, farmer, name, category, price, city, harvest, **kwargs):
        return Crop.objects.create(
            farmer=farmer, name=name, category=category, price_per_unit=price,
            farm_location=city, estimated_harvest_date=harvest,
            quantity=kwargs.pop('quantity', 10), **kwargs,
        )

    @classmethod
    def review(cls, crop, rating, hidden=False):
        inquiry = Inquiry.objects.create(
            crop=crop, buyer=cls.buyer, farmer=crop.farmer, message='Test',
            quantity_requested=1, offered_price=1, status='completed',
        )
        order = Order.objects.create(
            inquiry=inquiry, crop=crop, buyer=cls.buyer, farmer=crop.farmer,
            quantity=1, price_per_unit=1, total_price=1, status='completed',
        )
        return Review.objects.create(order=order, buyer=cls.buyer, farmer=crop.farmer, rating=rating, is_hidden=hidden)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.buyer)

    def response(self, **params):
        result = self.client.get(self.url, params)
        self.assertEqual(result.status_code, 200, result.data)
        return result.data

    def ids(self, **params):
        return [item['id'] for item in self.response(**params)['results']]

    def test_response_shape_and_existing_crop_fields_are_unchanged(self):
        result = self.response()
        self.assertEqual(set(result), {'count', 'next', 'previous', 'results'})
        self.assertEqual(result['count'], 5)
        self.assertIsNone(result['next'])
        self.assertIsNone(result['previous'])
        expected = CropSerializer(with_farmer_ratings(
            Crop.objects.select_related('farmer'), 'farmer_id',
        ).get(pk=self.corn.pk)).data
        self.assertEqual(result['results'][0], expected)

    def test_authentication_and_existing_farmer_access_are_preserved(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.client.force_authenticate(self.high)
        self.assertEqual(self.response()['count'], 5)

    def test_search_matches_crop_description_and_farmer_names_case_insensitively(self):
        for query, expected in (
            ('cArR', [self.carrot.pk]), ('ROOTS', [self.carrot.pk]),
            ('ayesHa', [self.wheat.pk, self.carrot.pk]),
            ('KHAN', [self.wheat.pk, self.carrot.pk]),
            ('low', [self.tomato.pk]), ('missing', []),
        ):
            with self.subTest(search=query):
                self.assertEqual(self.ids(search=query), expected)
        self.assertEqual(len(self.ids(search='  ')), 5)

    def test_category_iexact_is_not_a_substring(self):
        self.assertEqual(set(self.ids(category=' GrAiNs ')), {self.wheat.pk, self.rice.pk, self.corn.pk})
        self.assertEqual(self.ids(category='grain'), [])
        self.assertEqual(len(self.ids(category='')), 5)

    def test_city_matches_existing_farm_location_icontains(self):
        self.assertEqual(set(self.ids(city=' LAHORE ')), {self.carrot.pk, self.tomato.pk, self.rice.pk})
        self.assertEqual(set(self.ids(city='lah')), {self.carrot.pk, self.tomato.pk, self.rice.pk})
        self.assertEqual(self.ids(city='unknown'), [])

    def test_city_matches_mixed_case_and_full_addresses(self):
        matches = [
            self.make_crop(self.high, f'City crop {index}', 'vegetables', 25, location, date(2027, 6, 1))
            for index, location in enumerate(('Multan', 'multan', 'Gulgasht, Multan, Punjab, Pakistan'))
        ]
        self.assertEqual(set(self.ids(city='  Multan  ')), {crop.pk for crop in matches})
        self.assertNotIn(self.carrot.pk, self.ids(city='Multan'))

        params = {
            'city': ' Multan ', 'category': 'VEGETABLES', 'min_price': '25', 'max_price': '25',
            'min_rating': '4.5', 'harvest_from': '2027-06-01', 'harvest_to': '2027-06-01',
            'in_stock': 'true', 'ordering': 'price', 'page_size': '2',
        }
        first = self.response(**params)
        self.assertEqual(first['count'], 3)
        self.assertEqual([item['id'] for item in first['results']], [crop.pk for crop in matches[:2]])
        query = parse_qs(urlsplit(first['next']).query)
        for field, value in params.items():
            self.assertEqual(query[field], [value])
        second = self.client.get(first['next'])
        self.assertEqual(second.status_code, 200)
        self.assertEqual([item['id'] for item in second.data['results']], [matches[2].pk])
        self.assertEqual(self.client.get(second.data['previous']).data, first)

    def test_empty_city_is_ignored(self):
        expected = self.response(category='grains', ordering='price')
        for value in ('', '   ', '\t\n'):
            with self.subTest(city=value):
                self.assertEqual(self.response(city=value, category='grains', ordering='price'), expected)

    def test_city_length_limit_applies_after_whitespace_is_stripped(self):
        location = 'a' * 100
        crop = self.make_crop(self.high, 'Long location', 'grains', 5, location, None)
        self.assertEqual(self.ids(city=f'  {location}  '), [crop.pk])
        response = self.client.get(self.url, {'city': 'a' * 101})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(str(response.data['city'][0]), 'Ensure this field has no more than 100 characters.')

    def test_price_bounds_are_inclusive_and_can_be_used_independently(self):
        self.assertEqual(set(self.ids(min_price='30')), {self.carrot.pk, self.corn.pk, self.rice.pk})
        self.assertEqual(set(self.ids(max_price='20.00')), {self.tomato.pk, self.wheat.pk})
        self.assertEqual(self.ids(min_price='30', max_price='30'), [self.carrot.pk])
        self.assertEqual(self.ids(min_price='0', max_price='0'), [])

    def test_harvest_bounds_are_inclusive_and_exclude_null_dates(self):
        self.assertEqual(set(self.ids(harvest_from='2027-06-01')), {self.carrot.pk, self.tomato.pk, self.corn.pk})
        self.assertEqual(set(self.ids(harvest_to='2027-06-01')), {self.carrot.pk, self.wheat.pk})
        self.assertEqual(self.ids(harvest_from='2027-06-01', harvest_to='2027-06-01'), [self.carrot.pk])

    def test_min_rating_uses_all_visible_farmer_reviews_and_excludes_unrated(self):
        self.assertEqual(set(self.ids(min_rating='4.5')), {self.carrot.pk, self.wheat.pk})
        self.assertEqual(set(self.ids(min_rating='2')), {self.carrot.pk, self.wheat.pk, self.tomato.pk})
        self.assertEqual(self.ids(min_rating='4.6'), [])
        for item in self.response(min_rating='4')['results']:
            self.assertEqual((item['avg_rating'], item['rating_count']), (4.5, 2))
        Review.objects.filter(farmer=self.high).update(is_hidden=True)
        self.assertEqual(self.ids(min_rating='3'), [])

    def test_active_positive_stock_rule_cannot_be_bypassed(self):
        for params in ({}, {'in_stock': 'true'}, {'in_stock': '1'}, {'in_stock': 'TRUE'}, {'status': 'draft'}):
            result = self.response(**params)
            self.assertEqual(result['count'], 5)
            self.assertTrue(all(item['status'] == 'active' and float(item['quantity']) > 0 for item in result['results']))
        for value in ('false', '0', 'FALSE'):
            self.assertEqual(self.response(in_stock=value)['count'], 0)
        self.assertEqual(self.ids(search='Draft'), [])
        self.assertEqual(self.ids(search='Sold'), [])

    def test_combined_filters_use_and_semantics(self):
        self.assertEqual(self.ids(
            search='root', category='VEGETABLES', city='lahore', min_price='20', max_price='40',
            harvest_from='2027-05-01', harvest_to='2027-06-15', min_rating='4.5', in_stock='true',
        ), [self.carrot.pk])
        self.assertEqual(self.ids(category='grains', city='Lahore', min_rating='1'), [])

    def test_all_ordering_options_are_correct_with_nulls_last(self):
        self.assertEqual(self.ids(ordering='price'), [self.tomato.pk, self.wheat.pk, self.carrot.pk, self.corn.pk, self.rice.pk])
        self.assertEqual(self.ids(ordering='-price'), [self.rice.pk, self.corn.pk, self.carrot.pk, self.wheat.pk, self.tomato.pk])
        self.assertEqual(self.ids(ordering='-created_at'), [self.corn.pk, self.rice.pk, self.tomato.pk, self.wheat.pk, self.carrot.pk])
        self.assertEqual(self.ids(ordering='-rating'), [self.wheat.pk, self.carrot.pk, self.tomato.pk, self.corn.pk, self.rice.pk])
        self.assertEqual(self.ids(ordering='-harvest_date'), [self.corn.pk, self.tomato.pk, self.carrot.pk, self.wheat.pk, self.rice.pk])

    def test_ordering_ties_are_stable_across_pages(self):
        Crop.objects.filter(status='active').update(price_per_unit=10, created_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(self.ids(ordering='price'), sorted([self.carrot.pk, self.wheat.pk, self.tomato.pk, self.rice.pk, self.corn.pk]))
        first = self.response(ordering='-created_at', page_size=2)
        second = self.client.get(first['next']).data
        self.assertEqual([i['id'] for i in first['results'] + second['results']], [self.corn.pk, self.rice.pk, self.tomato.pk, self.wheat.pk])

    def test_invalid_numbers_dates_and_orderings_return_field_errors(self):
        for field, values in {
            'min_price': ('bad', '', 'NaN', 'Infinity', '-1', '100000000', '0.001'),
            'max_price': ('bad', '', '-Infinity', 'NaN', '-1'),
            'min_rating': ('bad', '', 'NaN', 'Infinity', '-Infinity', '0', '5.1', '-1'),
            'harvest_from': ('bad', '', '2027-02-30', '01/06/2027', '2027-06-01T00:00:00'),
            'harvest_to': ('bad', '', '2027-13-01'),
            'ordering': ('id', 'rating', 'harvest_date', 'created_at', 'price,-rating', 'farmer__email', ''),
            'in_stock': ('maybe', '', '2'),
            'page': ('bad', '0', '-1', '1.5', ''),
            'page_size': ('bad', '0', '-1', '1.5', ''),
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.client.get(self.url, {field: value})
                    self.assertEqual(response.status_code, 400, response.data)
                    self.assertIn(field, response.data)

    def test_reversed_ranges_return_clear_errors(self):
        for params, field, text in (
            ({'min_price': '30', 'max_price': '20'}, 'max_price', 'min_price'),
            ({'harvest_from': '2027-06-02', 'harvest_to': '2027-06-01'}, 'harvest_to', 'harvest_from'),
        ):
            result = self.client.get(self.url, params)
            self.assertEqual(result.status_code, 400)
            self.assertIn(text, str(result.data[field]))

    def test_page_links_preserve_every_filter_and_ordering(self):
        params = {
            'search': 'a', 'category': 'vegetables', 'city': 'Lahore', 'min_price': '10', 'max_price': '30',
            'harvest_from': '2027-06-01', 'harvest_to': '2027-06-30', 'min_rating': '1',
            'in_stock': 'true', 'ordering': 'price', 'page_size': '1',
        }
        first = self.response(**params)
        self.assertEqual(first['count'], 2)
        self.assertEqual(first['results'][0]['id'], self.tomato.pk)
        self.assertIsNone(first['previous'])
        parsed = parse_qs(urlsplit(first['next']).query)
        for key, value in params.items():
            self.assertEqual(parsed[key], [value])
        self.assertEqual(parsed['page'], ['2'])
        second = self.client.get(first['next'])
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.data['results'][0]['id'], self.carrot.pk)
        self.assertIsNone(second.data['next'])
        self.assertEqual(self.client.get(second.data['previous']).data, first)

    def test_page_size_default_and_cap_and_empty_results(self):
        for number in range(51):
            self.make_crop(self.high, f'Extra {number}', 'grains', 1, 'Lahore', None)
        self.assertEqual(len(self.response()['results']), 20)
        self.assertEqual(len(self.response(page_size=1000)['results']), 50)
        self.assertEqual(len(self.response(page_size=50, page=2)['results']), 6)
        empty = self.response(search='No matching crop')
        self.assertEqual(empty, {'count': 0, 'next': None, 'previous': None, 'results': []})
        self.assertEqual(self.client.get(self.url, {'page': 100}).status_code, 404)

    def test_rating_and_farmer_serialization_use_constant_queries(self):
        with CaptureQueriesContext(connection) as first:
            self.response(page_size=50, min_rating=1)
        for number in range(10):
            farmer = self.make_user(f'extra-{number}', 'farmer')
            crop = self.make_crop(farmer, 'Extra', 'grains', 2, 'Lahore', None)
            self.review(crop, 3)
        with CaptureQueriesContext(connection) as second:
            result = self.response(page_size=50, min_rating=1)
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertEqual(result['count'], 13)

    def test_postgresql_migration_creates_expected_partial_indexes(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL index definitions only')
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename IN ('crops_crop', 'inquiries_review')")
            indexes = dict(cursor.fetchall())
        for name in ('category', 'city', 'price', 'created', 'harvest'):
            definition = indexes[f'crop_market_{name}_idx']
            self.assertIn('WHERE', definition)
            self.assertIn('active', definition)
            self.assertIn('quantity >', definition)
        self.assertIn('upper', indexes['crop_market_category_idx'])
        self.assertIn('upper', indexes['crop_market_city_idx'])
        self.assertIn('INCLUDE (rating)', indexes['review_visible_farmer_idx'])
        self.assertIn('NOT is_hidden', indexes['review_visible_farmer_idx'])
