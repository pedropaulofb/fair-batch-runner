"""Consolidate existing native F-UJI JSON results into one CSV file."""

import argparse
import csv
import json
import sys
from decimal import Decimal
from pathlib import Path


PROVENANCE_COLUMNS = (
    "source_file",
    "object_identifier",
    "normalized_object_identifier",
    "resolved_url",
    "test_id",
    "start_timestamp",
    "end_timestamp",
    "metric_specification",
    "metric_version",
    "software_version",
    "total_metrics",
    "use_datacite",
    "request_metric_version",
)
SUMMARY_CATEGORIES = ("score_earned", "score_total", "score_percent", "status_total", "status_passed", "maturity")
RESULT_FIELDS = ("name", "score_earned", "score_total", "status", "maturity")


def optional_object(record, key, location):
    value = record.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{location} must be an object")
    return value


def cell(value, location):
    if value is None or isinstance(value, (str, bool, int, Decimal)):
        return value
    raise ValueError(f"{location} must contain a scalar value")


def invalid_json_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def assessment_row(path, source_file):
    with path.open(encoding="utf-8-sig") as source:
        assessment = json.load(source, parse_float=Decimal, parse_constant=invalid_json_constant)
    if not isinstance(assessment, dict):
        raise ValueError("expected a F-UJI assessment object")

    request = optional_object(assessment, "request", "request")
    summary = optional_object(assessment, "summary", "summary")
    metrics = assessment.get("results", [])
    if not isinstance(metrics, list):
        raise ValueError("results must be an array of metric objects")

    row = {name: cell(assessment.get(name), name) for name in PROVENANCE_COLUMNS}
    row["source_file"] = source_file
    for name in ("object_identifier", "normalized_object_identifier", "use_datacite"):
        row[name] = cell(request.get(name), f"request.{name}")
    row["request_metric_version"] = cell(request.get("metric_version"), "request.metric_version")

    for category in SUMMARY_CATEGORIES:
        values = optional_object(summary, category, f"summary.{category}")
        for identifier, value in values.items():
            if not identifier.strip():
                raise ValueError(f"summary.{category} has an empty identifier")
            column = f"summary.{identifier}.{category}"
            row[column] = cell(value, column)

    for metric in metrics:
        if not isinstance(metric, dict):
            raise ValueError("results must contain only metric objects")
        identifier = metric.get("metric_identifier")
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("a metric has no valid metric_identifier")
        add_result(row, f"metric.{identifier}", metric)
        tests = optional_object(metric, "metric_tests", f"metric.{identifier}.metric_tests")
        for test_id, test in tests.items():
            if not test_id.strip() or not isinstance(test, dict):
                raise ValueError(f"metric.{identifier}.metric_tests must map test identifiers to objects")
            add_result(row, f"test.{test_id}", test, test=True)

    if len(row) == len(PROVENANCE_COLUMNS):
        raise ValueError("assessment has no supported summary values or metric results")
    return row


def add_result(row, prefix, result, *, test=False):
    if f"{prefix}.name" in row:
        raise ValueError(f"duplicate result identifier {prefix}")
    if test:
        name, score_key, status, maturity = (
            "metric_test_name", "metric_test_score", "metric_test_status", "metric_test_maturity"
        )
    else:
        name, score_key, status, maturity = "metric_name", "score", "test_status", "maturity"
    score = optional_object(result, score_key, f"{prefix}.{score_key}")
    values = (result.get(name), score.get("earned"), score.get("total"), result.get(status), result.get(maturity))
    for field, value in zip(RESULT_FIELDS, values):
        column = f"{prefix}.{field}"
        row[column] = cell(value, column)


def warn_about_versions(rows):
    for label, field in (
        ("software versions", "software_version"),
        ("metric specification identifiers", "metric_specification"),
        ("metric specification versions", "metric_version"),
    ):
        known = sorted({str(row[field]) for row in rows if row[field] not in (None, "")})
        if len(known) > 1:
            print(
                f"Warning: multiple {label}: {', '.join(known)}. Review comparability before combining results.",
                file=sys.stderr,
            )


def export_assessments(source, output):
    if not source.is_dir():
        raise OSError(f"input is not a directory: {source}")
    paths = sorted(
        (item for item in source.rglob("fuji.json", case_sensitive=True) if item.is_file()),
        key=lambda item: item.relative_to(source).as_posix(),
    )
    if not paths:
        raise OSError(f"no fuji.json assessment files found in {source}")

    rows = []
    for path in paths:
        source_file = path.relative_to(source).as_posix()
        try:
            rows.append(assessment_row(path, source_file))
        except (OSError, ValueError, RecursionError) as exc:
            print(f"Could not export {source_file!r}: {exc}", file=sys.stderr)
    if rows:
        warn_about_versions(rows)
        fields = set().union(*(row.keys() for row in rows))
        columns = (*PROVENANCE_COLUMNS, *sorted(fields.difference(PROVENANCE_COLUMNS)))
        with output.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        print(f"Exported {len(rows)}/{len(paths)} F-UJI assessments to {output}.")
    else:
        print(f"Could not export any of the {len(paths)} F-UJI assessment files.", file=sys.stderr)
    return 0 if len(rows) == len(paths) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="directory to search recursively for fuji.json")
    parser.add_argument("--output", type=Path, required=True, help="new UTF-8 CSV file to create")
    args = parser.parse_args(argv)
    try:
        return export_assessments(args.input, args.output)
    except FileExistsError:
        print(f"CSV export could not run: output file already exists: {args.output}", file=sys.stderr)
    except OSError as exc:
        print(f"CSV export could not run: {exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
