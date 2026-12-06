SENTINEL_COLLECTION = 'COPERNICUS/S2_SR_HARMONIZED'

def aligned_patch(scene,lat,lon):
    proj=retry(lambda:scene.select('B4').projection().getInfo(),'read B4 projection')
    crs=proj['crs']; a,b,c,d,e,f=[float(x) for x in proj['transform']]
    forward=Transformer.from_crs('EPSG:4326',crs,always_xy=True).transform
    x,y=forward(lon,lat); det=a*e-b*d
    col=(e*(x-c)-b*(y-f))/det; row=(-d*(x-c)+a*(y-f))/det
    sc,sr=math.floor(col)-32,math.floor(row)-32
    tr=[a,b,c+a*sc+b*sr,d,e,f+d*sc+e*sr]
    def xy(cc,rr): return a*cc+b*rr+tr[2],d*cc+e*rr+tr[5]
    corners=[xy(0,0),xy(64,0),xy(64,64),xy(0,64)]
    ring=[list(p) for p in corners]+[list(corners[0])]
    region=ee.Geometry.Polygon([ring],proj=crs,geodesic=False)
    inverse=Transformer.from_crs(crs,'EPSG:4326',always_xy=True).transform
    geo=[inverse(*p) for p in corners]
    bounds=[min(p[0] for p in geo),min(p[1] for p in geo),max(p[0] for p in geo),max(p[1] for p in geo)]
    return crs,tr,region,bounds

def nearby_scenes(p):
    roi=ee.Geometry.Point([p['longitude'],p['latitude']]).buffer(1000,1)
    col=ee.ImageCollection(SENTINEL_COLLECTION).filterBounds(roi).filterDate(
        DATE_START,DATE_END).filter(ee.Filter.lte('CLOUDY_PIXEL_PERCENTAGE',MAX_SCENE_CLOUD)).sort(
        'CLOUDY_PIXEL_PERCENTAGE').limit(SCENES_TO_CHECK)
    def pack(obj):
        im=ee.Image(obj)
        return ee.Feature(None,{'scene_index':im.get('system:index'),'date':im.date().format('YYYY-MM-dd'),
            'scene_cloud':im.get('CLOUDY_PIXEL_PERCENTAGE')})
    info=retry(lambda:ee.FeatureCollection(col.toList(SCENES_TO_CHECK).map(pack)).getInfo(),'query S2 scene metadata')
    rows = []
    for feature in info.get('features', []):
        metadata = feature['properties']
        scene_index = metadata.get('scene_index')
        if scene_index:
            # ee.Image() needs the asset path, including its collection.
            metadata['scene_id'] = f'{SENTINEL_COLLECTION}/{scene_index}'
            rows.append(metadata)

    year = PREFERRED_YEAR[p['class_name']]
    def scene_score(metadata):
        cloud = metadata.get('scene_cloud')
        cloud = 100 if cloud is None else float(cloud)
        scene_year = int(metadata['date'][:4])
        return cloud + 1.5 * abs(scene_year - year)

    rows.sort(key=scene_score)
    return rows

def local_quality(scene,region,crs,tr):
    scl=scene.select('SCL'); valid=scl.mask().And(scl.neq(0))
    bad=scl.eq(1).Or(scl.eq(3)).Or(scl.gte(7).And(scl.lte(10))).Or(scl.eq(11))
    rgb=scene.select(['B4','B3','B2']).mask().reduce(ee.Reducer.min()).unmask(0)
    img=ee.Image.cat([rgb.rename('rgb_valid'),valid.unmask(0).rename('scl_valid'),
        bad.updateMask(valid).rename('bad_scl'),scene.select('AOT').multiply(.001).rename('aot_mean')])
    return retry(lambda:img.reduceRegion(reducer=ee.Reducer.mean(),geometry=region,crs=crs,
        crsTransform=tr,maxPixels=20000,tileScale=2).getInfo(),'local patch quality')

def quality_result(m):
    rgb=float(m.get('rgb_valid') or 0); scl=float(m.get('scl_valid') or 0)
    bad=float(m.get('bad_scl') if m.get('bad_scl') is not None else 1); aot=m.get('aot_mean')
    ok=rgb>=MIN_RGB_VALID and scl>=MIN_SCL_VALID and bad<=MAX_BAD_SCL
    if MAX_AOT_MEAN is not None and aot is not None: ok=ok and float(aot)<=MAX_AOT_MEAN
    haze=1 if aot is None else max(0,min(1,1-float(aot)/2))
    score=round(100*(.5*rgb+.2*scl+.2*max(0,1-bad)+.1*haze),2)
    return ok,score

def download_tif(scene,crs,tr):
    params={'bands':['B4','B3','B2'],'crs':crs,'crs_transform':tr,
        'dimensions':[64,64],'filePerBand':False,'format':'GEO_TIFF'}
    url=retry(lambda:scene.select(['B4','B3','B2']).getDownloadURL(params),'create download URL')
    err=None
    for i in range(MAX_RETRIES):
        try:
            r=requests.get(url,timeout=HTTP_TIMEOUT)
            if r.status_code in (429,502,503,504): raise requests.HTTPError(f'HTTP {r.status_code}')
            r.raise_for_status()
            if len(r.content)>32*1024*1024: raise ValueError('Unexpectedly large patch response.')
            return r.content
        except Exception as exc:
            err=exc
            if i+1<MAX_RETRIES: time.sleep(1.5*(2**i)+random.random())
    raise RuntimeError(f'Patch download failed: {err}') from err

print('Exact-grid patch extraction and local quality functions ready.')
