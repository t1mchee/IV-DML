# Phase 1 — data ingestion: status and open items

Eight ingest modules implemented per the brief. Each exposes
`download() / clean() / validate() / run()`, writes a manifest.json under
`data/raw/<module>/`, and a parquet under `data/interim/<module>.parquet`.
`make data` runs the lot.

## Inventory after one clean run

| Module | Rows | Coverage | Source | Status |
|---|---|---|---|---|
| `quarter_ends` | 84 | 2010-2030 | (computed) | OK |
| `treasurydirect` | 198 | 2010-01 → 2026-04 | fiscaldata.treasury.gov | OK |
| `fred` (VIX only) | 4,260 | 2010-01-04 → present | fredgraph.csv | OK |
| `fomc` | 146 | 2010-2027 (8/yr) | federalreserve.gov scrape | OK |
| `macro_releases` | 476 | 2010-2026 | (pattern generator) | **placeholder** |
| `nyfed_fr2004` | 682 | 2013-04-03 → present, weekly | NY Fed markets API | OK (history gap) |
| `cme_ty_ticks` | — | — | CME DataMine | **stub** (creds required) |
| `cme_ff_futures` | — | — | CME DataMine | **stub** (no free source) |

## Things you should look at before Phase 2

### Decisions I made without asking

1. **TreasuryDirect endpoint swap.** PROJECT.md cited
   `treasurydirect.gov/TA_WS/securities/announced|auctioned`. That endpoint
   caps at 250 records (~5y). I used `api.fiscaldata.treasury.gov` instead,
   which has full history and a cleaner snake_case schema. Same authoritative
   source (US Treasury), different surface.
2. **TIPS exclusion.** Filtered the auction pull to
   `inflation_index_security:eq:No`. Without this, TIPS show up with
   `original_security_term=10-Year` and contaminate `high_yield_pct` with
   negative real yields (caught by the validator on first run). The brief is
   about nominal 10y, so this is the right call — flagging it because it's a
   silent filter.
3. **fomc parser tolerates two cross-month forms.** Historical pages use
   `<h5>July 31-August 1 Meeting - 2012</h5>`; modern pages sometimes use
   `<strong>Jan/Feb</strong>` + date `31-1`. Both normalize to a slash-joined
   month token internally. Notation votes (inter-meeting policy actions, no
   statement) are skipped.

### Surfaced gaps that need a call from you

1. **MOVE index is not on FRED freely.** It's a proprietary ICE BofAML
   product. Options for Phase 2:
   - License a feed (Bloomberg / ICE Data Services).
   - Compute a DIY rates-vol proxy from realized vol of TY itself, or from
     option-implied vol on TY options (CME has free settlement data on TY
     options weeklies, paid on the rest).
   - Drop MOVE entirely and use VIX as the only vol regressor (weak — VIX is
     equity-vol; the rates-vol regime can decouple).
   The brief uses MOVE specifically. I recommend the DIY proxy unless you
   have feed access. Let me know which way to go.

2. **FOMC statement release timestamps unverified.** Every row has
   `release_time_et=14:00` and `release_time_verified=False`. Pre-2013
   meetings released ~12:30 ET, and individual meetings have moved. Phase 4
   needs the exact release moment to define the 30-min surprise window. We
   need a verified timestamp source (per-meeting press-release scrape, or a
   curated list). I have not done this — surfacing for your decision on how
   to source it.

3. **Macro releases module is a placeholder generator, not a verified
   calendar.** It emits "first Friday of month" for NFP, "13th of month" for
   CPI, "last business day of {Jan,Apr,Jul,Oct}" for GDP-advance. Real
   release dates deviate (NFP holiday shifts; CPI day-of-month varies by
   month). All rows have `release_time_verified=False`. This is fine for
   stubbing the schema, but cannot be used to define event windows. Same
   sourcing question as FOMC timestamps — Bloomberg ECO / ALFRED real-time
   release calendar / per-page scrape.

4. **CME ZN tick data: still no source.** Module has the documented schema
   and a working `validate()` against fixtures, but `download()` and
   `clean()` raise `NotImplementedError`. The whole study spine is gated on
   this. **Do you have a CME DataMine account, or an alternative
   tick source (vendor feed, broker API, exchange-direct)?** Without it,
   Phase 2-4 cannot proceed.

5. **CME ZQ Fed Funds futures daily settles: no free source.** Same stub
   pattern. Needed for the FOMC surprise instrument in Phase 2. If you
   don't have DataMine for ticks, you may have access to vendor settles
   separately — those would unblock the FOMC instrument even without ticks.

6. **NY Fed FR 2004 starts 2013-04-03, not 2010.** The current API doesn't
   expose the older form. Pre-2013 dealer positions (the financial crisis
   recovery years) are missing. Could be sourced from FRBNY archives or by
   request; flagging because it shrinks the FR-2004-as-control sample.

7. **Quarter-end calendar is weekday-only.** Doesn't adjust for SIFMA
   recommended-close dates (Good Friday on a quarter-end would still be
   flagged). Sufficient for the indicator feature; if you want true
   trade-settlement quarter-ends, this needs the SIFMA holiday list.

### Bonus from the reference repo I did NOT add

CFTC Traders in Financial Futures (TFF) data is freely available via Socrata
at `publicreporting.cftc.gov/resource/gpe5-46if.json`. The
`t1mchee/backtest_suite` repo confirmed the schema and contract codes (10y
T-Note = `043602`). This isn't in PROJECT.md, but TFF positioning is a
plausibly useful control or instrument candidate for the IV-DML stage.
**Want me to add a `cftc_tff` module before Phase 2, or skip?**

## Repro

```sh
make data            # runs all 8 modules; live downloads, ~10s
make data-cached     # re-clean from data/raw/ without network
make test            # unit tests against fixtures (no network)
```

Each module's `data/raw/<name>/manifest.json` records source URL, download
timestamp, file SHA256s, row count, and module-specific notes.
