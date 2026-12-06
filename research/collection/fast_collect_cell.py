TARGET = CONFIG['QUICK_TARGET_PER_CLASS'] if CONFIG['MODE'] == 'quick' else CONFIG['TARGET_PER_CLASS']
MAX_TILES = CONFIG['MAX_TILES_QUICK'] if CONFIG['MODE'] == 'quick' else CONFIG['MAX_TILES_FULL']
RUN_STATS = {}
PLAN_VERSION = 'fast-reference-v2'

def saved_patch_ids(frame, cls):
    return {
        str(row.patch_id) for row in frame.itertuples()
        if row.candidate_eurosat_label == cls and Path(str(row.filename)).is_file()
    }

def already_processed(tile_id):
    for row in tile_log_df.to_dict('records'):
        if str(row['tile_id']) != tile_id or row['status'] == 'error':
            continue
        if row.get('plan_version') != PLAN_VERSION or row.get('status') == 'interrupted':
            continue
        if CONFIG['MODE'] == 'full' and row.get('mode') == 'quick':
            continue
        return True
    return False

def collect_class(cls):
    global manifest_df, tile_log_df
    ids = saved_patch_ids(manifest_df, cls)
    stats = dict(previously_saved=len(ids), attempted_tiles=0, failed_tiles=0,
                 quality_rejected_patches=0, reference_rejected_patches=0, new_patches=0,
                 accepted_patches=len(ids), manual_candidates_saved=0, interrupted=False)
    RUN_STATS[cls] = stats
    centers = SEEDS_BY_CLASS[cls]
    with tqdm(total=min(MAX_TILES, len(centers)), desc=f'Collect {cls}', unit='tile') as bar:
        for seed in centers:
            if len(ids) >= TARGET or stats['attempted_tiles'] >= MAX_TILES:
                break
            grid = tile_grid(seed)
            tile_id = grid['tile_id']
            if already_processed(tile_id):
                continue
            stats['attempted_tiles'] += 1
            bar.set_postfix_str(f"{seed['site']} | fetching Sentinel-2 | saved {len(ids)}/{TARGET}")
            tile_path = TILES / f'{tile_id}.tif'
            started = time.monotonic()
            status, saved, checked, reason = 'interrupted', 0, 0, ''
            try:
                info = download_with_limited_retries(seed, grid, tile_path)
                bar.set_postfix_str(f"{seed['site']} | checking 64×64 patches")
                start_checks = time.monotonic()
                fresh, checked, rejects = save_tile_patches(
                    cls, seed, grid, tile_path, info, len(ids), TARGET, ids,
                )
                if fresh:
                    combined = pd.concat([manifest_df, pd.DataFrame(fresh)], ignore_index=True)
                    merged = combined.drop_duplicates('patch_id', keep='last')
                    save_atomic_csv(merged, MANIFEST)
                    manifest_df = merged
                    ids.update(row['patch_id'] for row in fresh)
                    saved = len(fresh)
                stats['new_patches'] += saved
                stats['accepted_patches'] = len(ids)
                if seed['reference_kind'] == 'manual':
                    stats['manual_candidates_saved'] += saved
                stats['reference_rejected_patches'] += rejects['weak_reference_match']
                stats['quality_rejected_patches'] += sum(rejects.values()) - rejects['weak_reference_match']
                status = 'saved_candidates' if saved else 'no_accepted_patches'
                reason = ', '.join(f'{key}={value}' for key, value in sorted(rejects.items()))
                print(f"  {seed['site']}: {saved} saved, {checked} checked, "
                      f"{time.monotonic() - start_checks:.1f}s local checks/saving. {reason}", flush=True)
                if not CONFIG['KEEP_RAW_TILES']:
                    tile_path.unlink(missing_ok=True)
            except KeyboardInterrupt:
                stats['interrupted'] = True
                reason = 'Interrupted during collection; this tile remains eligible for resume.'
                raise
            except Exception as exc:
                stats['failed_tiles'] += 1
                status, reason = 'error', clean_error(exc)
                record_error('tile_download_or_extract', cls, seed['site'], exc)
            finally:
                row = {'tile_id': tile_id, 'class': cls, 'site': seed['site'], 'status': status,
                       'saved': saved, 'checked': checked, 'elapsed_seconds': round(time.monotonic() - started, 2),
                       'reason': reason, 'mode': CONFIG['MODE'], 'plan_version': PLAN_VERSION,
                       'reference_kind': seed['reference_kind']}
                tile_log_df = pd.concat([tile_log_df, pd.DataFrame([row])], ignore_index=True)
                save_atomic_csv(tile_log_df, TILE_LOG)
                bar.update(1)
                bar.set_postfix_str(f'saved {len(ids)}/{TARGET} | tile failures {stats["failed_tiles"]}')
    print(f"{cls}: {len(ids)}/{TARGET} saved candidates, {stats['new_patches']} new.", flush=True)

try:
    for cls in CLASSES:
        collect_class(cls)
except KeyboardInterrupt:
    print('Collection interrupted. Completed tiles and patch records are saved.', flush=True)
else:
    print('Collection finished. Run Section 10 for diagnostics and review files.', flush=True)
