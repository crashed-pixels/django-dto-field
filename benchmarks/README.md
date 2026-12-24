# Field benchmarks (#80)

Run `uv sync --locked` and `make benchmark` from the repository root on an
idle machine. The command writes `benchmark.json` (pytest-benchmark samples
and machine metadata) and `benchmark.csv` (summary). Compare rows by
`operation,size,field` with [baseline.csv](baseline.csv). Lower medians are
better. IQR is the difference between the 75th and 25th percentiles within
one run. Repeat runs on the same machine before interpreting small changes.
There are no timing gates.

For a quick correctness check use
`DTO_TEST_DB=sqlite uv run pytest -n 0 --no-cov benchmarks --benchmark-disable`.
The suite runs separately from `make test`.

## What is measured

Each model has a primary key and one payload column. Small is a single
item, medium is an order with 10 items, large has 200 items. Each case
checks the prepared JSON and a database round trip before timing.

`json` receives a dict; `binary` receives pre-encoded compact UTF-8 JSON
bytes and returns bytes. The `_dict` and `_dataclass` variants use
`DTOField` or `DTOBinaryField` with the indicated Python input and result
type, default adapter and assignment validation enabled. Native binary
numbers exclude application encoding, decoding and validation.
`payload_bytes` measures the SQLite parameter, including JSON whitespace.

* `construct` creates a model. `full_clean` uses a fresh unsaved model.
* `serialize` calls `get_db_prep_save`; `deserialize` calls `from_db_value`
  on SQLite text or bytes. Native BinaryField has no read converter, so
  its isolated measurement uses `to_python(bytes)` as a pass-through.
  These four operations execute no SQL inside the timer.
* `save` inserts one fresh object. `bulk_create` inserts 1,000 fresh
  objects. Construction and table cleanup happen outside the timer.
* `load` evaluates a fresh queryset over 1,000 preloaded rows, including
  model construction. Times for both batch operations cover the entire batch.
  All SQL runs inside pytest-django's test transaction without a durable commit.

The CSV reports microseconds per operation. Each round averages `iterations`
calls. Cyclic GC is disabled during timing; coverage and xdist are off.
`peak_bytes` is a separate single-call tracemalloc peak after conversion
timing. It excludes input creation and may miss native allocations.

## Baseline environment

Library 1.1.0 at `f91a17e`, Apple M5, macOS 26.7.3 arm64, CPython 3.14.6,
Django 6.1.1, msgspec 0.22.0, pytest 9.1.1, pytest-django 4.14.0,
pytest-benchmark 5.3.0. SQLite 3.53.3 in memory with Django's test defaults.
Server latency, disk I/O and other database drivers can change the ratios.

In a separate cProfile run on the medium order, each DTO variant called
`DTOConverter.to_data` once on construction, six times during `full_clean`
and twice during `get_db_prep_save`. Each call also ran `from_data` to
validate the mapping. These counts describe the baseline and can change
as long as validation semantics are preserved.
