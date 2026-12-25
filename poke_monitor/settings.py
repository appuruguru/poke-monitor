"""Mutable runtime settings, shared by reference across modules, so the tray
menu can adjust size/speed/behavior live. Saved between runs by storage.py.
"""
from dataclasses import dataclass

from .config import SPRITE_SCALE

SIZES = {"Small": 0.5, "Normal": SPRITE_SCALE, "Large": 1.2}
SPEEDS = {"Slow": 0.6, "Normal": 1.0, "Fast": 1.8}

_SAVED_CHOICES = {"scale": SIZES, "speed_multiplier": SPEEDS}  # saved by label, so the numbers can be retuned
_SAVED_FLAGS = ("climbing_enabled", "sleep_enabled", "effects_enabled", "hide_in_fullscreen", "check_for_updates")


@dataclass
class Settings:
    scale: float = SPRITE_SCALE
    speed_multiplier: float = 1.0
    climbing_enabled: bool = True
    sleep_enabled: bool = True
    effects_enabled: bool = True
    hide_in_fullscreen: bool = True
    check_for_updates: bool = True
    paused: bool = False  # deliberately not saved: starting up frozen would look broken

    def to_dict(self) -> dict:
        saved = {name: getattr(self, name) for name in _SAVED_FLAGS}
        for name, choices in _SAVED_CHOICES.items():
            saved[name] = next(label for label, value in choices.items() if value == getattr(self, name))
        return saved

    def load(self, saved: dict) -> None:
        """Apply saved values, ignoring anything missing or unrecognised."""
        for name in _SAVED_FLAGS:
            if isinstance(saved.get(name), bool):
                setattr(self, name, saved[name])
        for name, choices in _SAVED_CHOICES.items():
            label = saved.get(name)
            if isinstance(label, str) and label in choices:
                setattr(self, name, choices[label])


settings = Settings()
