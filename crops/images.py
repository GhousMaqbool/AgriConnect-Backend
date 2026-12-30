"""Photo writes coordinate database rollback with compensating storage cleanup."""
import logging
from contextlib import contextmanager

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from rest_framework import serializers

from .models import CropImage, MAX_CROP_PHOTOS

logger = logging.getLogger(__name__)


def validate_photo_count(cover, extra_count):
    if bool(cover) + extra_count > MAX_CROP_PHOTOS:
        raise serializers.ValidationError({
            'extra_images': ['A crop can have at most 5 photos, including the cover.'],
        })


def delete_stored_image(storage, name):
    try:
        storage.delete(name)
    except Exception:
        # Do not hide the original failure or turn a committed delete into a 500.
        logger.exception('Could not delete crop image from storage: %s', name)


@contextmanager
def image_write():
    uploaded = []

    def upload(field, content):
        field.save(content.name, content, save=False)
        uploaded.append((field.storage, field.name))

    try:
        with transaction.atomic():
            yield upload
    except Exception:
        for storage, name in reversed(uploaded):
            delete_stored_image(storage, name)
        raise


def add_extra_images(crop, files, upload):
    existing = list(crop.images.all())
    validate_photo_count(crop.image, len(existing) + len(files))
    position = max((photo.position for photo in existing), default=-1) + 1
    for offset, content in enumerate(files):
        photo = CropImage(crop=crop, position=position + offset)
        upload(photo.image, content)
        photo.save()
    # A locked crop may already have been prefetched before the write.
    getattr(crop, '_prefetched_objects_cache', {}).pop('images', None)


@receiver(post_delete, sender=CropImage)
def delete_extra_image_file(sender, instance, using, **kwargs):
    if instance.image:
        storage, name = instance.image.storage, instance.image.name
        transaction.on_commit(lambda: delete_stored_image(storage, name), using=using)
