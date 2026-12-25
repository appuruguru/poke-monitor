import pywintypes
import pytest

from poke_monitor import winutils
from poke_monitor.winutils import FullscreenTracker, Monitor

ONE = Monitor("1", (0, 0, 1920, 1080), (0, 0, 1920, 1040))
TWO = Monitor("2", (1920, 0, 3840, 1080), (1920, 0, 3840, 1080))
BOTH = [ONE, TWO]


class Desktop:
    """A fake set of windows, topmost first: {hwnd: rect}."""

    def __init__(self):
        self.windows, self.cloaked, self.closing, self.foreground = {}, set(), set(), 0

    def rect(self, hwnd):
        if hwnd in self.closing or hwnd not in self.windows:
            raise pywintypes.error(1400, "GetWindowRect", "Invalid window handle.")
        return self.windows[hwnd]


@pytest.fixture
def desktop(monkeypatch):
    d = Desktop()
    gui = winutils.win32gui
    monkeypatch.setattr(gui, "EnumWindows", lambda cb, extra: [cb(h, extra) for h in list(d.windows)])
    monkeypatch.setattr(gui, "GetWindowRect", d.rect)
    monkeypatch.setattr(gui, "IsWindowVisible", lambda h: h in d.windows)
    monkeypatch.setattr(gui, "IsIconic", lambda h: False)
    monkeypatch.setattr(gui, "GetWindowText", lambda h: "title")
    monkeypatch.setattr(gui, "GetWindowLong", lambda h, i: 0)
    monkeypatch.setattr(gui, "GetClassName", lambda h: "App")
    monkeypatch.setattr(gui, "GetForegroundWindow", lambda: d.foreground)
    monkeypatch.setattr(winutils, "_is_cloaked", lambda h: h in d.cloaked)
    monkeypatch.setattr(winutils, "_visible_rect", lambda h, rect: rect)
    return d


def window_handles():
    return [s.hwnd for s in winutils.get_surfaces(BOTH) if not s.ground]



def test_ground_per_monitor(desktop):
    grounds = winutils.get_surfaces(BOTH)
    assert [(s.left, s.right, s.y, s.ground) for s in grounds] == [(0, 1920, 1040, True), (1920, 3840, 1080, True)]


def test_window_closing_mid_scan_is_skipped(desktop):
    desktop.windows = {1: (0, 100, 500, 600), 2: (600, 100, 900, 600)}
    desktop.closing = {1}
    assert window_handles() == [2]


def test_cloaked_windows_neither_hold_pets_nor_hide_others(desktop):
    desktop.windows = {1: (0, 0, 1920, 1040), 2: (600, 100, 900, 600)}
    desktop.cloaked = {1}
    assert window_handles() == [2]


def test_covered_and_fullscreen_windows_are_not_surfaces(desktop):
    desktop.windows = {1: ONE.rect, 2: (600, 100, 900, 600), 3: (2000, 100, 2900, 600)}
    assert window_handles() == [3]


def test_invisible_border_is_removed():
    assert winutils._inset_rect((93, 100, 507, 407), (93, 100, 507, 407), (100, 100, 500, 400)) == (100, 100, 500, 400)


def test_invisible_border_on_a_150_percent_display():
    scaled, physical, frame = (100, 100, 500, 400), (150, 150, 750, 600), (162, 150, 738, 588)
    assert winutils._inset_rect(scaled, physical, frame) == (108, 100, 492, 392)


def test_fullscreen_is_remembered_while_another_monitor_is_used(desktop):
    desktop.windows = {1: ONE.rect, 2: (2000, 100, 2900, 600), 3: (100, 100, 500, 500)}
    tracker = FullscreenTracker()
    desktop.foreground = 1
    assert tracker.update(BOTH) == {"1"}
    desktop.foreground = 2
    assert tracker.update(BOTH) == {"1"}
    desktop.foreground = 3  # a window over the fullscreen one
    assert tracker.update(BOTH) == set()


def test_fullscreen_ends_when_the_app_closes(desktop):
    desktop.windows = {1: ONE.rect}
    desktop.foreground = 1
    tracker = FullscreenTracker()
    assert tracker.update(BOTH) == {"1"}
    desktop.windows, desktop.foreground = {}, 0
    assert tracker.update(BOTH) == set()


def test_maximized_windows_and_the_desktop_are_not_fullscreen(desktop, monkeypatch):
    desktop.windows = {1: (-8, -8, 1928, 1088)}
    desktop.foreground = 1
    assert FullscreenTracker().update(BOTH) == set()
    desktop.windows = {1: ONE.rect}
    monkeypatch.setattr(winutils.win32gui, "GetClassName", lambda h: "WorkerW")
    assert FullscreenTracker().update(BOTH) == set()


def test_runs_against_the_real_desktop():
    monitors = winutils.get_monitors()
    assert monitors and [s for s in winutils.get_surfaces(monitors) if s.ground]
