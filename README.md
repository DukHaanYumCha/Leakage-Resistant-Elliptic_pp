# Leakage_Resistant_Elliptic_pp
We revisit how the 55 Elliptic++ address-level features are computed and propose a leakage-resistant pipeline.

# Leakage-resistant Elliptic++ address features

Code and data for the paper "Revisiting Elliptic++: ".

Elliptic++ releases 55 features for 265,354 labelled Bitcoin addresses, with a positional train/test split and features that summarise each address over the whole collection window. This repository recomputes the 55 features from public ledger data with exact definitions, applies a temporal split at block 457,734 (the last block of Elliptic time step 34), and restricts the feature computation process of each training address to its transactions up to that block. It contains the notebooks that build the dataset from the raw sources and reproduce every table and figure in the paper, and the resulting leakage-resistant features.

## Repository layout

| Path | Content |
|---|---|
| `data/raw/` | raw datasets, downloaded by the user (see `data/raw/README.md`) |
| `data/processed/` | intermediate tables written by the notebooks |
| `notebooks/` | the pipeline, run in numerical order, saved with their outputs |
| `outputs/features/` | the leakage-resistant features |
| `outputs/figures/` | the figures of the paper in PDF |

## Data sources

| Source | Provides | Where |
|---|---|---|
| Elliptic++ | labelled addresses, time steps, released features | https://github.com/git-disl/EllipticPlusPlus |
| Deanonymisation map | Elliptic transaction identifier to transaction hash, for 202,804 of 203,769 transactions | https://www.kaggle.com/datasets/alexbenzik/deanonymized-995-pct-of-elliptic-transactions |
| Kondor 2020 release | full Bitcoin ledger up to February 2020 | Dryad, https://doi.org/10.5061/dryad.qz612jmcf |

`data/raw/README.md` lists the nine files needed and where to place them.

## Pipeline

| Notebook | Step | Main outputs |
|---|---|---|
| `00_convert.ipynb` | converts the Kondor files to Parquet | Kondor tables in `data/processed/` |
| `01_link.ipynb` | joins Elliptic++ addresses to the ledger, maps Elliptic transactions to the ledger, derives the block range of each time step, the cutoff block, and the temporal split | address map, Elliptic transactions, time-step blocks |
| `02_features.ipynb` | computes the 55 features from the per-transaction table, once over each address's full history (lifetime set) and once restricted at the cutoff (leakage-resistant set) | `outputs/features/` |
| `03_validate.ipynb` | checks the recovered lifetime features against the released ones | match rates, fee-share check, feature redundancy/linear-dependency |
| `04_evaluate.ipynb` | reproduces the Elliptic++ classifiers and measures the effect of the split and the features | reproduction, scaling check, sensitivity, leakage table, and illicit share in each period |
| `05_correlations_release.ipynb` | computes correlations and generates the heatmap | feature correlations, `outputs/figures/`, leakage-resistant features `outputs/features/` |

## Requirements

Python 3.11, with the packages in `environment.yml` (DuckDB, PyArrow, pandas, NumPy, scikit-learn, Matplotlib).

```bash
conda env create -f environment.yml
conda activate Leakage-Resistant-Elliptic_pp
```

Notebooks `00` to `02` process about 1.2 billion transaction inputs and 1.3 billion outputs. They were run on a node of the Dutch national supercomputer Snellius with 192 threads and 336 GB of memory, and take out 40 minutes to finish. The DuckDB settings (threads, memory limit, temporary directory) are set in the first cell of each notebook and can be lowered, at the cost of longer run times and more disk spill.

Notebooks `03` to `05` only read the files written by `02` and the wallet file in `data/raw/elliptic_pp/`, so they run on a standard machine once the features exist.

## Reproducing the paper

1. Download the raw data into `data/raw/` as described in `data/raw/README.md`.
2. Create the environment.
3. Run the notebooks in order, from `00_convert.ipynb` to `05_figures_tables.ipynb`.

Random forest results are averaged over ten fixed seeds, and every query that loads data sorts its rows, so reruns give the same numbers.

Every number reported in the paper is printed in the outputs of the notebooks, which are saved with the repository.

## The released features

`outputs/features/[...]` holds one row per labelled address matched to the ledger (265,352 addresses), with

- `address`, the Bitcoin address,
- `split`, `train` or `test`, by the address's first appearance,
- the 55 leakage-resistant features, named as in Elliptic++.

The exact definition of each feature is given in the appendix of the paper.

## Leakage-resistant features for your own addresses

`notebooks/leakage_resistant_features.py` computes the 55 address-level features for any list of Bitcoin addresses, using
only the transactions of each address up to a cap block. The feature definitions are those of notebook `02`.

It needs the ledger files written by notebook `00` in `data/processed/`. The notebooks `01` to `05` are not required,
except for the scope `elliptic`, which also needs the files of notebook `01`.

### Usage

Run from the repository root.

```bash
python notebooks/leakage_resistant_features.py \
    --addresses BitcoinHeistData.csv \
    --cutoff-block 457734 \
    --out BitcoinHeistData.parquet
```
As an example, one can download the address list of the BitcoinHeist ransomware dataset (BitcoinHeistData.csv) from the UCI repository (https://archive.ics.uci.edu/dataset/526) and pass it, or a subset of it, to the script as input. For a chosen cutoff block (457734), the script then returns the 55 leakage-resistant features of these addresses.

### Input

A CSV file with a column `address`.

| Column | Required | Meaning |
|---|---|---|
| `address` | yes | Bitcoin address |
| `cap_block` | no | Last block whose transactions may be used for this address |
| any other, for example `label` | no | Copied to the output unchanged |

Labels are not needed to compute the features.

### The cap

The cap is what makes the features leakage-resistant. The features of an address use no transaction after its cap.

- An address uses its own `cap_block` if the file gives one.
- Otherwise it uses `--cutoff-block`.
- With neither, all its transactions are used, which gives lifetime features.

For a temporal evaluation, set the cap of every training address to the last block of the training period, and the cap of
every test address to the block at which it is scored.

### Options

| Option | Default | Meaning |
|---|---|---|
| `--scope ledger` | default | Uses all transactions of the address in the ledger |
| `--scope elliptic` | | Uses only the transactions of the Elliptic dataset, as in the paper |
| `--first-block N` | none | Ignores transactions before block `N`, so the features describe the block range from `N` to the cap |
| `--transactions FILE` | none | CSV file with a column `tx_hash`. Only these transactions are used, for example those sampled by another dataset |
| `--step-length L` | 2016 | Blocks per time step for the scope `ledger` |
| `--data DIR` | `data/processed` | Folder with the ledger files |
| `--threads`, `--memory-limit` | all cores, no limit | DuckDB settings |

### Output

- The output file, `.parquet` or `.csv`, with one row per address. It holds `address`, `addrID`, `cap_block`, the
  copied input columns, and the 55 features.
- A second file with the suffix `_missing.csv`. It lists the addresses without features and the reason, either
  `not in the ledger` or `no transaction up to the cap`.

### Scopes and comparability

The released Elliptic++ features, and the leakage-resistant features of this repository, are computed from the
transactions of the Elliptic dataset only. The scope `elliptic` reproduces them. The scope `ledger` applies the same 55
definitions to all transactions of an address, so its values are not comparable with those of Elliptic++.

One feature depends on the definition of a time step. In the scope `elliptic`, `num_timesteps_appeared_in` counts the 49
Elliptic time steps. In the scope `ledger` it counts periods of `--step-length` blocks. The default of 2,016 blocks is
close to the distance between two Elliptic time steps.

The ledger ends in early 2020. The script prints its last block. Addresses and transactions after it are not covered.


## Licence

The code is released under the MIT licence (`LICENSE`). The recomputed features are released under CC BY 4.0. The ledger data come from the Kondor release, published under CC0 on Dryad. The licit and illicit labels belong to Elliptic++ and are not redistributed here.

## Citation

Revisiting Elliptic++ for Bitcoin Forensics: Feature Reconstruction and Leakage-Resistant Evaluation.
