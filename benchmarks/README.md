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
