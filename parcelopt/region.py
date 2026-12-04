"""Rules package of a region: legal profile per kavel type, rulebook and assumptions."""
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import REGIONS

KAVEL_TYPES = ('standaard', 'landbouw', 'landschap')


@dataclass
class Profile:
    """Legal numbers of one kavel type in a region."""
    region: str
    kavel_type: str
    kavel: dict
    public_strip_m: float
    annex: dict
    parking: dict
    water: dict
    fire_access_m: float
    vat_new_build: float
    farming: dict = field(default_factory=lambda: dict(productive_min=0.8, min_width_m=3.0))

    def __getattr__(self, name):
        # red_max, infra_max, red_infra_max, farming_min, green_water_min, water_min, far ... of the kavel type
        kavel = self.__dict__.get('kavel', {})
        if name in kavel:
            return kavel[name]
        raise AttributeError(name)

    def annex_allowance(self, E):
        """Maximum permit-free annex area for a bebouwingsgebied E (R20)."""
        if E <= 0:
            return 0.0
        for t in self.annex['tiers']:
            if t['up_to'] is None or E <= t['up_to']:
                v = t['base'] + t['rate'] * (E - t['from'])
                return min(float(self.annex['max_total_m2']), v) if t['up_to'] is None else v
        return 0.0

    def resident_norm(self, living, zone):
        for limit, value in self.parking['zones'][zone]['residents']:
            if living < limit:
                return value

    def visitor_norm(self, zone):
        return self.parking['zones'][zone]['visitors']

    def walking_distance(self, zone):
        return self.parking['zones'][zone]['walking_distance_m']

    @property
    def driveway(self):
        return self.parking['double_driveway']


@dataclass
class Region:
    name: str
    folder: Path
    profile_data: dict
    assumptions: dict
    rulebook: dict = field(repr=False)

    @classmethod
    def load(cls, name='example_region'):
        folder = REGIONS / name
        read = lambda f: json.loads((folder / f).read_text(encoding='utf8'))
        return cls(name, folder, read('profile.json'), read('assumptions.json'), read('rulebook.json'))

    def profile(self, kavel_type='standaard'):
        if kavel_type not in self.profile_data['kavel']:
            raise ValueError(f'unknown kavel type: {kavel_type} (valid: {list(self.profile_data["kavel"])})')
        d = self.profile_data
        return Profile(region=self.name, kavel_type=kavel_type, kavel=d['kavel'][kavel_type],
                       public_strip_m=d['public_strip_m'], annex=d['annex'], parking=d['parking'], water=d['water'],
                       fire_access_m=d['fire_access_m'], vat_new_build=d['vat_new_build'],
                       farming=d.get('farming', dict(productive_min=0.8, min_width_m=3.0)))

    @property
    def rules(self):
        return {r['id']: r for r in self.rulebook['rules']}
