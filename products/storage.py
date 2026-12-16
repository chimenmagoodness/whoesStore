from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage


def product_image_storage():
    cloudinary_settings = getattr(settings, 'CLOUDINARY_STORAGE', {})
    if not all(cloudinary_settings.get(key) for key in ('CLOUD_NAME', 'API_KEY', 'API_SECRET')):
        return default_storage

    from cloudinary_storage.storage import MediaCloudinaryStorage

    return MediaCloudinaryStorage()


def product_image_url(image_field):
    if not image_field:
        return ''

    name = getattr(image_field, 'name', '') or ''
    if not name:
        return ''

    cloudinary_settings = getattr(settings, 'CLOUDINARY_STORAGE', {})
    if not all(cloudinary_settings.get(key) for key in ('CLOUD_NAME', 'API_KEY', 'API_SECRET')):
        return image_field.url

    if name.startswith('media/'):
        # Stored by MediaCloudinaryStorage: already a Cloudinary public ID.
        public_id = name
    elif (Path(settings.MEDIA_ROOT) / name).is_file():
        # Legacy local upload from before Cloudinary storage was wired up;
        # the file is still on local disk, so serve it from there.
        return f"{settings.MEDIA_URL.rstrip('/')}/{name.lstrip('/')}"
    else:
        # Legacy local-style name: the Cloudinary asset (if uploaded there)
        # lives under the media/ prefix with the extension stripped.
        public_id = 'media/' + Path(name).with_suffix('').as_posix()

    import cloudinary
    from cloudinary.utils import cloudinary_url

    cloudinary.config(
        cloud_name=cloudinary_settings['CLOUD_NAME'],
        api_key=cloudinary_settings['API_KEY'],
        api_secret=cloudinary_settings['API_SECRET'],
        secure=True,
    )

    url, _ = cloudinary_url(
        public_id,
        resource_type='image',
        width=1600,
        height=1600,
        crop='limit',
        quality='auto',
        fetch_format='auto',
        secure=True,
    )
    return url
