import random

import pytest

from poke_monitor import movement
from poke_monitor.movement import CLIMB, DRAG, FALL, IDLE, SLEEP, WALK, Mover
from poke_monitor.winutils import Surface

SIZE = 36
LEFT = Surface(0, 1920, 1040, "ground:1", 0, True)
RIGHT = Surface(1920, 3840, 1000, "ground:2", 0, True)
TICK = 40


@pytest.fixture(autouse=True)
def seeded():
    random.seed(1)


def mover(x=100, y=500, state=FALL, on=None, facing=1):
    m = Mover(x, y, SIZE, SIZE)
    m.facing_dir = facing
    m.state = state
    m.current_surface = on
    if on is not None:
        m.y = float(on.y - SIZE)
        m.state_timer = 1000
    return m


def settle(m, surfaces, ticks=300):
    for _ in range(ticks):
        m.move(surfaces, TICK)
        if m.state != FALL:
            return
    pytest.fail("never landed")


def test_falls_onto_the_first_surface_below():
    window = Surface(50, 400, 700, 7)
    m = mover()
    settle(m, [LEFT, window])
    assert m.current_surface == window and m.y == 700 - SIZE and m.state == IDLE


def test_second_monitor_has_its_own_ground():
    m = mover(x=2500)
    settle(m, [LEFT, RIGHT])
    assert m.current_surface == RIGHT and m.x == 2500


def test_dropped_beyond_every_monitor_returns_to_nearest_ground_and_stays():
    m = mover(x=5000)
    settle(m, [LEFT, RIGHT])
    assert m.current_surface == RIGHT and m.x == RIGHT.right - SIZE
    for _ in range(2000):
        m.move([LEFT, RIGHT], TICK)
        assert m.state != FALL


def test_dropped_over_the_taskbar_pops_back_up():
    m = mover(y=1040)
    settle(m, [LEFT])
    assert m.y == LEFT.y - SIZE


@pytest.mark.parametrize("start, facing, end, x", [
    (LEFT, 1, RIGHT, 1920 - SIZE + 1),  # on to the next monitor
    (RIGHT, -1, LEFT, 1920 - 1),
    (RIGHT, 1, LEFT, 0 - SIZE + 1),  # off the last one: round to the far side
    (LEFT, -1, RIGHT, 3840 - 1),
])
def test_walking_off_the_ground(start, facing, end, x):
    m = mover(x=start.right - SIZE if facing > 0 else start.left, state=WALK, on=start, facing=facing)
    m.move([LEFT, RIGHT], TICK)
    assert (m.current_surface, m.x, m.y, m.state) == (end, x, end.y - SIZE, WALK)
    m.move([LEFT, RIGHT], TICK)
    assert m.state == WALK


def test_climbs_a_window_side(monkeypatch):
    monkeypatch.setattr(movement, "CLIMB_CHANCE", 1)
    window = Surface(200, 600, 900, 7)
    m = mover(x=200 - SIZE - 1, state=WALK, on=LEFT)
    m.move([LEFT, window], TICK)
    assert m.state == CLIMB and m.x == 200 - SIZE
    for _ in range(100):
        m.move([LEFT, window], TICK)
    assert m.y == 900 - SIZE and m.current_surface == window


def test_never_stands_where_it_would_be_off_the_top_of_a_monitor():
    maximized = Surface(0, 1920, 10, 7, 0)
    m = mover(y=-SIZE)
    settle(m, [LEFT, maximized])
    assert m.current_surface == LEFT


def test_falls_when_its_window_closes():
    window = Surface(50, 400, 700, 7)
    m = mover(state=IDLE, on=window)
    m.move([LEFT], TICK)
    assert m.state == FALL


def test_sleep_lasts_the_same_time_at_the_slow_tick_rate():
    def seconds_asleep(dt):
        m = mover(state=SLEEP, on=LEFT)
        m.state_timer = 300
        elapsed = 0
        while m.state == SLEEP and m.state_timer > 0:
            m.move([LEFT], dt)
            elapsed += dt
        return elapsed / 1000

    assert seconds_asleep(40) == pytest.approx(seconds_asleep(120), abs=0.2)


def test_dragging_suspends_movement():
    m = mover(state=DRAG)
    m.move([LEFT], TICK)
    assert (m.x, m.y) == (100, 500)
