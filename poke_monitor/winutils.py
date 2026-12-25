"""Windows desktop introspection: monitors, the list of "surfaces" (ground +
visible window top edges) a pet can stand on, and fullscreen detection.
"""
import ctypes
from collections import namedtuple
from ctypes import wintypes

import pywintypes
import win32api
import win32con
import win32gui

# `top` is the top of the monitor the surface is on: a pet needs room to stand
# below it. `ground` marks a monitor's taskbar/bottom edge rather than a window;
# its `hwnd` is then a "ground:<monitor name>" string, so it still has an identity.
Surface = namedtuple("Surface", "left right y hwnd top ground", defaults=(0, False))
Monitor = namedtuple("Monitor", "name rect work")  # rects are (left, top, right, bottom)

_SM_YVIRTUALSCREEN = 77

_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)

_DESKTOP_CLASSES = {"Progman", "WorkerW"}

_dwm_get = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
_dwm_get.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
_dwm_get.restype = ctypes.c_long  # HRESULT

try:
    _set_thread_dpi = ctypes.WinDLL("user32").SetThreadDpiAwarenessContext
    _set_thread_dpi.argtypes = [ctypes.c_void_p]
    _set_thread_dpi.restype = ctypes.c_void_p
except AttributeError:  # before Windows 10 1607
    _set_thread_dpi = None


def get_virtual_top() -> int:
    """Top edge of the bounding box of all monitors combined."""
    return win32api.GetSystemMetrics(_SM_YVIRTUALSCREEN)


def get_monitors() -> list[Monitor]:
    """Every monitor, primary first."""
    monitors = []
    for handle, _dc, _rect in win32api.EnumDisplayMonitors():
        try:
            info = win32api.GetMonitorInfo(handle)
        except pywintypes.error:  # unplugged since it was listed
            continue
        monitors.append((not info["Flags"] & 1, Monitor(info["Device"], info["Monitor"], info["Work"])))
    return [m for _secondary, m in sorted(monitors, key=lambda pair: pair[0])]


def move_window(inner_hwnd, x, y):
    """Move the top-level window that `inner_hwnd` (Tk's winfo_id) sits in."""
    hwnd = win32gui.GetAncestor(inner_hwnd, win32con.GA_ROOT)
    flags = win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
    win32gui.SetWindowPos(hwnd, 0, x, y, 0, 0, flags)


def monitor_at(monitors, x, y):
    """The monitor containing a point, or None."""
    for m in monitors:
        left, top, right, bottom = m.rect
        if left <= x < right and top <= y < bottom:
            return m
    return None


def _monitor_of(monitors, rect):
    """The monitor a window is mostly on (None if it is entirely off-screen)."""
    def overlap(m):
        width = min(rect[2], m.rect[2]) - max(rect[0], m.rect[0])
        height = min(rect[3], m.rect[3]) - max(rect[1], m.rect[1])
        return max(0, width) * max(0, height)

    best = max(monitors, key=overlap, default=None)
    return best if best is not None and overlap(best) > 0 else None


def _is_cloaked(hwnd) -> bool:
    """True for windows Windows calls "visible" but doesn't draw: suspended Store
    apps, and windows on another virtual desktop."""
    value = wintypes.DWORD()
    ok = _dwm_get(hwnd, _DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)) == 0
    return ok and value.value != 0


def _inset_rect(rect, physical, frame):
    """Shrink `rect` by the invisible border between `physical` and `frame`.

    `physical` is the same window as `rect` but in real pixels, as is `frame`.
    On a scaled display `rect` is in scaled units, hence the conversion.
    """
    width, physical_width = rect[2] - rect[0], physical[2] - physical[0]
    if width <= 0 or physical_width <= 0:
        return rect
    ratio = width / physical_width
    return tuple(round(r + (f - p) * ratio) for r, p, f in zip(rect, physical, frame))


def _visible_rect(hwnd, rect):
    """`rect` without the invisible resize border Windows 10/11 puts around windows."""
    if _set_thread_dpi is None:
        return rect
    frame = wintypes.RECT()
    if _dwm_get(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(frame), ctypes.sizeof(frame)) != 0:
        return rect
    # DWM always answers in real pixels, so ask for the window rect in them too.
    previous = _set_thread_dpi(_PER_MONITOR_AWARE_V2)
    try:
        physical = win32gui.GetWindowRect(hwnd)
    finally:
        if previous:
            _set_thread_dpi(previous)
    return _inset_rect(rect, physical, (frame.left, frame.top, frame.right, frame.bottom))


def _covers_monitor(rect, monitor) -> bool:
    """True if a window's rect exactly covers its monitor (not just the work
    area), i.e. a fullscreen app/game/video rather than a normal maximized window.
    Needs the raw window rect: a maximized window's sticks out past the monitor.
    """
    return monitor is not None and all(abs(a - b) <= 2 for a, b in zip(rect, monitor.rect))


def _is_shown(hwnd) -> bool:
    return bool(win32gui.IsWindowVisible(hwnd)) and not win32gui.IsIconic(hwnd) and not _is_cloaked(hwnd)


def _passes_basic_filters(hwnd):
    if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        return False
    if not win32gui.GetWindowText(hwnd):
        return False
    # Tool windows include the pets themselves (Tk's borderless windows are).
    if win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW:
        return False
    return not _is_cloaked(hwnd)


def _covers_top_edge(occluder_rect, rect):
    """True if occluder_rect fully spans rect's width and its top edge lies
    within occluder_rect's vertical extent -- i.e. rect's whole top-edge
    strip (the part a pet would stand on) is hidden behind occluder_rect.
    """
    o_left, o_top, o_right, o_bottom = occluder_rect
    left, top, right, _bottom = rect
    return o_left <= left and o_right >= right and o_top <= top <= o_bottom


def get_surfaces(monitors) -> list[Surface]:
    """Each monitor's ground (taskbar top) plus the top edge of every relevant
    *visible* window.

    EnumWindows walks windows top-to-bottom in Z-order, so for each window we
    check it against every higher (already-seen) window: if one of those fully
    covers this window's top-edge strip, this window is hidden behind it and
    isn't a landable surface. A fullscreen window is never a landable surface
    itself (only the ground is, under one), but it still counts as an occluder
    for anything behind it.
    """
    surfaces = [
        Surface(m.work[0], m.work[2], m.work[3], f"ground:{m.name}", m.rect[1], True) for m in monitors
    ]
    occluders = []

    def visit(hwnd):
        if not _passes_basic_filters(hwnd):
            return
        raw = win32gui.GetWindowRect(hwnd)
        rect = _visible_rect(hwnd, raw)
        left, top, right, bottom = rect
        if right - left < 80 or bottom - top < 40:
            return
        monitor = _monitor_of(monitors, rect)
        if monitor is None:
            return
        occluded = any(_covers_top_edge(o, rect) for o in occluders)
        if not occluded and not _covers_monitor(raw, monitor):
            surfaces.append(Surface(left, right, top, hwnd, monitor.rect[1]))
        occluders.append(rect)  # every visible window can hide windows behind it

    def callback(hwnd, _extra):
        try:
            visit(hwnd)
        except pywintypes.error:
            pass  # the window closed while we were looking at it
        return True

    win32gui.EnumWindows(callback, None)
    return surfaces


class FullscreenTracker:
    """Knows which monitors are showing a fullscreen app.

    A window is recognised when it is in front, then remembered while it stays
    fullscreen, so clicking something on a second monitor doesn't bring the pets
    back on top of the video on the first. (Looking only at windows that have
    been in front avoids being fooled by invisible fullscreen overlays.)
    """

    def __init__(self):
        self._windows: dict[str, int] = {}  # monitor name -> fullscreen hwnd

    def update(self, monitors) -> set[str]:
        """Names of the monitors currently covered by a fullscreen app."""
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            try:
                monitor = _monitor_of(monitors, win32gui.GetWindowRect(hwnd))
                if monitor is not None:
                    if self._is_fullscreen(hwnd, monitor):
                        self._windows[monitor.name] = hwnd
                    else:  # something else is in front there now
                        self._windows.pop(monitor.name, None)
            except pywintypes.error:
                pass
        by_name = {m.name: m for m in monitors}
        for name, known in list(self._windows.items()):
            if name not in by_name or not self._is_fullscreen(known, by_name[name]):
                del self._windows[name]
        return set(self._windows)

    @staticmethod
    def _is_fullscreen(hwnd, monitor) -> bool:
        try:
            return (
                _is_shown(hwnd)
                and win32gui.GetClassName(hwnd) not in _DESKTOP_CLASSES
                and _covers_monitor(win32gui.GetWindowRect(hwnd), monitor)
            )
        except pywintypes.error:
            return False
