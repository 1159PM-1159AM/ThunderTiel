# Minimal DXGI Desktop Duplication (the API Windows screen sharing uses) over
# ctypes. Unlike GDI BitBlt it sees hardware-accelerated video (YouTube in a
# browser, video players), and it still honours WDA_EXCLUDEFROMCAPTURE, so
# the Blender window is left out of the image.
#
# Windows 8+ only. Used from the ThunderTiel capture thread only.

import ctypes
from ctypes import wintypes as wt
import numpy as np

HRESULT = ctypes.c_long
P = ctypes.c_void_p

DXGI_ERROR_WAIT_TIMEOUT = 0x887A0027 - (1 << 32)
DXGI_ERROR_ACCESS_LOST = 0x887A0026 - (1 << 32)
DXGI_ERROR_NOT_FOUND = 0x887A0002 - (1 << 32)
DXGI_FORMAT_B8G8R8A8_UNORM = 87
D3D_DRIVER_TYPE_UNKNOWN = 0
D3D11_SDK_VERSION = 7
D3D11_USAGE_DEFAULT, D3D11_USAGE_STAGING = 0, 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1


class GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        h = s.replace("-", "")
        super().__init__(int(h[0:8], 16), int(h[8:12], 16), int(h[12:16], 16),
                         (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:32])))


IID_IDXGIFactory1 = GUID("770aae78-f26f-4dba-a829-253c83d1b387")
IID_IDXGIOutput1 = GUID("00cddea8-939b-4b83-a340-a685226666cc")
IID_ID3D11Texture2D = GUID("6f15aaf2-d208-4e89-9ab4-489535d34f9c")


class DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [("DeviceName", wt.WCHAR * 32), ("DesktopCoordinates", wt.RECT),
                ("AttachedToDesktop", wt.BOOL), ("Rotation", ctypes.c_uint), ("Monitor", P)]


class DXGI_OUTDUPL_DESC(ctypes.Structure):
    _fields_ = [("Width", ctypes.c_uint), ("Height", ctypes.c_uint),
                ("RefreshNum", ctypes.c_uint), ("RefreshDen", ctypes.c_uint),
                ("Format", ctypes.c_uint), ("ScanlineOrdering", ctypes.c_uint),
                ("Scaling", ctypes.c_uint), ("Rotation", ctypes.c_uint),
                ("DesktopImageInSystemMemory", wt.BOOL)]


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [("Width", ctypes.c_uint), ("Height", ctypes.c_uint), ("MipLevels", ctypes.c_uint),
                ("ArraySize", ctypes.c_uint), ("Format", ctypes.c_uint),
                ("SampleCount", ctypes.c_uint), ("SampleQuality", ctypes.c_uint),
                ("Usage", ctypes.c_uint), ("BindFlags", ctypes.c_uint),
                ("CPUAccessFlags", ctypes.c_uint), ("MiscFlags", ctypes.c_uint)]


class D3D11_BOX(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint) for n in ("left", "top", "front", "right", "bottom", "back")]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", P), ("RowPitch", ctypes.c_uint), ("DepthPitch", ctypes.c_uint)]


_u32 = ctypes.WinDLL("user32")
_u32.MonitorFromWindow.restype, _u32.MonitorFromWindow.argtypes = P, [P, wt.DWORD]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


_u32.GetMonitorInfoW.restype, _u32.GetMonitorInfoW.argtypes = wt.BOOL, [P, ctypes.POINTER(MONITORINFO)]


def monitor_of_window(hwnd):
    return _u32.MonitorFromWindow(hwnd, 2) or 0   # MONITOR_DEFAULTTONEAREST


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, P, P, ctypes.POINTER(wt.RECT), wt.LPARAM)
_u32.EnumDisplayMonitors.restype = wt.BOOL
_u32.EnumDisplayMonitors.argtypes = [P, ctypes.POINTER(wt.RECT), _MONITORENUMPROC, wt.LPARAM]


def monitors_of_rect(sx, sy, w, h):
    """HMONITORs of every monitor that screen rect (sx, sy, w, h) overlaps."""
    found = []

    def cb(hmon, _hdc, _rc, _lp):
        found.append(hmon or 0)
        return True
    clip = wt.RECT(sx, sy, sx + w, sy + h)
    _u32.EnumDisplayMonitors(None, ctypes.byref(clip), _MONITORENUMPROC(cb), 0)
    return [m for m in found if m]


def monitor_rect(hmon):
    """Monitor rect in Blender's (window) coordinate space."""
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not _u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        raise OSError("GetMonitorInfoW failed")
    r = mi.rcMonitor
    return (r.left, r.top, r.right, r.bottom)


def _method(obj, index, *argtypes):
    """Bound COM method `index` of interface pointer `obj` (returns HRESULT)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(P)))[0]
    fn = ctypes.WINFUNCTYPE(HRESULT, P, *argtypes)(vtbl[index])
    return lambda *a: fn(obj, *a)


def _release(obj):
    if obj:
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(P)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, P)(vtbl[2])(obj)


def _check(hr, what):
    if hr < 0:
        raise OSError(f"{what} failed (0x{hr & 0xFFFFFFFF:08X})")


# vtable indices (IUnknown 0-2, IDXGIObject 3-6, ID3D11DeviceChild 3-6)
QI = 0
FACTORY1_ENUMADAPTERS1 = 12
ADAPTER_ENUMOUTPUTS = 7
OUTPUT_GETDESC = 7
OUTPUT1_DUPLICATEOUTPUT = 22
DUPL_GETDESC, DUPL_ACQUIRE, DUPL_RELEASEFRAME = 7, 8, 14
DEVICE_CREATETEXTURE2D = 5
CTX_MAP, CTX_UNMAP, CTX_COPYSUBRESOURCEREGION, CTX_COPYRESOURCE = 14, 15, 46, 47


class DesktopDuplicator:
    def __init__(self):
        self.dev = self.ctx = self.dup = self.cache = None
        self.staging, self.staging_size = None, (0, 0)
        self.rect = (0, 0, 0, 0)   # monitor in DXGI (physical) desktop coordinates
        self.mrect = (0, 0, 0, 0)  # same monitor in Blender's window coordinates
        self.hmon = 0
        self.has_frame = False

    # ------------------------------------------------------------ setup

    def contains(self, hmon):
        return self.dup is not None and self.hmon == hmon

    def open(self, hmon):
        """Duplicate monitor `hmon` (an HMONITOR)."""
        self.close()
        dxgi, d3d11 = ctypes.windll.dxgi, ctypes.windll.d3d11
        factory = P()
        _check(dxgi.CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory1), ctypes.byref(factory)), "CreateDXGIFactory1")
        adapter = output = None
        seen = []
        try:
            ai = 0
            while output is None:
                a = P()
                hr = _method(factory, FACTORY1_ENUMADAPTERS1, ctypes.c_uint, ctypes.POINTER(P))(ai, ctypes.byref(a))
                if hr == DXGI_ERROR_NOT_FOUND:
                    break
                _check(hr, "EnumAdapters1")
                oi = 0
                while True:
                    o = P()
                    hr = _method(a, ADAPTER_ENUMOUTPUTS, ctypes.c_uint, ctypes.POINTER(P))(oi, ctypes.byref(o))
                    if hr == DXGI_ERROR_NOT_FOUND:
                        break
                    _check(hr, "EnumOutputs")
                    d = DXGI_OUTPUT_DESC()
                    _method(o, OUTPUT_GETDESC, ctypes.POINTER(DXGI_OUTPUT_DESC))(ctypes.byref(d))
                    rc = d.DesktopCoordinates
                    seen.append((d.DeviceName, (rc.left, rc.top, rc.right, rc.bottom), d.Monitor))
                    if d.AttachedToDesktop and (d.Monitor or 0) == hmon:
                        adapter, output = a, o
                        self.rect = (rc.left, rc.top, rc.right, rc.bottom)
                        break
                    _release(o)
                    oi += 1
                if adapter is None:
                    _release(a)
                ai += 1
            if output is None:
                raise OSError(f"no DXGI output for monitor {hmon}; outputs: {seen}")

            dev, ctx = P(), P()
            _check(d3d11.D3D11CreateDevice(adapter, D3D_DRIVER_TYPE_UNKNOWN, None, 0, None, 0,
                                           D3D11_SDK_VERSION, ctypes.byref(dev), None, ctypes.byref(ctx)),
                   "D3D11CreateDevice")
            self.dev, self.ctx = dev, ctx

            out1 = P()
            _check(_method(output, QI, ctypes.POINTER(GUID), ctypes.POINTER(P))(
                ctypes.byref(IID_IDXGIOutput1), ctypes.byref(out1)), "QueryInterface(IDXGIOutput1)")
            try:
                dup = P()
                _check(_method(out1, OUTPUT1_DUPLICATEOUTPUT, P, ctypes.POINTER(P))(dev, ctypes.byref(dup)),
                       "DuplicateOutput")
                self.dup = dup
            finally:
                _release(out1)
        finally:
            _release(output)
            _release(adapter)
            _release(factory)

        dd = DXGI_OUTDUPL_DESC()
        _method(self.dup, DUPL_GETDESC, ctypes.POINTER(DXGI_OUTDUPL_DESC))(ctypes.byref(dd))
        if dd.Format != DXGI_FORMAT_B8G8R8A8_UNORM:
            raise OSError(f"desktop format {dd.Format} not supported (HDR on?)")
        if dd.Rotation not in (0, 1):
            raise OSError("rotated monitors are not supported")
        self.cache = self._texture(dd.Width, dd.Height, D3D11_USAGE_DEFAULT, 0)
        self.mrect = monitor_rect(hmon)
        self.hmon = hmon
        self.has_frame = False

    def _texture(self, w, h, usage, cpu):
        desc = D3D11_TEXTURE2D_DESC(w, h, 1, 1, DXGI_FORMAT_B8G8R8A8_UNORM, 1, 0, usage, 0, cpu, 0)
        tex = P()
        _check(_method(self.dev, DEVICE_CREATETEXTURE2D, ctypes.POINTER(D3D11_TEXTURE2D_DESC), P,
                       ctypes.POINTER(P))(ctypes.byref(desc), None, ctypes.byref(tex)), "CreateTexture2D")
        return tex

    def close(self):
        for name in ("staging", "cache", "dup", "ctx", "dev"):
            _release(getattr(self, name))
            setattr(self, name, None)
        self.staging_size = (0, 0)
        self.has_frame = False

    # ------------------------------------------------------------ frames

    def update(self, timeout_ms=0):
        """Pull the newest desktop image into the cache texture. True if it changed."""
        info = (ctypes.c_ubyte * 64)()
        res = P()
        hr = _method(self.dup, DUPL_ACQUIRE, ctypes.c_uint, P, ctypes.POINTER(P))(
            timeout_ms, ctypes.byref(info), ctypes.byref(res))
        if hr == DXGI_ERROR_WAIT_TIMEOUT:
            return False
        if hr == DXGI_ERROR_ACCESS_LOST:
            raise ConnectionResetError("desktop duplication lost (resolution change, UAC, fullscreen app)")
        _check(hr, "AcquireNextFrame")
        try:
            tex = P()
            _check(_method(res, QI, ctypes.POINTER(GUID), ctypes.POINTER(P))(
                ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex)), "QueryInterface(ID3D11Texture2D)")
            try:
                _method(self.ctx, CTX_COPYRESOURCE, P, P)(self.cache, tex)
                self.has_frame = True
            finally:
                _release(tex)
        finally:
            _release(res)
            _method(self.dup, DUPL_RELEASEFRAME)()
        return True

    def read(self, sx, sy, w, h, out, clear=True):
        """Copy screen rect (sx, sy, w, h), in Blender's window coordinates, into
        `out` (uint8 h x w x 4, BGRA, top-down). With clear=False only the part
        on this monitor is written, so several monitors can fill one rect."""
        if not self.has_frame:
            if clear:
                out[:] = 0
            return
        ml, mt, mr, mb = self.mrect
        l, t, r, b = self.rect
        kx = (r - l) / max(1, mr - ml)     # != 1 only if Blender's coordinates are DPI-scaled
        ky = (b - t) / max(1, mb - mt)
        # requested rect in DXGI coordinates, clipped to this monitor
        px0, py0 = int(round(l + (sx - ml) * kx)), int(round(t + (sy - mt) * ky))
        px1, py1 = int(round(l + (sx + w - ml) * kx)), int(round(t + (sy + h - mt) * ky))
        x0, y0, x1, y1 = max(px0, l), max(py0, t), min(px1, r), min(py1, b)
        if x1 <= x0 or y1 <= y0:
            if clear:
                out[:] = 0
            return
        cw, ch = x1 - x0, y1 - y0
        if self.staging_size != (cw, ch):
            _release(self.staging)
            self.staging = self._texture(cw, ch, D3D11_USAGE_STAGING, D3D11_CPU_ACCESS_READ)
            self.staging_size = (cw, ch)
        box = D3D11_BOX(x0 - l, y0 - t, 0, x1 - l, y1 - t, 1)
        _method(self.ctx, CTX_COPYSUBRESOURCEREGION, P, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                ctypes.c_uint, P, ctypes.c_uint, ctypes.POINTER(D3D11_BOX))(
            self.staging, 0, 0, 0, 0, self.cache, 0, ctypes.byref(box))
        m = D3D11_MAPPED_SUBRESOURCE()
        _check(_method(self.ctx, CTX_MAP, P, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                       ctypes.POINTER(D3D11_MAPPED_SUBRESOURCE))(
            self.staging, 0, D3D11_MAP_READ, 0, ctypes.byref(m)), "Map")
        try:
            src = np.ctypeslib.as_array((ctypes.c_ubyte * (m.RowPitch * ch)).from_address(m.pData))
            src = src.reshape(ch, m.RowPitch)[:, :cw * 4].reshape(ch, cw, 4)
            if (x0, y0, x1, y1) == (px0, py0, px1, py1) and (cw, ch) == (w, h):
                out[:] = src
                return
            # Map each output pixel back to the captured block (handles clipping and DPI scale).
            ys = np.floor(py0 + (np.arange(h) + 0.5) * (py1 - py0) / h).astype(np.int64) - y0
            xs = np.floor(px0 + (np.arange(w) + 0.5) * (px1 - px0) / w).astype(np.int64) - x0
            vy, vx = (ys >= 0) & (ys < ch), (xs >= 0) & (xs < cw)
            if clear:
                out[:] = 0
            out[np.ix_(vy, vx)] = src[np.ix_(ys[vy], xs[vx])]
        finally:
            _method(self.ctx, CTX_UNMAP, P, ctypes.c_uint)(self.staging, 0)
