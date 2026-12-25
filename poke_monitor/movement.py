"""How a pet moves: a small state machine (idle / walk / sleep / fall / climb /
drag) over the list of surfaces from winutils. No windows or drawing in here,
so it can be tested with made-up surfaces.
"""
import random

from .config import (
    CLIMB_CHANCE,
    CLIMB_SPEED,
    FALL_OFF_CHANCE,
    GRAVITY,
    IDLE_MAX,
    IDLE_MIN,
    MAX_CLIMB_PX,
    RUN_CHANCE,
    RUN_SPEED,
    SLEEP_CHANCE,
    SLEEP_MAX,
    SLEEP_MIN,
    TERMINAL_VELOCITY,
    TICK_MS,
    WALK_MAX,
    WALK_MIN,
    WALK_SPEED,
)
from .settings import settings

IDLE, WALK, SLEEP, FALL, CLIMB, DRAG = "idle", "walk", "sleep", "fall", "climb", "drag"

_LEADING_MARGIN = 3


class Mover:
    """(x, y) is the top-left of the pet's standing-size box, width/height its size."""

    def __init__(self, x: float, y: float, width: int, height: int):
        self.x, self.y = float(x), float(y)
        self.width, self.height = width, height
        self.current_surface = None
        self.climb_target_hwnd = None
        self.facing_dir = random.choice([-1, 1])
        self.speed = WALK_SPEED * settings.speed_multiplier
        self.vy = 0.0
        self.state = FALL
        self.state_timer = 0.0

    def move(self, surfaces, dt_ms):
        if self.state == DRAG:
            return
        if self.state == FALL:
            self._update_fall(surfaces)
        elif self.state == CLIMB:
            self._update_climb(surfaces)
        else:
            self._update_grounded(surfaces, dt_ms)

    def _enter_state(self, state):
        self.state = state
        if state == IDLE:
            self.state_timer = random.randint(IDLE_MIN, IDLE_MAX)
        elif state == WALK:
            self.state_timer = random.randint(WALK_MIN, WALK_MAX)
        elif state == SLEEP:
            self.state_timer = random.randint(SLEEP_MIN, SLEEP_MAX)

    def _start_fall(self):
        self.state = FALL
        self.vy = 0.0

    def _land(self, surface):
        self.y = float(surface.y - self.height)
        self.vy = 0.0
        self.current_surface = surface
        self._enter_state(IDLE)

    def _fits_on(self, surface):
        """Is there room to stand fully in view up there?"""
        return surface.y - self.height >= surface.top

    # ------------------------------------------------------------- grounded

    def _update_grounded(self, surfaces, dt_ms):
        match = next((s for s in surfaces if s.hwnd == self.current_surface.hwnd), None)
        if match is None or not self._fits_on(match):
            # Surface vanished, got covered, or moved (e.g. maximized) so that
            # standing on it would put us out of view: drop off it.
            self._start_fall()
            return
        self.current_surface = match
        self.y = float(match.y - self.height)
        if self.x + self.width < match.left or self.x > match.right:
            self._start_fall()
            return

        self.state_timer -= dt_ms / TICK_MS
        if self.state_timer <= 0:
            self._choose_next_grounded_state()
            return

        if self.state == WALK:
            self._walk_step(surfaces, match)

    def _choose_next_grounded_state(self):
        if settings.sleep_enabled and random.random() < SLEEP_CHANCE:
            self._enter_state(SLEEP)
            return
        base_speed = RUN_SPEED if random.random() < RUN_CHANCE else WALK_SPEED
        self.speed = base_speed * settings.speed_multiplier
        if random.random() < 0.5:
            self.facing_dir *= -1
        self._enter_state(WALK if random.random() < 0.7 else IDLE)

    def _leading_x(self, direction):
        return self.x + self.width if direction > 0 else self.x

    def _find_wall(self, surfaces, direction):
        if not settings.climbing_enabled:
            return None
        cur = self._leading_x(direction)
        nxt = cur + direction * self.speed
        lo, hi = (cur, nxt) if direction > 0 else (nxt, cur)
        best = None
        for s in surfaces:
            if s.ground or s.hwnd == self.current_surface.hwnd:
                continue
            if s.y >= self.y - 4 or self.y - s.y > MAX_CLIMB_PX or not self._fits_on(s):
                continue
            edge_x = s.left if direction > 0 else s.right
            if lo - _LEADING_MARGIN <= edge_x <= hi + _LEADING_MARGIN:
                if best is None or s.y < best.y:
                    best = s
        return best

    def _walk_step(self, surfaces, surface):
        wall = self._find_wall(surfaces, self.facing_dir)
        if wall is not None:
            if random.random() < CLIMB_CHANCE:
                self._start_climb(wall)
            else:
                self.facing_dir *= -1
            return

        next_leading = self._leading_x(self.facing_dir) + self.facing_dir * self.speed
        if next_leading < surface.left or next_leading > surface.right:
            if surface.ground:
                self._enter_ground(self._next_ground(surfaces, surface))
            elif random.random() < FALL_OFF_CHANCE:
                self._start_fall()
            else:
                self.facing_dir *= -1
            return

        self.x += self.facing_dir * self.speed

    def _next_ground(self, surfaces, current):
        """Where walking off the end of a monitor's ground leads: the next
        monitor over, or round to the far side if this was the last one."""
        grounds = [s for s in surfaces if s.ground]
        if self.facing_dir > 0:
            beyond = [s for s in grounds if s.left >= current.right]
            return min(beyond or grounds, key=lambda s: (s.left, abs(s.y - current.y)))
        beyond = [s for s in grounds if s.right <= current.left]
        return min(beyond or grounds, key=lambda s: (-s.right, abs(s.y - current.y)))

    def _enter_ground(self, ground):
        """Step in from the near edge of `ground`, still heading the same way."""
        self.x = float(ground.left - self.width + 1 if self.facing_dir > 0 else ground.right - 1)
        self.y = float(ground.y - self.height)
        self.current_surface = ground

    # ------------------------------------------------------ climb and fall

    def _start_climb(self, target):
        self.x = float(target.left - self.width if self.facing_dir > 0 else target.right)
        self.climb_target_hwnd = target.hwnd
        self.state = CLIMB

    def _update_climb(self, surfaces):
        match = next((s for s in surfaces if s.hwnd == self.climb_target_hwnd), None)
        if match is None:
            self._start_fall()
            return
        self.y -= CLIMB_SPEED * settings.speed_multiplier
        target_y = match.y - self.height
        if self.y <= target_y:
            self.y = float(target_y)
            self.current_surface = match
            self._enter_state(WALK)

    def _update_fall(self, surfaces):
        prev_feet = self.y + self.height
        self.vy = min(self.vy + GRAVITY, TERMINAL_VELOCITY)
        self.y += self.vy
        feet_y = self.y + self.height
        center_x = self.x + self.width / 2

        candidates = [
            s for s in surfaces
            if s.left <= center_x <= s.right and prev_feet <= s.y <= feet_y and self._fits_on(s)
        ]
        if candidates:
            self._land(min(candidates, key=lambda s: s.y))
            return

        # Nothing left below (dropped over the taskbar, or beside every monitor):
        # put it back on the nearest ground.
        grounds = [s for s in surfaces if s.ground]
        if grounds and not any(s.left <= center_x <= s.right and s.y > feet_y for s in grounds):
            def distance(s):
                return max(s.left - center_x, 0, center_x - s.right), abs(s.y - feet_y)

            ground = min(grounds, key=distance)
            self.x = float(min(max(self.x, ground.left), ground.right - self.width))
            self._land(ground)
