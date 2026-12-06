"""Strict, bounded environment configuration helpers."""

import math
import os


def bounded_int(
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    """Read an integer environment value constrained to a safe range."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default

    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"{name} must be an integer") from None

    if not minimum <= value <= maximum:
        raise RuntimeError(
            f"{name} must be between {minimum} and {maximum}"
        )
    return value


def bounded_float(
    name: str,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    """Read a finite float environment value constrained to a safe range."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default

    try:
        value = float(raw)
    except ValueError:
        raise RuntimeError(f"{name} must be a number") from None

    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise RuntimeError(
            f"{name} must be between {minimum} and {maximum}"
        )
    return value
