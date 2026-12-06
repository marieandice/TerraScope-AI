# Sources independent of the public Overpass endpoints.
DPWH_ROAD_URL = (
    "https://services1.arcgis.com/IwZZTMxZCmAmFYvF/arcgis/rest/services/"
    "Road_Classification/FeatureServer"
)
PEZA_ZONES_URL = "https://www.peza.gov.ph/press-releases/peza-holds-first-board-meeting-2024-baguio-city-economic-zone-bcez"
GHSL_DATA_URL = "https://developers.google.com/earth-engine/datasets/catalog/JRC_GHSL_P2023A_GHS_BUILT_C"
GHSL_BUILT_ID = "JRC/GHSL/P2023A/GHS_BUILT_C/2018"
BUKIDNON_PASTURE_URL = "https://bukidnon.gov.ph/wp-content/uploads/2025/10/BUK-SYB-2025-2024-Data.pdf"
COMMUNAL_RANCH_URL = "https://mirror.pia.gov.ph/features/2023/04/27/impasugong-communal-ranch-haven-for-nature-buffs"
MASBATE_GRAZING_URL = "https://mirror.pia.gov.ph/features/2023/08/09/masbates-cattle-industry-just-wont-go-away"

# Approximate search boxes, derived from the named site's public map position.
# Neither the rectangle nor its center represents a surveyed property boundary.
FAST_HIGHWAY_AREAS = [
    ('NLEX Bulacan', [120.880, 14.830, 120.950, 14.910]),
    ('SCTEX Pampanga', [120.440, 14.980, 120.520, 15.060]),
    ('TPLEX Pangasinan', [120.545, 15.850, 120.625, 15.930]),
    ('SLEX Laguna', [121.037, 14.222, 121.117, 14.302]),
    ('CALAX Cavite Laguna', [121.015, 14.235, 121.095, 14.315]),
]
FAST_INDUSTRIAL_AREAS = [
    ('Laguna Technopark', [121.035, 14.240, 121.085, 14.290]),
    ('Mactan Economic Zone 1', [123.959, 10.303, 124.009, 10.353]),
    ('Cavite Economic Zone', [120.835, 14.390, 120.885, 14.440]),
    ('LIMA Estate Batangas', [121.150, 13.989, 121.200, 14.039]),
    ('First Philippine Industrial Park', [121.103, 14.111, 121.153, 14.161]),
]
FAST_INDUSTRIAL_EVIDENCE = {
    'Laguna Technopark': (PEZA_ZONES_URL, 'PEZA listed manufacturing zone; Biñan site window'),
    'Cavite Economic Zone': (
        'https://www.peza.gov.ph/sites/default/files/philippine_economic_zone_authority1.html',
        'PEZA listed manufacturing zone; Rosario site window',
    ),
    'LIMA Estate Batangas': (PEZA_ZONES_URL, 'PEZA listed manufacturing zone; Lipa/Malvar site window'),
    'Mactan Economic Zone 1': (PEZA_ZONES_URL, 'PEZA listed manufacturing zone; Lapu-Lapu site window'),
    'First Philippine Industrial Park': (
        'https://www.peza.gov.ph/press-releases/peza-holds-first-board-meeting-2024-baguio-city-economic-zone-bcez',
        'PEZA lists First Philippine Industrial Park; Santo Tomas site window'
    ),
}
FAST_PASTURE_AREAS = [
    ('Impasug-ong Communal Ranch', [125.002, 8.280, 125.056, 8.331]),
    ('Milagros, Masbate grazing district', [123.440, 12.180, 123.565, 12.270]),
    ('Dalirig, Manolo Fortich', [124.870, 8.345, 124.931, 8.406]),
    ('Gango, Libona', [124.637, 8.365, 124.696, 8.425]),
    ('Intavas, La Fortuna', [124.952, 8.235, 125.013, 8.295]),
]
FAST_PASTURE_EVIDENCE = {
    'Impasug-ong Communal Ranch': (
        COMMUNAL_RANCH_URL, '2023 Philippine Information Agency report on active communal grazing'
    ),
    'Milagros, Masbate grazing district': (
        MASBATE_GRAZING_URL, '2023 Philippine Information Agency report documents cattle grazing in Milagros'
    ),
    'Dalirig, Manolo Fortich': (
        BUKIDNON_PASTURE_URL, 'Bukidnon Statistical Yearbook table 6.19 lists a cattle ranch in Dalirig'
    ),
    'Gango, Libona': (
        BUKIDNON_PASTURE_URL, 'Bukidnon Statistical Yearbook table 6.17 lists a pasture lease in Gango'
    ),
    'Intavas, La Fortuna': (
        BUKIDNON_PASTURE_URL, 'Bukidnon Statistical Yearbook table 6.17 lists a pasture lease in Intavas'
    ),
}

def dpwh_features(site, bbox):
    search_area = box(*bbox)
    for layer, where, fields, source in [
        (0, "STATUS='Operational'", "OBJECTID,XPRES_WAY,XPRES_NAME,STATUS",
         "DPWH RBIA operational expressway"),
        (1, "ROAD_SEC_CLASS='Primary'", "OBJECTID,ROAD_NAME,SECTION_ID,ROAD_SEC_CLASS",
         "DPWH RBIA national primary road"),
    ]:
        layer_url = f'{DPWH_ROAD_URL}/{layer}'
        payload = reference_json(
            'dpwh', 'GET', f'{layer_url}/query', params={
                'f': 'json', 'where': where,
                'geometry': ','.join(str(x) for x in bbox),
                'geometryType': 'esriGeometryEnvelope', 'inSR': 4326, 'outSR': 4326,
                'returnGeometry': 'true', 'outFields': fields, 'resultRecordCount': 100,
            },
        )
        if 'error' in payload:
            raise RuntimeError(f'DPWH road layer {layer} returned a query error for {site}.')
        result = []
        for item in payload.get('features', []):
            attrs = item.get('attributes', {})
            object_id = attrs.get('OBJECTID')
            for index, path in enumerate(item.get('geometry', {}).get('paths', [])):
                if len(path) < 2:
                    continue
                segment = LineString([(point[0], point[1]) for point in path])
                if not segment.is_valid:
                    continue
                clipped = segment.intersection(search_area)
                parts = [clipped] if clipped.geom_type == 'LineString' else [
                    part for part in getattr(clipped, 'geoms', []) if part.geom_type == 'LineString'
                ]
                for part_index, part in enumerate(parts):
                    if part.is_empty:
                        continue
                    result.append({
                        'id': f'DPWH-{layer}-{object_id}-{index}-{part_index}', 'geometry': part,
                        'tags': attrs, 'source': source, 'source_url': layer_url,
                        'year': '2026 (DPWH inventory)',
                    })
        if result:
            return result
    return []

MACTAN_LOT_URL = (
    'https://services7.arcgis.com/poQdgvLD6DHnbpsT/ArcGIS/rest/services/'
    'Economic_Lot_Map/FeatureServer/1'
)

def mactan_lot_features(site, bbox):
    """A public mapped polygon cross-checked against the PEZA directory."""
    if site != 'Mactan Economic Zone 1':
        return []
    payload = reference_json(
        'mactan_lot', 'GET', f'{MACTAN_LOT_URL}/query', params={
            'f': 'geojson', 'where': "NATURE='Manufacturing Economic Zone'",
            'geometry': ','.join(str(x) for x in bbox),
            'geometryType': 'esriGeometryEnvelope', 'inSR': 4326, 'outSR': 4326,
            'returnGeometry': 'true', 'outFields': 'OBJECTID,NATURE,NAME_OF_ECOZONE',
            'resultRecordCount': 30,
        },
    )
    if 'error' in payload:
        raise RuntimeError('The public Mactan manufacturing lot query returned an error.')
    output = []
    for feature in payload.get('features', []):
        props = feature.get('properties') or {}
        if not feature.get('geometry') or props.get('NATURE') != 'Manufacturing Economic Zone':
            continue
        geom = shape(feature['geometry'])
        if not geom.is_valid:
            geom = geom.buffer(0)
        if geom.geom_type not in ('Polygon', 'MultiPolygon') or geom.is_empty:
            continue
        output.append({
            'id': f'MACTAN-LOT-{props.get("OBJECTID")}', 'geometry': geom, 'tags': props,
            'source': 'Public Mactan manufacturing economic lot polygon + PEZA zone listing',
            'source_url': MACTAN_LOT_URL, 'evidence_url': PEZA_ZONES_URL, 'year': '2023 (mapped lot)',
        })
    return output
