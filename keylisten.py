# -*- coding: utf-8 -*-
"""常驻键盘监听：Raw Input，只收 MINI60（VID 0C45）的按键

不占用设备、不拦截输入、不影响正常打字。只把"按了哪个键"通知出去。
"""
import ctypes
import ctypes.wintypes as wt
import threading
from ctypes import (POINTER, byref, sizeof, Structure, c_uint, c_ushort, c_ulong,
                    c_void_p, create_unicode_buffer)

user32 = ctypes.WinDLL("user32", use_last_error=True)

WM_INPUT = 0x00FF
WM_CLOSE = 0x0010
RID_INPUT = 0x10000003
RIDI_DEVICENAME = 0x20000007
RIDEV_INPUTSINK = 0x00000100
RIM_TYPEKEYBOARD = 1
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104        # Alt / F10 这类走系统键通道
WM_SYSKEYUP = 0x0105
RI_KEY_E0 = 0x0002
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LSHIFT, VK_RSHIFT = 0xA0, 0xA1
VK_LCONTROL, VK_RCONTROL = 0xA2, 0xA3
VK_LMENU, VK_RMENU = 0xA4, 0xA5


def normalize_modifier_vk(vk, make_code, flags):
    """把 Raw Input 的通用 Shift/Ctrl/Alt 虚拟键码拆成左右实体键码。"""
    if vk == VK_SHIFT:
        if make_code == 0x2A:
            return VK_LSHIFT
        if make_code == 0x36:
            return VK_RSHIFT
    elif vk == VK_CONTROL:
        return VK_RCONTROL if flags & RI_KEY_E0 else VK_LCONTROL
    elif vk == VK_MENU:
        return VK_RMENU if flags & RI_KEY_E0 else VK_LMENU
    return vk


class RAWINPUTDEVICE(Structure):
    _fields_ = [("usUsagePage", c_ushort), ("usUsage", c_ushort),
                ("dwFlags", c_ulong), ("hwndTarget", wt.HWND)]


class RAWINPUTHEADER(Structure):
    _fields_ = [("dwType", c_ulong), ("dwSize", c_ulong),
                ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]


class RAWKEYBOARD(Structure):
    _fields_ = [("MakeCode", c_ushort), ("Flags", c_ushort), ("Reserved", c_ushort),
                ("VKey", c_ushort), ("Message", c_uint), ("ExtraInformation", c_ulong)]


class RAWINPUT(Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("keyboard", RAWKEYBOARD)]


class WNDCLASSW(Structure):
    _fields_ = [("style", c_uint), ("lpfnWndProc", c_void_p), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]


user32.GetRawInputData.argtypes = [wt.HANDLE, c_uint, c_void_p, POINTER(c_uint), c_uint]
user32.GetRawInputData.restype = c_uint
user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, c_uint, c_void_p, POINTER(c_uint)]
user32.GetRawInputDeviceInfoW.restype = c_uint

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wt.HWND, c_uint, wt.WPARAM, wt.LPARAM)


class KeyListener:
    """callback(vk:int, down:bool, devname:str)"""

    def __init__(self, callback, log=None, only_vid="0C45"):
        self.cb = callback
        self.log = log or (lambda m: None)
        self.only_vid = only_vid
        self.hwnd = None
        self.thread = None
        self._proc = None          # 必须保持引用，否则被回收就会崩
        self._names = {}
        self.ready = threading.Event()
        self.other_seen = 0

    # ---- 内部
    def _dev_name(self, h):
        if h in self._names:
            return self._names[h]
        size = c_uint(0)
        user32.GetRawInputDeviceInfoW(h, RIDI_DEVICENAME, None, byref(size))
        buf = create_unicode_buffer(size.value + 2)
        user32.GetRawInputDeviceInfoW(h, RIDI_DEVICENAME, buf, byref(size))
        self._names[h] = buf.value
        return buf.value

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            size = c_uint(0)
            user32.GetRawInputData(lparam, RID_INPUT, None, byref(size), sizeof(RAWINPUTHEADER))
            if size.value:
                buf = (ctypes.c_char * size.value)()
                n = user32.GetRawInputData(lparam, RID_INPUT, buf, byref(size),
                                           sizeof(RAWINPUTHEADER))
                if n:
                    ri = ctypes.cast(buf, POINTER(RAWINPUT)).contents
                    if ri.header.dwType == RIM_TYPEKEYBOARD:
                        kb = ri.keyboard
                        name = self._dev_name(ri.header.hDevice)
                        if kb.Message in (WM_KEYDOWN, WM_KEYUP,
                                          WM_SYSKEYDOWN, WM_SYSKEYUP):
                            mine = self.only_vid.upper() in name.upper()
                            down = kb.Message in (WM_KEYDOWN, WM_SYSKEYDOWN)
                            if mine:
                                try:
                                    vk = normalize_modifier_vk(kb.VKey, kb.MakeCode, kb.Flags)
                                    self.cb(vk, down, name)
                                except Exception as e:
                                    self.log('按键回调异常: %s' % e)
                            else:
                                self.other_seen += 1
        elif msg == WM_CLOSE:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self):
        try:
            self._proc = WNDPROC(self._wndproc)
            hinst = ctypes.windll.kernel32.GetModuleHandleW(None)
            cls = "mini60KeyListen"
            wc = WNDCLASSW()
            wc.lpfnWndProc = ctypes.cast(self._proc, c_void_p)
            wc.hInstance = hinst
            wc.lpszClassName = cls
            user32.RegisterClassW(byref(wc))

            self.hwnd = user32.CreateWindowExW(0, cls, cls, 0, 0, 0, 0, 0,
                                               None, None, hinst, None)
            if not self.hwnd:
                self.log('监听窗口创建失败')
                self.ready.set()
                return

            rid = RAWINPUTDEVICE()
            rid.usUsagePage = 0x01
            rid.usUsage = 0x06
            rid.dwFlags = RIDEV_INPUTSINK
            rid.hwndTarget = self.hwnd
            if not user32.RegisterRawInputDevices(byref(rid), 1, sizeof(RAWINPUTDEVICE)):
                self.log('Raw Input 注册失败: %d' % ctypes.get_last_error())
                self.ready.set()
                return

            self.log('键盘监听已启动')
            self.ready.set()

            msg = wt.MSG()
            while user32.GetMessageW(byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(byref(msg))
                user32.DispatchMessageW(byref(msg))
        except Exception as e:
            import traceback
            self.log('监听线程异常: %s | %s' % (e, traceback.format_exc(limit=2)))
            self.ready.set()

    def start(self):
        self.thread = threading.Thread(target=self._run, name='keylisten', daemon=True)
        self.thread.start()
        self.ready.wait(6)
        return self.hwnd is not None

    def stop(self):
        try:
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
