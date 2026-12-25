"""The individual pets you own, as opposed to the species in config.PETS: there
can be two of the same species, and a pet keeps its id, level and xp whatever
happens to its species. Nothing awards xp yet; it is saved ready for that.
"""
import uuid
from dataclasses import asdict, dataclass, field


@dataclass
class PetRecord:
    species: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    level: int = 1
    xp: int = 0
    active: bool = True  # on the desktop, rather than put away


def _parse(raw) -> PetRecord | None:
    if not isinstance(raw, dict):
        return None
    species, pet_id = raw.get("species"), raw.get("id")
    if not (isinstance(species, str) and species and isinstance(pet_id, str) and pet_id):
        return None

    def number(key, default):
        value = raw.get(key)
        return value if type(value) is int and value >= default else default

    return PetRecord(species, pet_id, number("level", 1), number("xp", 0), raw.get("active") is not False)


class Roster:
    def __init__(self):
        self.pets: list[PetRecord] = []
        self._introduced: list[str] = []  # species already handed out once, so releasing one sticks

    def load(self, saved: dict) -> None:
        raw_pets, introduced = saved.get("pets"), saved.get("introduced")
        by_id = {}
        for raw in raw_pets if isinstance(raw_pets, list) else []:
            record = _parse(raw)
            if record:
                by_id.setdefault(record.id, record)
        self.pets = list(by_id.values())
        self._introduced = [s for s in introduced if isinstance(s, str)] if isinstance(introduced, list) else []

    def to_dict(self) -> dict:
        return {"pets": [asdict(p) for p in self.pets], "introduced": self._introduced}

    def introduce(self, species_names) -> None:
        """Hand out one pet of every species not seen before."""
        for species in species_names:
            if species not in self._introduced:
                self._introduced.append(species)
                if not any(p.species == species for p in self.pets):
                    self.add(species)

    def add(self, species: str) -> PetRecord:
        record = PetRecord(species)
        self.pets.append(record)
        return record

    def release(self, record: PetRecord) -> None:
        self.pets.remove(record)

    def label(self, record: PetRecord) -> str:
        """"Pikachu", or "Pikachu 2" for the second one."""
        same = [p.id for p in self.pets if p.species == record.species]
        number = same.index(record.id) + 1 if record.id in same else 1
        return record.species.capitalize() + (f" {number}" if number > 1 else "")
