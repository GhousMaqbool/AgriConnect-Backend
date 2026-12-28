from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import User
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import UserProfile
from .models import Crop, FavouriteCrop
from .serializers import CropSerializer


class FavouriteFixtures:
    url = '/api/crops/favourites/'

    def make_user(self, name, role='buyer', **kwargs):
        verified = kwargs.pop('verified', True)
        profile = kwargs.pop('profile', True)
        user = User.objects.create_user(username=name, email=f'{name}@example.com', **kwargs)
        if profile:
            UserProfile.objects.create(user=user, role=role, is_email_verified=verified)
        return user

    def make_crop(self, **kwargs):
        fields = dict(farmer=self.farmer, name='Wheat', category='grains',
                      quantity='10', price_per_unit='20', unit='kg', farm_location='Test farm')
        fields.update(kwargs)
        return Crop.objects.create(**fields)

    def client_for(self, user):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
        return client

    def setUp(self):
        self.farmer = self.make_user('farmer', role='farmer')
        self.buyer = self.make_user('buyer')
        self.other = self.make_user('other')
        self.crop = self.make_crop()
        self.client = self.client_for(self.buyer)


@override_settings(PRIMARY_ADMIN_EMAIL='admin@example.com')
class FavouriteAPITests(FavouriteFixtures, TestCase):
    def test_persistence_contract_and_idempotent_add(self):
        original = Crop.objects.values().get(pk=self.crop.pk)
        response = self.client.post(self.url, {'crop_id': self.crop.pk}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(set(response.data), {'id', 'crop', 'created_at'})
        self.assertEqual(response.data['crop'], CropSerializer(self.crop).data)
        repeated = self.client.post(self.url, {'crop_id': self.crop.pk}, format='json')
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.data, response.data)
        reopened = self.client_for(self.buyer)
        listed = reopened.get(self.url)
        self.assertEqual(set(listed.data), {'count', 'next', 'previous', 'results'})
        self.assertEqual(listed.data['count'], 1)
        self.assertEqual(listed.data['results'], [response.data])
        self.assertEqual(FavouriteCrop.objects.get().buyer, self.buyer)
        self.assertEqual(Crop.objects.values().get(pk=self.crop.pk), original)

    def test_buyer_scoping_and_idempotent_removal(self):
        other_record = FavouriteCrop.objects.create(buyer=self.other, crop=self.crop)
        url = f'{self.url}{self.crop.pk}/'
        # A supplied buyer selector cannot reveal or remove someone else's row.
        self.assertEqual(self.client.get(self.url, {'buyer': self.other.pk}).data['count'], 0)
        self.assertEqual(self.client.delete(url, {'buyer': self.other.pk}, format='json').status_code, 204)
        self.assertTrue(FavouriteCrop.objects.filter(pk=other_record.pk).exists())
        self.assertEqual(self.client.post(self.url, {'crop_id': self.crop.pk}, format='json').status_code, 201)
        self.assertEqual(FavouriteCrop.objects.filter(crop=self.crop).count(), 2)
        for _ in range(2):
            response = self.client.delete(url)
            self.assertEqual(response.status_code, 204)
            self.assertEqual(response.content, b'')
        self.assertEqual(self.client.delete(f'{self.url}999999/').status_code, 204)
        self.assertEqual(FavouriteCrop.objects.get().pk, other_record.pk)
        self.assertTrue(Crop.objects.filter(pk=self.crop.pk).exists())

    def test_invalid_inputs_and_owner_overrides_cannot_create_rows(self):
        for data in ({}, {'crop_id': 0}, {'crop_id': -1}, {'crop_id': 'bad'},
                     {'crop_id': self.crop.pk, 'buyer': self.other.pk},
                     {'crop_id': self.crop.pk, 'buyer_id': self.other.pk}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(self.url, data, format='json').status_code, 400)
        self.assertEqual(self.client.post(self.url, {'crop_id': 999999}, format='json').status_code, 404)
        self.assertFalse(FavouriteCrop.objects.exists())

    def test_unavailable_crops_and_draft_visibility(self):
        draft = self.make_crop(status='draft')
        sold_out = self.make_crop(status='sold_out', quantity=0)
        for crop in (draft, sold_out):
            self.assertEqual(self.client.post(self.url, {'crop_id': crop.pk}, format='json').status_code, 404)
        self.client.post(self.url, {'crop_id': self.crop.pk}, format='json')
        self.crop.status, self.crop.quantity = 'sold_out', 0
        self.crop.save(update_fields=['status', 'quantity'])
        self.assertEqual(self.client.get(self.url).data['results'][0]['crop']['status'], 'sold_out')
        self.crop.status = 'draft'
        self.crop.save(update_fields=['status'])
        self.assertEqual(self.client.get(self.url).data['count'], 0)
        self.assertTrue(FavouriteCrop.objects.filter(buyer=self.buyer, crop=self.crop).exists())
        self.assertEqual(self.client.delete(f'{self.url}{self.crop.pk}/').status_code, 204)
        self.assertFalse(FavouriteCrop.objects.exists())

    def test_permissions_apply_to_list_add_and_remove(self):
        favourite = FavouriteCrop.objects.create(buyer=self.buyer, crop=self.crop)
        clients = [(APIClient(), 401)]
        for name, role, flags in (
            ('farmer-denied', 'farmer', {}),
            ('admin', 'admin', {'is_staff': True}),
            ('staff', 'buyer', {'is_staff': True}),
            ('superuser', 'buyer', {'is_superuser': True}),
            ('unverified', 'buyer', {'verified': False}),
            ('missing-profile', 'buyer', {'profile': False}),
        ):
            clients.append((self.client_for(self.make_user(name, role=role, **flags)), 403))
        inactive_client = self.client_for(self.buyer)
        self.buyer.is_active = False
        self.buyer.save(update_fields=['is_active'])
        clients.append((inactive_client, 401))
        for client, expected in clients:
            with self.subTest(expected=expected, credentials=bool(client._credentials)):
                self.assertEqual(client.get(self.url).status_code, expected)
                self.assertEqual(client.post(self.url, {'crop_id': self.crop.pk}, format='json').status_code, expected)
                self.assertEqual(client.delete(f'{self.url}{self.crop.pk}/').status_code, expected)
        self.assertEqual(FavouriteCrop.objects.get().pk, favourite.pk)

    def test_live_role_verification_and_primary_admin_policy(self):
        for field, value in (('role', 'farmer'), ('is_email_verified', False)):
            with self.subTest(field=field):
                profile = UserProfile.objects.get(user=self.buyer)
                setattr(profile, field, value)
                profile.save(update_fields=[field])
                self.assertEqual(self.client.get(self.url).status_code, 403)
                profile.role, profile.is_email_verified = 'buyer', True
                profile.save(update_fields=['role', 'is_email_verified'])
        with self.settings(PRIMARY_ADMIN_EMAIL=self.buyer.email):
            self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_database_unique_constraint(self):
        FavouriteCrop.objects.create(buyer=self.buyer, crop=self.crop)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FavouriteCrop.objects.create(buyer=self.buyer, crop=self.crop)
        self.assertEqual(FavouriteCrop.objects.count(), 1)

    def test_pagination_and_latest_first(self):
        crops = [self.make_crop(name=f'Crop {i}') for i in range(51)]
        FavouriteCrop.objects.bulk_create([FavouriteCrop(buyer=self.buyer, crop=crop) for crop in crops])
        first = self.client.get(self.url)
        self.assertEqual(first.data['count'], 51)
        self.assertEqual(len(first.data['results']), 50)
        self.assertIsNotNone(first.data['next'])
        second = self.client.get(self.url, {'page': 2})
        self.assertEqual(len(second.data['results']), 1)
        ids = [item['id'] for item in first.data['results'] + second.data['results']]
        self.assertEqual(ids, list(FavouriteCrop.objects.values_list('id', flat=True)))

    def test_existing_crop_delete_rules_and_history_are_preserved(self):
        from inquiries.models import Inquiry, Order, OrderStatusHistory
        from chat.models import Conversation, Message
        from notifications_app.models import Notification

        FavouriteCrop.objects.create(buyer=self.buyer, crop=self.crop)
        farmer = self.client_for(self.farmer)
        self.assertEqual(farmer.delete(f'/api/crops/{self.crop.pk}/').status_code, 200)
        self.assertFalse(FavouriteCrop.objects.exists())
        crop = self.make_crop()
        favourite = FavouriteCrop.objects.create(buyer=self.buyer, crop=crop)
        inquiry = Inquiry.objects.create(crop=crop, buyer=self.buyer, farmer=self.farmer,
                                        message='History', offered_price=20, quantity_requested=2, status='accepted')
        order = Order.objects.create(inquiry=inquiry, crop=crop, buyer=self.buyer, farmer=self.farmer,
                                     quantity=2, price_per_unit=20, total_price=40)
        OrderStatusHistory.objects.create(order=order, status='confirmed', changed_by=self.farmer)
        conversation = Conversation.objects.create(inquiry=inquiry, buyer=self.buyer, farmer=self.farmer)
        Message.objects.create(conversation=conversation, sender=self.farmer, text='History')
        models = (Crop, Inquiry, Order, OrderStatusHistory, Conversation, Message, Notification)
        snapshots = {model: list(model.objects.order_by('pk').values()) for model in models}
        self.assertEqual(farmer.delete(f'/api/crops/{crop.pk}/').status_code, 409)
        self.assertTrue(FavouriteCrop.objects.filter(pk=favourite.pk).exists())
        self.assertEqual(self.client.delete(f'{self.url}{crop.pk}/').status_code, 204)
        for model in models:
            self.assertEqual(list(model.objects.order_by('pk').values()), snapshots[model])


@override_settings(PRIMARY_ADMIN_EMAIL='admin@example.com')
class FavouriteConcurrencyTests(FavouriteFixtures, TransactionTestCase):
    def race(self, first, second):
        barrier = Barrier(2)

        def run(action):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return action()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, action) for action in (first, second)]
            return [future.result(timeout=20) for future in futures]

    @skipUnlessDBFeature('has_select_for_update')
    def test_simultaneous_add_is_one_persistent_favourite(self):
        token = str(RefreshToken.for_user(self.buyer).access_token)

        def add():
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
            response = client.post(self.url, {'crop_id': self.crop.pk}, format='json')
            return response.status_code, response.data['id']

        results = self.race(add, add)
        self.assertEqual(sorted(result[0] for result in results), [200, 201])
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(FavouriteCrop.objects.count(), 1)

    @skipUnlessDBFeature('has_select_for_update')
    def test_add_racing_crop_deletion_has_no_server_error_or_orphan(self):
        buyer_token = str(RefreshToken.for_user(self.buyer).access_token)
        farmer_token = str(RefreshToken.for_user(self.farmer).access_token)

        def add():
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f'Bearer {buyer_token}')
            return client.post(self.url, {'crop_id': self.crop.pk}, format='json').status_code

        def delete_crop():
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f'Bearer {farmer_token}')
            return client.delete(f'/api/crops/{self.crop.pk}/').status_code

        added, deleted = self.race(add, delete_crop)
        self.assertIn(added, [201, 404])
        self.assertEqual(deleted, 200)
        self.assertFalse(Crop.objects.filter(pk=self.crop.pk).exists())
        self.assertFalse(FavouriteCrop.objects.exists())
