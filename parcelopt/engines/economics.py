"""Prices (curve per m2 or hedonic model with plot size) and cost budget."""
import math

TYPOLOGIES = {  # side gaps home - plot boundary (left, right) and price factor of the old curve (assumption)
    'detached': dict(gaps=(2.5, 2.5), price_factor=1.00),
    'semi': dict(gaps=(0.0, 2.5), price_factor=0.97),
    'terraced': dict(gaps=(0.0, 0.0), price_factor=0.93),
}

# cost lines that are construction of the homes (scaled by the build factor of series production)
BUILD_LINES = ('Structure, envelope and finishes', 'Foundations and roof', 'Annexes', 'Kitchen, bathrooms and services')


def price_curve(asm, living, factor):
    m = asm['market']
    return m['transaction_factor']['value'] * m['curve_eur_m2']['a'] * living ** (1 + m['curve_eur_m2']['b']) * factor


def price_hedonic(h, living, plot, typology):
    """Hedonic model of the region (market.model): asking price x transaction factor."""
    det = 1.0 if typology == 'detached' else h['semi_detached'] if typology == 'semi' else 0.0
    return h['transaction_factor'] * math.exp(h['a'] + h['b'] * math.log(living) + h['c'] * math.log(max(plot, 50.0)) + h['d'] * det)


def price(ctx, living, plot, typology):
    """Sale price (VAT included) of a home under the context's scenario."""
    if ctx.scenario.get('price', 'hedonic') == 'curve':
        return price_curve(ctx.asm, living, TYPOLOGIES[typology]['price_factor'])
    return price_hedonic(ctx.price_model, living, plot, typology)


def net_of_vat(ctx, gross):
    return gross / (1.0 + ctx.profile.vat_new_build)


def budget(asm, n, gfa_main, footprints, annexes, lanes, private_paving, farming_green, pond, net,
           cost_factor=1.0, build_factor=1.0, costs=None):
    """Cost lines excluding VAT. `costs` replaces assumptions['costs'] (e.g. a supplier quote)."""
    k, wa = (costs or asm['costs']), asm['water']
    L = {
        'Structure, envelope and finishes': (k['structure_eur_m2_gfa'] + k['envelope_eur_m2_gfa'] + k['finishes_eur_m2_gfa']) * gfa_main,
        'Foundations and roof': (k['foundation_eur_m2_footprint'] + k['roof_eur_m2_footprint']) * footprints,
        'Annexes': k['annex_eur_m2'] * annexes,
        'Kitchen, bathrooms and services': (k['kitchen_bath_services_per_home'] + k['transport_crane_per_home']) * n,
        'Utility connections': k['utility_connections_per_home'] * n,
        'Internal lanes': k['lane_eur_m2'] * lanes,
        'Driveways and parking': k['driveway_eur_m2'] * private_paving,
        'Farming and green': k['farming_green_eur_m2'] * farming_green,
        'Pond': k['pond_eur_m2_per_075m'] * pond * wa['active_depth_m']['value'] / 0.75,
        'Drainage and site preparation': k['drainage'] + k['site_preparation'],
    }
    for line in BUILD_LINES:
        L[line] *= build_factor          # series construction of a single home type (prefab/modular)
    direct = sum(L.values())
    L['Site management'] = k['site_management_pct'] * direct
    L['Contractor'] = k['contractor_pct'] * (direct + L['Site management'])
    hard = sum(L.values())
    L['Design'] = k['design_fixed'] + k['design_per_home'] * n
    L['Surveys'] = k['surveys']
    L['Permits and quality'] = k['permits_per_home'] * n
    L['Legal split'] = k['legal_split_fixed'] + k['legal_split_per_home'] * n
    L['Contingency'] = k['contingency_pct'] * hard
    development = sum(L.values())
    L['Finance'] = k['finance_pct_of_development'] * development + k['finance_fixed']
    L['Sales'] = k['sales_pct_of_net'] * net
    return {kk: v * cost_factor for kk, v in L.items()}


def pond_area(ctx, impervious):
    """Pond area needed to store the water of the new impervious surface (R27)."""
    wa = ctx.asm['water']
    return ctx.profile.water['m3_per_m2_impervious'] * impervious / wa['active_depth_m']['value'] * wa['slope_factor']['value']
