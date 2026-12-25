import io
import json

import pytest

from poke_monitor import assets, storage, updates
from poke_monitor.roster import Roster
from poke_monitor.settings import SIZES, Settings


def test_settings_round_trip():
    s = Settings(scale=SIZES["Large"], climbing_enabled=False, paused=True)
    restored = Settings()
    restored.load(json.loads(json.dumps(s.to_dict())))
    assert restored == Settings(scale=SIZES["Large"], climbing_enabled=False, paused=False)


def test_bad_settings_are_ignored():
    s = Settings()
    s.load({"scale": "Gigantic", "speed_multiplier": ["x"], "sleep_enabled": "yes", "unknown": 1})
    assert s == Settings()


def test_roster_round_trip_keeps_identity_and_progress():
    r = Roster()
    r.introduce(["pikachu"])
    second = r.add("pikachu")
    second.level, second.xp, second.active = 5, 120, False
    restored = Roster()
    restored.load(json.loads(json.dumps(r.to_dict())))
    assert restored.pets == r.pets
    assert [restored.label(p) for p in restored.pets] == ["Pikachu", "Pikachu 2"]


def test_released_pets_stay_gone_but_new_species_arrive():
    r = Roster()
    r.introduce(["pikachu", "squirtle"])
    r.release(r.pets[0])
    r.introduce(["pikachu", "squirtle", "eevee"])
    assert [p.species for p in r.pets] == ["squirtle", "eevee"]


def test_garbage_pets_are_dropped():
    r = Roster()
    r.load({"pets": [None, {}, {"species": "pikachu", "id": "a", "level": "x", "xp": -4}, {"species": "x", "id": "a"}]})
    assert [(p.species, p.level, p.xp) for p in r.pets] == [("pikachu", 1, 0)]
    r.load({"pets": "nope", "introduced": 3})
    assert r.pets == []


def test_save_file(tmp_path):
    path = str(tmp_path / "sub" / "save.json")
    assert storage.load(path) == {}
    storage.save({"a": 1}, path)
    assert storage.load(path) == {"version": 1, "a": 1}


@pytest.mark.parametrize("content", ["{half", "[]", ""])
def test_damaged_save_is_set_aside(tmp_path, content):
    path = tmp_path / "save.json"
    path.write_text(content)
    assert storage.load(str(path)) == {}
    assert (tmp_path / "save.json.bad").read_text() == content


def test_one_failed_download_does_not_stop_the_others(monkeypatch):
    done = []

    def download(name):
        if name == "charmander":
            raise OSError("offline")
        done.append(name)

    monkeypatch.setattr(assets, "_download_one", download)
    assert list(assets.download_sprites(["pikachu", "charmander", "squirtle"])) == ["charmander"]
    assert done == ["pikachu", "squirtle"]


def test_usable_sprites(monkeypatch, tmp_path):
    monkeypatch.setattr(assets, "ASSETS_DIR", str(tmp_path))
    (tmp_path / "pikachu").mkdir()
    (tmp_path / "pikachu" / "stand_0.png").touch()
    (tmp_path / "pikachu" / "meta.json").write_text('{"version": 1}')
    assert assets.usable_sprites() == ["pikachu"]
    assert "pikachu" in assets.missing_sprites()  # out of date: usable, but re-downloaded when possible


@pytest.mark.parametrize("tag, current, newer", [
    ("v1.2.0", "1.1.0", True), ("v1.10.0", "1.9.0", True), ("v1.1.0", "1.1.0", False),
    ("v1.0.1", "1.1.0", False), ("nightly", "1.1.0", False),
])
def test_is_newer(tag, current, newer):
    assert updates.is_newer(tag, current) is newer


@pytest.mark.parametrize("reply, expected", [({"tag_name": "v99.0.0"}, "99.0.0"), ({"tag_name": "v0.1.0"}, None), ([], None)])
def test_newer_release(monkeypatch, reply, expected):
    monkeypatch.setattr(updates.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(reply).encode()))
    assert updates.newer_release() == expected
