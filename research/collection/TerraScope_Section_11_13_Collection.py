# Sections 11-13: Check quality, remove duplicates, and collect patches

from threading import Event, Thread

MANIFEST=ROOT/'metadata'/'philippine_four_class_candidates.csv'
QUALITY=ROOT/'metadata'/'philippine_four_class_quality_report.csv'
DUPES=ROOT/'metadata'/'philippine_four_class_duplicates.csv'
M_COLS=['patch_id','filename','site','province','latitude','longitude','sentinel_item','acquisition_date',
'candidate_eurosat_label','reviewed_eurosat_label','review_status','reviewer','is_ground_truth','quality_status',
'quality_score','reference_source','reference_class','notes','geotiff_filename','relative_path','geotiff_relative_path',
'crs','crs_transform','footprint_wgs84','rgb_valid_fraction','scl_valid_fraction','local_bad_scl_fraction','aot_mean',
'scene_cloud_percent','sha256','source_bands','source_resolution_m','patch_width','patch_height']
Q_COLS=['candidate_eurosat_label','site','province','latitude','longitude','sentinel_item','acquisition_date',
'scene_cloud_percent','rgb_valid_fraction','scl_valid_fraction','local_bad_scl_fraction','aot_mean','quality_score',
'quality_status','reason','reference_source','reference_class']
D_COLS=['candidate_eurosat_label','site','latitude','longitude','duplicate_of','reason']

def save_csv(rows,path,cols):
    df=pd.DataFrame(rows)
    for c in cols:
        if c not in df: df[c]=pd.Series(dtype='object')
    df[cols+[c for c in df.columns if c not in cols]].to_csv(path,index=False)
def checkpoint():
    save_csv(records,MANIFEST,M_COLS); save_csv(qrows,QUALITY,Q_COLS); save_csv(drows,DUPES,D_COLS)
def find_resume():
    if RESUME_MANIFEST_PATH and Path(RESUME_MANIFEST_PATH).exists(): return Path(RESUME_MANIFEST_PATH)
    if MANIFEST.exists(): return MANIFEST
    for path in Path('/kaggle/input').rglob('philippine_four_class_candidates.csv'): return path
    return None
resume=find_resume(); records=[]; qrows=[]; drows=[]; existing_centers=[]
existing_path=Path(EXISTING_MANIFEST_PATH) if EXISTING_MANIFEST_PATH else None
if existing_path is None:
    for candidate_path in Path('/kaggle/input').rglob('philippine_patch_manifest.csv'):
        existing_path=candidate_path; break
if existing_path and existing_path.exists():
    try:
        old=pd.read_csv(existing_path)
        lat_col=next((c for c in ['latitude','patch_latitude','lat'] if c in old.columns),None)
        lon_col=next((c for c in ['longitude','patch_longitude','lon'] if c in old.columns),None)
        if lat_col and lon_col:
            for _,r in old[[lat_col,lon_col]].dropna().iterrows():
                existing_centers.append({'latitude':float(r[lat_col]),'longitude':float(r[lon_col])})
        print('Existing manifest centers loaded for overlap avoidance:',len(existing_centers))
    except Exception as exc: print('Existing manifest skipped:',exc)
if resume:
    try:
        records=pd.read_csv(resume).replace({np.nan:None}).to_dict('records')
        if resume!=MANIFEST:
            source=resume.parent.parent
            for row in records:
                for key in ['relative_path','geotiff_relative_path']:
                    rel=row.get(key)
                    if rel:
                        src=source/str(rel); dst=ROOT/str(rel)
                        if src.exists() and not dst.exists(): dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)
        print('Resuming with',len(records),'candidate records.')
    except Exception as exc: print('Resume manifest could not be loaded:',exc)
if QUALITY.exists(): qrows=pd.read_csv(QUALITY).replace({np.nan:None}).to_dict('records')
if DUPES.exists(): drows=pd.read_csv(DUPES).replace({np.nan:None}).to_dict('records')
accepted=[r for r in records if r.get('quality_status')=='accepted']
hashes={str(r.get('sha256')) for r in accepted if r.get('sha256')}

def new_id(cls):
    used={str(r.get('patch_id')) for r in records}; i=1
    while f'{cls}_{i:04d}' in used or (ROOT/cls/f'{cls}_{i:04d}.png').exists(): i+=1
    return f'{cls}_{i:04d}'
def near(p):
    for row in existing_centers+accepted:
        try: dist=distance_m(p,row)
        except Exception: continue
        if dist<MIN_SPACING_M: return row,dist
    return None,None
def save_png(arr,path,metadata):
    rgb=np.moveaxis(arr.astype(np.float32),0,-1)
    pixels=(np.power(np.clip(rgb/3000.,0,1),1/1.15)*255).round().astype(np.uint8)
    info=PngImagePlugin.PngInfo()
    for k,v in metadata.items(): info.add_text(str(k),str(v))
    Image.fromarray(pixels).save(path,pnginfo=info,optimize=True)

def collect_one(p, show_stage):
    show_stage('Finding Sentinel-2 scenes')
    scenes=nearby_scenes(p)
    if not scenes:
        qrows.append({**p,'quality_status':'rejected','reason':'No S2 scenes passed date and scene-cloud filters.'}); checkpoint(); return False
    for scene_number, sm in enumerate(scenes, start=1):
        sid=sm.get('scene_id')
        if not sid: continue
        scene_label = f'Scene {scene_number}/{len(scenes)}'
        show_stage(f'{scene_label}: reading image grid')
        scene=ee.Image(sid); crs,tr,region,bounds=aligned_patch(scene,p['latitude'],p['longitude'])
        show_stage(f'{scene_label}: checking clouds and coverage')
        metrics=local_quality(scene,region,crs,tr); ok,score=quality_result(metrics)
        common={**p,'sentinel_item':sid,'acquisition_date':sm.get('date'),
            'scene_cloud_percent':sm.get('scene_cloud'),'rgb_valid_fraction':metrics.get('rgb_valid'),
            'scl_valid_fraction':metrics.get('scl_valid'),'local_bad_scl_fraction':metrics.get('bad_scl'),
            'aot_mean':metrics.get('aot_mean'),'quality_score':score}
        if not ok:
            qrows.append({**common,'quality_status':'rejected','reason':'Local quality thresholds failed.'}); checkpoint(); continue
        pid=new_id(p['class_name']); folder=ROOT/p['class_name']
        png=folder/f'{pid}.png'; tif=folder/f'{pid}.tif'; tmp=folder/f'.{pid}.tmp.tif'
        try:
            show_stage(f'{scene_label}: downloading patch')
            content=download_tif(scene,crs,tr); digest=hashlib.sha256(content).hexdigest()
            if digest in hashes:
                drows.append({'candidate_eurosat_label':p['class_name'],'site':p['site'],
                    'latitude':p['latitude'],'longitude':p['longitude'],'duplicate_of':'SHA-256 match','reason':digest})
                checkpoint(); continue
            show_stage(f'{scene_label}: validating and saving patch')
            tmp.write_bytes(content)
            with rasterio.open(tmp) as src:
                if (src.width,src.height,src.count)!=(64,64,3): raise ValueError('Expected 64x64 GeoTIFF with three RGB bands.')
                if src.crs is None: raise ValueError('GeoTIFF has no CRS.')
                arr=src.read(); actual=list(src.transform)[:6]
                completeness=float((src.read_masks().all(axis=0)>0).mean())
            if completeness<MIN_RGB_VALID: raise ValueError('GeoTIFF nodata coverage failed.')
            tmp.replace(tif)
            props={'patch_id':pid,'candidate_class':p['class_name'],'site':p['site'],'province':p['province'],
                'latitude':p['latitude'],'longitude':p['longitude'],'sentinel_item':sid,'acquisition_date':sm.get('date'),
                'crs':crs,'crs_transform':json.dumps(actual),'footprint_wgs84':json.dumps(bounds),
                'source_resolution_m':10,'rgb_bands':'B4,B3,B2','verified_label':'NO - human review required'}
            save_png(arr,png,props)
            row={'patch_id':pid,'filename':png.name,'site':p['site'],'province':p['province'],
                'latitude':p['latitude'],'longitude':p['longitude'],'sentinel_item':sid,'acquisition_date':sm.get('date'),
                'candidate_eurosat_label':p['class_name'],'reviewed_eurosat_label':'','review_status':'not_reviewed',
                'reviewer':'','is_ground_truth':False,'quality_status':'accepted','quality_score':score,
                'reference_source':p['reference_source'],'reference_class':p['reference_class'],'notes':p.get('notes',''),
                'geotiff_filename':tif.name,'relative_path':f'{p["class_name"]}/{png.name}',
                'geotiff_relative_path':f'{p["class_name"]}/{tif.name}','crs':crs,'crs_transform':json.dumps(actual),
                'footprint_wgs84':json.dumps(bounds),'rgb_valid_fraction':metrics.get('rgb_valid'),
                'scl_valid_fraction':metrics.get('scl_valid'),'local_bad_scl_fraction':metrics.get('bad_scl'),
                'aot_mean':metrics.get('aot_mean'),'scene_cloud_percent':sm.get('scene_cloud'),'sha256':digest,
                'source_bands':'B4,B3,B2','source_resolution_m':10,'patch_width':64,'patch_height':64}
            records.append(row); accepted.append(row); hashes.add(digest)
            qrows.append({**common,'quality_status':'accepted','reason':'Passed configured checks.','patch_id':pid})
            checkpoint(); return True
        except Exception as exc:
            if tmp.exists(): tmp.unlink()
            qrows.append({**common,'quality_status':'download_or_validation_failed','reason':str(exc)}); checkpoint()
    return False

def collect_at_location(p, progress, saved):
    stopped = Event()
    active_step = None
    site = p['site']
    class_name = p['class_name']
    wait_interval = 20

    def show_stage(stage):
        nonlocal active_step
        active_step = (stage, time.monotonic())
        progress.set_postfix_str(f'{site} | {stage} | saved {saved}/{TARGET}', refresh=True)

    def report_wait():
        while not stopped.wait(wait_interval):
            step = active_step
            if step is None:
                continue
            stage, started = step
            elapsed = int(time.monotonic() - started)
            if elapsed >= wait_interval:
                print(f'Still working on {class_name} / {site}: {stage} ({elapsed}s).', flush=True)

    reporter = Thread(target=report_wait, daemon=True)
    reporter.start()
    try:
        return collect_one(p, show_stage)
    finally:
        stopped.set()

try:
    for cls in CLASSES:
        site_counts={}
        for row in accepted:
            if row.get('candidate_eurosat_label')==cls: site_counts[row.get('site')]=site_counts.get(row.get('site'),0)+1
        count = sum(site_counts.values())
        locations = candidates[cls]
        with tqdm(total=len(locations), desc=f'Collect {cls}', unit='location', miniters=1) as progress:
            for p in locations:
                if count >= TARGET:
                    break
                site = p['site']
                progress.set_postfix_str(f'{site} | saved {count}/{TARGET}')
                if site_counts.get(site, 0) >= MAX_PER_SITE:
                    progress.update(1)
                    continue
                duplicate, dist = near(p)
                if duplicate:
                    drows.append({'candidate_eurosat_label':cls,'site':site,'latitude':p['latitude'],
                        'longitude':p['longitude'],'duplicate_of':duplicate.get('patch_id',''),
                        'reason':f'Center only {dist:.1f} m from accepted patch.'})
                    checkpoint()
                elif collect_at_location(p, progress, count):
                    site_counts[site] = site_counts.get(site, 0) + 1
                    count += 1
                    progress.set_postfix_str(f'{site} | saved {count}/{TARGET}')
                progress.update(1)
        status = 'target reached' if count >= TARGET else 'candidate locations exhausted'
        print(f'{cls}: {count}/{TARGET} patches saved ({status}).', flush=True)
except KeyboardInterrupt:
    print('Collection stopped. Saving completed work.')
else:
    print('Collection pass finished; actual counts are in the reports.')
finally:
    checkpoint()
