"""Route the studio's own shortcuts when a native 3D child has input focus.

The X11 connection only registers the listed combinations on the Tk drawing
area, never the desktop. Other applications, dialog windows and ordinary key
events are outside its scope. Tk's own bindings remain usable without XCB.
"""
from __future__ import annotations

import ctypes as ct
import tkinter as tk


class DrawingKeys:
    def __init__(self, stage, actions):
        self.stage = stage
        self.connection = self.fd = None
        self.actions = {}
        if stage.tk.call("tk", "windowingsystem") != "x11":
            return
        try:
            self.start(actions)
        except (OSError, AttributeError, RuntimeError, tk.TclError):
            self.close()

    def start(self, actions):
        void, u32, u8 = ct.c_void_p, ct.c_uint32, ct.c_uint8
        x = self.x = ct.CDLL("libxcb.so.1")
        keys = ct.CDLL("libxcb-keysyms.so.1")
        self.libc = ct.CDLL(None)
        self.libc.free.argtypes = [void]
        self.libc.free.restype = None
        x.xcb_connect.argtypes = [ct.c_char_p, void]
        x.xcb_connect.restype = void
        x.xcb_disconnect.argtypes = [void]
        x.xcb_disconnect.restype = None
        for func in (x.xcb_connection_has_error, x.xcb_get_file_descriptor, x.xcb_flush):
            func.argtypes = [void]
        x.xcb_grab_key.argtypes = [void, u8, u32, ct.c_uint16, u8, u8, u8]
        x.xcb_grab_key.restype = u32
        x.xcb_poll_for_event.argtypes = [void]
        x.xcb_poll_for_event.restype = void
        keys.xcb_key_symbols_alloc.argtypes = [void]
        keys.xcb_key_symbols_alloc.restype = void
        keys.xcb_key_symbols_free.argtypes = [void]
        keys.xcb_key_symbols_free.restype = None
        keys.xcb_key_symbols_get_keycode.argtypes = [void, u32]
        keys.xcb_key_symbols_get_keycode.restype = ct.POINTER(u8)
        window = self.stage.winfo_id()
        conn = self.connection = x.xcb_connect(None, None)
        if not conn or x.xcb_connection_has_error(conn):
            raise OSError("X11 视窗不可用")
        table = keys.xcb_key_symbols_alloc(conn)
        if not table:
            raise OSError("键盘映射不可用")
        try:
            for (symbol, modifiers), handler in actions.items():
                codes = keys.xcb_key_symbols_get_keycode(table, symbol)
                if not codes:
                    continue
                try:
                    for idx in range(256):
                        code = codes[idx]
                        if not code:
                            break
                        # Shift=1, Control=4. Ignore Lock and Mod2 (NumLock).
                        for lock in (0, 2, 16, 18):
                            x.xcb_grab_key(conn, 0, window, modifiers|lock, code, 1, 1)
                        self.actions[code, modifiers] = handler
                finally:
                    self.libc.free(codes)
        finally:
            keys.xcb_key_symbols_free(table)
        x.xcb_flush(conn)
        self.fd = x.xcb_get_file_descriptor(conn)
        self.stage.tk.createfilehandler(self.fd, tk.READABLE, self.ready)
        self.stage.bind("<Destroy>", lambda _: self.close(), add="+")

    def ready(self, _fd, _mask):
        # xcb_key_press_event_t has the keycode at byte 1 and modifiers at byte 28.
        # Ignore synthetic events, releases and notifications.
        while self.connection:
            event = self.x.xcb_poll_for_event(self.connection)
            if not event:
                break
            try:
                if ct.c_uint8.from_address(event).value != 2:
                    continue
                code = ct.c_uint8.from_address(event + 1).value
                state = ct.c_uint16.from_address(event + 28).value & 0xED
                action = self.actions.get((code, state))
                if action and not self.stage.grab_current():
                    self.stage.after_idle(action)
            finally:
                self.libc.free(event)
        if self.connection and self.x.xcb_connection_has_error(self.connection):
            self.close()

    def close(self):
        if self.fd is not None:
            self.stage.tk.deletefilehandler(self.fd)
            self.fd = None
        if self.connection:
            self.x.xcb_disconnect(self.connection)
            self.connection = None
