from io import BytesIO

from PIL import Image


MAX_IMAGE_PIXELS = 25_000_000
MAX_FRAME_PIXELS = 50_000_000
MAX_FRAMES = 60


def check_dimensions(image: Image.Image) -> int:
    pixels = image.width * image.height
    pillow_limit = Image.MAX_IMAGE_PIXELS
    if pixels > MAX_IMAGE_PIXELS or (pillow_limit is not None and pixels > pillow_limit):
        raise ValueError("Image exceeds the pixel limit")
    return pixels


def check_header(data: bytes) -> None:
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG", "GIF", "WEBP")) as image:
            check_dimensions(image)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValueError("Image exceeds the pixel limit") from error
    except (OSError, SyntaxError) as error:
        raise ValueError("Could not read the image header") from error
