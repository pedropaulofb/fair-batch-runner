import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import export_fuji_csv as exporter


def metric(identifier, name, earned, tests):
    return {
        "id": 1,
        "metric_identifier": identifier,
        "metric_name": name,
        "score": {"earned": earned, "total": 2},
        "test_status": "pass" if earned else "fail",
        "maturity": 1 if earned else 0,
        "metric_tests": tests,
        "output": {"evidence": ["test evidence stays in JSON"]},
        "test_debug": ["debug stays in JSON"],
    }


def metric_test(name, earned):
    return {
        "metric_test_name": name,
        "metric_test_score": {"earned": earned, "total": 1},
        "metric_test_status": "pass" if earned else "fail",
        "metric_test_maturity": 1 if earned else 0,
        "metric_test_requirements": [{"evidence": "test requirements stay in JSON"}],
    }


def sample_assessment():
    return {
        "request": {
            "object_identifier": "https://example.org/data",
            "normalized_object_identifier": "10.1234/example",
            "metric_version": "0.5",
            "use_datacite": False,
        },
        "resolved_url": "https://example.org/data/landing",
        "test_id": "test-1",
        "start_timestamp": "2026-12-14T12:00:00Z",
        "end_timestamp": "2026-12-14T12:01:00Z",
        "metric_specification": "https://doi.org/10.5281/zenodo.6461229",
        "metric_version": "0.5",
        "software_version": "4.0.1",
        "total_metrics": 2,
        "summary": {
            "score_earned": {"FAIR": 2.5, "F1": 0},
            "score_total": {"FAIR": 4},
            "score_percent": {"FAIR": 62.5, "R1.1": 100},
            "status_total": {"FAIR": 2},
            "status_passed": {"FAIR": 1},
            "maturity": {"FAIR": 1, "F": 0},
        },
        "results": [
            metric("FsF-F1-01D", 'Données, "identifiées"\nNom', 0, {
                "FsF-F1-01D-1": metric_test("Stable identifier", 0),
                "FsF-F1-01D-2": metric_test("Identifier resolves", 1),
            }),
            metric("FsF-R1.1-01M", "License", 2, {"FsF-R1.1-01M-1": metric_test("Find license", 1)}),
        ],
        "harvested_metadata": [{"metadata": {"title": "Harvested evidence stays in JSON"}}],
    }


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "results"
        self.source.mkdir()
        self.output = self.root / "export.csv"
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def write_assessment(self, relative_path, assessment):
        path = self.source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(assessment, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def run_cli(self, *, source=None, output=None):
        return exporter.main(["--input", str(source or self.source), "--output", str(output or self.output)])

    def read_rows(self):
        with self.output.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_extracts_provenance_all_summary_categories_metrics_and_tests(self):
        original = sample_assessment()
        path = self.write_assessment("dataset-000001/fuji.json", original)
        raw = path.read_bytes()

        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.stderr.getvalue(), "")
        self.assertIn("Exported 1/1", self.stdout.getvalue())
        row, = self.read_rows()
        for field in ("resolved_url", "test_id", "start_timestamp", "end_timestamp", "metric_specification",
                      "metric_version", "software_version", "total_metrics"):
            self.assertEqual(row[field], str(original[field]))
        self.assertEqual(row["source_file"], "dataset-000001/fuji.json")
        self.assertEqual(row["object_identifier"], original["request"]["object_identifier"])
        self.assertEqual(row["normalized_object_identifier"], original["request"]["normalized_object_identifier"])
        self.assertEqual(row["request_metric_version"], "0.5")
        self.assertEqual(row["use_datacite"], "False")
        self.assertEqual({key: value for key, value in row.items() if key.startswith("summary.")}, {
            f"summary.{identifier}.{category}": str(value)
            for category, entries in original["summary"].items() for identifier, value in entries.items()
        })
        self.assertEqual(row["metric.FsF-F1-01D.name"], original["results"][0]["metric_name"])
        self.assertEqual(row["metric.FsF-F1-01D.score_earned"], "0")
        self.assertEqual(row["metric.FsF-F1-01D.score_total"], "2")
        self.assertEqual(row["metric.FsF-F1-01D.status"], "fail")
        self.assertEqual(row["metric.FsF-F1-01D.maturity"], "0")
        self.assertEqual(row["test.FsF-F1-01D-1.name"], "Stable identifier")
        self.assertEqual(row["test.FsF-F1-01D-1.score_earned"], "0")
        self.assertEqual(row["test.FsF-F1-01D-1.score_total"], "1")
        self.assertEqual(row["test.FsF-F1-01D-1.status"], "fail")
        self.assertEqual(row["test.FsF-F1-01D-1.maturity"], "0")
        self.assertFalse(any("stays in JSON" in value for value in row.values()))

    def test_discovers_union_and_aligns_different_orders_and_duplicate_urls(self):
        first = sample_assessment()
        second = sample_assessment()
        second["test_id"] = "test-2"
        second["summary"]["score_earned"] = {"FAIR": None, "I1": 0}
        second["results"].reverse()
        second["results"][1]["metric_tests"] = dict(reversed(list(second["results"][1]["metric_tests"].items())))
        second["results"][1]["metric_tests"]["FsF-F1-01D-1"]["metric_test_score"]["earned"] = 1
        second["results"][1]["metric_tests"]["FsF-F1-01D-1"]["metric_test_maturity"] = None
        second["results"][1]["metric_tests"]["FsF-F1-01D-3"] = metric_test("Additional test", 0)
        second["results"][1]["metric_tests"].pop("FsF-F1-01D-2")
        second["results"][1]["score"].pop("earned")
        third = sample_assessment()
        third["test_id"] = "test-3"
        third["results"] = [metric("FsF-I1-01M", "Additional metric", 0, {})]
        self.write_assessment("z/fuji.json", third)
        self.write_assessment("a/nested/fuji.json", first)
        self.write_assessment("b/fuji.json", second)
        self.write_assessment("a/fuji-backup.json", first)

        self.assertEqual(self.run_cli(), 0)
        a, b, c = self.read_rows()
        self.assertEqual([row["source_file"] for row in (a, b, c)], ["a/nested/fuji.json", "b/fuji.json", "z/fuji.json"])
        self.assertEqual([row["test_id"] for row in (a, b, c)], ["test-1", "test-2", "test-3"])
        self.assertEqual({row["object_identifier"] for row in (a, b, c)}, {"https://example.org/data"})
        self.assertEqual((a["metric.FsF-F1-01D.score_earned"], b["metric.FsF-F1-01D.score_earned"]), ("0", ""))
        self.assertEqual((a["test.FsF-F1-01D-1.score_earned"], b["test.FsF-F1-01D-1.score_earned"]), ("0", "1"))
        self.assertEqual((a["test.FsF-F1-01D-1.maturity"], b["test.FsF-F1-01D-1.maturity"]), ("0", ""))
        self.assertEqual((a["test.FsF-F1-01D-2.status"], b["test.FsF-F1-01D-2.status"]), ("pass", ""))
        self.assertEqual((a["test.FsF-F1-01D-3.score_earned"], b["test.FsF-F1-01D-3.score_earned"]), ("", "0"))
        self.assertEqual((a["summary.I1.score_earned"], b["summary.I1.score_earned"]), ("", "0"))
        self.assertEqual(b["summary.FAIR.score_earned"], "")
        self.assertEqual((a["metric.FsF-I1-01M.score_earned"], c["metric.FsF-I1-01M.score_earned"]), ("", "0"))
        self.assertEqual(c["metric.FsF-R1.1-01M.name"], "")
        repeat = self.root / "repeat.csv"
        self.assertEqual(self.run_cli(output=repeat), 0)
        self.assertEqual(self.output.read_bytes(), repeat.read_bytes())

    def test_warns_about_mixed_versions_and_records_each_row_version(self):
        self.write_assessment("a/fuji.json", sample_assessment())
        other = sample_assessment()
        other["metric_version"] = "0.8"
        other["software_version"] = "4.1.0"
        self.write_assessment("b/fuji.json", other)

        self.assertEqual(self.run_cli(), 0)
        a, b = self.read_rows()
        self.assertEqual((a["metric_version"], b["metric_version"]), ("0.5", "0.8"))
        self.assertEqual((a["software_version"], b["software_version"]), ("4.0.1", "4.1.0"))
        self.assertIn("multiple software versions: 4.0.1, 4.1.0", self.stderr.getvalue())
        self.assertIn("multiple metric specification versions: 0.5, 0.8", self.stderr.getvalue())

    def test_preserves_decimal_precision_from_native_json(self):
        path = self.source / "fuji.json"
        path.write_text('{"summary":{"score_percent":{"FAIR":0.1234567890123456789}}}', encoding="utf-8")

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual(row["summary.FAIR.score_percent"], "0.1234567890123456789")
        self.assertEqual(row["object_identifier"], "")

    def test_reports_invalid_files_and_exports_valid_files(self):
        malformed = self.write_assessment("a/fuji.json", {})
        malformed.write_text("{", encoding="utf-8")
        self.write_assessment("b/fuji.json", {"results": [{"id": 1}]})
        self.write_assessment("c/fuji.json", {"summary": {}, "results": []})
        duplicate = sample_assessment()
        duplicate["results"].append(duplicate["results"][0])
        self.write_assessment("d/fuji.json", duplicate)
        self.write_assessment("e/fuji.json", sample_assessment())

        self.assertEqual(self.run_cli(), 1)
        for path in ("a/fuji.json", "b/fuji.json", "c/fuji.json", "d/fuji.json"):
            self.assertIn(f"Could not export {path!r}", self.stderr.getvalue())
        row, = self.read_rows()
        self.assertEqual(row["source_file"], "e/fuji.json")
        self.assertIn("Exported 1/5", self.stdout.getvalue())

    def test_entirely_invalid_input_produces_no_csv(self):
        self.write_assessment("fuji.json", ["unrelated data"])

        self.assertEqual(self.run_cli(), 1)
        self.assertFalse(self.output.exists())
        self.assertIn("Could not export any", self.stderr.getvalue())

    def test_empty_or_invalid_input_directory_produces_no_csv(self):
        self.assertEqual(self.run_cli(), 2)
        self.assertIn("no fuji.json assessment files", self.stderr.getvalue())
        self.assertEqual(self.run_cli(source=self.root / "nonexistent"), 2)
        self.assertIn("input is not a directory", self.stderr.getvalue())
        self.assertFalse(self.output.exists())

    def test_existing_output_cannot_be_overwritten(self):
        self.write_assessment("fuji.json", sample_assessment())
        self.output.write_bytes(b"previous analysis\n")

        self.assertEqual(self.run_cli(), 2)
        self.assertIn("output file already exists", self.stderr.getvalue())
        self.assertEqual(self.output.read_bytes(), b"previous analysis\n")


if __name__ == "__main__":
    unittest.main()
