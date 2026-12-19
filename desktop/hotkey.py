"""System-wide hotkeys.

Windows uses RegisterHotKey, which tells us only about our own shortcuts (no
keyboard hook). macOS and Linux (X11) use pynput.
"""

from __future__ import annotations

import sys
import threading
from typing import Callable

_MODIFIERS = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004, "win": 0x0008}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012


def parse_hotkey(combo: str) -> tuple[int, int]:
    """'ctrl+shift+space' -> (Windows modifier flags, virtual key code)."""
    *mods, key = [p.strip().lower() for p in combo.split("+")]
    flags = 0
    for mod in mods:
        if mod not in _MODIFIERS:
            raise ValueError(f"unknown modifier {mod!r} in hotkey {combo!r}")
        flags |= _MODIFIERS[mod]
    if key == "space":
        code = 0x20
    elif len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    else:
        raise ValueError(f"unsupported key {key!r} in hotkey {combo!r}")
    if not flags:
        raise ValueError(f"hotkey {combo!r} needs a modifier such as ctrl")
    return flags, code


class GlobalHotkeys:
    """`bindings` maps a combo to a callback, which runs on a background thread
    (emit a Qt signal from it). `failed` lists combos another app already owns."""

    def __init__(self, bindings: dict[str, Callable[[], None]]) -> None:
        self.bindings = bindings
        self.failed: list[str] = []
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._listener = None

    def start(self) -> None:
        if sys.platform == "win32":
            ready = threading.Event()
            self._thread = threading.Thread(target=self._windows_loop, args=(ready,),
                                            name="findthat-hotkeys", daemon=True)
            self._thread.start()
            ready.wait(3)
            return
        try:
            from pynput import keyboard

            combos = {"+".join(p if len(p) == 1 else f"<{p}>" for p in c.lower().split("+")): fn
                      for c, fn in self.bindings.items()}
            self._listener = keyboard.GlobalHotKeys(combos)
            self._listener.start()
        except Exception:  # no X server, no accessibility permission, ...
            self.failed = list(self.bindings)

    def _windows_loop(self, ready: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # creates the message queue
        callbacks = {}
        for number, (combo, fn) in enumerate(self.bindings.items(), start=1):
            flags, code = parse_hotkey(combo)
            if user32.RegisterHotKey(None, number, flags | _MOD_NOREPEAT, code):
                callbacks[number] = fn
            else:
                self.failed.append(combo)
        ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY and msg.wParam in callbacks:
                    callbacks[msg.wParam]()
        finally:
            for number in callbacks:
                user32.UnregisterHotKey(None, number)

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
            self._thread.join(2)
        if self._listener:
            self._listener.stop()
