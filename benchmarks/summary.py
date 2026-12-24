"""Export the timing distribution and allocation peaks from pytest-benchmark."""

import csv
import json
import sys
from pathlib import Path


def main() -> None:
    report = json.loads(Path(sys.argv[1]).read_text())
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        [
            "operation",
            "size",
            "field",
            "payload_bytes",
            "median_us",
            "iqr_us",
            "rounds",
            "iterations",
            "peak_bytes",
        ]
    )
    for entry in report["benchmarks"]:
        params = entry["params"]
        operation = params.get("operation", entry["name"].split("[")[0][5:])
        info = entry["extra_info"]
        stats = entry["stats"]
        writer.writerow(
            [
                operation,
                params["size"],
                params["kind"],
                info["payload_bytes"],
                round(stats["median"] * 1e6, 4),
                round(stats["iqr"] * 1e6, 4),
                stats["rounds"],
                stats["iterations"],
                info.get("peak_bytes", ""),
            ]
        )


if __name__ == "__main__":
    main()
