(() => {
  // Project credits are editable here and shared by every installation of this frontend.
  const credits = {
    team: ['Jhanna Candice Marie S. Lauron', 'Ryvin Lorese A. Chin'],
    instructor: 'Engr. Issa Joyce C. Carsula',
    institution: 'Caraga State University - Cabadbaran Campus',
  };
  const projectModel = 'philippines_convnext_tiny';
  const workflow = [
    ['satellite', 'Satellite imagery', 'Sentinel-2 acquisition or uploaded RGB image.'],
    ['settings', 'Preprocessing', 'Read image dimensions, georeferencing and validity masks.'],
    ['focus', 'Patch extraction', 'Build a non-overlapping grid and exclude unusable patches.'],
    ['cpu', 'Model inference', 'Apply checkpoint resize and normalization to each valid crop.'],
    ['layers', 'Land-cover classification', 'Assign one predicted class and its original confidence per patch.'],
    ['map', 'Geospatial visualization', 'Inspect patch overlays, coverage, and georeferenced footprints.'],
  ];
  const methodology = [
    ['Start from EuroSAT', 'Use a ConvNeXt-Tiny checkpoint trained on the ten-class EuroSAT RGB benchmark as the transfer-learning starting point.'],
    ['Collect Philippine imagery', 'Obtain Sentinel-2 surface reflectance through Earth Engine and form 64 × 64 RGB patches at 10 m per pixel.'],
    ['Verify labels by hand', 'Review imagery against the ten EuroSAT classes and record the verified label in Dataset Studio.'],
    ['Remap ten classes to eight', 'Merge AnnualCrop and PermanentCrop into Cropland, and HerbaceousVegetation and Pasture into Grassland.'],
    ['Split by geography', 'Keep related patches in the same partition to reduce geographic leakage.'],
    ['Fine-tune and evaluate', 'Compare the fine-tuned model with the original EuroSAT baseline on held-out Philippine geographic groups. Use validation for model selection and test metrics for reporting.'],
  ];
  const technologies = [
    ['zap', 'FastAPI + Uvicorn', 'Serve satellite analysis, account workspaces, and shared dataset jobs.'],
    ['cpu', 'PyTorch + timm', 'Checkpoint loading, ConvNeXt inference and gradient explanations.'],
    ['satellite', 'Sentinel-2 + Earth Engine', 'Surface-reflectance imagery and acquisition metadata.'],
    ['map', 'Rasterio + pyproj', 'GeoTIFF validity, coordinate transforms and geographic footprints.'],
    ['layers', 'Leaflet', 'Interactive maps with satellite and street basemap layers.'],
    ['shield', 'Argon2 + authenticated sessions', 'Password hashing and role-based access to staff tools and workspace records.'],
    ['file-text', 'ReportLab', 'Local PDF analysis reports.'],
  ];
  const references = [
    ['Helber et al. (2019). EuroSAT: A Novel Dataset and Deep Learning Benchmark for Land Use and Land Cover Classification.', 'https://doi.org/10.1109/JSTARS.2019.2918242'],
    ['Copernicus / ESA. Harmonized Sentinel-2 MultiSpectral Instrument Level-2A Surface Reflectance.', 'https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S2_SR_HARMONIZED'],
    ['Liu et al. (2022). A ConvNet for the 2020s.', 'https://openaccess.thecvf.com/content/CVPR2022/html/Liu_A_ConvNet_for_the_2020s_CVPR_2022_paper.html'],
    ['Selvaraju et al. (2017). Grad-CAM: Visual Explanations From Deep Networks via Gradient-Based Localization.', 'https://openaccess.thecvf.com/content_ICCV_2017/html/Selvaraju_Grad-CAM_Visual_Explanations_ICCV_2017_paper.html'],
  ];
  const icon = name => window.icon(name);
  const esc = value => window.escapeHTML(value || '');
  const section = (id, title, body) => `<section class="panel about-section" id="about-${id}" aria-labelledby="about-heading-${id}"><h2 id="about-heading-${id}">${title}</h2>${body}</section>`;
  const cards = items => `<div class="about-cards">${items.map(([symbol,title,copy]) => `
    <article>${icon(symbol)}<h3>${title}</h3><p>${copy}</p></article>`).join('')}</div>`;
  const architecture = nodes => `<div class="about-architecture">${nodes.map(([symbol,title,copy], index) => `
    ${index ? '<span class="about-arrow" aria-hidden="true">→</span>' : ''}<div>${icon(symbol)}<strong>${title}</strong><small>${copy}</small></div>`).join('')}</div>`;

  window.renderTerraScopeAbout = (metrics, models, database) => {
    const engine = database === 'MySQL' ? 'MySQL' : 'SQLite';
    const model = models.find(item => item.id === projectModel);
    const evaluation = metrics.find(item => item.id === projectModel);
    const split = evaluation?.dataset_split;
    const total = split?.total?.toLocaleString() || 'Unavailable';
    const classCount = model?.class_names?.length || evaluation?.class_names?.length || 'Unavailable';
    const patch = '64 × 64 px';
    const number = value => value?.toLocaleString();
    return `<div class="about-showcase">
      <header class="panel about-hero">
        <span class="about-hero-logo" aria-hidden="true">${icon('orbit')}</span>
        <div><h1>About TerraScope AI</h1><p>AI-powered Earth observation and collaborative geospatial research for Philippine land cover.</p>
          <div class="about-hero-actions"><a class="button button-primary" href="#analysis">Open Satellite Analysis ${icon('arrow-right')}</a>
          <a class="button" href="#dataset">Explore the dataset</a></div></div>
      </header>
      <div class="about-two">
        ${section('overview','Project Overview','<p>TerraScope AI is an AI-powered Earth Observation and Geospatial Research Platform designed for Philippine land-cover classification. It integrates deep learning, satellite imagery analysis, interactive geographic visualization, explainable AI, and collaborative dataset verification within a secure, role-based research environment.</p>')}
        ${section('objectives','Project Objectives',`<ul><li>Build a reviewed Philippine land-cover dataset from Sentinel-2 imagery.</li><li>Evaluate transfer learning from EuroSAT on geographically held-out Philippine patches.</li><li>Make predictions and their limitations inspectable in a map and patch workspace.</li></ul>`)}
      </div>
      ${section('statistics','Project Statistics',`<div class="about-stats">
        <div><strong>${total}</strong><span>Philippine patches in the deployed training study</span></div>
        <div><strong>${classCount}</strong><span>Philippine model classes</span></div>
        <div><strong>${patch}</strong><span>Source patch · 10 m/pixel at training scale</span></div>
        <div><strong>${esc(model?.architecture || evaluation?.architecture || 'Unavailable')}</strong><span>Philippine model${model?.input_size_pixels ? ` · ${model.input_size_pixels}px network input` : ''}</span></div>
      </div>
        ${split ? `<p class="about-stat-detail">${number(split.train)} training · ${number(split.validation)} validation · ${number(split.test)} test patches</p>` : ''}
        ${evaluation ? `<p class="about-stat-detail"><strong>${window.formatPercent(evaluation.accuracy, 2)}</strong> on ${number(evaluation.test_images)} held-out Philippine test patches across ${number(evaluation.geographic_groups)} geographic groups. <a href="#models">View evaluation</a></p>` : ''}`)}
      ${section('architecture','System Architecture',`
        <p class="about-flow-heading">Imagery analysis</p>
        ${architecture([['satellite','Imagery inputs','Image upload or Earth Engine'],['zap','FastAPI','Preprocessing and patch extraction'],['cpu','PyTorch','Inference and gradient explanations'],['map','Analysis Workspace','Classification overlays, maps, and PDF reports']])}
        <p class="about-flow-heading">Accounts and private storage</p>
        ${architecture([['globe','Guest','Public tools and browser history'],['shield','Authenticated session','FastAPI checks role and ownership'],['folder-open','Private workspace',`Own analyses, files, places and notifications in ${engine}`],['activity','Contribution counts','Personal activity and administrator monitoring']])}
        <p class="about-flow-heading">Shared dataset and training</p>
        ${architecture([['satellite','Sentinel-2 collection','Earth Engine and patch quality checks'],['database','Dataset Studio','Private Researcher collection and verification'],['clipboard-list','Administrator approval','Review staged contributions and curate dataset releases'],['cpu','Offline training','Geographically split training data and frozen deployment checkpoint']])}`)}
      ${section('access','Access Levels',cards([
        ['globe','Guest','Use public satellite analysis, Geospatial Explorer, Model Comparison, and Dataset Explorer. Results stay in the browser.'],
        ['graduation-cap','Researcher','After approval, use a private analysis workspace, collect satellite patches, verify labels online or through Word batches, and submit and export your own contributions.'],
        ['shield','Administrator','Maintain a private workspace, approve applications and patch contributions, manage official dataset splits and exports, and monitor attributed research activity.'],
      ]))}
      ${section('capabilities','Analysis and Evaluation',cards([
        ['target','Explainable AI','Generate Grad-CAM and Layer-CAM visualizations on demand for the Philippine ConvNeXt-Tiny model.'],
        ['bar-chart-3','Model evaluation',evaluation?.evaluation_details ?
          'Model Comparison includes a confusion matrix and per-class precision, recall, and F1 for the verified Philippine study release.' :
          'Model Comparison shows available evaluation results and the study’s test-set scope.'],
        ['file-text','Analysis reports','Export PDF reports with imagery, model results, original confidence, and available patch coverage and explanations.'],
      ]))}
      ${section('workflow','How It Works',`<ol class="about-workflow">${workflow.map(([symbol,title,copy]) =>
        `<li>${icon(symbol)}<strong>${title}</strong><span>${copy}</span></li>`).join('')}</ol>`)}
      ${section('method','Research Methodology',`<ol class="about-method">${methodology.map(([title,copy]) =>
        `<li><strong>${title}</strong><p>${copy}</p></li>`).join('')}</ol>`)}
      ${section('technology','Technologies Used',cards([...technologies, ['database', `${engine} + IndexedDB`,
        `${engine} stores private account records and dataset metadata. IndexedDB stores guest history in the browser.`]]))}
      ${section('applications','Applications',cards([
        ['clipboard-list','Education','Teach remote sensing, geographic validation and AI interpretation.'],
        ['sprout','Agriculture','Explore broad cropland and grassland patterns for follow-up research.'],
        ['tree-pine','Environment','Inspect forest and surface-water patterns in selected imagery.'],
        ['building-2','Urban analysis','Explore residential, industrial and transport patterns at patch scale.'],
      ]))}
      ${section('limitations','System Limitations',`<ul class="about-limitations">
        <li><strong>Geographic generalization.</strong> The study covers selected Philippine sites. Accuracy can change in new regions, seasons, and imagery sources.</li>
        <li><strong>Satellite resolution.</strong> The 10 m RGB training imagery may miss small objects and fine boundaries.</li>
        <li><strong>Mixed land cover.</strong> A 64 × 64 source patch can contain several cover types while the model assigns one class.</li>
        <li><strong>Class imbalance.</strong> Rare classes and underrepresented landscapes may be less reliable.</li>
        <li><strong>Prediction confidence.</strong> High confidence can accompany an incorrect prediction. Test accuracy is measured separately on labeled data.</li>
      </ul>`)}
      ${section('credits','Development Team and References',`<div class="about-credit-grid">
        <div><h3>Project credits</h3><dl>
          <div><dt>Team members</dt><dd>${esc(credits.team.join(', ') || 'Team members to be added')}</dd></div>
          <div><dt>Instructor</dt><dd>${esc(credits.instructor || 'Instructor to be added')}</dd></div>
          <div><dt>Institution</dt><dd>${esc(credits.institution || 'Institution to be added')}</dd></div></dl></div>
        <div><h3>Dataset and research references</h3><ul>${references.map(([label,url]) => `<li><a href="${url}" target="_blank" rel="noopener">${label}</a></li>`).join('')}</ul></div>
      </div>`)}
    </div>`;
  };
})();
