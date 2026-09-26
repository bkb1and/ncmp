"""Single-line visual text bounds using Windows DirectWrite's font fallback.

Only the standard library is needed. COM slots below come from dwrite.h;
IDWriteTextLayout inherits IDWriteTextFormat, including its 25 methods.
"""

from __future__ import annotations

import ctypes
import sys
from uuid import UUID


class _TextMetrics(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_float)
        for name in (
            "left", "top", "width", "width_including_trailing_whitespace",
            "height", "layout_width", "layout_height",
        )
    ] + [("max_bidi_depth", ctypes.c_uint32), ("line_count", ctypes.c_uint32)]


class _OverhangMetrics(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("left", "top", "right", "bottom")]


def _method(pointer, slot, result_type, *arg_types):
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result_type, ctypes.c_void_p, *arg_types)(vtable[slot])


def _check(result: int) -> None:
    if result < 0:
        raise OSError(f"DirectWrite failed (HRESULT 0x{result & 0xffffffff:08X})")


def _call(pointer, slot, arg_types, *args):
    _check(_method(pointer, slot, ctypes.c_int32, *arg_types)(pointer, *args))


def _release(pointer) -> None:
    if pointer:
        _method(pointer, 2, ctypes.c_uint32)(pointer)
        pointer.value = None


class WindowsTextWidth:
    """Shape complete titles, then measure their horizontal visible bounds.

    DirectWrite resolves missing glyphs against installed system fonts and keeps
    combining marks, ligatures, joiners and emoji sequences in their context.
    Widths are device-independent pixels (CSS pixels at 100% scaling).
    """

    def __init__(self, font_family: str = "Microsoft YaHei", font_size: int = 16):
        if sys.platform != "win32":
            raise OSError("DirectWrite text measurement requires Windows")
        if font_size <= 0:
            raise ValueError("font_size must be positive")
        self._factory = ctypes.c_void_p()
        self._format = ctypes.c_void_p()
        self._dll = ctypes.WinDLL("dwrite.dll")
        create_factory = self._dll.DWriteCreateFactory
        create_factory.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        create_factory.restype = ctypes.c_int32
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(
            UUID("b859ee5a-d838-4b5b-a2e8-1adc7d93db48").bytes_le
        )
        try:
            _check(create_factory(0, ctypes.byref(iid), ctypes.byref(self._factory)))
            self._require_font_family(font_family)
            # IDWriteFactory::CreateTextFormat: normal weight/style/stretch.
            _call(
                self._factory, 15,
                [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                 ctypes.c_uint32, ctypes.c_float, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)],
                font_family, None, 400, 0, 5, font_size, "zh-cn", ctypes.byref(self._format),
            )
            # DWRITE_WORD_WRAPPING_NO_WRAP: title length must not depend on a column width.
            _call(self._format, 5, [ctypes.c_uint32], 1)
        except Exception:
            self.close()
            raise

    def _require_font_family(self, font_family: str) -> None:
        collection = ctypes.c_void_p()
        try:
            # GetSystemFontCollection / IDWriteFontCollection::FindFamilyName.
            _call(
                self._factory, 3, [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int32],
                ctypes.byref(collection), 0,
            )
            index = ctypes.c_uint32()
            exists = ctypes.c_int32()
            _call(
                collection, 5,
                [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_int32)],
                font_family, ctypes.byref(index), ctypes.byref(exists),
            )
            if not exists.value:
                raise OSError(f"Font family is not installed: {font_family}. Set --font-family to an installed font.")
        finally:
            _release(collection)

    def measure(self, text: str) -> float:
        if not self._format:
            raise RuntimeError("Text measurement is closed")
        if not text:
            return 0.0
        layout = ctypes.c_void_p()
        try:
            # DirectWrite counts UTF-16 code units, not Python Unicode characters.
            _call(
                self._factory, 18,
                [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_float,
                 ctypes.c_float, ctypes.POINTER(ctypes.c_void_p)],
                text, len(text.encode("utf-16-le")) // 2, self._format,
                1.0, 1.0, ctypes.byref(layout),
            )
            metrics = _TextMetrics()
            _call(layout, 60, [ctypes.POINTER(_TextMetrics)], ctypes.byref(metrics))
            # Fit the box to the advance first, avoiding cancellation against a
            # huge layout width when calculating subpixel ink bounds.
            layout_width = max(1.0, metrics.width_including_trailing_whitespace)
            _call(layout, 28, [ctypes.c_float], layout_width)
            overhang = _OverhangMetrics()
            _call(layout, 61, [ctypes.POINTER(_OverhangMetrics)], ctypes.byref(overhang))
            # Negative overhangs are blank side bearings. Vertical decorations
            # do not increase width; genuine horizontal swashes do.
            return max(0.0, layout_width + overhang.left + overhang.right)
        finally:
            _release(layout)

    def close(self) -> None:
        _release(self._format)
        _release(self._factory)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
