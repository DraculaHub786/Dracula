"""Optional Rust native accelerator loader with transparent Python/NumPy fallbacks."""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path
from typing import Any

log = logging.getLogger("dracula.core.accel")

_F32_PTR = ctypes.POINTER(ctypes.c_float)
_U8_PTR = ctypes.POINTER(ctypes.c_uint8)
_I16_PTR = ctypes.POINTER(ctypes.c_int16)
_F64_PTR = ctypes.POINTER(ctypes.c_double)
_SIZE_PTR = ctypes.POINTER(ctypes.c_size_t)


def _library_candidates() -> tuple[Path, ...]:
    if sys.platform == "win32":
        name = "dracula_accel.dll"
    elif sys.platform == "darwin":
        name = "libdracula_accel.dylib"
    else:
        name = "libdracula_accel.so"
    here = Path(__file__).resolve()
    return (
        here.parent / "_native" / name,
        here.parents[3] / "native" / "dracula_accel" / "target" / "release" / name,
    )


def _load_library() -> ctypes.CDLL | None:
    for path in _library_candidates():
        if not path.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(path))
            lib.dracula_render_border_strip_bgra.argtypes = [
                _F32_PTR,
                _F32_PTR,
                _F32_PTR,
                _F32_PTR,
                ctypes.c_size_t,
                ctypes.c_float,
                ctypes.c_float,
                ctypes.c_float,
                _U8_PTR,
            ]
            lib.dracula_render_border_strip_bgra.restype = ctypes.c_int32

            lib.dracula_premultiply_rgba_to_bgra.argtypes = [_U8_PTR, _U8_PTR, ctypes.c_size_t]
            lib.dracula_premultiply_rgba_to_bgra.restype = ctypes.c_int32

            lib.dracula_vad_rms_zcr_i16.argtypes = [_I16_PTR, ctypes.c_size_t, _F64_PTR, _F64_PTR]
            lib.dracula_vad_rms_zcr_i16.restype = ctypes.c_int32

            lib.dracula_vad_count_speech_i16.argtypes = [
                _I16_PTR,
                ctypes.c_size_t,
                ctypes.c_size_t,
                ctypes.c_double,
                _F64_PTR,
                _SIZE_PTR,
            ]
            lib.dracula_vad_count_speech_i16.restype = ctypes.c_size_t
            return lib
        except Exception:
            log.debug("failed loading Rust accelerator at %s", path, exc_info=True)
    return None


_LIB: ctypes.CDLL | None = _load_library()


def available() -> bool:
    """True when the compiled Rust `dracula_accel` shared library is loaded."""
    return _LIB is not None


def _as_f32_contig(arr: Any) -> Any:
    flags = getattr(arr, "flags", None)
    if flags is not None and getattr(flags, "c_contiguous", False) and str(getattr(arr, "dtype", "")) == "float32":
        return arr
    import numpy as np

    return np.ascontiguousarray(arr, dtype=np.float32)


def render_border_strip_bgra(
    along: Any,
    dist: Any,
    noise: Any,
    fade: Any,
    perim: float,
    thickness: int,
    phase: float,
) -> bytes | None:
    """Render one shooting-star border strip via Rust (`None` if library is not loaded)."""
    lib = _LIB
    if lib is None:
        return None
    along_c = _as_f32_contig(along)
    dist_c = _as_f32_contig(dist)
    noise_c = _as_f32_contig(noise)
    fade_c = _as_f32_contig(fade)
    n = int(dist_c.size)
    if n <= 0:
        return b""
    out = ctypes.create_string_buffer(n * 4)
    rc = lib.dracula_render_border_strip_bgra(
        ctypes.cast(along_c.ctypes.data, _F32_PTR),
        ctypes.cast(dist_c.ctypes.data, _F32_PTR),
        ctypes.cast(noise_c.ctypes.data, _F32_PTR),
        ctypes.cast(fade_c.ctypes.data, _F32_PTR),
        n,
        float(perim),
        float(thickness),
        float(phase),
        ctypes.cast(out, _U8_PTR),
    )
    if rc != 0:
        return None
    return out.raw


def premultiply_rgba_to_bgra(rgba_bytes: bytes, n_pixels: int) -> bytes | None:
    """Premultiply RGBA bytes into BGRA bytes via Rust (`None` if library is not loaded)."""
    lib = _LIB
    if lib is None or n_pixels <= 0 or len(rgba_bytes) != n_pixels * 4:
        return None
    out = ctypes.create_string_buffer(n_pixels * 4)
    src_ptr = ctypes.cast(ctypes.c_char_p(rgba_bytes), _U8_PTR)
    rc = lib.dracula_premultiply_rgba_to_bgra(src_ptr, ctypes.cast(out, _U8_PTR), n_pixels)
    if rc != 0:
        return None
    return out.raw


def _as_i16_ptr_and_len(pcm: Any) -> tuple[Any, int, Any] | None:
    """Return `(i16_ptr, n_samples, keepalive_owner)` for bytes/bytearray/c-contiguous int16 arrays."""
    if isinstance(pcm, bytes):
        n = len(pcm) // 2
        if n <= 0:
            return None
        return ctypes.cast(ctypes.c_char_p(pcm), _I16_PTR), n, pcm
    if isinstance(pcm, bytearray):
        n = len(pcm) // 2
        if n <= 0:
            return None
        arr = (ctypes.c_char * (n * 2)).from_buffer(pcm)
        return ctypes.cast(arr, _I16_PTR), n, arr
    try:
        mv = memoryview(pcm)
    except TypeError:
        return None
    if mv.format != "h" or not mv.c_contiguous or mv.ndim != 1:
        return None
    n = len(mv)
    if n <= 0:
        return None
    cdata = getattr(pcm, "ctypes", None)
    if cdata is not None:
        return ctypes.cast(cdata.data, _I16_PTR), n, pcm
    raw = mv.tobytes()
    return ctypes.cast(ctypes.c_char_p(raw), _I16_PTR), n, raw


def vad_rms_zcr_i16(pcm: Any) -> tuple[float, float] | None:
    """Compute `(rms, zcr)` for `int16` PCM directly in Rust (`None` if unavailable/unsupported)."""
    lib = _LIB
    if lib is None:
        return None
    resolved = _as_i16_ptr_and_len(pcm)
    if resolved is None:
        return None
    ptr, n, _keepalive = resolved
    rms = ctypes.c_double(0.0)
    zcr = ctypes.c_double(0.0)
    if lib.dracula_vad_rms_zcr_i16(ptr, n, ctypes.byref(rms), ctypes.byref(zcr)) != 0:
        return None
    return float(rms.value), float(zcr.value)


def vad_count_speech_i16(
    pcm: Any,
    *,
    win: int,
    energy_threshold: float,
    noise_floor: float,
) -> tuple[int, int, float] | None:
    """Count voiced windows & total windows in Rust, returning `(voiced, total, new_noise_floor)`."""
    lib = _LIB
    if lib is None or win <= 0:
        return None
    resolved = _as_i16_ptr_and_len(pcm)
    if resolved is None:
        return None
    ptr, n, _keepalive = resolved
    nf = ctypes.c_double(float(noise_floor))
    total = ctypes.c_size_t(0)
    voiced = int(
        lib.dracula_vad_count_speech_i16(
            ptr,
            n,
            win,
            float(energy_threshold),
            ctypes.byref(nf),
            ctypes.byref(total),
        )
    )
    return voiced, total.value, float(nf.value)
