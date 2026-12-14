# Подготовка изображений игроков и доступ к объектному хранилищу.

import io
import os
import warnings

import boto3
from botocore.config import Config
from PIL import Image, ImageOps, UnidentifiedImageError

BUCKET = "player-images"
MARKER = "mineshield-s3-v1"
MAX_INPUT_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_OUTPUT_BYTES = 200 * 1024


def storage_client():
    required = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_ENDPOINT_URL_S3", "AWS_REGION")
    if not all(os.environ.get(name) for name in required):
        raise RuntimeError("Neon Object Storage is not configured")
    return boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL_S3"],
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )


def object_key(player_id: int) -> str:
    # У игрока один постоянный ключ: новая загрузка заменяет предыдущую.
    return f"players/{player_id}.webp"


def prepare_image(stream) -> bytes:
    data = stream.read(MAX_INPUT_BYTES + 1)
    if not data or len(data) > MAX_INPUT_BYTES:
        raise ValueError("Выберите изображение размером не более 2 МБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as original:
                if original.format not in {"JPEG", "PNG", "WEBP"}:
                    raise ValueError("Поддерживаются только JPEG, PNG и WebP.")
                if original.width * original.height > MAX_PIXELS:
                    raise ValueError("Изображение слишком велико по размерам.")
                original.load()
                image = ImageOps.exif_transpose(original).convert("RGBA")
                image.thumbnail((512, 512), Image.Resampling.LANCZOS)
                # Снижаем качество, пока WebP не поместится в ограничение размера.
                for quality in (80, 65, 50, 35):
                    output = io.BytesIO()
                    image.save(output, format="WEBP", quality=quality, method=4)
                    if output.tell() <= MAX_OUTPUT_BYTES:
                        return output.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError("Не удалось прочитать изображение.") from exc
    raise ValueError("Не удалось уменьшить изображение до 200 КБ.")
