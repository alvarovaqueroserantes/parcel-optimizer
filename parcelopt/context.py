"""Evaluation context: parcel + local frame + rules + assumptions + economic scenario."""
import math
from dataclasses import dataclass, field

from .parcel import Parcel, Frame
from .region import Region, Profile
from .field import DevelopmentField


def _local_side(bearing, angle):
    """Side of the local frame that an outward normal with this bearing faces after rotating `angle` degrees."""
    nx, ny = math.sin(math.radians(bearing)), math.cos(math.radians(bearing))
    a = math.radians(angle)
    lx, ly = nx * math.cos(a) - ny * math.sin(a), nx * math.sin(a) + ny * math.cos(a)
    if ly < -0.7:
        return 'bottom'
    if ly > 0.7:
        return 'top'
    return 'left' if lx < 0 else 'right'


@dataclass
class Context:
    parcel: Parcel
    frame: Frame
    region: Region
    profile: Profile
    parking_zone: str = 'D'
    scenario: dict = field(default_factory=lambda: dict(price='hedonic', build_factor=1.0))
    side_streets: dict = field(default_factory=dict)        # {'left'|'right': (y0, y1)} stretch with a street, local frame
    water_side: str = None                                   # local side with existing water ('top', 'left', 'right', 'bottom')
    costs: dict = None                                       # own budget replacing assumptions['costs']
    price_model: dict = None                                 # current hedonic model (market.model)
    development_field: DevelopmentField = None               # confirmed field and its residential subarea, if supplied
    housing_mask: object = None                               # local residential placement mask
    cache: dict = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def create(cls, parcel, angle, region='example_region', kavel_type='standaard', zone='D', price='hedonic',
               build_factor=1.0, costs=None, development_field=None, **scenario):
        from . import market
        if development_field is not None:
            development_field.require_confirmed()
            if development_field.polygon.symmetric_difference(parcel.polygon).area > .01:
                raise ValueError('the development field must match the parcel used by the engine')
        reg = Region.load(region) if isinstance(region, str) else region
        profile = reg.profile(kavel_type)
        frame = parcel.frame(angle, public_strip_m=profile.public_strip_m)
        mask = (frame.local(development_field.residential_area).intersection(frame.parcel)
                if development_field is not None and development_field.residential_area is not None else None)
        ctx = cls(parcel=parcel, frame=frame, region=reg, profile=profile, parking_zone=zone,
                   scenario=dict(price=price, build_factor=build_factor, **scenario), costs=costs,
                   price_model=market.model(reg), development_field=development_field, housing_mask=mask)
        ctx._analyse_surroundings()
        return ctx

    def _analyse_surroundings(self):
        """Streets along the sides of the frame (corner access) and the side with existing water."""
        p, f = self.parcel, self.frame
        if p.agencyq:
            contact = f.local(p.polygon.boundary.intersection(p.carriageway().buffer(1.0)))
            for fr in p.frontages('street'):
                side = _local_side(fr['bearing'], f.angle)
                if side not in ('left', 'right'):
                    continue
                x_edge = f.xmin if side == 'left' else f.xmax
                pieces = [g for g in getattr(contact, 'geoms', [contact]) if not g.is_empty
                          and abs((g.bounds[0] if side == 'left' else g.bounds[2]) - x_edge) <= 2.0]
                if pieces:
                    self.side_streets[side] = (min(g.bounds[1] for g in pieces), max(g.bounds[3] for g in pieces))
            waters = p.frontages('water', min_m=5)
            if waters:
                self.water_side = _local_side(waters[0]['bearing'], f.angle)

    @property
    def asm(self):
        """Assumptions of the region (product, design, costs, market)."""
        return self.region.assumptions

    def with_scenario(self, **changes):
        sc = {**self.scenario, **changes}
        return Context(parcel=self.parcel, frame=self.frame, region=self.region, profile=self.profile,
                       parking_zone=self.parking_zone, scenario=sc, side_streets=dict(self.side_streets),
                       water_side=self.water_side, costs=self.costs, price_model=self.price_model,
                       development_field=self.development_field, housing_mask=self.housing_mask)

    def __getstate__(self):
        d = dict(self.__dict__)
        d['cache'] = {}                     # the cache does not travel to worker processes
        return d
