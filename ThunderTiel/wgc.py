# Capture one window with Windows Graphics Capture (the API OBS and the Snipping
# Tool use), over ctypes. Unlike Desktop Duplication it gets the window's own
# image, so other windows on top of it don't show up, and it still sees
# hardware-accelerated video. Used for the pinned window (see pin.py).
#
# Windows 10 1903+ only. Used from the ThunderTiel capture thread only.
# The frame pool is free-threaded and polled with TryGetNextFrame, so no
# WinRT event handlers or message loop are needed.

import ctypes
from ctypes import wintypes as wt
import numpy as np
from .dda import (GUID, P, HRESULT, _method, _release, _check, D3D11_TEXTURE2D_DESC, D3D11_BOX,
                  D3D11_MAPPED_SUBRESOURCE, DXGI_FORMAT_B8G8R8A8_UNORM, D3D11_SDK_VERSION,
                  D3D11_USAGE_STAGING, D3D11_USAGE_DEFAULT, D3D11_CPU_ACCESS_READ, D3D11_MAP_READ, QI,
                  DEVICE_CREATETEXTURE2D, CTX_MAP, CTX_UNMAP, CTX_COPYSUBRESOURCEREGION)

IID_IGraphicsCaptureItemInterop = GUID("3628e81b-3cac-4c60-b7f4-23ce0e0c3356")
IID_IGraphicsCaptureItem = GUID("79c3f95b-31f7-4ec2-a464-632ef5d30760")
IID_IDirect3D11CaptureFramePoolStatics2 = GUID("589b103f-6bbc-5df5-a991-02e28b3b66d5")
IID_IGraphicsCaptureSession2 = GUID("2c39ae40-7d2e-5044-804e-8b6799d4cf9e")
IID_IGraphicsCaptureSession3 = GUID("f2cdd966-22ae-5ea1-9596-3a289344c3be")
IID_IClosable = GUID("30d5a829-7fa4-4026-83bb-d75bae4ea99e")
IID_IDirect3DDevice = GUID("a37624ab-8d5f-4650-9d3e-9eae3d9bc670")
IID_IDirect3DDxgiInterfaceAccess = GUID("a9b3d012-3df2-4ee3-b8d1-8695f457d3c1")
IID_IDXGIDevice = GUID("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
IID_ID3D11Texture2D = GUID("6f15aaf2-d208-4e89-9ab4-489535d34f9c")

D3D_DRIVER_TYPE_HARDWARE = 1
D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
PIXEL_B8G8R8A8 = 87   # DirectXPixelFormat.B8G8R8A8UIntNormalized

# vtable indices: IUnknown 0-2, IInspectable 3-5, then the interface's own methods
INTEROP_CREATEFORWINDOW = 3
STATICS2_CREATEFREETHREADED = 6
POOL_RECREATE, POOL_TRYGETNEXTFRAME, POOL_CREATECAPTURESESSION = 6, 7, 10
SESSION_STARTCAPTURE = 6
SESSION2_PUT_CURSOR = 7
SESSION3_PUT_BORDER = 7
FRAME_GET_SURFACE, FRAME_GET_CONTENTSIZE = 6, 8
CLOSABLE_CLOSE = 6
DXGIACCESS_GETINTERFACE = 3
TEX_GETDESC = 10


class SizeInt32(ctypes.Structure):
    _fields_ = [("Width", ctypes.c_int32), ("Height", ctypes.c_int32)]


_combase = ctypes.WinDLL("combase")
_combase.RoInitialize.restype, _combase.RoInitialize.argtypes = HRESULT, [ctypes.c_int]
_combase.WindowsCreateString.restype = HRESULT
_combase.WindowsCreateString.argtypes = [wt.LPCWSTR, ctypes.c_uint32, ctypes.POINTER(P)]
_combase.WindowsDeleteString.restype, _combase.WindowsDeleteString.argtypes = HRESULT, [P]
_combase.RoGetActivationFactory.restype = HRESULT
_combase.RoGetActivationFactory.argtypes = [P, ctypes.POINTER(GUID), ctypes.POINTER(P)]


def _factory(class_name, iid):
    hs = P()
    _check(_combase.WindowsCreateString(class_name, len(class_name), ctypes.byref(hs)), "WindowsCreateString")
    try:
        f = P()
        _check(_combase.RoGetActivationFactory(hs, ctypes.byref(iid), ctypes.byref(f)),
               "RoGetActivationFactory(%s)" % class_name)
        return f
    finally:
        _combase.WindowsDeleteString(hs)


def _qi(obj, iid):
    out = P()
    hr = _method(obj, QI, ctypes.POINTER(GUID), ctypes.POINTER(P))(ctypes.byref(iid), ctypes.byref(out))
    return out if hr >= 0 and out else None


def _close(obj):
    """IClosable.Close() then Release."""
    if not obj:
        return
    c = _qi(obj, IID_IClosable)
    if c:
        _method(c, CLOSABLE_CLOSE)()
        _release(c)
    _release(obj)


class WindowCapture:
    """Latest image of one window, kept on the GPU (`cache`, `size` = its width,
    height; (0, 0) until the first frame). read() copies out only the part
    that is needed, like dda.DesktopDuplicator."""

    def __init__(self, hwnd):
        self.dev = self.ctx = self.wdev = self.item = self.pool = self.session = None
        self.staging, self.staging_size = None, (0, 0)
        self.cache, self.cache_size = None, (0, 0)
        self.pool_size = (0, 0)
        self.size = (0, 0)
        try:
            self._open(hwnd)
        except Exception:
            self.close()
            raise

    def _open(self, hwnd):
        _combase.RoInitialize(1)   # RO_INIT_MULTITHREADED; "already initialised" is fine
        d3d11 = ctypes.windll.d3d11
        dev, ctx = P(), P()
        _check(d3d11.D3D11CreateDevice(None, D3D_DRIVER_TYPE_HARDWARE, None, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                                       None, 0, D3D11_SDK_VERSION, ctypes.byref(dev), None, ctypes.byref(ctx)),
               "D3D11CreateDevice")
        self.dev, self.ctx = dev, ctx

        dxgi = _qi(dev, IID_IDXGIDevice)
        if not dxgi:
            raise OSError("no IDXGIDevice")
        try:
            insp = P()
            d3d11.CreateDirect3D11DeviceFromDXGIDevice.restype = HRESULT
            d3d11.CreateDirect3D11DeviceFromDXGIDevice.argtypes = [P, ctypes.POINTER(P)]
            _check(d3d11.CreateDirect3D11DeviceFromDXGIDevice(dxgi, ctypes.byref(insp)),
                   "CreateDirect3D11DeviceFromDXGIDevice")
        finally:
            _release(dxgi)
        self.wdev = _qi(insp, IID_IDirect3DDevice)
        _release(insp)
        if not self.wdev:
            raise OSError("no IDirect3DDevice")

        interop = _factory("Windows.Graphics.Capture.GraphicsCaptureItem", IID_IGraphicsCaptureItemInterop)
        try:
            item = P()
            _check(_method(interop, INTEROP_CREATEFORWINDOW, P, ctypes.POINTER(GUID), ctypes.POINTER(P))(
                hwnd, ctypes.byref(IID_IGraphicsCaptureItem), ctypes.byref(item)), "CreateForWindow")
            self.item = item
        finally:
            _release(interop)
        size = SizeInt32()
        _check(_method(self.item, 7, ctypes.POINTER(SizeInt32))(ctypes.byref(size)), "GraphicsCaptureItem.Size")

        statics = _factory("Windows.Graphics.Capture.Direct3D11CaptureFramePool",
                           IID_IDirect3D11CaptureFramePoolStatics2)
        try:
            pool = P()
            _check(_method(statics, STATICS2_CREATEFREETHREADED, P, ctypes.c_int, ctypes.c_int32, SizeInt32,
                           ctypes.POINTER(P))(self.wdev, PIXEL_B8G8R8A8, 2, size, ctypes.byref(pool)),
                   "CreateFreeThreaded")
            self.pool = pool
            self.pool_size = (size.Width, size.Height)
        finally:
            _release(statics)

        session = P()
        _check(_method(self.pool, POOL_CREATECAPTURESESSION, P, ctypes.POINTER(P))(self.item, ctypes.byref(session)),
               "CreateCaptureSession")
        self.session = session
        s2 = _qi(session, IID_IGraphicsCaptureSession2)   # Windows 10 2004+
        if s2:
            _method(s2, SESSION2_PUT_CURSOR, ctypes.c_ubyte)(0)
            _release(s2)
        s3 = _qi(session, IID_IGraphicsCaptureSession3)   # Windows 11: no yellow frame around the window
        if s3:
            _method(s3, SESSION3_PUT_BORDER, ctypes.c_ubyte)(0)
            _release(s3)
        _check(_method(session, SESSION_STARTCAPTURE)(), "StartCapture")

    def update(self):
        """Take the newest frame, if any, into the GPU cache. True if it changed."""
        got, frame = False, P()
        while True:   # drain the pool, keep only the newest
            f = P()
            if _method(self.pool, POOL_TRYGETNEXTFRAME, ctypes.POINTER(P))(ctypes.byref(f)) < 0 or not f:
                break
            _close(frame)
            frame = f
        if not frame:
            return False
        try:
            cs = SizeInt32()
            _method(frame, FRAME_GET_CONTENTSIZE, ctypes.POINTER(SizeInt32))(ctypes.byref(cs))
            cw, ch = cs.Width, cs.Height
            if (cw, ch) != self.pool_size and cw > 0 and ch > 0:
                # The window was resized: the next frames come at the new size.
                _method(self.pool, POOL_RECREATE, P, ctypes.c_int, ctypes.c_int32, SizeInt32)(
                    self.wdev, PIXEL_B8G8R8A8, 2, cs)
                self.pool_size = (cw, ch)
            surface = P()
            _check(_method(frame, FRAME_GET_SURFACE, ctypes.POINTER(P))(ctypes.byref(surface)), "Frame.Surface")
            try:
                access = _qi(surface, IID_IDirect3DDxgiInterfaceAccess)
                if not access:
                    return False
                tex = P()
                try:
                    _check(_method(access, DXGIACCESS_GETINTERFACE, ctypes.POINTER(GUID), ctypes.POINTER(P))(
                        ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex)), "GetInterface(ID3D11Texture2D)")
                finally:
                    _release(access)
                try:
                    desc = D3D11_TEXTURE2D_DESC()
                    _method(tex, TEX_GETDESC, ctypes.POINTER(D3D11_TEXTURE2D_DESC))(ctypes.byref(desc))
                    cw, ch = min(cw, desc.Width), min(ch, desc.Height)
                    if cw <= 0 or ch <= 0:
                        return False
                    if self.cache_size != (desc.Width, desc.Height):
                        _release(self.cache)
                        self.cache = None
                        self.cache = self._texture(desc.Width, desc.Height, D3D11_USAGE_DEFAULT, 0)
                        self.cache_size = (desc.Width, desc.Height)
                    box = D3D11_BOX(0, 0, 0, cw, ch, 1)
                    self._copy(self.cache, tex, box)
                    self.size = (cw, ch)
                    got = True
                finally:
                    _release(tex)
            finally:
                _release(surface)
        finally:
            _close(frame)
        return got

    def _texture(self, w, h, usage, cpu):
        desc = D3D11_TEXTURE2D_DESC(w, h, 1, 1, DXGI_FORMAT_B8G8R8A8_UNORM, 1, 0, usage, 0, cpu, 0)
        tex = P()
        _check(_method(self.dev, DEVICE_CREATETEXTURE2D, ctypes.POINTER(D3D11_TEXTURE2D_DESC), P,
                       ctypes.POINTER(P))(ctypes.byref(desc), None, ctypes.byref(tex)), "CreateTexture2D")
        return tex

    def _copy(self, dst, src, box):
        _method(self.ctx, CTX_COPYSUBRESOURCEREGION, P, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                ctypes.c_uint, P, ctypes.c_uint, ctypes.POINTER(D3D11_BOX))(
            dst, 0, 0, 0, 0, src, 0, ctypes.byref(box))

    def read(self, win_rect, sx, sy, w, h, out):
        """Copy screen rect (sx, sy, w, h) of the window, whose screen rect is
        win_rect (l, t, r, b), into `out` (uint8 h x w x 4, BGRA, top-down).
        Only the part of the window under that rect leaves the GPU; the rest
        of `out` is black (not drawn anyway: see the "show" rect)."""
        iw, ih = self.size
        if not iw or not ih:
            out[:] = 0
            return
        l, t, r, b = win_rect
        kx, ky = iw / max(1, r - l), ih / max(1, b - t)   # 1 unless DPI-scaled coordinates
        # requested rect in image pixels, then clipped to the image
        px0, py0 = int(round((sx - l) * kx)), int(round((sy - t) * ky))
        px1, py1 = int(round((sx + w - l) * kx)), int(round((sy + h - t) * ky))
        x0, y0, x1, y1 = max(px0, 0), max(py0, 0), min(px1, iw), min(py1, ih)
        if x1 <= x0 or y1 <= y0:
            out[:] = 0
            return
        cw, ch = x1 - x0, y1 - y0
        if self.staging_size != (cw, ch):
            _release(self.staging)
            self.staging = None
            self.staging = self._texture(cw, ch, D3D11_USAGE_STAGING, D3D11_CPU_ACCESS_READ)
            self.staging_size = (cw, ch)
        self._copy(self.staging, self.cache, D3D11_BOX(x0, y0, 0, x1, y1, 1))
        m = D3D11_MAPPED_SUBRESOURCE()
        _check(_method(self.ctx, CTX_MAP, P, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint,
                       ctypes.POINTER(D3D11_MAPPED_SUBRESOURCE))(
            self.staging, 0, D3D11_MAP_READ, 0, ctypes.byref(m)), "Map")
        try:
            src = np.ctypeslib.as_array((ctypes.c_ubyte * (m.RowPitch * ch)).from_address(m.pData))
            src = src.reshape(ch, m.RowPitch)[:, :cw * 4].reshape(ch, cw, 4)
            if (px1 - px0, py1 - py0) == (w, h):
                # 1:1 pixels (the usual case): plain slice copies, no per-pixel lookups
                ox, oy = x0 - px0, y0 - py0
                if (ox, oy, cw, ch) != (0, 0, w, h):
                    out[:] = 0
                out[oy:oy + ch, ox:ox + cw] = src
                return
            ys = np.floor(py0 + (np.arange(h) + 0.5) * (py1 - py0) / h).astype(np.int64) - y0
            xs = np.floor(px0 + (np.arange(w) + 0.5) * (px1 - px0) / w).astype(np.int64) - x0
            vy, vx = (ys >= 0) & (ys < ch), (xs >= 0) & (xs < cw)
            out[:] = 0
            out[np.ix_(vy, vx)] = src[np.ix_(ys[vy], xs[vx])]
        finally:
            _method(self.ctx, CTX_UNMAP, P, ctypes.c_uint)(self.staging, 0)

    def close(self):
        _close(self.session)
        _close(self.pool)
        _release(self.item)
        _release(self.staging)
        _release(self.cache)
        _close(self.wdev)
        for name in ("ctx", "dev"):
            _release(getattr(self, name))
        self.session = self.pool = self.item = self.staging = self.cache = self.wdev = self.ctx = self.dev = None
        self.staging_size = self.cache_size = self.size = (0, 0)

