from __future__ import annotations


RESOLUTIONS = (
    "Original",
    "1920 width",
    "1280 width",
    "1080 square",
    "1080p",
    "720p",
    "480p",
    "854 width",
    "640 width",
    "Custom",
)

ASPECTS = {
    "Original": "original",
    "1:1": "1:1",
    "16:9": "16:9",
    "9:16": "9:16",
    "Custom": "custom",
}


def resolve_output_size(
    resolution: str,
    aspect: str,
    custom_width: int,
    custom_height: int,
) -> tuple[int | None, int | None]:
    if resolution == "Original" and aspect == "original":
        return None, None
    if resolution == "Custom" or aspect == "custom":
        return _even(max(custom_width, 2)), _even(max(custom_height, 2))
    if resolution == "1080 square" or aspect == "1:1":
        side = 1080 if resolution in ("Original", "1080 square") else _first_int(resolution, 1080)
        return _even(side), _even(side)
    if aspect == "9:16":
        if resolution == "1080p":
            base_width = 1080
        elif resolution == "720p":
            base_width = 720
        elif resolution == "480p":
            base_width = 480
        else:
            base_width = _first_int(resolution, 0)
        if base_width <= 0:
            return None, None
        return _even(base_width), _even(round(base_width * 16 / 9))
    if resolution == "1080p":
        base_width = 1920
    elif resolution == "720p":
        base_width = 1280
    elif resolution == "480p":
        base_width = 854
    else:
        base_width = _first_int(resolution, 0)
    if base_width <= 0:
        return None, None
    base_width = _even(base_width)
    if aspect in ("16:9", "original"):
        return base_width, _even(round(base_width * 9 / 16)) if aspect == "16:9" else None
    return base_width, None


def _first_int(text: str, fallback: int) -> int:
    for part in text.split():
        if part.isdigit():
            return int(part)
    return fallback


def _even(value: int) -> int:
    return value if value % 2 == 0 else value + 1
