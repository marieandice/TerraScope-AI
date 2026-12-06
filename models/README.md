# Trained model checkpoints

This directory contains the eight checkpoints declared in [backend/config.py](../backend/config.py), including the Philippine default and original EuroSAT ConvNeXt-Tiny. The validation-selected ensemble combines two existing models. It uses no separate weights.

Git stores LFS pointers for these files. Use `git lfs pull` after cloning to hydrate the files. [SHA256SUMS.txt](SHA256SUMS.txt) records expected digests. The [Philippine release record](../results/philippines/release.json) links the deployed checkpoint and evaluation. Load weights from trusted project copies.
