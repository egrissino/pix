import math

import numpy as np

MAX_SIDE = 100
LUMA_LIMIT_OPAQUE = 7
LUMA_LIMIT_ALPHA = 5


def _js_round(value: float) -> int:
    return math.floor(value + 0.5)


def _encode_channel(channel: np.ndarray, nx: int, ny: int) -> tuple[float, list[float], float]:
    height, width = channel.shape
    dc = 0.0
    ac: list[float] = []
    scale = 0.0
    xs = (np.arange(width) + 0.5) * math.pi / width
    ys = (np.arange(height) + 0.5) * math.pi / height
    for cy in range(ny):
        fy = np.cos(ys * cy)
        cx = 0
        while cx * ny < nx * (ny - cy):
            fx = np.cos(xs * cx)
            value = float((channel * np.outer(fy, fx)).mean())
            if cx or cy:
                ac.append(value)
                scale = max(scale, abs(value))
            else:
                dc = value
            cx += 1
    if scale:
        ac = [0.5 + 0.5 / scale * value for value in ac]
    return dc, ac, scale


def rgba_to_thumbhash(width: int, height: int, rgba: bytes) -> bytes:
    if width > MAX_SIDE or height > MAX_SIDE:
        raise ValueError(f"thumbhash input must be at most {MAX_SIDE}x{MAX_SIDE}")
    pixels = np.frombuffer(rgba, dtype=np.uint8).reshape(height, width, 4).astype(np.float64)
    alpha = pixels[:, :, 3] / 255
    weighted = pixels[:, :, :3] / 255 * alpha[:, :, None]
    alpha_total = float(alpha.sum())
    average = weighted.reshape(-1, 3).sum(axis=0) / alpha_total if alpha_total else np.zeros(3)
    has_alpha = alpha_total < width * height
    limit = LUMA_LIMIT_ALPHA if has_alpha else LUMA_LIMIT_OPAQUE
    lx = max(1, _js_round(limit * width / max(width, height)))
    ly = max(1, _js_round(limit * height / max(width, height)))

    composited = average[None, None, :] * (1 - alpha[:, :, None]) + weighted
    red, green, blue = composited[:, :, 0], composited[:, :, 1], composited[:, :, 2]
    luma = (red + green + blue) / 3
    chroma_p = (red + green) / 2 - blue
    chroma_q = red - green

    l_dc, l_ac, l_scale = _encode_channel(luma, max(3, lx), max(3, ly))
    p_dc, p_ac, p_scale = _encode_channel(chroma_p, 3, 3)
    q_dc, q_ac, q_scale = _encode_channel(chroma_q, 3, 3)
    channels = [l_ac, p_ac, q_ac]
    if has_alpha:
        a_dc, a_ac, a_scale = _encode_channel(alpha, 5, 5)
        channels.append(a_ac)

    is_landscape = width > height
    header24 = (
        _js_round(63 * l_dc)
        | (_js_round(31.5 + 31.5 * p_dc) << 6)
        | (_js_round(31.5 + 31.5 * q_dc) << 12)
        | (_js_round(31 * l_scale) << 18)
        | (int(has_alpha) << 23)
    )
    header16 = (
        (ly if is_landscape else lx)
        | (_js_round(63 * p_scale) << 3)
        | (_js_round(63 * q_scale) << 9)
        | (int(is_landscape) << 15)
    )
    result = [header24 & 255, (header24 >> 8) & 255, header24 >> 16, header16 & 255, header16 >> 8]
    if has_alpha:
        result.append(_js_round(15 * a_dc) | (_js_round(15 * a_scale) << 4))
    ac_start = len(result)
    coefficients = [value for channel in channels for value in channel]
    result.extend([0] * ((len(coefficients) + 1) // 2))
    for index, value in enumerate(coefficients):
        result[ac_start + (index >> 1)] |= _js_round(15 * value) << ((index & 1) << 2)
    return bytes(result)
