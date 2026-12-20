from __future__ import annotations


def seconds_to_timecode(seconds: float) -> str:
    total_millis = int(round(max(0.0, float(seconds)) * 1000))
    total_seconds, millis = divmod(total_millis, 1000)
    hours, rem = divmod(total_seconds, 3600)
    minutes, whole_seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d}.{millis:03d}"


def seconds_to_label(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    whole_seconds = int(seconds % 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{whole_seconds:02d}"
    return f"{minutes:d}:{whole_seconds:02d}"


def clamp_time(value: float, lower: float, upper: float) -> float:
    return min(max(float(value), lower), upper)
