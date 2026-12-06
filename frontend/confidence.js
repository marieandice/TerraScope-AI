(() => {
  const levels = [
    {minimum: .90, label: 'Very High', range: '90–100%', color: '#70f5b2'},
    {minimum: .80, label: 'High', range: '80% to <90%', color: '#60d9ef'},
    {minimum: .70, label: 'Moderate', range: '70% to <80%', color: '#f5dc81'},
    {minimum: .50, label: 'Low', range: '50% to <70%', color: '#fca869'},
    {minimum: 0, label: 'Very Low', range: 'Below 50%', color: '#fa7b99'},
  ];
  const statuses = {
    available: 'Calibration Available',
    not_recommended: 'Calibration Not Recommended',
    insufficient_validation_data: 'Insufficient Validation Data',
  };

  function level(score) {
    return Number.isFinite(score) && score <= 1 ? levels.find(item => score >= item.minimum) : undefined;
  }

  function score(prediction) {
    return prediction?.original_confidence ?? prediction?.confidence;
  }

  function distribution(patches) {
    const counts = new Map(levels.map(category => [category, 0]));
    let total = 0;
    for (const patch of patches) {
      const category = level(score(patch));
      if (!category) continue;
      counts.set(category, counts.get(category) + 1);
      total += 1;
    }
    if (!total) return [];
    return levels.map(category => ({...category, count: counts.get(category), fraction: counts.get(category) / total}));
  }

  const status = value => statuses[value?.status] || 'Original Confidence';
  const explanation = 'Confidence describes the model’s certainty about its prediction. Checking correctness requires verified labels.';
  const levelExplanation = 'The confidence levels are descriptive display categories. Use verified labels to assess prediction correctness.';

  window.terraConfidence = {levels, level, score, distribution, status, explanation, levelExplanation};
})();
