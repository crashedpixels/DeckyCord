"""Presses Discord's own shortcut for answering or declining a call, in Discord's window and nowhere else.

Run by main.py in a process of its own, because Xlib ends the process on some errors:
    python3 discord_keys.py answer|decline DISPLAY...

The window may be hidden or behind a game. It is told that it has the focus for a moment, or it would ignore the keys. The
real focus stays where it is, so the game notices nothing.
"""
import ctypes as C
import sys
import time

KEY_PRESS, KEY_RELEASE, FOCUS_IN, FOCUS_OUT = 2, 3, 9, 10
CONTROL_L, RETURN, ESCAPE, CONTROL_MASK = 0xFFE3, 0xFF0D, 0xFF1B, 4
# type, key, modifiers held at that moment
SHORTCUTS = {
    "answer": ((KEY_PRESS, CONTROL_L, 0), (KEY_PRESS, RETURN, CONTROL_MASK), (KEY_RELEASE, RETURN, CONTROL_MASK), (KEY_RELEASE, CONTROL_L, CONTROL_MASK)),
    "decline": ((KEY_PRESS, ESCAPE, 0), (KEY_RELEASE, ESCAPE, 0)),
}

UL, P = C.c_ulong, C.c_void_p


class KeyEvent(C.Structure):
    _fields_ = [("type", C.c_int), ("serial", UL), ("send_event", C.c_int), ("display", P), ("window", UL), ("root", UL), ("subwindow", UL),
                ("time", UL), ("x", C.c_int), ("y", C.c_int), ("x_root", C.c_int), ("y_root", C.c_int), ("state", C.c_uint),
                ("keycode", C.c_uint), ("same_screen", C.c_int)]


class FocusEvent(C.Structure):
    _fields_ = [("type", C.c_int), ("serial", UL), ("send_event", C.c_int), ("display", P), ("window", UL), ("mode", C.c_int), ("detail", C.c_int)]


class Event(C.Union):
    _fields_ = [("key", KeyEvent), ("focus", FocusEvent), ("pad", C.c_long * 24)]


def load_xlib():
    x = C.CDLL("libX11.so.6")
    x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = P, [C.c_char_p]
    x.XDefaultRootWindow.restype, x.XDefaultRootWindow.argtypes = UL, [P]
    x.XQueryTree.argtypes = [P, UL, C.POINTER(UL), C.POINTER(UL), C.POINTER(C.POINTER(UL)), C.POINTER(C.c_uint)]
    x.XInternAtom.restype, x.XInternAtom.argtypes = UL, [P, C.c_char_p, C.c_int]
    x.XGetWindowProperty.argtypes = [P, UL, UL, C.c_long, C.c_long, C.c_int, UL, C.POINTER(UL), C.POINTER(C.c_int), C.POINTER(UL),
                                     C.POINTER(UL), C.POINTER(P)]
    x.XKeysymToKeycode.restype, x.XKeysymToKeycode.argtypes = C.c_ubyte, [P, UL]
    x.XSendEvent.argtypes = [P, UL, C.c_int, C.c_long, C.POINTER(Event)]
    x.XSync.argtypes = [P, C.c_int]
    x.XFree.argtypes = [P]
    return x


def text(x, display, window, name):
    kind, form, count, left, value = UL(), C.c_int(), UL(), UL(), P()
    x.XGetWindowProperty(display, window, x.XInternAtom(display, name, 0), 0, 256, 0, 0, C.byref(kind), C.byref(form), C.byref(count),
                         C.byref(left), C.byref(value))
    found = C.string_at(value, count.value) if value.value and form.value == 8 else b""
    if value.value:
        x.XFree(value)
    return found


def discord_windows(x, display, window):
    found = []
    if b"discord" in text(x, display, window, b"WM_CLASS").lower() and text(x, display, window, b"_NET_WM_NAME"):
        found.append(window)
    root, parent, children, count = UL(), UL(), C.POINTER(UL)(), C.c_uint()
    if x.XQueryTree(display, window, C.byref(root), C.byref(parent), C.byref(children), C.byref(count)) and children:
        for i in range(count.value):
            found += discord_windows(x, display, children[i])
        x.XFree(C.cast(children, P))
    return found


def press(x, display, window, shortcut):
    def focus(kind):
        event = Event()
        event.focus = FocusEvent(type=kind, display=display, window=window, mode=0, detail=3)
        x.XSendEvent(display, window, 0, 1 << 21, C.byref(event))
        x.XSync(display, 0)
        time.sleep(0.1)

    focus(FOCUS_IN)
    for kind, key, held in shortcut:
        event = Event()
        event.key = KeyEvent(type=kind, display=display, window=window, root=x.XDefaultRootWindow(display), state=held,
                             keycode=x.XKeysymToKeycode(display, key), same_screen=1)
        x.XSendEvent(display, window, 1, 1 if kind == KEY_PRESS else 2, C.byref(event))
    x.XSync(display, 0)
    time.sleep(0.2)
    focus(FOCUS_OUT)


def main(what, displays):
    x = load_xlib()
    ignore = C.CFUNCTYPE(C.c_int, P, P)(lambda *_: 0)  # a window may close while we look
    x.XSetErrorHandler(ignore)
    for name in displays:
        display = x.XOpenDisplay(name.encode())
        windows = discord_windows(x, display, x.XDefaultRootWindow(display)) if display else []
        for window in windows:
            press(x, display, window, SHORTCUTS[what])
        if windows:
            print(f"pressed in {len(windows)} window{'s' if len(windows) > 1 else ''} on {name}")
            return 0
    print(f"no Discord window on {' '.join(displays) or 'any display'}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
