-- HyperSpeed two-wheeler profile, DRY: planned speed at most 30 km/h.
api_version = 4
HS_PROFILE = { name = 'dry', max_speed_kmh = 30 }
return require('two_wheeler_base')
