"""
Fast Win32 GDI BitBlt screen capture for Windows (DPI-aware, zero external deps beyond numpy/cv2).
Returns BGR numpy arrays directly for OpenCV processing.
"""
import ctypes
from ctypes import wintypes
import numpy as np

try:
    ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

SRCCOPY = 0x00CC0020
BI_RGB = 0
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
shell32 = ctypes.windll.shell32

user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int


def get_screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def get_foreground_title() -> str:
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value.strip()


def is_hsr_foreground() -> bool:
    return get_foreground_title() in ("崩坏：星穹铁道", "Honkai: Star Rail")


def is_admin() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


class FastScreenGrabber:
    """Reusable GDI BitBlt grabber for 30-60 FPS ROI or fullscreen capture."""

    def __init__(self, region: tuple[int, int, int, int] | None = None):
        sw, sh = get_screen_size()
        if region is None:
            x, y, w, h = 0, 0, sw, sh
        else:
            x, y, w, h = region
        self.x, self.y, self.w, self.h = int(x), int(y), int(w), int(h)

        self.hdc_screen = user32.GetDC(0)
        self.hdc_mem = gdi32.CreateCompatibleDC(self.hdc_screen)
        self.hbmp = gdi32.CreateCompatibleBitmap(self.hdc_screen, self.w, self.h)
        self.old_bmp = gdi32.SelectObject(self.hdc_mem, self.hbmp)

        self.bmi = BITMAPINFO()
        self.bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        self.bmi.bmiHeader.biWidth = self.w
        self.bmi.bmiHeader.biHeight = -self.h  # top-down DIB
        self.bmi.bmiHeader.biPlanes = 1
        self.bmi.bmiHeader.biBitCount = 32
        self.bmi.bmiHeader.biCompression = BI_RGB
        self._buf = np.empty((self.h, self.w, 4), dtype=np.uint8)

    def grab(self) -> np.ndarray:
        """Capture ROI and return a (H, W, 3) BGR contiguous numpy array."""
        gdi32.BitBlt(
            self.hdc_mem, 0, 0, self.w, self.h,
            self.hdc_screen, self.x, self.y, SRCCOPY
        )
        gdi32.GetDIBits(
            self.hdc_mem, self.hbmp, 0, self.h,
            self._buf.ctypes.data, ctypes.byref(self.bmi), DIB_RGB_COLORS
        )
        return self._buf[:, :, :3].copy()

    def close(self):
        if getattr(self, "hdc_mem", None):
            gdi32.SelectObject(self.hdc_mem, self.old_bmp)
            gdi32.DeleteObject(self.hbmp)
            gdi32.DeleteDC(self.hdc_mem)
            user32.ReleaseDC(0, self.hdc_screen)
            self.hdc_mem = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
