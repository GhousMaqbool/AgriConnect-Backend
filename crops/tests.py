from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from accounts.models import UserProfile
from chat.models import Conversation, Message
from inquiries.models import Inquiry, Order, OrderStatusHistory

from .models import Crop
from .serializers import CropSerializer


class CropDeletionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.farmer = self._create_user('farmer', 'farmer')
        self.buyer = self._create_user('buyer', 'buyer')
        self.other_farmer = self._create_user('other-farmer', 'farmer')

    def _create_user(self, username, role):
        user = User.objects.create_user(
            username=username,
            password='test-password',
        )
        UserProfile.objects.create(
            user=user,
            role=role,
        )
        return user

    def _create_crop(self, farmer=None):
        return Crop.objects.create(
            farmer=farmer or self.farmer,
            name='Wheat',
            category='grains',
            quantity=Decimal('10'),
            unit='kg',
            price_per_unit=Decimal('20'),
            farm_location='Test farm',
            status='active',
        )

    def _create_inquiry(self, crop, status='pending'):
        return Inquiry.objects.create(
            crop=crop,
            buyer=self.buyer,
            farmer=self.farmer,
            message='Please accept',
            offered_price=Decimal('20'),
            quantity_requested=Decimal('2'),
            status=status,
        )

    def _create_order(self, crop):
        inquiry = self._create_inquiry(crop, status='accepted')
        return inquiry, Order.objects.create(
            inquiry=inquiry,
            crop=crop,
            buyer=self.buyer,
            farmer=self.farmer,
            quantity=Decimal('2'),
            price_per_unit=Decimal('20'),
            total_price=Decimal('40'),
        )

    def test_farmer_can_delete_own_crop_without_history(self):
        crop = self._create_crop()
        self.client.force_authenticate(user=self.farmer)

        response = self.client.delete(f'/api/crops/{crop.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['message'], 'Crop deleted successfully')
        self.assertFalse(Crop.objects.filter(pk=crop.pk).exists())

    def test_farmer_cannot_delete_crop_with_inquiry_history(self):
        crop = self._create_crop()
        inquiry = self._create_inquiry(crop)
        self.client.force_authenticate(user=self.farmer)

        response = self.client.delete(f'/api/crops/{crop.id}/')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.data['error'],
            'Crop cannot be deleted because inquiry or order history exists.',
        )
        self.assertTrue(Crop.objects.filter(pk=crop.pk).exists())
        self.assertTrue(Inquiry.objects.filter(pk=inquiry.pk).exists())

    def test_farmer_cannot_delete_crop_with_order_history(self):
        crop = self._create_crop()
        inquiry, order = self._create_order(crop)
        history = OrderStatusHistory.objects.create(
            order=order,
            status='confirmed',
            changed_by=self.farmer,
        )
        conversation = Conversation.objects.create(
            inquiry=inquiry,
            buyer=self.buyer,
            farmer=self.farmer,
        )
        message = Message.objects.create(
            conversation=conversation,
            sender=self.farmer,
            text='Order confirmed.',
        )
        self.client.force_authenticate(user=self.farmer)

        response = self.client.delete(f'/api/crops/{crop.id}/')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.data['error'],
            'Crop cannot be deleted because inquiry or order history exists.',
        )
        self.assertTrue(Crop.objects.filter(pk=crop.pk).exists())
        self.assertTrue(Inquiry.objects.filter(pk=inquiry.pk).exists())
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())
        self.assertTrue(OrderStatusHistory.objects.filter(pk=history.pk).exists())
        self.assertTrue(Conversation.objects.filter(pk=conversation.pk).exists())
        self.assertTrue(Message.objects.filter(pk=message.pk).exists())
        inquiry.refresh_from_db()
        order.refresh_from_db()
        history.refresh_from_db()
        message.refresh_from_db()
        self.assertEqual(inquiry.status, 'accepted')
        self.assertEqual(order.status, 'confirmed')
        self.assertEqual(history.status, 'confirmed')
        self.assertEqual(message.text, 'Order confirmed.')

    def test_farmer_cannot_delete_another_farmers_crop(self):
        crop = self._create_crop(farmer=self.other_farmer)
        self.client.force_authenticate(user=self.farmer)

        response = self.client.delete(f'/api/crops/{crop.id}/')

        self.assertEqual(response.status_code, 404)
        self.assertTrue(Crop.objects.filter(pk=crop.pk).exists())


class CropIntegrityTests(TestCase):
    def setUp(self):
        self.farmer = User.objects.create_user(username='integrity-farmer')
        UserProfile.objects.create(user=self.farmer, role='farmer')
        self.client = APIClient()
        self.client.force_authenticate(user=self.farmer)
        self.data = {
            'name': 'Wheat', 'category': 'grains', 'quantity': '10',
            'unit': 'kg', 'price_per_unit': '20', 'farm_location': 'Farm',
            'status': 'active',
        }

    def test_invalid_values_and_status_are_field_errors(self):
        for changes, field in (
            ({'price_per_unit': '0'}, 'price_per_unit'),
            ({'quantity': '-1'}, 'quantity'),
            ({'quantity': '0'}, 'status'),
            ({'status': 'sold_out'}, 'status'),
        ):
            with self.subTest(changes=changes):
                response = self.client.post('/api/crops/', {**self.data, **changes}, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)

    def test_database_rejects_invalid_updates(self):
        crop = Crop.objects.create(farmer=self.farmer, **self.data)
        for values in ({'price_per_unit': 0}, {'quantity': -1}, {'status': 'sold_out'}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                Crop.objects.filter(pk=crop.pk).update(**values)
        if connection.vendor == 'postgresql':
            for field in ('price_per_unit', 'quantity'):
                with self.subTest(field=field), self.assertRaises(IntegrityError), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute(
                            f"UPDATE crops_crop SET {field} = 'NaN'::numeric WHERE id = %s",
                            [crop.pk],
                        )

    def test_partial_update_checks_existing_status_and_quantity(self):
        crop = Crop.objects.create(farmer=self.farmer, **self.data)
        response = self.client.patch(f'/api/crops/{crop.pk}/', {'quantity': '0'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('status', response.data)
        response = self.client.patch(f'/api/crops/{crop.pk}/', {'quantity': '0', 'status': 'sold_out'}, format='json')
        self.assertEqual(response.status_code, 200)

    def test_image_content_and_size(self):
        image_bytes = BytesIO()
        Image.new('RGB', (2, 2)).save(image_bytes, format='PNG')
        gif_bytes = BytesIO()
        Image.new('RGB', (2, 2)).save(gif_bytes, format='GIF')
        for content, valid in (
            (image_bytes.getvalue(), True),
            (b'not an image', False),
            (gif_bytes.getvalue(), False),
            (image_bytes.getvalue() + b'x' * (5 * 1024 * 1024), False),
        ):
            with self.subTest(valid=valid, size=len(content)):
                upload = SimpleUploadedFile('crop.png', content, content_type='image/png')
                serializer = CropSerializer(data={**self.data, 'image': upload})
                self.assertEqual(serializer.is_valid(), valid, serializer.errors)
                if valid:
                    self.assertFalse(upload.closed)
                    self.assertTrue(upload.read().startswith(b'\x89PNG'))

    @override_settings(PRIMARY_ADMIN_EMAIL='admin@example.com')
    def test_admin_status_update_rejects_inconsistent_stock(self):
        admin = User.objects.create_user(
            username='admin', email='admin@example.com', is_staff=True,
        )
        UserProfile.objects.create(user=admin, role='admin', is_email_verified=True)
        crop = Crop.objects.create(farmer=self.farmer, **self.data)
        self.client.force_authenticate(user=admin)
        response = self.client.patch(
            f'/api/admin/crops/{crop.pk}/status/', {'status': 'sold_out'}, format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('status', response.data)
        crop.refresh_from_db()
        self.assertEqual(crop.status, 'active')
