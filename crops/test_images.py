from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import User
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from PIL import Image
from rest_framework import serializers
from rest_framework.test import APIClient, APIRequestFactory

from accounts.models import UserProfile
from admin_api.serializers import AdminCropSerializer
from admin_api.views import crop_queryset
from .admin import CropAdmin
from .models import Crop, CropImage
from .serializers import CropSerializer


def photo(fmt='PNG', name=None):
    output = BytesIO()
    Image.new('RGB', (10, 10), 'green').save(output, format=fmt)
    return SimpleUploadedFile(name or f'photo.{fmt.lower()}', output.getvalue(), content_type=f'image/{fmt.lower()}')


class ImageFixtures:
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        override = override_settings(
            MEDIA_ROOT=directory.name,
            STORAGES={**settings.STORAGES, 'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}},
        )
        override.enable()
        self.addCleanup(override.disable)
        self.farmer = User.objects.create_user(username='photos-farmer')
        UserProfile.objects.create(user=self.farmer, role='farmer', is_email_verified=True)
        self.other = User.objects.create_user(username='photos-other')
        UserProfile.objects.create(user=self.other, role='farmer', is_email_verified=True)
        self.buyer = User.objects.create_user(username='photos-buyer')
        UserProfile.objects.create(user=self.buyer, role='buyer', is_email_verified=True)
        self.client = APIClient()
        self.client.force_authenticate(self.farmer)
        self.payload = {
            'name': 'Wheat', 'category': 'grains', 'quantity': '10',
            'price_per_unit': '20', 'farm_location': 'Farm',
        }

    def crop(self, cover=True, extras=0, **kwargs):
        crop = Crop.objects.create(farmer=self.farmer, **self.payload, **kwargs)
        if cover:
            crop.image.save('cover.png', photo())
        for index in range(extras):
            CropImage.objects.create(crop=crop, image=photo(), position=index)
        return crop

    def files(self):
        return sorted(str(p.relative_to(self.directory)) for p in self.directory.rglob('*') if p.is_file())

    def add(self, crop, files):
        return self.client.post(f'/api/crops/{crop.pk}/images/', {'extra_images': files}, format='multipart')


class CropImageTests(ImageFixtures, TestCase):
    def test_model_uses_cover_storage_and_ordering(self):
        self.assertIs(Crop._meta.get_field('image').storage, CropImage._meta.get_field('image').storage)
        crop = self.crop(extras=2)
        self.assertEqual(list(crop.images.values_list('position', flat=True)), [0, 1])
        self.assertTrue(all(extra.created_at for extra in crop.images.all()))

    def test_standalone_serializer_create_still_works(self):
        serializer = CropSerializer(data={**self.payload, 'image': photo(), 'extra_images': [photo()]})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        crop = serializer.save(farmer=self.farmer)
        self.assertEqual(crop.images.count(), 1)
        self.assertEqual(len(self.files()), 2)

    def test_django_admin_cannot_add_a_sixth_photo_as_cover(self):
        crop = self.crop(cover=False, extras=5)
        staff = User.objects.create_superuser(username='photos-superuser', email='photos-admin@example.com')
        request = RequestFactory().post(f'/admin/crops/crop/{crop.pk}/change/')
        request.user = staff
        model_admin = CropAdmin(Crop, admin.site)
        with CaptureQueriesContext(connection) as queries:
            locked = model_admin.get_object(request, str(crop.pk))
        if connection.features.has_select_for_update:
            self.assertTrue(any('FOR UPDATE' in q['sql'] for q in queries))
        form_class = model_admin.get_form(request, locked)
        form = form_class(
            data={**self.payload, 'farmer': self.farmer.pk, 'unit': 'kg', 'status': 'active'},
            files={'image': photo()}, instance=locked,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('image', form.errors)
        self.assertIn('at most 5 photos', str(form.errors['image']))

    def test_legacy_create_with_no_photo_or_only_cover(self):
        for cover in (False, True):
            data = {**self.payload, **({'image': photo()} if cover else {})}
            response = self.client.post('/api/crops/', data, format='multipart')
            self.assertEqual(response.status_code, 201, response.data)
            result = response.data['data']
            self.assertEqual(len(result['images']), int(cover))
            if cover:
                self.assertEqual(result['images'], [{'id': None, 'url': result['image'], 'is_cover': True}])
            else:
                self.assertIsNone(result['image'])
            self.assertEqual(CropImage.objects.count(), 0)

    def test_create_cover_and_repeated_extras_accepts_all_formats(self):
        response = self.client.post('/api/crops/', {
            **self.payload, 'image': photo(),
            'extra_images': [photo('JPEG'), photo('PNG'), photo('WEBP'), photo('JPEG')],
        }, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        data = response.data['data']
        self.assertEqual(len(data['images']), 5)
        self.assertNotIn('extra_images', data)
        self.assertEqual(data['images'][0], {'id': None, 'url': data['image'], 'is_cover': True})
        self.assertTrue(all(p['id'] and not p['is_cover'] for p in data['images'][1:]))
        self.assertEqual(len(self.files()), 5)

    def test_add_preserves_cover_and_order(self):
        crop = self.crop(extras=1)
        cover, first = crop.image.name, crop.images.first()
        response = self.add(crop, [photo('JPEG'), photo('WEBP')])
        self.assertEqual(response.status_code, 201, response.data)
        crop.refresh_from_db()
        self.assertEqual(crop.image.name, cover)
        self.assertEqual([p['id'] for p in response.data['data']['images'][1:]], list(crop.images.values_list('id', flat=True)))
        self.assertEqual(crop.images.first().pk, first.pk)

    def test_five_extras_without_cover_and_later_cover_limit(self):
        crop = self.crop(cover=False)
        self.assertEqual(self.add(crop, [photo() for _ in range(5)]).status_code, 201)
        before = self.files()
        result = self.client.patch(f'/api/crops/{crop.pk}/', {'image': photo()}, format='multipart')
        self.assertEqual(result.status_code, 400)
        self.assertIn('extra_images', result.data)
        self.assertEqual(self.files(), before)
        crop.refresh_from_db()
        self.assertFalse(crop.image)

    def test_create_and_add_limit_validated_before_any_upload(self):
        crop = self.crop(extras=3)
        with patch.object(default_storage, 'save', wraps=default_storage.save) as save:
            for request in (
                lambda: self.client.post('/api/crops/', {**self.payload, 'image': photo(), 'extra_images': [photo() for _ in range(5)]}, format='multipart'),
                lambda: self.add(crop, [photo(), photo()]),
                lambda: self.add(crop, [photo() for _ in range(6)]),
            ):
                result = request()
                self.assertEqual(result.status_code, 400, result.data)
                self.assertIn('extra_images', result.data)
            save.assert_not_called()
        self.assertEqual(Crop.objects.count(), 1)
        self.assertEqual(crop.images.count(), 3)

    def test_required_nonempty_files_on_add(self):
        crop = self.crop()
        for data, fmt in (({}, 'multipart'), ({'extra_images': []}, 'json'), ({'extra_images': ['text']}, 'json')):
            response = self.client.post(f'/api/crops/{crop.pk}/images/', data, format=fmt)
            self.assertEqual(response.status_code, 400)
            self.assertIn('extra_images', response.data)

    def test_invalid_files_reject_whole_create_add_and_cover_update(self):
        crop = self.crop(extras=1)
        bad_files = [
            lambda: SimpleUploadedFile('empty.png', b'', 'image/png'),
            lambda: SimpleUploadedFile('fake.png', b'not an image', 'image/png'),
            lambda: photo('GIF', 'disguised.png'),
            lambda: SimpleUploadedFile('huge.png', photo().read() + b'x' * (5 * 1024 * 1024), 'image/png'),
            lambda: SimpleUploadedFile('broken.png', photo().read()[:40], 'image/png'),
            lambda: SimpleUploadedFile('broken.jpg', photo('JPEG').read()[:-20], 'image/jpeg'),
        ]
        before = self.files()
        for bad in bad_files:
            for endpoint in ('create', 'add', 'update'):
                with self.subTest(file=bad, endpoint=endpoint), patch.object(default_storage, 'save', wraps=default_storage.save) as save:
                    if endpoint == 'create':
                        result = self.client.post('/api/crops/', {**self.payload, 'image': photo(), 'extra_images': [photo(), bad()]}, format='multipart')
                    elif endpoint == 'add':
                        result = self.add(crop, [photo(), bad()])
                    else:
                        result = self.client.patch(f'/api/crops/{crop.pk}/', {'image': bad()}, format='multipart')
                    self.assertEqual(result.status_code, 400, result.data)
                    self.assertIn('image' if endpoint == 'update' else 'extra_images', result.data)
                    save.assert_not_called()
        self.assertEqual(Crop.objects.count(), 1)
        self.assertEqual(crop.images.count(), 1)
        self.assertEqual(self.files(), before)

    def test_exact_five_mb_is_accepted(self):
        content = photo().read()
        upload = SimpleUploadedFile('limit.png', content + b'\0' * (5 * 1024 * 1024 - len(content)), 'image/png')
        crop = self.crop()
        self.assertEqual(self.add(crop, [upload]).status_code, 201)

    def test_other_users_cannot_add_or_delete(self):
        crop = self.crop(extras=1)
        extra = crop.images.first()
        before = self.files()
        for user in (self.other, self.buyer, None):
            self.client.force_authenticate(user)
            self.assertIn(self.add(crop, [photo()]).status_code, (401, 403, 404))
            self.assertIn(self.client.delete(f'/api/crops/{crop.pk}/images/{extra.pk}/').status_code, (401, 403, 404))
        self.assertTrue(CropImage.objects.filter(pk=extra.pk).exists())
        self.assertEqual(self.files(), before)

    def test_cannot_delete_another_crops_image_or_cover(self):
        crop, other = self.crop(extras=1), self.crop(extras=1)
        for image_id in (other.images.first().pk, 999999, 'null'):
            self.assertEqual(self.client.delete(f'/api/crops/{crop.pk}/images/{image_id}/').status_code, 404)
        self.assertEqual(CropImage.objects.count(), 2)
        self.assertTrue(default_storage.exists(crop.image.name))

    def test_delete_extra_after_commit_keeps_cover_and_other_extra(self):
        crop = self.crop(extras=2)
        extra, keep = list(crop.images.all())
        name = extra.image.name
        with self.captureOnCommitCallbacks(execute=True):
            result = self.client.delete(f'/api/crops/{crop.pk}/images/{extra.pk}/')
            self.assertEqual(result.status_code, 204)
            self.assertTrue(default_storage.exists(name))
        self.assertFalse(default_storage.exists(name))
        self.assertTrue(default_storage.exists(crop.image.name))
        self.assertTrue(default_storage.exists(keep.image.name))
        self.assertEqual(self.add(crop, [photo()]).status_code, 201)
        self.assertEqual(list(crop.images.values_list('position', flat=True)), [1, 2])

    def test_rolled_back_delete_keeps_file_and_row(self):
        crop = self.crop(extras=1)
        extra = crop.images.first()
        name, pk = extra.image.name, extra.pk
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError), transaction.atomic():
                extra.delete()
                raise RuntimeError('rollback')
        self.assertTrue(CropImage.objects.filter(pk=pk).exists())
        self.assertTrue(default_storage.exists(name))

    def test_crop_deletion_cleans_up_extras_after_commit(self):
        crop = self.crop(extras=2)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.delete(f'/api/crops/{crop.pk}/').status_code, 200)
        self.assertEqual(CropImage.objects.count(), 0)
        self.assertEqual(self.files(), [])

    def test_history_blocked_crop_deletion_keeps_all_photos(self):
        from inquiries.models import Inquiry
        crop = self.crop(extras=2)
        Inquiry.objects.create(crop=crop, farmer=self.farmer, buyer=self.buyer, message='Interested', offered_price=20, quantity_requested=1)
        before = self.files()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.delete(f'/api/crops/{crop.pk}/').status_code, 409)
        self.assertEqual(crop.images.count(), 2)
        self.assertEqual(self.files(), before)

    def test_non_photo_patch_and_put_preserve_all_photos(self):
        crop = self.crop(extras=4)
        cover, extras, files = crop.image.name, list(crop.images.values()), self.files()
        for method, data in (('patch', {'name': 'Updated'}), ('put', {**self.payload, 'name': 'Updated again'})):
            result = getattr(self.client, method)(f'/api/crops/{crop.pk}/', data, format='json')
            self.assertEqual(result.status_code, 200, result.data)
            crop.refresh_from_db()
            self.assertEqual(crop.image.name, cover)
            self.assertEqual(list(crop.images.values()), extras)
            self.assertEqual(self.files(), files)

    def test_explicit_cover_replace_and_clear_do_not_change_extras(self):
        crop = self.crop(extras=4)
        extras = list(crop.images.values())
        before = crop.image.name
        response = self.client.patch(f'/api/crops/{crop.pk}/', {'image': photo('JPEG')}, format='multipart')
        self.assertEqual(response.status_code, 200, response.data)
        crop.refresh_from_db()
        self.assertNotEqual(crop.image.name, before)
        response = self.client.patch(f'/api/crops/{crop.pk}/', {'image': None}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        crop.refresh_from_db()
        self.assertFalse(crop.image)
        self.assertEqual(list(crop.images.values()), extras)

    def test_update_rejects_extra_uploads_and_ignores_readonly_images(self):
        crop = self.crop(extras=1)
        before = self.files()
        result = self.client.patch(f'/api/crops/{crop.pk}/', {'extra_images': [photo()]}, format='multipart')
        self.assertEqual(result.status_code, 400)
        result = self.client.patch(f'/api/crops/{crop.pk}/', {'name': 'Updated', 'images': []}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(crop.images.count(), 1)
        self.assertEqual(self.files(), before)

    def test_failed_second_upload_rolls_back_create_cover_and_extras(self):
        original = default_storage.save
        calls = 0
        def fail_third(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError('storage unavailable')
            return original(*args, **kwargs)
        with patch.object(default_storage, 'save', side_effect=fail_third), self.assertRaises(OSError):
            self.client.post('/api/crops/', {**self.payload, 'image': photo(), 'extra_images': [photo(), photo()]}, format='multipart')
        self.assertEqual(Crop.objects.count(), 0)
        self.assertEqual(CropImage.objects.count(), 0)
        self.assertEqual(self.files(), [])

    def test_database_failure_after_upload_rolls_back_add_preserves_existing(self):
        crop = self.crop(extras=1)
        before = self.files()
        original = CropImage.save
        calls = 0
        def fail_second(instance, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise IntegrityError('database failure')
            return original(instance, *args, **kwargs)
        with patch.object(CropImage, 'save', fail_second), self.assertRaises(IntegrityError):
            self.add(crop, [photo(), photo()])
        self.assertEqual(crop.images.count(), 1)
        self.assertEqual(self.files(), before)

    def test_failed_cover_update_keeps_original_cover_and_extras(self):
        crop = self.crop(extras=1)
        before, cover = self.files(), crop.image.name
        with patch.object(Crop, 'save', side_effect=IntegrityError('failure')), self.assertRaises(IntegrityError):
            self.client.patch(f'/api/crops/{crop.pk}/', {'image': photo()}, format='multipart')
        crop.refresh_from_db()
        self.assertEqual(crop.image.name, cover)
        self.assertEqual(self.files(), before)

    def test_legacy_image_field_unchanged_in_marketplace_and_farmer_lists(self):
        crops = [self.crop(cover=False), self.crop(), self.crop(extras=2)]
        request = APIRequestFactory().get('/')
        old_field = serializers.ImageField()
        parent = serializers.Serializer(context={'request': request})
        old_field.bind('image', parent)
        for url, key in (('/api/crops/', None), ('/api/crops/marketplace/', 'results'), (f'/api/farmers/{self.farmer.pk}/crops/', 'results')):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, response.data)
            records = response.data[key] if key else response.data
            by_id = {row['id']: row for row in records}
            for crop in crops:
                self.assertEqual(by_id[crop.pk]['image'], old_field.to_representation(crop.image))
                self.assertEqual(by_id[crop.pk]['image_url'], crop.image.url if crop.image else None)
                self.assertEqual(len(by_id[crop.pk]['images']), bool(crop.image) + crop.images.count())

    def test_admin_images_and_constant_prefetch_queries(self):
        self.crop(extras=2)
        with self.assertNumQueries(2):
            result = AdminCropSerializer(crop_queryset(), many=True).data
        self.assertEqual(len(result[0]['images']), 3)
        self.assertEqual(result[0]['image'], result[0]['images'][0]['url'])
        for _ in range(4):
            self.crop(extras=4)
        with self.assertNumQueries(2):
            self.assertEqual(len(AdminCropSerializer(crop_queryset(), many=True).data), 5)

    def test_farmer_marketplace_and_favourites_query_counts_stay_constant(self):
        crop = self.crop()
        from .models import FavouriteCrop
        FavouriteCrop.objects.create(buyer=self.buyer, crop=crop)
        urls = ['/api/crops/', '/api/crops/marketplace/', f'/api/farmers/{self.farmer.pk}/crops/', '/api/crops/favourites/']
        def counts():
            result = []
            for url in urls:
                self.client.force_authenticate(self.buyer if 'favourites' in url else self.farmer)
                with CaptureQueriesContext(connection) as queries:
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200, response.data)
                result.append(len(queries))
                self.assertEqual(sum('FROM "crops_cropimage"' in q['sql'] for q in queries), 1)
            return result
        before = counts()
        CropImage.objects.create(crop=crop, image=photo())
        for _ in range(5):
            extra_crop = self.crop(extras=4)
            FavouriteCrop.objects.create(buyer=self.buyer, crop=extra_crop)
        self.assertEqual(counts(), before)

    @override_settings(STORAGES={**settings.STORAGES, 'default': {'BACKEND': 'cloudinary_storage.storage.MediaCloudinaryStorage'}})
    def test_cloudinary_returned_public_ids_are_used_for_rollback(self):
        with patch('cloudinary.uploader.upload', side_effect=[{'public_id': 'crops/cover-id'}, {'public_id': 'crops/extra-id'}, OSError('failure')]), patch('cloudinary.uploader.destroy', return_value={'result': 'ok'}) as destroy:
            with self.assertRaises(OSError):
                self.client.post('/api/crops/', {**self.payload, 'image': photo(), 'extra_images': [photo(), photo()]}, format='multipart')
        self.assertEqual([call.args[0] for call in destroy.call_args_list], ['crops/extra-id', 'crops/cover-id'])
        self.assertTrue(all(call.kwargs['invalidate'] for call in destroy.call_args_list))
        self.assertEqual(Crop.objects.count(), 0)
        self.assertEqual(CropImage.objects.count(), 0)

    @override_settings(STORAGES={**settings.STORAGES, 'default': {'BACKEND': 'cloudinary_storage.storage.MediaCloudinaryStorage'}})
    def test_cloudinary_extra_delete_invalidates_after_commit(self):
        crop = self.crop(cover=False)
        extra = CropImage.objects.create(crop=crop, image='crops/extra-id')
        with patch('cloudinary.uploader.destroy', return_value={'result': 'ok'}) as destroy:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.delete(f'/api/crops/{crop.pk}/images/{extra.pk}/').status_code, 204)
                destroy.assert_not_called()
            destroy.assert_called_once_with('crops/extra-id', invalidate=True, resource_type='image')


class ConcurrentCropImageTests(ImageFixtures, TransactionTestCase):
    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_adds_cannot_exceed_five(self):
        crop = self.crop(extras=3)
        barrier = Barrier(2)
        def add():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(User.objects.get(pk=self.farmer.pk))
                barrier.wait(timeout=10)
                return client.post(f'/api/crops/{crop.pk}/images/', {'extra_images': [photo()]}, format='multipart').status_code
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: add(), range(2)))
        self.assertEqual(sorted(responses), [201, 400])
        self.assertEqual(crop.images.count(), 4)
        self.assertEqual(len(self.files()), 5)
