"""An evidenced development field, distinct from an individual cadastral parcel.

All geometries are in RD (EPSG:28992). Adjacency alone is not evidence that two
parcels may share a planning budget: multi-parcel fields must be confirmed before
the optimisation engine may treat their union as one development site.
"""
from dataclasses import dataclass

from shapely.strtree import STRtree
from shapely.ops import unary_union

from .parcel import Parcel


@dataclass(frozen=True)
class FieldPart:
    ref: str
    polygon: object
    source: str
    snapshot: str

    def __post_init__(self):
        if not self.ref or not self.source or not self.snapshot:
            raise ValueError('a field part requires a reference, source and snapshot')
        if self.polygon.geom_type not in ('Polygon', 'MultiPolygon') or not self.polygon.is_valid or self.polygon.is_empty:
            raise ValueError('a field part must be a valid polygon or multipolygon')


@dataclass(frozen=True)
class DevelopmentField:
    id: str
    parts: tuple[FieldPart, ...]
    residential_area: object = None  # RD mask; mandatory for a multi-parcel field
    residential_source: str = ''       # provenance of the housing subarea, distinct from the cadastral outlines
    status: str = 'proposed'         # proposed | confirmed; no implicit confirmation from adjacency
    evidence: str = ''               # reference to the decision establishing a shared planning field

    def __post_init__(self):
        parts = tuple(self.parts)
        object.__setattr__(self, 'parts', parts)
        if not self.id or not parts or self.status not in ('proposed', 'confirmed'):
            raise ValueError('a field requires an id, parts and a valid status')
        if len({p.ref for p in parts}) != len(parts):
            raise ValueError('the same cadastral reference cannot occur twice')
        for i, part in enumerate(parts):
            if any(part.polygon.intersection(other.polygon).area > .01 for other in parts[i + 1:]):
                raise ValueError('field parts overlap')
        union = unary_union([p.polygon for p in parts])
        if union.geom_type != 'Polygon' or not union.is_valid:
            raise ValueError('a development field must be a connected valid polygon')
        if len(parts) > 1 and self.residential_area is None:
            raise ValueError('a multi-parcel field needs an explicit residential area')
        if len(parts) > 1 and not self.residential_source:
            raise ValueError('a multi-parcel residential area needs a source')
        if len(parts) > 1 and self.status == 'confirmed' and not self.evidence:
            raise ValueError('confirming a multi-parcel field requires evidence')
        mask = self.residential_area
        if mask is not None and (mask.geom_type not in ('Polygon', 'MultiPolygon') or mask.is_empty
                                 or not mask.is_valid or mask.difference(union).area > .01):
            raise ValueError('residential area must be a valid nonempty polygon within the field')

    @property
    def polygon(self):
        return unary_union([p.polygon for p in self.parts])

    def require_confirmed(self):
        if len(self.parts) > 1 and self.status != 'confirmed':
            raise ValueError('confirm the shared planning field before combining parcel rule budgets')

    def as_parcel(self, agencyq=()):
        """Present the confirmed field to existing parcel-geometry engines."""
        self.require_confirmed()
        return Parcel(id=self.id, polygon=self.polygon, agencyq=list(agencyq),
                      sources=dict(parts=[dict(ref=p.ref, source=p.source, snapshot=p.snapshot) for p in self.parts],
                                   field_evidence=self.evidence, residential_source=self.residential_source))


@dataclass(frozen=True)
class FieldSuggestion:
    """A geometric lead, not a confirmed planning field or housing designation."""
    parts: tuple[FieldPart, FieldPart]
    shared_edge_m: float

    def propose(self, residential_area, residential_source):
        return DevelopmentField(id='+'.join(p.ref for p in self.parts), parts=self.parts,
                                residential_area=residential_area, residential_source=residential_source)


def suggest_neighbors(parts, selected_ref, min_shared_m=8.0):
    """Find candidates via a spatial index; never silently merge or designate their land."""
    parts = tuple(parts)
    selected = next((p for p in parts if p.ref == selected_ref), None)
    if selected is None:
        raise ValueError(f'unknown field part: {selected_ref}')
    if min_shared_m <= 0:
        raise ValueError('shared-edge threshold must be positive')
    tree = STRtree([p.polygon for p in parts])
    suggestions = []
    for index in tree.query(selected.polygon):
        other = parts[int(index)]
        if other.ref == selected_ref or selected.polygon.intersection(other.polygon).area > .01:
            continue
        length = selected.polygon.boundary.intersection(other.polygon.boundary).length
        if length >= min_shared_m:
            suggestions.append(FieldSuggestion((selected, other), round(length, 2)))
    return sorted(suggestions, key=lambda item: (-item.shared_edge_m, item.parts[1].ref))
