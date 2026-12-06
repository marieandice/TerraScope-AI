# Research files

## Reproduce the documented workflow

- **EuroSAT benchmark** — `notebooks/terrascope-ai-eurosat.ipynb`, `notebooks/terrascope-ai-kaggle-experiment-3.ipynb`, and the named comparison notebooks. The [EuroSAT dataset](https://zenodo.org/records/7711810) supplies RGB images. The source project used a Kaggle copy. The split manifest and overlap audit are under [results](../results).
- **Frozen Philippine run** — `notebooks/TerraScope_PH_5037_8Class_70-15-15_Kaggle.ipynb`. Attach the matching reviewed archive named `TerraScope_8_Class_Kaggle.zip` and original EuroSAT checkpoint as notebook inputs. Use the frozen recipe and audit files to reproduce the reported membership. The figures show the [workflow](../docs/figures/06_Dataset_preparation_workflow.png) and [class distributions](../docs/figures/07_Philippine_split_distribution.png).
- **Collection and preprocessing** — the supported collector lives in `backend/sentinel.py`, `backend/studio_geo.py` and `backend/studio_jobs.py`. `collection/` includes historical notebook cells and needs the context of the accompanying notebooks. `preparation/` contains the prior archive and workbook preparation scripts. Read script arguments and use disposable output directories.
- **Evaluation** — `python -m tools.verify_release_evaluation PATH_TO_RESULTS_ZIP` checks the frozen archive and recomputes aggregate metrics from its saved predictions. Add `--dataset-zip PATH_TO_INPUT_ZIP` to rerun inference. Generate logits via `tools.collect_eurosat_logits` or `tools.collect_philippine_logits` with their corresponding archives. Exact invocation options are available through `--help`.
- **Earlier research** — the other notebooks represent exploratory runs. They can use different data, mappings, dependencies or holdout definitions. Use the release manifest for the current deployment.

Notebook code and explanatory markdown are included. Saved notebook outputs and private runtime data were omitted. The full Philippine training images and raw run archives may be shared separately with authorized recipients.
