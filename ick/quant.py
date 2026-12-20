"""Numerics shared with the 528-bit group port. Little-endian throughout."""
import numpy as np

GROUP = 128
RECORD = 66


def _matrix(values):
    x = np.asarray(values, dtype=np.float32)
    if x.ndim != 2 or min(x.shape) == 0 or x.shape[1] % GROUP:
        raise ValueError("matrix must be nonempty, K divisible by 128")
    if not np.isfinite(x).all():
        raise ValueError("non-finite input")
    return x


def pack_weights(values):
    """Pack [N,K] floats into [N,K/128,66] bytes. One FP16 scale per group."""
    w = _matrix(values)
    g = w.reshape(w.shape[0], -1, GROUP)
    peak = np.abs(g).max(axis=2)
    raw = np.where(peak == 0, 1.0, peak / 7)
    if np.any(raw > 65504):
        raise ValueError("scale exceeds binary16 range")
    scale = np.maximum(raw, 2.0**-24).astype('<f2')
    codes = np.clip(np.rint(g / scale.astype(np.float32)[..., None]), -7, 7).astype(np.int8)
    codes = codes.view(np.uint8)
    out = np.empty((*g.shape[:2], RECORD), dtype=np.uint8)
    out[..., :64] = (codes[..., 0::2] & 15) | (codes[..., 1::2] << 4)
    out[..., 64:] = scale.view(np.uint8).reshape(*scale.shape, 2)
    return out


def scales(records):
    if records.ndim != 3 or records.shape[-1] != RECORD or records.dtype != np.uint8:
        raise ValueError("expected W4 records")
    return records[..., 64:].view('<f2')[..., 0]


def unpack_weights(records):
    """Return signed integer values including possible two's-complement -8."""
    w = np.empty((*records.shape[:2], GROUP), dtype=np.int8)
    byte = records[..., :64].view(np.int8)
    w[..., 0::2] = (byte << 4) >> 4
    w[..., 1::2] = byte >> 4
    return w


def activations(values):
    a = _matrix(values)
    peak = np.max(np.abs(a), axis=1)
    scale = np.where(peak == 0, 1.0, np.maximum(peak / 127, np.finfo(np.float32).tiny))
    return np.clip(np.rint(a / scale[:, None]), -127, 127).astype(np.int8), scale


def partials(records, codes):
    """Independent CPU integer reference. Result [B,N,G] before scaling."""
    if codes.ndim != 2 or codes.dtype != np.int8 or codes.shape[1] != records.shape[1]*GROUP:
        raise ValueError("A8 codes do not match K")
    a = codes.reshape(len(codes), -1, GROUP)
    return np.einsum("bgk,ngk->bng", a, unpack_weights(records), dtype=np.int32)


def reduce_groups(dot, weight_scale, act_scale):
    """Specify rounding and left-to-right FP32 order, including across groups."""
    scaled = dot.astype(np.float32) * weight_scale.astype(np.float32)[None, :, :]
    scaled *= np.asarray(act_scale, dtype=np.float32)[:, None, None]
    return np.cumsum(scaled, axis=-1, dtype=np.float32)[:, :, -1]


def project(records, values):
    codes, act_scale = activations(values)
    if not 1 <= len(codes) <= 4:
        raise ValueError("one to four activations per issue")
    return reduce_groups(partials(records, codes), scales(records), act_scale)
