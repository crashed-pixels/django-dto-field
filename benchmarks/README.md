# Django field benchmarks

`make benchmark` compares Django's `JSONField` and `BinaryField` with
`DTOField` and `DTOBinaryField` on in-memory SQLite. Each case checks that
the prepared value and the database round trip preserve the same data.
The payloads are a single item, an order with 10 items and an order with
200 items.

## What the benchmarks measure

| Operation | Timed work |
| --- | --- |
| `construct` | Create a model instance, including assignment validation for DTO fields. |
| `full_clean` | Validate a fresh, unsaved model. |
| `serialize` | Prepare one field value for a write without executing SQL. |
| `deserialize` | Convert one SQLite value back to Python without executing SQL. |
| `save` | Insert one prebuilt model. |
| `bulk_create` | Insert 1,000 prebuilt models. |
| `load` | Fetch 1,000 rows and construct model instances from a fresh queryset. |
| `loaded_dataclass` | Validate or update a loaded row, or fetch one row by primary key. See [single-row comparison](#single-row-comparison). |

Fixture setup and cleanup are outside the timer. Conversion cases also
measure peak Python allocations separately with `tracemalloc`.
`BinaryField` takes pre-encoded JSON bytes and returns bytes, so its times
exclude application-level JSON encoding and decoding. DTO fields take and
return dictionaries or dataclasses. Strict mode also checks for unknown
dataclass fields.

## Example results

Median times for an order with 10 items on an Apple M5 with Python 3.14.6,
Django 6.1.1, msgspec 0.22.0 and SQLite 3.53.3. Batch times cover all 1,000
rows. These examples illustrate the output; timings vary by machine.

| Field | Construct (µs) | `full_clean` (µs) | Serialize (µs) | Deserialize (µs) | Save (µs) | Bulk create (ms) | Load (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `JSONField` | 2.7 | 11.8 | 7.5 | 4.6 | 62.4 | 11.6 | 7.3 |
| `DTOField` (dict) | 16.2 | 33.9 | 21.2 | 17.7 | 83.1 | 26.1 | 34.8 |
| `DTOField` (dataclass) | 21.5 | 44.5 | 26.6 | 10.6 | 89.5 | 31.1 | 33.1 |
| `DTOField` (strict dataclass) | 32.6 | 66.1 | 37.4 | 21.6 | 103.0 | 42.2 | 55.7 |
| `BinaryField` | 2.7 | 5.1 | 1.7 | 0.1 | 52.9 | 5.8 | 2.1 |
| `DTOBinaryField` (dict) | 16.3 | 34.5 | 16.0 | 6.8 | 74.5 | 20.7 | 23.8 |
| `DTOBinaryField` (dataclass) | 21.5 | 44.9 | 21.1 | 7.7 | 79.2 | 25.9 | 29.5 |

## Single-row comparison

For [#76](https://github.com/crashed-pixels/django-dto-field/issues/76),
each model has one DTO field containing an order with 10 or 200 items.
`full_clean()` and `save()` operate on an existing row loaded before timing.
The update writes an unchanged payload.
Each `get(pk=...)` runs a fresh query and constructs a model instance.

Adapter calls per field were identical across sizes and storage types.
Each pair shows `from_data` / `to_data` calls. The benchmark counts them
in a separate, untimed operation and exports them in `extra_info`.

| Operation | Before #105 (`f91a17e`) | After #105 (`8a46480`) | Baseline (`11f235d`) |
| --- | ---: | ---: | ---: |
| `full_clean()` | 6 / 6 | 2 / 2 | 2 / 2 |
| `save()` | 2 / 2 | 1 / 1 | 1 / 1 |
| `get()` | 2 / 1 | 2 / 1 | 2 / 1 |

The field now shares a validated mapping during standard cleaning and
validates each DTO once per write. Django assigns the cleaned value back to
the instance and assigns reconstructed DTOs during loading. With assignment
validation enabled, both assignments trigger another validation. A field
validator with access to the instance can mutate its DTO during cleaning.
On reads, a `pre_init` receiver can change the reconstructed DTO before
the constructor assigns it. The assignment check catches both mutations.

Median (interquartile range) in microseconds over 101 rounds after five
warmups, with Python 3.14.6, Django 6.1.1, msgspec 0.22.0 and SQLite 3.53.3:

| Operation | Items | Storage | Before #105 | After #105 | Baseline |
| --- | ---: | --- | ---: | ---: | ---: |
| `full_clean()` | 10 | JSON | 108.7 (2.5) | 27.5 (1.1) | 28.8 (1.1) |
| `full_clean()` | 10 | Binary | 110.4 (2.6) | 28.0 (1.0) | 28.4 (1.2) |
| `full_clean()` | 200 | JSON | 1739.5 (16.7) | 276.3 (7.2) | 275.7 (3.1) |
| `full_clean()` | 200 | Binary | 1745.7 (19.3) | 279.5 (3.9) | 282.1 (2.9) |
| `save()` | 10 | JSON | 88.1 (2.7) | 65.0 (3.1) | 66.3 (2.7) |
| `save()` | 10 | Binary | 84.2 (3.5) | 60.6 (2.7) | 60.2 (3.2) |
| `save()` | 200 | JSON | 683.3 (7.6) | 239.0 (3.4) | 244.1 (4.7) |
| `save()` | 200 | Binary | 675.6 (113.1) | 191.1 (4.3) | 194.1 (4.9) |
| `get()` | 10 | JSON | 85.7 (3.5) | 75.5 (3.3) | 76.5 (2.4) |
| `get()` | 10 | Binary | 84.5 (4.7) | 73.9 (2.6) | 74.9 (2.6) |
| `get()` | 200 | JSON | 472.9 (9.9) | 280.1 (3.6) | 279.4 (4.7) |
| `get()` | 200 | Binary | 450.8 (12.9) | 253.2 (4.7) | 255.5 (5.2) |

The first two revisions isolate [#105](https://github.com/crashed-pixels/django-dto-field/pull/105).
The third includes later changes such as validation of mapping keys.
To compare revisions, keep the benchmark code and Python environment fixed
and change only the library under test:

```bash
results=$(mktemp -d)
for rev in f91a17e 8a46480 11f235d; do
    git archive --prefix="$rev/" "$rev" src | tar -x -C "$results"
    DTO_TEST_DB=sqlite uv run pytest -n 0 --no-cov benchmarks -k loaded_dataclass \
        -o "pythonpath=$results/$rev/src tests/e2e" \
        --benchmark-disable-gc --benchmark-json="$results/$rev.json"
done
```

### Repeated dataclasses

The key collision check now recognizes repeated dataclass types from
the field names collected during the same dump. For an order containing
200 items, this reduces `is_dataclass()` calls in the check from 201 to
two (one order type and one item type). Each item's values are still
checked. The adapter call counts above remain unchanged.

The table compares `2405dcd` with the optimized code using the same
single-row benchmark and environment as above. Times are the median of
three run medians in microseconds, alternating which revision ran first.
Small differences can fall within normal run-to-run variation.

| Operation | Items | JSON before | JSON after | Binary before | Binary after |
| --- | ---: | ---: | ---: | ---: | ---: |
| `full_clean()` | 10 | 28.0 | 26.8 | 28.2 | 26.8 |
| `full_clean()` | 200 | 276.1 | 250.2 | 280.4 | 254.7 |
| `save()` | 10 | 65.5 | 64.0 | 60.4 | 59.5 |
| `save()` | 200 | 240.9 | 227.5 | 191.9 | 179.1 |
| `get()` | 10 | 76.0 | 75.7 | 73.8 | 72.9 |
| `get()` | 200 | 280.6 | 263.9 | 259.0 | 240.7 |
