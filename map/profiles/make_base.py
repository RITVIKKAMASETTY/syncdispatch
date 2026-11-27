"""Generate two_wheeler_base.lua from the pinned upstream car.lua.

Every change is an exact, asserted substitution so the diff from upstream stays small and reviewable.
Run: python3 map/profiles/make_base.py
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
src = (HERE / "upstream-v26.11.0" / "car.lua").read_text()

CHANGES = [
    ("-- Car profile\n",
     "-- HyperSpeed two-wheeler base profile, generated from OSRM v26.11.0 car.lua by make_base.py.\n"
     "-- Do not edit by hand. Wrappers set HS_PROFILE = { name, max_speed_kmh } before requiring this file.\n"
     "-- These rules are PROJECT ASSUMPTIONS, not verified traffic law.\n"),
    ("function setup()\n  return {\n",
     "function setup()\n  assert(HS_PROFILE and HS_PROFILE.max_speed_kmh, 'HS_PROFILE.max_speed_kmh must be set by the wrapper')\n  return {\n"),
    # Two-wheeler dimensions (only matter for physical width/height/length/weight limits)
    ("    vehicle_height = 2.0, -- in meters, 2.0m is the height slightly above biggest SUVs\n",
     "    vehicle_height = 1.5, -- HyperSpeed: two-wheeler with rider and delivery box\n"),
    ("    vehicle_width = 1.9, -- in meters, ways with narrow tag are considered narrower than 2.2m\n",
     "    vehicle_width = 0.9, -- HyperSpeed: two-wheeler with delivery box\n"),
    ("    vehicle_length = 4.8, -- in meters, 4.8m is the length of large or family car\n",
     "    vehicle_length = 2.1, -- HyperSpeed: two-wheeler\n"),
    ("    vehicle_weight = 2000, -- in kilograms\n",
     "    vehicle_weight = 250, -- HyperSpeed: two-wheeler, rider and load (kg)\n"),
    # The speed cap: applied by WayHandlers.vehicle_speed_cap AFTER speed, maxspeed and surface
    # handlers and BEFORE penalties/weights, so rates are computed from the capped speed.
    ("    vehicle_max_speed = nil, -- in km/h\n",
     "    vehicle_max_speed = HS_PROFILE.max_speed_kmh, -- HyperSpeed: planning cap (dry 30, rain 20 km/h)\n"),
    # Access: motorcycle-specific tags first
    ("      'yes',\n      'motorcar',\n      'motor_vehicle',",
     "      'yes',\n      'motorcycle', -- HyperSpeed: was motorcar\n      'motor_vehicle',"),
    ("    access_tags_hierarchy = Sequence {\n      'motorcar',",
     "    access_tags_hierarchy = Sequence {\n      'motorcycle', -- HyperSpeed: was motorcar"),
    ("    restrictions = Sequence {\n      'motorcar',",
     "    restrictions = Sequence {\n      'motorcycle', -- HyperSpeed: was motorcar (turn restrictions, oneway:<mode>)"),
    # No motorway or ferry classes; nothing to exclude except toll
    ("        'toll', 'motorway', 'ferry', 'restricted', 'tunnel'",
     "        'toll', 'restricted', 'tunnel' -- HyperSpeed: no motorways or ferries are routable"),
    ("        Set {'toll'},\n        Set {'motorway'},\n        Set {'ferry'}\n",
     "        Set {'toll'}\n"),
    # Road-type defaults: motorways removed (excluded); every other value is capped by vehicle_max_speed
    ("        motorway        = 90,\n        motorway_link   = 45,\n",
     "        -- HyperSpeed: motorway and motorway_link removed (excluded by default)\n"),
    # No ferries or shuttle trains
    ("    route_speeds = {\n      ferry = 5,\n      shuttle_train = 10\n    },\n",
     "    route_speeds = {}, -- HyperSpeed: no ferries or shuttle trains\n"),
    # Hard exclusions, before any handler can make the way routable via an access tag
    ("  if (not data.highway or data.highway == '') and\n  (not data.route or data.route == '')\n  then\n    return\n  end\n",
     "  if (not data.highway or data.highway == '') and\n  (not data.route or data.route == '')\n  then\n    return\n  end\n\n"
     "  -- HyperSpeed: never route two-wheelers on these, whatever their access tags say\n"
     "  if not data.highway or data.highway == '' or HS_EXCLUDED_HIGHWAYS[data.highway] then\n    return\n  end\n"
     "  if data.route == 'ferry' or data.route == 'shuttle_train' then\n    return\n  end\n"),
    ("function setup()\n",
     "-- HyperSpeed: highway types two-wheelers never use (footways, pedestrian-only, cycle-only, motorways)\n"
     "HS_EXCLUDED_HIGHWAYS = Set {\n  'motorway', 'motorway_link', 'footway', 'pedestrian', 'cycleway', 'path',\n"
     "  'steps', 'bridleway', 'corridor', 'platform', 'elevator', 'escalator', 'via_ferrata'\n}\n\nfunction setup()\n"),
]

out = src
for old, new in CHANGES:
    n = out.count(old)
    assert n == 1, f"expected exactly one match ({n} found) for: {old[:60]!r}"
    out = out.replace(old, new)
(HERE / "hyperspeed" / "two_wheeler_base.lua").write_text(out)
print("wrote", HERE / "hyperspeed" / "two_wheeler_base.lua", f"({len(CHANGES)} changes)")
