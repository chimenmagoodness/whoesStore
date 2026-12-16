from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError


ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP'}
MAX_IMAGE_DIMENSION = 1600
MAX_IMAGE_FILE_SIZE = 10 * 1024 * 1024


def optimize_product_image(upload):
    if upload.size > MAX_IMAGE_FILE_SIZE:
        raise ValidationError('Each product image must be 10 MB or smaller.')

    try:
        with Image.open(upload) as source:
            if source.format not in ALLOWED_IMAGE_FORMATS:
                raise ValidationError('Use a JPG, PNG, or WebP product image.')
            if source.width * source.height > 40_000_000:
                raise ValidationError('Product images must be 40 megapixels or smaller.')

            image = ImageOps.exif_transpose(source)
            image.thumbnail(
                (MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION),
                Image.Resampling.LANCZOS,
            )
            has_transparency = 'A' in image.getbands() or 'transparency' in image.info
            image = image.convert('RGBA' if has_transparency else 'RGB')
            output = BytesIO()
            image.save(output, format='WEBP', quality=82, method=6)
    except UnidentifiedImageError as exc:
        raise ValidationError('The uploaded file is not a valid image.') from exc
    except OSError as exc:
        raise ValidationError('The uploaded image could not be processed.') from exc

    name = f'{Path(upload.name).stem[:100] or "product-image"}.webp'
    return ContentFile(output.getvalue(), name=name)
