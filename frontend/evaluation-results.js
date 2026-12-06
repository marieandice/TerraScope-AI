(() => {
  'use strict';

  // Bundled held-out EuroSAT metrics keep model comparison available in file preview mode.
  window.TERRASCOPE_EVALUATION_RESULTS = {
    default_model: 'validation_ensemble',
    models: [
      {id: 'validation_ensemble', name: 'Validation-selected ensemble', accuracy: 0.991358024691358, precision: 0.9910044992255284, recall: 0.9911777777777777, f1: 0.9910786742764375, test_images: 4050, source: 'Experiment 3', source_file: 'experiment3_test_results.csv'},
      {id: 'convnext_tiny', name: 'ConvNeXt-Tiny', accuracy: 0.9901234567901235, precision: 0.989967341562213, recall: 0.9895555555555555, f1: 0.9897473153509466, test_images: 4050, source: 'Experiment 3', source_file: 'experiment3_test_results.csv'},
      {id: 'efficientnet_b2', name: 'EfficientNet-B2', accuracy: 0.9883950617283951, precision: 0.9881453240756741, recall: 0.9879111111111111, f1: 0.9880240670990854, test_images: 4050, source: 'Experiment 3', source_file: 'experiment3_test_results.csv'},
      {id: 'efficientnet_b3', name: 'EfficientNet-B3', accuracy: 0.9859259259259259, precision: 0.9853185061988192, recall: 0.9856666666666666, f1: 0.98546632396091, test_images: 4050, source: 'Experiment 3', source_file: 'experiment3_test_results.csv'},
      {id: 'resnet50', name: 'ResNet-50', accuracy: 0.971604938271605, precision: 0.9709438036237195, recall: 0.9716, f1: 0.9709259550240589, test_images: 4050, source: 'Earlier experiments', source_file: 'model_comparison.csv'},
      {id: 'vit_b_16', name: 'ViT-B/16', accuracy: 0.9644444444444444, precision: 0.9632828740640609, recall: 0.9635555555555555, f1: 0.9633482646601058, test_images: 4050, source: 'Earlier experiments', source_file: 'model_comparison.csv'},
      {id: 'resnet18', name: 'ResNet-18', accuracy: 0.9437037037037037, precision: 0.9460848852926057, recall: 0.9412444444444444, f1: 0.9421602046850385, test_images: 4050, source: 'Earlier experiments', source_file: 'model_comparison.csv'},
      {id: 'baseline_cnn', name: 'Baseline CNN', accuracy: 0.7358024691358025, precision: 0.7398187311912716, recall: 0.7315111111111111, f1: 0.7131759061934194, test_images: 4050, source: 'Earlier experiments', source_file: 'model_comparison.csv'},
    ],
  };
})();
