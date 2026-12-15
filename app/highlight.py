"""
A coloured border around the screen or window being recorded.

Four thin strips, plain Win32 windows so they can follow any window on any monitor in real
pixels. Clicks go through them, and Windows leaves them out of screen captures, so they don't
appear in the video or to people you're sharing your screen with. If Windows can't leave them out
(before Windows 10 version 2004), no border is drawn around a whole screen.

Must be used from the Tk thread: Tk's main loop handles the strips' messages.
"""

from __future__ import annotations

import sys

import video as V

IS_WINDOWS = sys.platform == "win32"
THICK = 5

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes as w

    _u = ctypes.WinDLL("user32", use_last_error=True)
    _dwm = ctypes.WinDLL("dwmapi")
    _gdi = ctypes.WinDLL("gdi32")
    _k = ctypes.WinDLL("kernel32")

    class _WndClass(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                    ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                    ("lpszClassName", w.LPCWSTR)]

    _k.GetModuleHandleW.restype, _k.GetModuleHandleW.argtypes = w.HMODULE, (w.LPCWSTR,)
    _gdi.CreateSolidBrush.restype, _gdi.CreateSolidBrush.argtypes = w.HBRUSH, (w.COLORREF,)
    _u.RegisterClassW.argtypes = (ctypes.POINTER(_WndClass),)
    _u.CreateWindowExW.restype = w.HWND
    _u.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
    _u.SetLayeredWindowAttributes.argtypes = (w.HWND, w.COLORREF, w.BYTE, w.DWORD)
    _u.SetWindowDisplayAffinity.argtypes = (w.HWND, w.DWORD)
    _u.SetWindowPos.argtypes = (w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT)
    _u.ShowWindow.argtypes = (w.HWND, ctypes.c_int)
    _u.GetWindow.restype, _u.GetWindow.argtypes = w.HWND, (w.HWND, w.UINT)
    _u.GetWindowLongW.argtypes = (w.HWND, ctypes.c_int)
    for _f in (_u.IsWindow, _u.IsWindowVisible, _u.IsIconic, _u.IsZoomed, _u.DestroyWindow):
        _f.argtypes = (w.HWND,)
    _dwm.DwmGetWindowAttribute.argtypes = (w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD)


class _RealPixels:
    """Inside this block, positions are real pixels even when monitors have different scaling."""

    def __enter__(self):
        try:
            _u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            _u.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
            self.old = _u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            self.old = None

    def __exit__(self, *_):
        if self.old:
            _u.SetThreadDpiAwarenessContext(ctypes.c_void_p(self.old))


class Border:
    def __init__(self, color: str):
        self.color = color
        self.strips: list[int] = []
        self.source: dict | None = None
        self.hidden_from_capture = True
        self.drawn = None               # where the strips are now; None = not showing

    def show(self, source: dict) -> None:
        if not IS_WINDOWS:
            return
        self.hide()
        self.source = source
        self.update()

    def hide(self) -> None:
        self.source = None
        self._put_away()

    def update(self) -> None:
        """Follow the window (or screen). Cheap; call it often."""
        if self.source is None:
            return
        with _RealPixels():
            rect = self._rect()
            if rect is None:
                self._put_away()
                return
            if not self.strips:
                self._create()
            if self.source["kind"] == "screen" and not self.hidden_from_capture:
                return                  # it would end up in the video
            self._place(*rect)

    # ---------------------------------------------------------------- inside
    def _create(self):
        name = "TablesideBorder" + self.color.strip("#")
        inst = _k.GetModuleHandleW(None)
        r, g, b = (int(self.color[i:i + 2], 16) for i in (1, 3, 5))
        cls = _WndClass(lpfnWndProc=ctypes.cast(_u.DefWindowProcW, ctypes.c_void_p).value, hInstance=inst,
                        hbrBackground=_gdi.CreateSolidBrush(r | g << 8 | b << 16), lpszClassName=name)
        _u.RegisterClassW(ctypes.byref(cls))        # fails harmlessly if it's already there
        for _ in range(4):
            # layered + transparent: clicks go through; tool window + no-activate: never in Alt+Tab
            h = _u.CreateWindowExW(0x80000 | 0x20 | 0x80 | 0x08000000, name, "", 0x80000000,
                                   0, 0, 1, 1, None, None, inst, None)
            if not h:
                raise ctypes.WinError(ctypes.get_last_error())
            self.strips.append(h)
            _u.SetLayeredWindowAttributes(h, 0, 255, 2)
            if not _u.SetWindowDisplayAffinity(h, 0x11):        # leave it out of captures
                self.hidden_from_capture = False

    def _rect(self):
        """Outer edge of the border, or None if there's nothing to draw around."""
        screens = V.list_screens()
        if self.source["kind"] == "screen":
            return next((s["rect"] for s in screens if s["index"] == self.source["index"]), None)
        h = self.source["hwnd"]
        if not _u.IsWindow(h) or not _u.IsWindowVisible(h) or _u.IsIconic(h):
            return None
        cloaked = w.DWORD(0)                # on another virtual desktop
        _dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
        r = w.RECT()
        if cloaked.value or _dwm.DwmGetWindowAttribute(h, 9, ctypes.byref(r), ctypes.sizeof(r)):
            return None
        box = (r.left - THICK, r.top - THICK, r.right + THICK, r.bottom + THICK)
        x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        s = next((s["rect"] for s in screens
                  if s["rect"][0] <= x < s["rect"][2] and s["rect"][1] <= y < s["rect"][3]), None)
        fills = s and r.left <= s[0] and r.top <= s[1] and r.right >= s[2] and r.bottom >= s[3]
        if s and (_u.IsZoomed(h) or fills):     # no room outside it, so draw just inside its edges
            box = (max(box[0], s[0]), max(box[1], s[1]), min(box[2], s[2]), min(box[3], s[3]))
        return box

    def _place(self, x0, y0, x1, y1):
        after = -1                          # on top of everything
        in_place = True
        if self.source["kind"] == "window":
            h = self.source["hwnd"]
            if not _u.GetWindowLongW(h, -20) & 0x8:
                # just above its own window, so it doesn't show over windows covering that one
                above = _u.GetWindow(h, 3)
                in_place = above in self.strips
                after = above or 0
        if self.drawn == (x0, y0, x1, y1) and in_place:
            return
        t = THICK
        for strip, (x, y, cx, cy) in zip(self.strips, (
                (x0, y0, x1 - x0, t), (x0, y1 - t, x1 - x0, t),
                (x0, y0 + t, t, y1 - y0 - 2 * t), (x1 - t, y0 + t, t, y1 - y0 - 2 * t))):
            # 0x10 don't activate, 0x40 show, 0x200 leave owners alone, 0x4 keep the order
            flags = 0x10 | 0x40 | 0x200 | (0x4 if in_place and after != -1 else 0)
            _u.SetWindowPos(strip, after, x, y, cx, cy, flags)
        self.drawn = (x0, y0, x1, y1)

    def _put_away(self):
        for h in self.strips:
            _u.DestroyWindow(h)
        self.strips = []
        self.drawn = None
