import sys
from tqdm import tqdm as search_progress

try:
    from shapely import transform as shapely_transform
except ImportError:
    # Shapely 1.x exposes the older geometry transform.
    from shapely.ops import transform as project_geometry
else:
    def project_geometry(transform_coordinates, geometry):
        def convert(coordinates):
            x, y = transform_coordinates(coordinates[:, 0], coordinates[:, 1])
            return np.column_stack((x, y))
        return shapely_transform(geometry, convert)

def log_search(message):
    search_progress.write(message, file=sys.stdout)
    sys.stdout.flush()

def retry(fn, label, pause=EE_PAUSE, show_retries=False):
    error=None
    for i in range(MAX_RETRIES):
        try:
            value=fn(); time.sleep(pause); return value
        except Exception as exc:
            error=exc
            if i + 1 < MAX_RETRIES:
                delay = 1.5 * 2**i + random.random()
                if show_retries:
                    log_search(f'  {label}: attempt {i + 1}/{MAX_RETRIES} failed ({type(exc).__name__}). Retrying in {delay:.1f}s.')
                time.sleep(delay)
    raise RuntimeError(f'{label} failed: {error}') from error

def distance_m(a,b):
    r=6371008.8; p1,p2=math.radians(a['latitude']),math.radians(b['latitude'])
    dp=math.radians(b['latitude']-a['latitude']); dl=math.radians(b['longitude']-a['longitude'])
    h=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*r*math.asin(min(1,math.sqrt(h)))

def thin(points):
    kept=[]
    for p in points:
        if not any(distance_m(p,q)<MIN_SPACING_M for q in kept): kept.append(p)
    return kept

def sample_reference(cls,area,quota,seed):
    if cls=='AnnualCrop':
        mask,score,scale=annual_mask,annual_score,10
        source,ref='ESA WorldCereal 2021 temporarycrops','temporarycrops'
    else:
        mask,score,scale=pasture_mask,pasture_prob,30
        source,ref='Global Pasture Watch 2022 cultivated grassland','cultivated_grassland_probability'
    west,south,east,north=area['bbox']
    roi=ee.Geometry.Rectangle([west,south,east,north],proj='EPSG:4326',geodesic=False)
    # Exclude background pixels from the strata that Earth Engine can sample.
    candidate_band = mask.selfMask().rename('candidate').toByte()
    image=candidate_band.addBands(ee.Image.pixelLonLat()).addBands(
        score.unmask(0).rename('reference_score').float())
    fc=image.stratifiedSample(numPoints=quota,classBand='candidate',region=roi,scale=scale,
        classValues=[1],classPoints=[quota],seed=seed,dropNulls=True,geometries=True,tileScale=4)
    info = retry(lambda: fc.getInfo(), f'{cls}/{area["site"]} Earth Engine', show_retries=True)
    out=[]
    for f in info.get('features',[]):
        props=f.get('properties',{}); xy=f.get('geometry',{}).get('coordinates',[])
        lon=props.get('longitude',xy[0] if len(xy)>1 else None); lat=props.get('latitude',xy[1] if len(xy)>1 else None)
        if lon is not None and lat is not None:
            out.append({'class_name':cls,'site':area['site'],'province':area['province'],
                'latitude':float(lat),'longitude':float(lon),'reference_source':source,
                'reference_class':ref,'reference_score':props.get('reference_score'),
                'notes':'Reference mask proposes this location; human visual review required.'})
    return out

OVERPASS='https://overpass-api.de/api/interpreter'
HEADERS={'User-Agent':'TerraScope-Philippine-Research-Collector/1.0'}
HIGHWAY_RE='^(motorway|trunk|primary|secondary|motorway_link|trunk_link|primary_link|secondary_link)$'
search_errors=[]; candidates={c:[] for c in CLASSES}

def query_osm(query,label):
    error=None
    for i in range(MAX_RETRIES):
        try:
            r=requests.post(OVERPASS,data={'data':query},headers=HEADERS,timeout=HTTP_TIMEOUT)
            if r.status_code in (429,502,503,504): raise requests.HTTPError(f'Overpass HTTP {r.status_code}')
            r.raise_for_status(); data=r.json(); time.sleep(OVERPASS_PAUSE); return data
        except Exception as exc:
            error=exc
            if i + 1 < MAX_RETRIES:
                delay = 2 * 2**i + random.random()
                log_search(f'  {label}: Overpass attempt {i + 1}/{MAX_RETRIES} failed ({type(exc).__name__}). Retrying in {delay:.1f}s.')
                time.sleep(delay)
    raise RuntimeError(f'{label}: {error}') from error

def utm(lon,lat):
    zone=int(math.floor((lon+180)/6))+1
    return f'EPSG:{(32600 if lat>=0 else 32700)+zone}'

def osm_points(cls,area):
    w,s,e,n=area['bbox']; box=f'{s},{w},{n},{e}'
    if cls=='Highway':
        q=f'[out:json][timeout:60];way["highway"~"{HIGHWAY_RE}"]({box});out geom;'
    else:
        q=f'[out:json][timeout:60];(way["landuse"="industrial"]({box});way["building"~"^(industrial|warehouse|factory)$"]({box}););out geom;'
    data=query_osm(q,f'{cls}/{area["site"]}'); out=[]; seen=set()
    for item in data.get('elements',[]):
        if str(item.get('id')) in seen: continue
        seen.add(str(item.get('id')))
        coords=[(float(v['lon']),float(v['lat'])) for v in item.get('geometry',[]) if 'lon' in v and 'lat' in v]
        if cls=='Highway' and len(coords)>=2:
            line=LineString(coords); mid=line.interpolate(.5,normalized=True); crs=utm(mid.x,mid.y)
            forward=Transformer.from_crs('EPSG:4326',crs,always_xy=True).transform
            line=project_geometry(forward,line)
            if line.length<400: continue
            distances=np.arange(600,line.length,1200)
            if len(distances)==0: distances=[line.length/2]
            inverse=Transformer.from_crs(crs,'EPSG:4326',always_xy=True).transform
            tag=(item.get('tags') or {}).get('highway','unknown')
            for d in distances:
                pt=line.interpolate(float(d)); lon,lat=inverse(pt.x,pt.y)
                out.append({'class_name':cls,'site':area['site'],'province':area['province'],
                    'latitude':float(lat),'longitude':float(lon),'reference_source':'OpenStreetMap Overpass major-road way',
                    'reference_class':f'highway={tag}','reference_score':None,
                    'notes':'OSM major-road candidate; confirm highway identity and visibility.'})
        elif cls=='Industrial' and len(coords)>=4:
            poly=Polygon(coords)
            if not poly.is_valid: poly=poly.buffer(0)
            if poly.is_empty or poly.geom_type!='Polygon': continue
            center=poly.representative_point(); crs=utm(center.x,center.y)
            forward=Transformer.from_crs('EPSG:4326',crs,always_xy=True).transform
            poly=project_geometry(forward,poly)
            if poly.area<50000: continue
            core=poly.buffer(-PATCH_M/2); area2=core if not core.is_empty else poly
            minx,miny,maxx,maxy=area2.bounds; points=[]
            for x in np.arange(minx+1,maxx,1100):
                for y in np.arange(miny+1,maxy,1100):
                    pt=Point(float(x),float(y))
                    if area2.covers(pt): points.append(pt)
            if not points: points=[area2.representative_point()]
            inverse=Transformer.from_crs(crs,'EPSG:4326',always_xy=True).transform
            tags=item.get('tags') or {}
            ref='landuse=industrial' if tags.get('landuse')=='industrial' else 'building='+tags.get('building','industrial')
            for pt in points:
                lon,lat=inverse(pt.x,pt.y)
                out.append({'class_name':cls,'site':area['site'],'province':area['province'],
                    'latitude':float(lat),'longitude':float(lon),'reference_source':'OpenStreetMap Overpass industrial way',
                    'reference_class':ref,'reference_score':None,
                    'notes':'OSM industrial candidate; confirm actual industrial cover visually.'})
    return out

search_order = ['AnnualCrop', 'Pasture', 'Highway', 'Industrial']
raster_classes = {'AnnualCrop', 'Pasture'}
total_sites = sum(len(AREAS[cls]) for cls in search_order)
quota = max(12, math.ceil(MAX_ATTEMPTS / max(len(AREAS[cls]) for cls in search_order)))

with search_progress(total=total_sites, desc='Sections 7–8: Search sites', unit='site',
                     file=sys.stdout, miniters=1) as progress:
    for cls in search_order:
        groups = []
        source = 'Earth Engine' if cls in raster_classes else 'OpenStreetMap Overpass'
        for i, area in enumerate(AREAS[cls]):
            site = area['site']
            progress.set_postfix_str(f'{cls} / {site}')
            log_search(f'[{progress.n + 1}/{total_sites}] Searching {cls} / {site} via {source}…')
            started = time.monotonic()
            try:
                if cls in raster_classes:
                    points = sample_reference(cls, area, quota, SEED + i)
                else:
                    points = osm_points(cls, area)
                    random.shuffle(points)
            except Exception as exc:
                points = []
                search_errors.append({'class_name': cls, 'site': site, 'error': str(exc)})
                error_line = (str(exc).strip() or type(exc).__name__).splitlines()[0]
                status = f'failed ({error_line[:180]})'
            else:
                status = f'{len(points)} points returned'
            groups.append(points)
            elapsed = time.monotonic() - started
            log_search(f'  {site}: {status} after {elapsed:.1f}s.')
            progress.update(1)

        max_group_size = max((len(group) for group in groups), default=0)
        interleaved = [group[i] for i in range(max_group_size) for group in groups if i < len(group)]
        candidates[cls] = thin(interleaved)[:MAX_ATTEMPTS]
        log_search(f'{cls}: {len(candidates[cls])} candidate locations kept after spacing checks.')
    progress.set_postfix_str(f'{len(search_errors)} search sites failed')

log_search('Sections 7–8 finished. The collection section will check imagery and save patches.')
