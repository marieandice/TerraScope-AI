(() => {
  const finite = value => Number.isFinite(value) ? value : undefined;
  const timestamp = value => Number.isFinite(Date.parse(value))
    ? new Intl.DateTimeFormat(undefined, {year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit',
      second:'2-digit', timeZoneName:'short'}).format(new Date(value)) : value;

  function payload(result, assets) {
    const geo = result.georeferencing;
    const location = result.location || result.embedded_center;
    const source = result.imagery_provenance;
    const plan = result.patch_plan || result;
    const multi = result.analysis_mode === 'multi_patch';
    const single = !multi && Boolean(result.predicted_class);
    const preciseGeoref = Boolean(geo?.affine && geo?.source_crs && result.geographic_footprint);
    const selected = Array.isArray(result.patches) ? result.patches[0] : result.map_patches?.[0];
    const distribution = multi ? result.class_distribution || [] : single ? [{
      class_name:result.predicted_class, patch_count:1, coverage_share:1,
      mean_confidence:result.original_confidence ?? result.confidence,
      estimated_area_m2: selected?.estimated_area_m2,
    }] : [];
    const preview = result.preview_data_url || assets?.preview_data_url;
    return {
      id:result.id, date:timestamp(result.timestamp), filename:result.filename, model:result.model_name || result.model,
      source:source?.collection ? `Sentinel-2 · ${source.collection}` : result.is_sample ? 'TerraScope Philippine Sentinel-2 sample' : 'User-provided satellite image',
      acquired:source?.scene_date_min,
      location:location?.label, latitude:finite(location?.latitude), longitude:finite(location?.longitude),
      width:plan.width, height:plan.height,
      patch_width:plan.patch_size_pixels?.width, patch_height:plan.patch_size_pixels?.height,
      resolution_x:result.ground_resolution_m?.x ?? geo?.ground_resolution_m?.x,
      resolution_y:result.ground_resolution_m?.y ?? geo?.ground_resolution_m?.y,
      total:plan.candidate_patch_count ?? (single ? 1 : undefined),
      classified:plan.patch_count ?? (single ? 1 : undefined),
      excluded:plan.omitted_nodata_patches ?? (single ? 0 : undefined),
      coverage:plan.coverage_fraction ?? (single ? 1 : undefined),
      mean_confidence:result.confidence_summary?.mean,
      multi_patch:multi,
      preview:preview || result.thumbnail,
      thumbnail_only:!preview && Boolean(result.thumbnail),
      grid:result.classification_grid_data_url || assets?.classification_grid_data_url,
      excluded_bounds:(plan.excluded_patches || []).map(({x,y,width,height}) => ({x,y,width,height})),
      distribution:distribution.map(row => ({...row, estimated_area_m2:preciseGeoref ? row.estimated_area_m2 : undefined})),
      patch_scores:(result.patches || assets?.patch_confidences || result.map_patches || [])
        .filter(patch => Number.isInteger(patch.row) && Number.isInteger(patch.column) && patch.predicted_class)
        .map(({row, column, predicted_class, original_confidence, confidence}) =>
          ({row, column, predicted_class, original_confidence:original_confidence ?? confidence})),
      grad_cam:result.grad_cam || assets?.grad_cam,
    };
  }

  window.downloadAnalysisReport = async (result, button) => {
    if (button.disabled) return;
    const label = button.textContent;
    button.textContent = 'Preparing PDF…';
    button.disabled = true;
    try {
      let assets = result.reportAssets;
      if (!result.preview_data_url && !result.session_only) {
        const loaded = await window.terraActiveHistory.details(result);
        assets = loaded.result;
      }
      const data = result.inference_provenance === 'server_recorded' ? {
        id:result.id, location:result.location?.label, latitude:finite(result.location?.latitude),
        longitude:finite(result.location?.longitude), grad_cam:result.grad_cam || assets?.grad_cam,
      } : payload(result, assets);
      const response = await window.terraStaff.request('/api/analysis/report', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data),
        signal:AbortSignal.timeout(90000),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === 'string' ? error.detail : 'The saved analysis could not be converted to a PDF.');
      }
      const name = String(result.id).replace(/[^a-z0-9-]/gi, '-');
      window.downloadTerraScopeFile(await response.blob(), 'application/pdf', `terrascope-analysis-${name}.pdf`);
      window.terraContributions?.invalidate(window.terraStaff.user()?.id);
      window.terraReviewer?.refreshNotifications();
      window.notifyTerraScope('PDF report downloaded.');
    } catch (error) {
      window.notifyTerraScope(error instanceof TypeError ? 'Could not reach the PDF service. Check that TerraScope is running.' : error.message);
    } finally {
      button.textContent = label;
      button.disabled = false;
    }
  };
})();
