import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import export_fair_checker_csv as exporter


FTR, PROV, DQV = exporter.FTR, exporter.PROV, exporter.DQV
XSD, DCT, DCAT, RDFS, SKOS = exporter.XSD, exporter.DCT, exporter.DCAT, exporter.RDFS, exporter.SKOS
TEST_NAMESPACE = "https://w3id.org/fairchecker/test/"
TARGET = "https://example.org/dataset"


def reference(iri):
    return [{"@id": iri}]


def literal(value, datatype=None):
    return [{"@value": value, **({"@type": datatype} if datatype else {})}]


def result(tag, score=2, *, target=TARGET, iri=None, timestamp="2026-12-14T15:00:00.010000", completion=2):
    return {
        "@id": "https://example.org/evaluation/" + tag,
        "@type": [FTR + "TestResult"],
        FTR + "assessmentTarget": reference(target),
        FTR + "outputFromTest": reference(iri or TEST_NAMESPACE + tag),
        PROV + "value": literal(score, XSD + "integer"),
        FTR + "completion": literal(completion, XSD + "integer"),
        PROV + "generatedAtTime": literal(timestamp, XSD + "dateTime"),
        PROV + "wasAttributedTo": reference("https://github.com/IFB-ElixirFr/fair-checker"),
        PROV + "wasGeneratedBy": reference("_:activity-" + tag),
        RDFS + "seeAlso": reference("https://doi.org/10.1186/s13326-023-00289-5"),
    }


def description(tag, principle="F1", *, iri=None):
    test_iri = iri or TEST_NAMESPACE + tag
    return {
        "@id": test_iri,
        "@type": [FTR + "Test"],
        DCT + "title": [{"@language": "en", "@value": 'Métadonnées, "structured"\ncheck'}],
        DCT + "description": [{"@language": "en", "@value": "Example description"}],
        DCT + "identifier": reference(test_iri),
        DCAT + "landingPage": reference(test_iri),
        exporter.IMPLEMENTATION: reference(exporter.FAIR_TERMS + principle),
    }


def activity():
    return {"@id": "_:activity-F1A", "@type": [FTR + "TestExecutionActivity"], PROV + "used": reference(TARGET)}


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "results"
        self.source.mkdir()
        self.output = self.root / "checker.csv"
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def write_assessment(self, path, graph):
        target = self.source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(graph, indent=2, ensure_ascii=False), encoding="utf-8")
        return target

    def run_cli(self, *, source=None, output=None):
        return exporter.main(["--input", str(source or self.source), "--output", str(output or self.output)])

    def read_rows(self):
        with self.output.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_extracts_provenance_descriptions_and_four_principle_aggregates(self):
        a11 = result("A11", "1", timestamp="2026-12-14T15:00:15")
        f1a = result("F1A", 0, timestamp="2026-12-14T15:00:00", completion=2)
        f1a["https://schema.org/softwareVersion"] = literal("1.3.5")
        f1a_description = description("F1A")
        f1a_description[DCAT + "version"] = literal("1.0")
        path = self.write_assessment("dataset-001/fair-checker.jsonld", [
            activity(), a11, f1a_description, result("R13"), f1a, result("I2"),
        ])
        raw = path.read_bytes()

        self.assertEqual(self.run_cli(), 0)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.stderr.getvalue(), "")
        row, = self.read_rows()
        expected = {
            "assessment_target": TARGET, "source_file": "dataset-001/fair-checker.jsonld",
            "earliest_test_generated_at": "2026-12-14T15:00:00", "latest_test_generated_at": "2026-12-14T15:00:15",
            "software_version": "1.3.5", "test.F1A.version": "1.0",
            "test.F1A.iri": TEST_NAMESPACE + "F1A", "test.F1A.score": "0", "test.F1A.completion": "2",
            "test.F1A.result_id": f1a["@id"], "test.F1A.generated_at": "2026-12-14T15:00:00",
            "test.F1A.attributed_to": "https://github.com/IFB-ElixirFr/fair-checker",
            "test.F1A.execution_activity": "_:activity-F1A", "test.F1A.reference": "https://doi.org/10.1186/s13326-023-00289-5",
            "test.F1A.title": 'Métadonnées, "structured"\ncheck', "test.F1A.description": "Example description",
            "test.F1A.fair_principle": exporter.FAIR_TERMS + "F1", "test.F1A.landing_page": TEST_NAMESPACE + "F1A",
            "test.A11.score": "1", "test.A11.title": "", "test.A11.fair_principle": "",
            "derived.test_count": "4", "derived.scored_test_count": "4",
        }
        for group, scores in {
            "FAIR": (5, 8, 62.5), "F": (0, 2, 0), "A": (1, 2, 50), "I": (2, 2, 100), "R": (2, 2, 100),
        }.items():
            for name, value in zip(("earned", "total", "percent"), scores):
                expected[f"derived.{group}.score_{name}"] = str(value)
        self.assertEqual({name: row[name] for name in expected}, expected)
        self.assertNotIn("metric_version", row)
        self.assertNotIn("start_timestamp", row)

    def test_aligns_full_iris_across_sorts_repeats_and_extra_tests(self):
        custom = "https://example.org/test/F1A"
        custom_result = result("other", 1, iri=custom)
        missing_score = result("A12")
        for prop in (PROV + "value", PROV + "generatedAtTime", PROV + "wasGeneratedBy"):
            del missing_score[prop]
        self.write_assessment("z/fair-checker.jsonld", [result("F1A", 0), missing_score, result("I1")])
        self.write_assessment("a/nested/fair-checker.jsonld", [result("I1", 1), custom_result, result("F1A")])
        self.write_assessment("b/fair-checker.jsonld", [result("F1A", target=TARGET + "/other")])
        self.write_assessment("b/fuji.json", {})
        self.write_assessment("b/fair-enough.json", {})

        self.assertEqual(self.run_cli(), 0)
        a, b, z = self.read_rows()
        self.assertEqual([row["source_file"] for row in (a, b, z)], [
            "a/nested/fair-checker.jsonld", "b/fair-checker.jsonld", "z/fair-checker.jsonld",
        ])
        self.assertEqual((a["assessment_target"], b["assessment_target"], z["assessment_target"]),
                         (TARGET, TARGET + "/other", TARGET))
        self.assertEqual([row["test.F1A.score"] for row in (a, b, z)], ["2", "2", "0"])
        self.assertEqual([row["test.I1.score"] for row in (a, b, z)], ["1", "", "2"])
        self.assertEqual(a[f"test.iri:{custom}.iri"], custom)
        self.assertEqual(a[f"test.iri:{custom}.score"], "1")
        self.assertEqual(z["test.A12.iri"], TEST_NAMESPACE + "A12")
        self.assertEqual(z["test.A12.score"], "")
        self.assertEqual(z["test.A12.generated_at"], "")
        self.assertEqual((z["derived.test_count"], z["derived.scored_test_count"]), ("3", "2"))
        self.assertEqual(z["derived.FAIR.score_total"], "4")
        self.assertEqual(z["derived.FAIR.score_percent"], "50")

    def test_preserves_multivalued_metadata_and_reports_ambiguous_scores(self):
        f1 = result("F1A", 1)
        f1[PROV + "value"] += literal(2, XSD + "integer")
        f1[FTR + "completion"] += literal(1, XSD + "integer")
        f1[PROV + "wasAttributedTo"] += reference("https://example.org/agent")
        labels = description("F1A")
        translated = {"@id": labels["@id"], "@type": labels["@type"], DCT + "title": [{"@language": "pt", "@value": "Título"}]}
        self.write_assessment("fair-checker.jsonld", [translated, f1, labels, result("A12", 0)])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        for field, expected in (
            ("score", f1[PROV + "value"]), ("completion", f1[FTR + "completion"]),
            ("attributed_to", f1[PROV + "wasAttributedTo"]),
            ("title", labels[DCT + "title"] + translated[DCT + "title"]),
        ):
            actual = json.loads(row[f"test.F1A.{field}"])
            self.assertCountEqual(actual, expected)
        self.assertIn("multivalued or non-numeric", self.stderr.getvalue())
        self.assertEqual((row["derived.scored_test_count"], row["derived.FAIR.score_earned"],
                          row["derived.FAIR.score_total"]), ("1", "0", "2"))

    def test_unknown_scale_keeps_scores_and_declared_principles_without_percentage(self):
        custom = "https://example.org/test/new"
        new = result("new", iri=custom)
        new[PROV + "value"] = literal("0.125", XSD + "decimal")
        self.write_assessment("fair-checker.jsonld", [
            new, description("new", "R1.1", iri=custom), result("F1A"),
        ])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual(row["derived.FAIR.score_earned"], "2.125")
        self.assertEqual(row["derived.FAIR.score_total"], "")
        self.assertEqual(row["derived.FAIR.score_percent"], "")
        self.assertEqual(row["derived.F.score_total"], "2")
        self.assertEqual(row["derived.R.score_earned"], "0.125")
        self.assertEqual(row["derived.R.score_percent"], "")

    def test_out_of_scale_and_invalid_typed_scores_keep_original_values(self):
        self.write_assessment("fair-checker.jsonld", [result("F1A", 3), result("F1B", "1.5"), result("A11", 0)])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual((row["test.F1A.score"], row["test.F1B.score"]), ("3", "1.5"))
        self.assertEqual((row["derived.scored_test_count"], row["derived.FAIR.score_earned"]), ("2", "3"))
        self.assertEqual(row["derived.FAIR.score_total"], "")
        self.assertEqual(row["derived.F.score_percent"], "")
        self.assertEqual(row["derived.A.score_total"], "2")
        self.assertIn("falls outside 0/1/2", self.stderr.getvalue())
        self.assertIn("non-numeric", self.stderr.getvalue())

    def test_numeric_sum_is_exact_when_unknown_scores_differ_greatly_in_size(self):
        large = 10 ** 30
        self.write_assessment("fair-checker.jsonld", [
            result("custom-a", large, iri="urn:test:a"), result("F1A", 1),
            result("custom-b", -large, iri="urn:test:b"),
        ])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual(row["derived.FAIR.score_earned"], "1")
        self.assertEqual(row["derived.FAIR.score_total"], "")

    def test_maps_attributed_self_hosted_tests_and_flags_conflicting_principles(self):
        local = "http://127.0.0.1:5000/test/A12"
        self.write_assessment("fair-checker.jsonld", [
            result("A12", iri=local), description("A12", "R1.1", iri=local), result("F1A"),
        ])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual(row["derived.FAIR.score_total"], "4")
        self.assertEqual(row["derived.A.score_earned"], "")
        self.assertEqual(row["derived.R.score_earned"], "")
        self.assertIn("conflicting FAIR principle mapping", self.stderr.getvalue())

    def test_orders_timestamp_offsets_chronologically_and_preserves_original_strings(self):
        later = "2026-12-14T12:00:00+00:00"
        earlier = "2026-12-14T13:00:00+02:00"
        self.write_assessment("fair-checker.jsonld", [result("F1A", timestamp=later), result("F1B", timestamp=earlier)])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual((row["earliest_test_generated_at"], row["latest_test_generated_at"]), (earlier, later))

    def test_mixed_timestamp_offsets_keep_values_with_no_assessment_range(self):
        self.write_assessment("fair-checker.jsonld", [result("F1A"), result("F1B", timestamp="2026-12-14T15:00:00Z")])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        self.assertEqual(row["test.F1B.generated_at"], "2026-12-14T15:00:00Z")
        self.assertEqual(row["earliest_test_generated_at"], "")
        self.assertIn("offset-aware and offset-free", self.stderr.getvalue())

    def test_reports_duplicate_tests_conflicting_targets_and_ambiguous_iris(self):
        duplicate = result("F1A", 1)
        duplicate["@id"] += "-second"
        ambiguous = result("F1A")
        ambiguous[FTR + "outputFromTest"] += reference(TEST_NAMESPACE + "F1B")
        self.write_assessment("duplicate/fair-checker.jsonld", [result("F1A"), duplicate])
        self.write_assessment("two-targets/fair-checker.jsonld", [result("F1A"), result("F1B", target=TARGET + "/other")])
        self.write_assessment("ambiguous/fair-checker.jsonld", [ambiguous])
        self.write_assessment("valid/fair-checker.jsonld", [result("I2")])

        self.assertEqual(self.run_cli(), 1)
        row, = self.read_rows()
        self.assertEqual(row["source_file"], "valid/fair-checker.jsonld")
        for message in ("multiple individual results for test", "different assessment targets", "exactly one IRI"):
            self.assertIn(message, self.stderr.getvalue())

    def test_supports_verified_legacy_individual_dimensions_and_ignores_aggregates(self):
        iri = "https://fair-checker.france-bioinformatique.fr/eval/F1B"
        legacy = {
            "@id": "https://example.org/evaluation/legacy", "@type": [DQV + "QualityMeasurement"],
            DQV + "computedOn": reference(TARGET), DQV + "isMeasurementOf": reference(iri), DQV + "value": literal(1),
        }
        aggregate = {
            "@id": "https://example.org/assessment/aggregate", "@type": [DQV + "QualityMeasurement"],
            DQV + "computedOn": reference(TARGET), DQV + "value": literal(20),
            PROV + "wasDerivedFrom": reference(legacy["@id"]),
        }
        self.write_assessment("fair-checker.jsonld", [aggregate, legacy, {
            "@id": iri, "@type": [DQV + "Dimension"], SKOS + "prefLabel": literal("Legacy identifier check"),
            RDFS + "seeAlso": reference(exporter.FAIR_TERMS + "F1"),
        }])

        self.assertEqual(self.run_cli(), 0)
        row, = self.read_rows()
        prefix = f"test.iri:{iri}"
        self.assertEqual(row[f"{prefix}.iri"], iri)
        self.assertEqual(row[f"{prefix}.score"], "1")
        self.assertEqual(row[f"{prefix}.completion"], "")
        self.assertEqual(row[f"{prefix}.title"], "Legacy identifier check")
        self.assertEqual((row["derived.test_count"], row["derived.FAIR.score_earned"],
                          row["derived.F.score_percent"]), ("1", "1", "50"))

    def test_rejects_empty_malformed_unsupported_and_aggregate_only_files(self):
        broken = self.write_assessment("broken/fair-checker.jsonld", [])
        broken.write_text("[", encoding="utf-8")
        repeated_property = self.write_assessment("repeated-property/fair-checker.jsonld", [])
        repeated_property.write_text('[{"@type":[],"@type":[]}]', encoding="utf-8")
        self.write_assessment("empty/fair-checker.jsonld", [])
        self.write_assessment("compact/fair-checker.jsonld", {"@graph": [result("F1A")]})
        self.write_assessment("unknown/fair-checker.jsonld", [activity()])
        self.write_assessment("unmapped/fair-checker.jsonld", [{"@type": [DQV + "QualityMeasurement"]}])
        self.write_assessment("aggregate/fair-checker.jsonld", [{"@type": [DQV + "QualityMeasurement", FTR + "TestResultSet"]}])

        self.assertEqual(self.run_cli(), 1)
        self.assertFalse(self.output.exists())
        for folder in ("broken", "repeated-property", "empty", "compact", "unknown", "unmapped", "aggregate"):
            self.assertIn(f"Could not export '{folder}/fair-checker.jsonld'", self.stderr.getvalue())
        self.assertIn("duplicate JSON property '@type'", self.stderr.getvalue())

    def test_csv_is_deterministic_for_reordered_nodes_and_values(self):
        f1a = result("F1A")
        f1a[RDFS + "seeAlso"] += reference("https://example.org/source")
        graph = [f1a, description("F1A"), activity()]
        self.write_assessment("fair-checker.jsonld", graph)
        self.assertEqual(self.run_cli(), 0)
        graph.reverse()
        f1a[RDFS + "seeAlso"].reverse()
        self.write_assessment("fair-checker.jsonld", graph)
        repeat = self.root / "repeat.csv"
        self.assertEqual(self.run_cli(output=repeat), 0)
        self.assertEqual(self.output.read_bytes(), repeat.read_bytes())

    def test_existing_output_cannot_be_overwritten(self):
        self.write_assessment("fair-checker.jsonld", [result("F1A")])
        self.output.write_bytes(b"previous analysis\n")

        self.assertEqual(self.run_cli(), 2)
        self.assertIn("output file already exists", self.stderr.getvalue())
        self.assertEqual(self.output.read_bytes(), b"previous analysis\n")

    def test_empty_or_invalid_input_directory_produces_no_csv(self):
        self.assertEqual(self.run_cli(), 2)
        self.assertIn("no fair-checker.jsonld assessment files", self.stderr.getvalue())
        self.assertEqual(self.run_cli(source=self.root / "nonexistent"), 2)
        self.assertIn("input is not a directory", self.stderr.getvalue())
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
