# Cost ML forecast comparison

The Cost Agent ML Forecast page retains the existing Holt-Winters/linear calculation and adds two comparison engines:

- Local gradient boosting: scikit-learn point and quantile regressors using calendar features and past-only lag/rolling features. This is labelled local and is not Snowflake ML.
- Native Snowflake GBM: `SNOWFLAKE.ML.FORECAST` with `CONFIG_OBJECT.method='fast'`. This explicitly selects Snowflake's GBM algorithm rather than the default ensemble.

Account, top 25 service and top 25 tenant series use the same filtered daily credits from PostgreSQL. Forecasts cover at least 90 future days and the collection year end. Month/year projections include collected actuals once; next 30 days includes only future values. Monetary estimates use the account's configured credit price and currency. Partial calendar actuals are flagged. Missing dates within a series are zero-filled and counted, not silently treated as observed dates. Training uses at most 400 collected days, independently of the page's observation window.

ASTRO requires 60 observed daily dates before offering native training. This is an application history-quality policy, not Snowflake's documented minimum. Local GBM also requires sufficient calendar history. Insufficient histories show an explicit unavailable result.

## Native setup and execution

Select the ML execution account, an existing scratch database and schema, enable native Snowflake GBM, then click Refresh. This can incur warehouse compute charges. Reference-account daily aggregates can be sent to that explicitly selected execution account. The top LLM account continues to govern AI_COMPLETE; it does not silently authorize native ML execution.

The Snowflake role needs USAGE on the warehouse, database and schema, plus CREATE TABLE and CREATE SNOWFLAKE.ML.FORECAST in the scratch schema. Standard unquoted database/schema identifiers are accepted. Each run creates UUID-named input/model objects; cleanup targets only those names. Failed cleanup names are retained in provenance. General collection SQL remains read-only.

Official references: [CREATE FORECAST](https://docs.snowflake.com/en/sql-reference/classes/forecast/commands/create-forecast), [FORECAST](https://docs.snowflake.com/en/sql-reference/classes/forecast/methods/forecast), [DROP FORECAST](https://docs.snowflake.com/en/sql-reference/classes/forecast/commands/drop-forecast).

## Persistence and reuse

GET requests only read saved PostgreSQL results. Explicit refresh runs a background job. Each successful model result is saved in `cost_forecast_cache`; assembled comparisons in `cost_forecast_views`; progress in `cost_forecast_jobs`. Cache identity includes method version, engine, series identity, dated history, horizon and interval settings. Execution account and currency conversion do not invalidate identical predictions. Original native execution provenance is retained. Only changed or uncached series require a new fit; native models are immutable, so changed-series training is a new model rather than an in-place incremental update.

Existing native results remain cached after a later failure. An older snapshot is presented separately when current native output is unavailable. Local calculations remain usable if native training fails. No LLM call is needed for these forecasts.

The chart shows daily 90% bounds. Summed daily GBM/native bounds are planning envelopes, not calibrated 90% intervals for the whole month or year. Existing Holt-Winters aggregate simulation intervals are retained. The comparison and forecast points support CSV export. Orange anomaly bars use the existing local robust-z detector; they are not labelled native Snowflake anomaly detection.
