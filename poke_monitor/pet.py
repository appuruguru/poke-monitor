"""A single desktop pet: a borderless always-on-top Tk window that draws a
Mover (see movement.py), driven by the app's shared tick loop.
"""
import random
import tkinter as tk

from . import effects, sprites, winutils
from .config import EFFECT_COOLDOWN_MAX_MS, EFFECT_COOLDOWN_MIN_MS, STAND_DRAW_EVERY, TRANSPARENT_KEY, WALK_SPEED
from .movement import CLIMB, DRAG, IDLE, SLEEP, WALK, Mover
from .roster import PetRecord
from .settings import settings


class Pet(Mover):
    def __init__(self, record: PetRecord, root: tk.Tk, monitors, on_right_click=None):
        self.record = record
        self.sprite = sprites.get_sprite_set(record.species, settings.scale)

        # Spawn above the screen and fall in, eSheep-style, so it can land on
        # whatever window (or the ground) happens to be below it.
        width, height = self.sprite.width, self.sprite.height
        left, _top, right, _bottom = monitors[0].work
        super().__init__(
            random.randint(left, max(left, right - width)), winutils.get_virtual_top() - height, width, height
        )

        # The window extends `pad` beyond the sprite's box on every side, leaving
        # room for effects (sparks, vines, water).
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.config(bg=TRANSPARENT_KEY)
        self.win.wm_attributes("-transparentcolor", TRANSPARENT_KEY)

        self.canvas = tk.Canvas(self.win, bg=TRANSPARENT_KEY, highlightthickness=0)
        self.canvas.pack()
        self.image_item = self.canvas.create_image(0, 0, anchor="nw")
        self.z_item = self.canvas.create_text(
            0, 0, text="Z z", fill="white", anchor="sw", font=("Segoe UI", 9, "bold"), state="hidden"
        )
        self._layout()

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        if on_right_click:
            self.canvas.bind("<ButtonPress-3>", lambda event: on_right_click(self, event))

        self.anim_index = 0
        self._anim_accum_ms = 0.0
        self._anim_key_now = "stand"
        self._drawn = {}  # what Tk was last told, so unchanged frames cost nothing
        self.effect = None
        self._effect_cooldown_ms = random.uniform(EFFECT_COOLDOWN_MIN_MS, EFFECT_COOLDOWN_MAX_MS)
        self._drag_offset = (0, 0)
        self.alive = True
        self.hidden = False

        self._render()

    def _layout(self):
        self.width, self.height = self.sprite.width, self.sprite.height
        self.pad = round(0.9 * max(self.width, self.height))
        size_w, size_h = self.width + 2 * self.pad, self.height + 2 * self.pad
        self.win.geometry(f"{size_w}x{size_h}")
        self.canvas.config(width=size_w, height=size_h)
        self.canvas.coords(self.z_item, self.pad + self.width * 0.62, self.pad + self.height * 0.18)

    def rescale(self):
        """Pick up a new settings.scale in place, keeping the pet's feet and centre where they are."""
        feet_y = self.y + self.height
        center_x = self.x + self.width / 2
        self.sprite = sprites.get_sprite_set(self.record.species, settings.scale)
        self._layout()
        self.x = center_x - self.width / 2
        self.y = feet_y - self.height
        self.anim_index = 0
        self._stop_effect()
        self._render()

    def destroy(self):
        self.alive = False
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def set_hidden(self, hidden: bool):
        if hidden == self.hidden:
            return
        self.hidden = hidden
        if hidden:
            if self.state == DRAG:  # the button release would never reach a hidden window
                self._start_fall()
            self.win.withdraw()
        else:
            self.win.deiconify()
            self.win.attributes("-topmost", True)

    @property
    def resting(self) -> bool:
        """Nothing about it needs the full tick rate."""
        return self.hidden or self.state == SLEEP

    # ------------------------------------------------------------------ tick

    def tick(self, surfaces, dt_ms):
        if not self.alive:
            return
        self._advance_animation(dt_ms)
        self.move(surfaces, dt_ms)
        self._render(dt_ms)

    def _anim_key(self):
        """Which animation to show: walk/sleep art when it exists, else the standing one."""
        if self.state == SLEEP and self.sprite.has("sleep"):
            return "sleep"
        if self.state == WALK:
            key = "walk_left" if self.facing_dir < 0 else "walk_right"
            if self.sprite.has(key):
                return key
        return "stand"

    def _advance_animation(self, dt_ms):
        key = self._anim_key()
        if key != self._anim_key_now:
            self._anim_key_now = key
            self.anim_index = 0
            self._anim_accum_ms = 0.0
        if self.state == SLEEP and key == "stand":
            self.anim_index = 0  # no sleeping art for this pet: hold the first frame
            return
        anim = self.sprite.anims[key]
        rate = 1.0
        if key.startswith("walk_"):  # step faster when running
            rate = min(2.5, max(1.0, self.speed / (WALK_SPEED * settings.speed_multiplier)))
        self._anim_accum_ms += dt_ms * rate
        while self._anim_accum_ms >= anim.durations[self.anim_index % anim.count]:
            self._anim_accum_ms -= anim.durations[self.anim_index % anim.count]
            self.anim_index = (self.anim_index + 1) % anim.count

    # ---------------------------------------------------------------- mouse

    def _on_press(self, event):
        self.state = DRAG
        self._drag_offset = (event.x, event.y)
        self.win.lift()

    def _on_drag(self, event):
        win_x = self.win.winfo_x() + event.x - self._drag_offset[0]
        win_y = self.win.winfo_y() + event.y - self._drag_offset[1]
        self.x, self.y = float(win_x + self.pad), float(win_y + self.pad)
        self._draw("position", (win_x, win_y), self._move_window)

    def _on_release(self, _event):
        self._start_fall()

    # -------------------------------------------------------------- render

    def _draw(self, what, value, apply):
        """Tell Tk about `value` only if it changed since last time."""
        if self._drawn.get(what) != value:
            self._drawn[what] = value
            apply(value)

    def _move_window(self, position):
        if self.win.winfo_ismapped():  # much of walking's CPU cost is here, and this is cheaper than geometry()
            winutils.move_window(self.win.winfo_id(), *position)
        else:
            self.win.geometry("+{}+{}".format(*position))

    def _render(self, dt_ms=0):
        key = self._anim_key()
        frame = self.anim_index
        if key == "stand":
            frame -= frame % STAND_DRAW_EVERY
        mirror = key == "stand" and self.facing_dir > 0  # the standing sprites face left
        rotate = 0
        if self.state == CLIMB:
            # PIL rotates counter-clockwise for positive angles.
            rotate = 90 if self.facing_dir > 0 else -90
        img = self.sprite.get_image(key, frame, mirror, rotate)
        photo = self.sprite.get_photo(key, frame, mirror, rotate)
        self._draw("photo", photo, lambda p: self.canvas.itemconfig(self.image_item, image=p))

        # Feet stay on the box's bottom edge (centre for the rotated climbing pose).
        origin_x = round(self.pad + self.width / 2 - img.width / 2)
        if rotate:
            origin_y = round(self.pad + self.height / 2 - img.height / 2)
        else:
            origin_y = round(self.pad + self.height - img.height)
        origin = (origin_x, origin_y)
        self._draw("origin", origin, lambda o: self.canvas.coords(self.image_item, *o))

        position = (int(self.x) - self.pad, int(self.y) - self.pad)
        self._draw("position", position, self._move_window)
        z_state = "normal" if self.state == SLEEP else "hidden"
        self._draw("z", z_state, lambda z: self.canvas.itemconfig(self.z_item, state=z))
        self._update_effect(img, origin, dt_ms)

    # ------------------------------------------------------------- effects

    def _stop_effect(self):
        self.effect = None
        self.canvas.delete("fx")
        self._effect_cooldown_ms = random.uniform(EFFECT_COOLDOWN_MIN_MS, EFFECT_COOLDOWN_MAX_MS)

    def _update_effect(self, img, origin, dt_ms):
        can_play = (
            settings.effects_enabled and self.state in (IDLE, WALK) and self.record.species in effects.EFFECTS
        )
        if self.effect is None:
            if can_play:
                self._effect_cooldown_ms -= dt_ms
                if self._effect_cooldown_ms <= 0:
                    self.effect = effects.EFFECTS[self.record.species]()
            return
        if not can_play:
            self._stop_effect()
            return

        prims = self.effect.step(dt_ms, effects.Ctx(img, origin, self.facing_dir))
        self.canvas.delete("fx")
        for kind, data, color, extra in prims:  # extra: line width, or a polygon's outline colour
            if kind == "line":
                self.canvas.create_line(
                    *[c for point in data for c in point], fill=color, width=extra,
                    capstyle="round", joinstyle="round", tags="fx",
                )
            elif kind == "poly":
                self.canvas.create_polygon(*[c for point in data for c in point], fill=color, outline=extra, tags="fx")
            else:
                self.canvas.create_oval(*data, fill=color, outline="", tags="fx")
        if self.effect.done:
            self._stop_effect()
