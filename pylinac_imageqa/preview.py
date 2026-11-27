"""Grayscale preview of a DICOM image for the case tab."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pydicom


def _first_float(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (list, tuple)) or (
        hasattr(value, "__getitem__") and not isinstance(value, (str, bytes, float, int))
    ):
        try:
            value = value[0]
        except Exception:
            return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_gray_2d(pixels) -> np.ndarray | None:
    """Return a 2D float image, using the middle frame of a stack."""
    image = np.asarray(pixels, dtype=np.float32)
    if image.ndim == 3 and image.shape[-1] in (3, 4):
        image = image[..., :3].mean(axis=2)
    elif image.ndim == 3:
        image = image[image.shape[0] // 2]
    if image.ndim != 2 or image.size == 0:
        return None
    return np.ascontiguousarray(image)


def auto_window(pixels) -> tuple[float, float]:
    """Center and width that spread the displayed pixels across the gray range."""
    image = np.asarray(pixels, dtype=np.float32)
    low, high = np.percentile(image, [0.5, 99.5])
    low = float(low)
    high = float(high)
    if high <= low:
        high = low + 1.0
    return (low + high) / 2.0, high - low


def equalize(image: np.ndarray, tiles: int = 8, clip: float = 3.0) -> np.ndarray:
    """Adaptive histogram equalization so local phantom detail is visible."""
    img = np.asarray(image, dtype=np.uint8)
    if img.ndim != 2 or img.size == 0:
        return img
    tiles = max(int(tiles), 1)
    height, width = img.shape
    y_edges = np.linspace(0, height, tiles + 1).astype(int)
    x_edges = np.linspace(0, width, tiles + 1).astype(int)
    luts = np.zeros((tiles, tiles, 256), dtype=np.float32)
    for iy in range(tiles):
        for ix in range(tiles):
            tile = img[y_edges[iy] : y_edges[iy + 1], x_edges[ix] : x_edges[ix + 1]]
            luts[iy, ix] = _tile_lut(tile, clip)
    y_pos = (np.arange(height) + 0.5) / height * tiles - 0.5
    x_pos = (np.arange(width) + 0.5) / width * tiles - 0.5
    y0 = np.clip(np.floor(y_pos).astype(int), 0, tiles - 1)
    x0 = np.clip(np.floor(x_pos).astype(int), 0, tiles - 1)
    y1 = np.clip(y0 + 1, 0, tiles - 1)
    x1 = np.clip(x0 + 1, 0, tiles - 1)
    y_weight = np.clip(y_pos - y0, 0, 1).reshape(height, 1)
    x_weight = np.clip(x_pos - x0, 0, 1).reshape(1, width)
    values = img
    top_left = luts[y0[:, None], x0[None, :], values]
    top_right = luts[y0[:, None], x1[None, :], values]
    bottom_left = luts[y1[:, None], x0[None, :], values]
    bottom_right = luts[y1[:, None], x1[None, :], values]
    blended = (
        top_left * (1 - y_weight) * (1 - x_weight)
        + top_right * (1 - y_weight) * x_weight
        + bottom_left * y_weight * (1 - x_weight)
        + bottom_right * y_weight * x_weight
    )
    return np.ascontiguousarray(np.clip(blended, 0, 255).astype(np.uint8))


def _tile_lut(tile: np.ndarray, clip: float) -> np.ndarray:
    hist = np.bincount(tile.ravel(), minlength=256).astype(np.float64)
    if clip > 0 and tile.size:
        limit = max(clip * tile.size / 256.0, 1.0)
        excess = np.clip(hist - limit, 0, None).sum()
        hist = np.minimum(hist, limit)
        hist += excess / 256.0
    cdf = hist.cumsum()
    occupied = np.flatnonzero(cdf)
    cdf_min = float(cdf[occupied[0]]) if occupied.size else 0.0
    lut = (cdf - cdf_min) / max(float(cdf[-1]) - cdf_min, 1.0) * 255.0
    return np.clip(lut, 0, 255)


def _rescaled_pixels(dataset) -> np.ndarray:
    pixels = dataset.pixel_array.astype(np.float32)
    slope = _first_float(getattr(dataset, "RescaleSlope", 1)) or 1.0
    intercept = _first_float(getattr(dataset, "RescaleIntercept", 0)) or 0.0
    return pixels * slope + intercept


def load_preview(path: str | Path) -> tuple[np.ndarray, bool] | None:
    """Return rescaled 2D pixels and whether the display should be inverted."""
    try:
        dataset = pydicom.dcmread(str(path))
        pixels = _rescaled_pixels(dataset)
    except Exception:
        return None
    image = as_gray_2d(pixels)
    if image is None:
        return None
    invert = str(getattr(dataset, "PhotometricInterpretation", "") or "").upper() == "MONOCHROME1"
    return image, invert


def load_volume(files: list[str]) -> np.ndarray | None:
    """Stack every slice, in the given order, into one rescaled volume."""
    slices: list[np.ndarray] = []
    for item in files:
        try:
            dataset = pydicom.dcmread(str(item))
            pixels = _rescaled_pixels(dataset)
        except Exception:
            return None
        if pixels.ndim == 2:
            slices.append(pixels)
        elif pixels.ndim == 3:
            slices.extend(np.asarray(frame) for frame in pixels)
        else:
            return None
    if not slices:
        return None
    if len({image.shape for image in slices}) != 1:
        raise ValueError("The slices do not all have the same size.")
    return np.stack(slices, axis=0)


def to_uint8(pixels, center: float | None = None, width: float | None = None) -> np.ndarray | None:
    """Window a 2D image, or the middle frame of a stack, into 8-bit grayscale."""
    image = as_gray_2d(pixels)
    if image is None:
        return None
    if center is not None and width is not None and width > 0:
        low = center - width / 2.0
        high = center + width / 2.0
        image = np.clip(image, low, high)
        image = (image - low) / max(high - low, 1e-6) * 255.0
    else:
        low = float(np.min(image))
        high = float(np.max(image))
        if high <= low:
            image = np.zeros_like(image)
        else:
            image = (image - low) / (high - low) * 255.0
    return np.ascontiguousarray(image.astype(np.uint8))


def preview_array(path: str | Path, center: float | None = None, width: float | None = None, do_equalize: bool = False) -> np.ndarray | None:
    """Return an 8-bit preview, or None when the file has no pixel data."""
    loaded = load_preview(path)
    if loaded is None:
        return None
    pixels, invert = loaded
    if center is None or width is None:
        center, width = auto_window(pixels)
    image = to_uint8(pixels, center, width)
    if image is None:
        return None
    if invert:
        image = np.ascontiguousarray(255 - image)
    if do_equalize:
        image = equalize(image)
    return image


def source_preview_file(files: list[str], dim: int) -> Path | None:
    existing = [Path(path) for path in files if Path(path).is_file()]
    if not existing:
        return None
    if int(dim) == 3 and len(existing) > 1:
        return existing[len(existing) // 2]
    return existing[0]
