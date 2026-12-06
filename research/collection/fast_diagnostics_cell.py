from IPython.display import display

diagnostic_rows = []
for cls in CLASSES:
    sources = [entry for entry in SEARCH_EVENTS if entry['class_name'] == cls]
    failed_searches = sum(entry['status'] == 'failed' for entry in sources)
    empty_sites = sum(entry['status'] == 'no_candidates' for entry in sources)
    centers = SEEDS_BY_CLASS[cls]
    stats = RUN_STATS.get(cls, {})
    valid_ids = saved_patch_ids(manifest_df, cls)
    saved_for_class = manifest_df[manifest_df['patch_id'].astype(str).isin(valid_ids)]
    manual_count = int(saved_for_class.get('reference_kind', pd.Series(dtype=str)).eq('manual').sum())
    diagnostic_rows.append({
        'class': cls, 'candidate_locations': len(centers),
        'automated_locations': sum(seed['reference_kind'] != 'manual' for seed in centers),
        'manual_locations': sum(seed['reference_kind'] == 'manual' for seed in centers),
        'failed_search_requests': failed_searches, 'sites_without_candidates': empty_sites,
        'tiles_attempted': stats.get('attempted_tiles', 0), 'tiles_failed': stats.get('failed_tiles', 0),
        'quality_rejected_patches': stats.get('quality_rejected_patches', 0),
        'reference_rejected_patches': stats.get('reference_rejected_patches', 0),
        'previously_saved': stats.get('previously_saved', len(valid_ids)),
        'new_patches_saved': stats.get('new_patches', 0),
        'accepted_patches_saved': len(valid_ids), 'manual_patches_needing_reference': manual_count,
    })

diagnostics = pd.DataFrame(diagnostic_rows)
diagnostics_path = REPORTS / f'{CONFIG["MODE"]}_diagnostics.csv'
save_atomic_csv(diagnostics, diagnostics_path)
with pd.option_context('display.max_columns', None):
    display(diagnostics)
print('Diagnostics:', diagnostics_path, '| Search details:', SEARCH_LOG)
if CONFIG['MODE'] == 'quick':
    empty = [row['class'] for row in diagnostic_rows if not row['accepted_patches_saved']]
    if empty:
        print('Quick mode has no saved patches for:', ', '.join(empty))
        print('Review the diagnostics and keep quick mode selected while investigating those classes.')
    else:
        print('Quick mode found saved candidates for all four classes. Check the contact sheets before switching to full mode.')
