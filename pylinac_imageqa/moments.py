"""Translation-invariant moments of a full image or CT volume."""

from __future__ import annotations

import itertools

import numpy as np
from skimage.measure import moments_central, moments_hu, moments_normalized

# Central moments through order 3. The first-order terms are zero because the
# axes are shifted to the center of mass. Hu's seven invariants use the 2D set.
_CENTRAL_2D = (
    (0, 0),
    (1, 0),
    (0, 1),
    (2, 0),
    (1, 1),
    (0, 2),
    (3, 0),
    (2, 1),
    (1, 2),
    (0, 3),
)


def image_moments(image) -> dict:
    """Return the mean and central moments of every voxel. Hu moments are 2D only."""
    pixels = np.ascontiguousarray(image, dtype=np.float64)
    if pixels.ndim not in (2, 3) or pixels.size == 0 or not np.isfinite(pixels).all():
        raise ValueError("The image must be a finite 2D or 3D array.")
    central = moments_central(pixels, order=3)
    hu = None
    if pixels.ndim == 2:
        hu = np.asarray(moments_hu(moments_normalized(central, order=3)), dtype=np.float64)
    return {
        "shape": tuple(int(size) for size in pixels.shape),
        "mean": float(pixels.mean()),
        "central": central,
        "hu": hu,
    }


def format_image_moments(image, note: str = "") -> str:
    """Text block of the mean, central moments, and, for a 2D image, seven Hu moments."""
    found = image_moments(image)
    shape = found["shape"]
    lines = []
    if note:
        lines.append(note)
    if len(shape) == 3:
        lines.append(f"{shape[0]} × {shape[1]} × {shape[2]} voxels")
        lines.append(f"Mean pixel value: {_fmt(found['mean'])}")
        lines.append("Central moments (slice, row, column):")
    else:
        lines.append(f"{shape[0]} × {shape[1]} pixels")
        lines.append(f"Mean pixel value: {_fmt(found['mean'])}")
        lines.append("Central moments:")
    central = found["central"]
    for orders in _central_orders(len(shape)):
        name = "mu" + "".join(str(order) for order in orders)
        lines.append(f"  {name}: {_fmt(float(central[orders]))}")
    if found["hu"] is not None:
        lines.append("Hu moments:")
        for index, value in enumerate(found["hu"], start=1):
            lines.append(f"  phi{index}: {_fmt(float(value))}")
    return "\n".join(lines)


def _central_orders(ndim: int) -> tuple:
    if ndim == 2:
        return _CENTRAL_2D
    orders = []
    for total in range(4):
        for combo in itertools.product(range(total + 1), repeat=ndim):
            if sum(combo) == total:
                orders.append(combo)
    return tuple(orders)


def _fmt(value: float) -> str:
    return f"{value:.6e}"
