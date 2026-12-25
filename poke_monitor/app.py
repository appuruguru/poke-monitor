"""PetManager, system tray icon, and the shared tick loop that drives every
active pet. This module owns the single Tk root and the pystray icon thread.
"""
import ctypes
import logging
import logging.handlers
import os
import threading
import tkinter as tk
import webbrowser
from ctypes import wintypes
from tkinter import messagebox

import pystray

from . import __version__, assets, startup, storage, updates, winutils
from .config import APP_ID, APP_NAME, DATA_DIR, LOG_FILE, PETS, SCAN_MS, SLOW_TICK_MS, TICK_MS
from .icon import make_icon
from .pet import Pet
from .roster import PetRecord, Roster
from .settings import SIZES, SPEEDS, settings

log = logging.getLogger(__name__)

_FIRST_UPDATE_CHECK_MS = 5_000
_UPDATE_CHECK_MS = 24 * 60 * 60 * 1000


class PetManager:
    """Owns the pets on screen and everything that gets saved. Tk thread only."""

    def __init__(self, root: tk.Tk, available, saved: dict):
        self.root = root
        self.available = set(available)  # species whose sprites are downloaded
        self.pets: dict[str, Pet] = {}  # by PetRecord.id
        self.on_change = lambda: None  # called when a pet's own menu changed something
        self.update_version: str | None = None
        self._fullscreen = winutils.FullscreenTracker()
        self._surfaces = []
        self._since_scan_ms = SCAN_MS
        self._last_error = None

        saved_settings = saved.get("settings")
        settings.load(saved_settings if isinstance(saved_settings, dict) else {})
        self.notified_version = saved.get("notified_version")
        self.roster = Roster()
        self.roster.load(saved)
        self.roster.introduce(name for name in PETS if name in self.available)
        self.save()

    def save(self):
        storage.save({
            "settings": settings.to_dict(),
            **self.roster.to_dict(),
            "notified_version": self.notified_version,
        })

    # ---------------------------------------------------------------- pets

    def spawn_active(self):
        for record in self.roster.pets:
            if record.active:
                self._spawn(record)

    def _spawn(self, record: PetRecord):
        if record.id in self.pets or record.species not in self.available:
            return
        try:
            self.pets[record.id] = Pet(record, self.root, winutils.get_monitors(), self._pet_menu)
        except (OSError, ValueError, KeyError):  # damaged sprite files: do without this one
            log.exception("Couldn't show %s", record.species)

    def _despawn(self, record: PetRecord):
        pet = self.pets.pop(record.id, None)
        if pet is not None:
            pet.destroy()

    def set_active(self, record: PetRecord, active: bool):
        record.active = active
        if active:
            self._spawn(record)
        else:
            self._despawn(record)
        self.save()

    def add(self, species: str):
        self._spawn(self.roster.add(species))
        self.save()

    def release(self, record: PetRecord):
        self._despawn(record)
        self.roster.release(record)
        self.save()

    def despawn_all(self):
        for pet in self.pets.values():
            pet.destroy()
        self.pets.clear()

    def rescale_all(self):
        for pet in self.pets.values():
            pet.rescale()

    def _pet_menu(self, pet: Pet, event):
        label = self.roster.label(pet.record)

        def put_away():
            self.set_active(pet.record, False)
            self.on_change()

        def release():
            if messagebox.askyesno(
                APP_NAME, f"Release {label} for good? This can't be undone.", icon="warning", default="no"
            ):
                self.release(pet.record)
                self.on_change()

        menu = tk.Menu(pet.win, tearoff=0)
        menu.add_command(label=f"Put away {label}", command=put_away)
        menu.add_command(label=f"Release {label} for good…", command=release)
        menu.add_separator()
        menu.add_command(label="Cancel")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ---------------------------------------------------------------- tick

    def tick(self, dt_ms: int) -> int:
        """Advance every pet; returns how long to wait before the next tick."""
        try:
            self._since_scan_ms += dt_ms
            scan_due = self._since_scan_ms >= SCAN_MS
            if scan_due:
                monitors = winutils.get_monitors()
                self._hide_behind_fullscreen(monitors)
                self._surfaces = winutils.get_surfaces(monitors)
                self._since_scan_ms = 0
            moving = [pet for pet in self.pets.values() if not pet.hidden]
            if settings.paused or not moving:
                return SLOW_TICK_MS
        except Exception as exc:
            self._log_once(exc)
            return SLOW_TICK_MS
        for pet in moving:
            try:
                pet.tick(self._surfaces, dt_ms)
            except Exception as exc:  # one pet's trouble shouldn't freeze the rest
                self._log_once(exc)
        return SLOW_TICK_MS if all(pet.resting for pet in moving) else TICK_MS

    def _hide_behind_fullscreen(self, monitors):
        covered = self._fullscreen.update(monitors) if settings.hide_in_fullscreen else set()
        for pet in self.pets.values():
            monitor = winutils.monitor_at(monitors, pet.x + pet.width / 2, pet.y + pet.height / 2)
            pet.set_hidden(monitor is not None and monitor.name in covered)

    def _log_once(self, exc):
        """Log a tick error, but not again 25 times a second while it persists."""
        if repr(exc) != self._last_error:
            self._last_error = repr(exc)
            log.error("Tick failed", exc_info=exc)


def _build_tray_icon(manager: PetManager, root: tk.Tk, check_for_updates) -> pystray.Icon:
    def on_tk(action):
        """Menu handler that runs `action` on the Tk thread.

        Tk isn't thread-safe and pystray calls handlers on the tray thread. It
        redraws the menu's checkmarks as soon as the handler returns, so wait
        for the action to have happened.
        """
        def handler(_icon, _item):
            done = threading.Event()

            def run_action():
                try:
                    action()
                finally:
                    done.set()

            root.after(0, run_action)
            done.wait(timeout=2)
        return handler

    def change(name, value, then=lambda: None):
        def action():
            setattr(settings, name, value() if callable(value) else value)
            then()
            manager.save()
        return on_tk(action)

    def toggle(text, name, then=lambda: None):
        return pystray.MenuItem(
            text, change(name, lambda: not getattr(settings, name), then),
            checked=lambda item: getattr(settings, name),
        )

    def choices(name, options, then=lambda: None):
        return pystray.Menu(*[
            pystray.MenuItem(
                label, change(name, value, then), radio=True,
                checked=lambda item, v=value: getattr(settings, name) == v,
            )
            for label, value in options.items()
        ])

    def pet_item(record):
        return pystray.MenuItem(
            manager.roster.label(record),
            on_tk(lambda: manager.set_active(record, not record.active)),
            checked=lambda item: record.active,
            enabled=record.species in manager.available,
        )

    def add_item(species):
        return pystray.MenuItem(
            species.capitalize(), on_tk(lambda: manager.add(species)), enabled=species in manager.available
        )

    def toggle_startup(_icon, _item):
        startup.set_enabled(not startup.is_enabled())

    def quit_app(icon, _item):
        icon.stop()
        root.after(0, root.quit)

    add_menu = pystray.Menu(*[add_item(species) for species in PETS])
    size_menu = choices("scale", SIZES, manager.rescale_all)
    behavior_menu = pystray.Menu(
        toggle("Allow climbing", "climbing_enabled"),
        toggle("Allow sleeping", "sleep_enabled"),
        toggle("Special effects", "effects_enabled"),
        toggle("Hide during fullscreen apps", "hide_in_fullscreen"),
        pystray.MenuItem("Speed", choices("speed_multiplier", SPEEDS)),
    )

    def items():  # called afresh each time the menu is rebuilt
        if manager.update_version:
            yield pystray.MenuItem(
                f"Get version {manager.update_version}…", lambda icon, item: webbrowser.open(updates.RELEASES_URL)
            )
            yield pystray.Menu.SEPARATOR
        for record in list(manager.roster.pets):
            if record.species in PETS:
                yield pet_item(record)
        yield pystray.MenuItem("Add another", add_menu)
        yield pystray.Menu.SEPARATOR
        yield pystray.MenuItem("Resume" if settings.paused else "Pause", change("paused", lambda: not settings.paused))
        yield pystray.MenuItem("Size", size_menu)
        yield pystray.MenuItem("Behavior", behavior_menu)
        yield pystray.MenuItem("Run at startup", toggle_startup, checked=lambda item: startup.is_enabled())
        yield toggle("Check for updates", "check_for_updates", check_for_updates)
        yield pystray.Menu.SEPARATOR
        yield pystray.MenuItem(f"{APP_NAME} {__version__}", None, enabled=False)
        yield pystray.MenuItem("Quit", quit_app)

    return pystray.Icon(APP_ID, make_icon(), APP_NAME, pystray.Menu(items))


def _update_checker(manager: PetManager, root: tk.Tk, icon_ref: list):
    """Returns a function that checks for a new release in the background."""
    def found(version):
        manager.update_version = version
        for icon in icon_ref:
            icon.update_menu()
            if manager.notified_version != version:  # one popup per release; the menu item stays
                icon.notify(f"Version {version} is available. Right-click the tray icon to get it.", APP_NAME)
        manager.notified_version = version
        manager.save()

    def work():
        try:
            version = updates.newer_release()
            if version:
                root.after(0, found, version)
        except (OSError, ValueError) as exc:
            log.info("Update check failed: %s", exc)
        except RuntimeError:
            pass  # the app quit meanwhile

    def check():
        if settings.check_for_updates:
            threading.Thread(target=work, daemon=True).start()

    return check


_ERROR_ALREADY_EXISTS = 183
_single_instance_mutex = None  # kept alive for the life of the process


def _already_running() -> bool:
    """True if another copy holds the per-session mutex (so a second launch doesn't double the pets)."""
    global _single_instance_mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _single_instance_mutex = kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}-single-instance")
    return ctypes.get_last_error() == _ERROR_ALREADY_EXISTS


def _ensure_sprites(root: tk.Tk) -> dict[str, Exception]:
    """Download whatever sprites are missing; returns {species: error} for failures."""
    todo = assets.missing_sprites()
    if not todo:
        return {}
    splash = tk.Toplevel(root)
    splash.title(APP_NAME)
    splash.attributes("-topmost", True)
    splash.resizable(False, False)
    splash.protocol("WM_DELETE_WINDOW", lambda: None)  # it goes away by itself
    label = tk.Label(splash, text="Preparing…", padx=40, pady=24)
    label.pack()

    def progress(i, total, name):
        label.config(text=f"Downloading sprites ({i}/{total}): {name.capitalize()}…")
        splash.update()

    splash.update()
    try:
        return assets.download_sprites(todo, progress)
    finally:
        splash.destroy()


def _start_logging():
    """The packaged app has no console, so problems go to a small log file."""
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=200_000, backupCount=1, encoding="utf8")
    except OSError:
        return
    logging.basicConfig(
        level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )


def run():
    root = tk.Tk()
    root.withdraw()

    if _already_running():
        messagebox.showinfo(APP_NAME, f"{APP_NAME} is already running. Look for its pokeball icon in the system tray.")
        return

    _start_logging()
    log.info("%s %s starting", APP_NAME, __version__)
    root.report_callback_exception = lambda *exc_info: log.error("Unexpected error", exc_info=exc_info)

    failed = _ensure_sprites(root)
    available = assets.usable_sprites()
    if not available:
        reason = next(iter(failed.values()), "")
        messagebox.showerror(
            APP_NAME,
            f"Couldn't download the sprites on first launch. Check your internet connection and try again.\n\n{reason}",
        )
        return

    manager = PetManager(root, available, storage.load())
    manager.spawn_active()

    icon_ref: list = []
    check_for_updates = _update_checker(manager, root, icon_ref)
    icon = _build_tray_icon(manager, root, check_for_updates)
    icon_ref.append(icon)
    manager.on_change = icon.update_menu

    def on_tray_ready(icon):
        icon.visible = True
        missing = [name.capitalize() for name in PETS if name not in manager.available]
        if missing:
            icon.notify(f"Couldn't download {', '.join(missing)}. Will try again next launch.", APP_NAME)

    threading.Thread(target=icon.run, args=(on_tray_ready,), daemon=True).start()

    def loop(dt_ms):
        delay = TICK_MS
        try:
            delay = manager.tick(dt_ms)
        finally:  # whatever happens, keep ticking
            root.after(delay, loop, delay)

    def update_loop():
        check_for_updates()
        root.after(_UPDATE_CHECK_MS, update_loop)

    root.after(TICK_MS, loop, TICK_MS)
    root.after(_FIRST_UPDATE_CHECK_MS, update_loop)
    try:
        root.mainloop()
    finally:
        manager.despawn_all()


if __name__ == "__main__":
    run()
