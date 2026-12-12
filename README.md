# Forecast Accuracy in Kalshi's 2026 Congressional Markets

STAT 139 final project, Fall 2026. Kiran Bishop, Charlie Scheuermann, Christian Armaly.

Were Kalshi's prices for the 2026 U.S. House and Senate races calibrated probabilities, and which characteristics
of a race or its market are associated with larger forecast errors? One row per race (457: 423 House, 34 Senate),
joined to the race's Kalshi market, election result, FEC fundraising, and 2024 presidential margin.

## Layout

```
data_pull.py          pulls the raw Kalshi and Wikipedia files (Python; no API key needed)
build_dataset.R       reads data/raw/ and writes data/clean/      <- all cleaning and joining happens here
analysis.Rmd          every analysis in the paper, in paper order
data/raw/kalshi/      Kalshi events, contracts, daily and hourly price candles   (pulled Dec 8, 2026)
data/raw/fec/         FEC candidate summary (weball26.txt) and Schedule E export (downloaded Nov 14, 2026)
data/raw/results/     Wikipedia results tables, one labeled long file          (pulled Dec 8, 2026)
data/raw/pres2024/    2024 presidential results by 2026 district (The Downballot) and by state
data/clean/races.csv  the dataset (the build also writes results_candidates.csv and dropped_rows.csv)
eda/                  the EDA milestone as submitted
paper/                the paper
```

## Reproducing

**The dataset.** Clone the repository and, from its root, run

```
Rscript build_dataset.R        # needs dplyr, readr, stringr, tidyr, purrr, lubridate
```

It reads the committed raw files and writes `data/clean/races.csv`. The raw files are the frozen December 8 pull;
`build_dataset.R` is the only place cleaning happens, so the dataset is fully determined by them.

**The analysis.** Knit `analysis.Rmd` from the repository root (seed 139 for every bootstrap and cross-validation step).
It needs `ggplot2`, `gridExtra`, `sandwich`, `lmtest`, `car`, `MASS`, `lme4`, and `knitr`.

**The raw pull.** `python data_pull.py` re-pulls Kalshi and Wikipedia (`pip install requests pandas beautifulsoup4 lxml`).
The FEC files and the 2024 presidential files are manual downloads from the links below. A fresh pull will not match
the committed files: Wikipedia has posted more results, the FEC has newer reports, and Kalshi has settled more markets
since the freeze.

## The dataset: `data/clean/races.csv`

For each race the **favorite** is the contract with the highest price at 6:00 pm ET on Election Day, the last full
hour before any polls closed. The response is `forecast_error = (prob_final - favorite_won)^2`, the Brier score of
one race. Main columns:

- outcomes: `favorite_won`, `forecast_error` (and `_30d`, `_7d`, `_1d`), `vote_margin` (favorite's two-party margin)
- market: `prob_final`, `prob_30d/7d/1d`, `market_uncertainty`, `price_vol_30d`, `contract_volume_race`, `open_contract_race`
- race: `chamber`, `state`, `district`, `incumbency_status`, `fundraising_log_ratio`, `pres_margin_2024`

Coverage: 455 of 457 markets settled (the two Louisiana runoffs were open at the freeze); `fundraising_log_ratio` for 408
races (45 opponents never filed with the FEC); `vote_margin` for 381 (Wikipedia had not posted the rest). Every column is
defined in the paper's codebook appendix; every dropped or partly matched race is listed with its reason in `data/clean/dropped_rows.csv` after a build.

## Sources

- Kalshi public trade API, `https://api.elections.kalshi.com/trade-api/v2`. Prices are dollars on a 0-1 contract,
  volume is in contracts. No Alabama Senate market existed; the event `SENATELA-26` is actually Kentucky.
- FEC bulk candidate summary, 2025-26 cycle: `https://www.fec.gov/files/bulk-downloads/2026/weball26.zip`
  (column definitions: `https://www.fec.gov/campaign-finance-data/all-candidates-file-description/`).
  Independent expenditures: Schedule E export from `https://www.fec.gov/data/independent-expenditures/`
  (two-year period 2026, House + Senate).
- Election results: each state's Wikipedia page for its 2026 House and Senate elections.
- 2024 presidential results by congressional district on the 2026 lines: The Downballot
  (`https://www.the-downballot.com/p/the-downballots-calculations-of-presidential`); statewide results for Senate races.

We used Claude (Anthropic) to help write the data pull and build scripts and to check code and interpretation.
The models, tests, and writing are our own.
