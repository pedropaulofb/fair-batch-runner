import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import fair_batch_runner as runner


CONFIG = {
    "FUJI_USERNAME": "mock-user",
    "FUJI_PASSWORD": "mock-password",
    "FAIR_CHECKER_API_URL": "https://checker.example/api/",
    "FAIR_ENOUGH_API_URL": "https://enough.example",
}
FIRST = "https://datasets.example/landing?name=A%20B&version=2#dataset"
SECOND = "https://datasets.example/landing?name=B"


def native_bodies(url, version="0.5", collection="fair-enough-data"):
    fuji = {
        "request": {"object_identifier": url, "metric_version": version, "use_datacite": True},
        "test_id": "example-test",
        "software_version": "4.0.1",
        "metric_version": version,
        "summary": {"score_earned": {"FAIR": 2.0}},
        "results": [{"metric_identifier": "FsF-F1-01D", "test_status": "pass"}],
    }
    checker = [
        {
            "@id": "https://checker.example/eval/measurement",
            "@type": ["http://www.w3.org/ns/dqv#QualityMeasurement"],
            "http://www.w3.org/ns/dqv#computedOn": [{"@id": url}],
            "http://www.w3.org/ns/dqv#value": [{"@value": 0}],
        },
        {"@id": url, "https://schema.org/name": [{"@value": "Données"}]},
    ]
    enough = {
        "_id": "example-evaluation",
        "@context": {"contains": "http://www.w3.org/ns/ldp#contains"},
        "subject": url,
        "collection": collection,
        "score": 1,
        "contains": {
            "https://metrics.example/test-1": [{"@id": "urn:example:metric-result"}],
            "https://metrics.example/test-2": "Error: metric service timed out",
        },
    }
    documents = {"fuji.json": fuji, "fair-checker.jsonld": checker, "fair-enough.json": enough}
    return {
        filename: ("\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        for filename, data in documents.items()
    }


def reply(body, status=200):
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = status
    response.read.return_value = body
    return response


def ftr_graph(url):
    ftr = "https://w3id.org/ftr#"
    return [
        {"@id": "_:activity", "@type": [ftr + "TestExecutionActivity"]},
        {
            "@id": "https://checker.example/eval/result",
            "@type": [ftr + "TestResult"],
            ftr + "assessmentTarget": [{"@id": url}],
            ftr + "outputFromTest": [{"@id": "https://checker.example/test/F1A"}],
            "http://www.w3.org/ns/prov#value": [{"@value": 0, "@type": "http://www.w3.org/2001/XMLSchema#integer"}],
        },
    ]


class BatchTests(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.input = work / "input.txt"
        self.output = work / "results"
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.dict(os.environ, CONFIG, clear=True))
        self.open = self.enterContext(patch.object(runner, "build_opener")).return_value.open

    def run_cli(self, output=None, extra=()):
        return runner.main(["--input", str(self.input), "--output", str(output or self.output), *extra])

    def manifest(self, output=None):
        with ((output or self.output) / "datasets.tsv").open(encoding="utf-8", newline="") as manifest:
            return list(csv.DictReader(manifest, delimiter="\t"))

    def respond(self, request, timeout):
        self.assertEqual(request.get_header("Accept"), "application/json")
        parsed = urlsplit(request.full_url)
        if parsed.path == "/fuji/api/v1/evaluate":
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Content-type"), "application/json")
            self.assertEqual(request.get_header("Authorization"), "Basic bW9jay11c2VyOm1vY2stcGFzc3dvcmQ=")
            data = json.loads(request.data)
            url = data["object_identifier"]
            version = os.environ.get("FUJI_METRIC_VERSION", "0.5")
            self.assertEqual(
                data, {"object_identifier": url, "metric_version": version, "use_datacite": True}
            )
            return reply(native_bodies(url, version=version)["fuji.json"])
        if parsed.path == "/api/check/metrics_all":
            self.assertEqual(request.get_method(), "GET")
            self.assertIsNone(request.get_header("Authorization"))
            url = parse_qs(parsed.query)["url"][0]
            return reply(native_bodies(url)["fair-checker.jsonld"])
        self.assertEqual(parsed.path, "/evaluations")
        self.assertEqual(request.get_method(), "POST")
        self.assertIsNone(request.get_header("Authorization"))
        self.assertEqual(request.get_header("Content-type"), "application/json")
        data = json.loads(request.data)
        url = data["subject"]
        collection = os.environ.get("FAIR_ENOUGH_COLLECTION", "fair-enough-data")
        self.assertEqual(data, {"subject": url, "collection": collection})
        return reply(native_bodies(url, collection=collection)["fair-enough.json"], status=201)

    def test_all_inputs_keep_native_bytes_and_have_distinct_traceable_directories(self):
        self.input.write_text(f"  {FIRST}  \n\n{SECOND}\n{FIRST}\n", encoding="utf-8-sig")
        self.output.mkdir()
        self.open.side_effect = self.respond

        self.assertEqual(self.run_cli(extra=("--timeout", "42")), 0)
        self.assertEqual(self.open.call_count, 9)
        self.assertEqual(self.stderr.getvalue(), "")
        expected_requests = []
        for url in (FIRST, SECOND, FIRST):
            expected_requests.extend(
                [("/fuji/api/v1/evaluate", url), ("/api/check/metrics_all", url), ("/evaluations", url)]
            )
        observed_requests = []
        for call in self.open.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 42)
            request = call.args[0]
            parsed = urlsplit(request.full_url)
            if request.data:
                fields = json.loads(request.data)
                url = fields.get("object_identifier", fields.get("subject"))
            else:
                url = parse_qs(parsed.query)["url"][0]
            observed_requests.append((parsed.path, url))
        self.assertEqual(observed_requests, expected_requests)

        rows = self.manifest()
        self.assertEqual([row["url"] for row in rows], [FIRST, SECOND, FIRST])
        self.assertEqual([row["input_line"] for row in rows], ["1", "3", "4"])
        self.assertEqual(len({row["directory"] for row in rows}), 3)
        for row in rows:
            self.assertRegex(row["directory"], r"^dataset-\d{6}-[0-9a-f]{12}$")
            directory = self.output / row["directory"]
            files = {path.name: path.read_bytes() for path in directory.iterdir()}
            self.assertEqual(files, native_bodies(row["url"]))

        again = self.output.with_name("another-run")
        self.assertEqual(self.run_cli(again), 0)
        self.assertEqual(self.manifest(again), rows)

    def test_network_http_and_invalid_response_failures_leave_later_input_intact(self):
        self.input.write_text(f"{FIRST}\n{SECOND}\n", encoding="utf-8")
        http_error = HTTPError("https://checker.example", 429, "Too Many Requests", {}, io.BytesIO(b"{}"))
        self.open.side_effect = [
            URLError("connection refused"),
            http_error,
            reply(b'{"detail":"not an evaluation"}', 201),
            reply(native_bodies(SECOND)["fuji.json"]),
            reply(native_bodies(SECOND)["fair-checker.jsonld"]),
            reply(native_bodies(SECOND)["fair-enough.json"], 201),
        ]

        self.assertEqual(self.run_cli(), 1)
        first, second = self.manifest()
        self.assertEqual(list((self.output / first["directory"]).iterdir()), [])
        second_directory = self.output / second["directory"]
        self.assertEqual({path.name for path in second_directory.iterdir()}, set(native_bodies(SECOND)))
        errors = self.stderr.getvalue().splitlines()
        self.assertEqual(len(errors), 3)
        for error, tool, message in zip(
            errors, ("fuji", "fair-checker", "fair-enough"), ("connection refused", "HTTP 429", "completed")
        ):
            self.assertIn(f"{tool} failed for line 1", error)
            self.assertIn(FIRST, error)
            self.assertIn(message, error)

    def test_timeout_and_malformed_json_do_not_prevent_third_result(self):
        self.input.write_text(FIRST, encoding="utf-8")
        self.open.side_effect = [
            TimeoutError(),
            reply(b"<html>bad gateway</html>"),
            reply(native_bodies(FIRST)["fair-enough.json"], 201),
        ]

        self.assertEqual(self.run_cli(), 1)
        directory = self.output / self.manifest()[0]["directory"]
        self.assertEqual([path.name for path in directory.iterdir()], ["fair-enough.json"])
        self.assertIn("request timed out", self.stderr.getvalue())
        self.assertIn("response was not valid JSON", self.stderr.getvalue())

    def test_missing_service_settings_fail_only_their_own_tools(self):
        self.input.write_text(FIRST, encoding="utf-8")
        del os.environ["FUJI_PASSWORD"]
        del os.environ["FAIR_CHECKER_API_URL"]
        self.open.side_effect = self.respond

        self.assertEqual(self.run_cli(), 1)
        self.open.assert_called_once()
        self.assertIn("FUJI_PASSWORD", self.stderr.getvalue())
        self.assertIn("FAIR_CHECKER_API_URL", self.stderr.getvalue())
        self.assertTrue((self.output / self.manifest()[0]["directory"] / "fair-enough.json").is_file())

    def test_configuration_overrides_are_sent_to_the_services(self):
        self.input.write_text(FIRST, encoding="utf-8")
        os.environ.update(
            FUJI_API_URL="https://fuji.example/fuji/api/v1/",
            FUJI_METRIC_VERSION="0.4",
            FAIR_ENOUGH_COLLECTION="institutional-data",
        )
        self.open.side_effect = self.respond

        self.assertEqual(self.run_cli(), 0)
        hosts = [urlsplit(call.args[0].full_url).hostname for call in self.open.call_args_list]
        self.assertEqual(hosts, ["fuji.example", "checker.example", "enough.example"])

    def test_incomplete_response_is_rejected(self):
        self.open.return_value = reply(b'{"_id":"queued"}', 202)
        with self.assertRaisesRegex(runner.AssessmentError, "expected HTTP 201, received HTTP 202"):
            runner.assess_fair_enough(FIRST, 180)
        self.open.assert_called_once()

    def test_checker_rejects_json_without_a_measurement(self):
        unrelated = [
            [],
            [*ftr_graph(FIRST), "invalid node"],
            {"error": "https://w3id.org/ftr#TestResult"},
            [{"message": "http://www.w3.org/ns/dqv#QualityMeasurement"}],
            [{"@id": "urn:fake", "@type": ["https://w3id.org/ftr#TestResult"]}],
            [{"@id": "urn:fake", "@type": ["http://www.w3.org/ns/dqv#QualityMeasurement"]}],
            [{"@id": "urn:fake", "@type": ["https://w3id.org/ftr#TestResult"],
              "https://w3id.org/ftr#assessmentTarget": [FIRST],
              "https://w3id.org/ftr#outputFromTest": [{"@id": "urn:metric"}],
              "http://www.w3.org/ns/prov#value": [{"@value": 0}]}],
        ]
        for data in unrelated:
            with self.subTest(data=data):
                self.open.return_value = reply(json.dumps(data).encode("utf-8"))
                with self.assertRaisesRegex(runner.AssessmentError, "JSON-LD test results or quality measurements"):
                    runner.assess_fair_checker(FIRST, 180)

    def test_checker_accepts_upstream_test_result_and_preserves_its_bytes(self):
        self.input.write_text(FIRST, encoding="utf-8")
        payload = (json.dumps(ftr_graph(FIRST), indent=2) + "\n").encode("utf-8")
        self.open.return_value = reply(payload)

        self.assertEqual(self.run_cli(extra=("--tools", "fair-checker")), 0)
        directory = self.output / self.manifest()[0]["directory"]
        self.assertEqual((directory / "fair-checker.jsonld").read_bytes(), payload)
        self.open.assert_called_once()

    def test_selecting_only_fuji_requires_no_other_configuration(self):
        self.input.write_text(f"{FIRST}\n{SECOND}\n", encoding="utf-8")
        del os.environ["FAIR_CHECKER_API_URL"]
        del os.environ["FAIR_ENOUGH_API_URL"]
        self.open.side_effect = self.respond

        self.assertEqual(self.run_cli(extra=("--tools", "fuji")), 0)
        self.assertEqual(self.stderr.getvalue(), "")
        self.assertIn("Saved 2/2 assessment results", self.stdout.getvalue())
        self.assertEqual(self.open.call_count, 2)
        for call, row in zip(self.open.call_args_list, self.manifest()):
            self.assertEqual(urlsplit(call.args[0].full_url).path, "/fuji/api/v1/evaluate")
            directory = self.output / row["directory"]
            self.assertEqual([path.name for path in directory.iterdir()], ["fuji.json"])

    def test_multiple_tool_selections_run_in_order_and_duplicates_run_once(self):
        self.input.write_text(FIRST, encoding="utf-8")
        del os.environ["FUJI_PASSWORD"]
        self.open.side_effect = [HTTPError("https://enough.example", 502, "Bad Gateway", {}, io.BytesIO()),
                                 reply(native_bodies(FIRST)["fair-checker.jsonld"])]

        self.assertEqual(self.run_cli(extra=("--tools", "fair-enough", "fair-checker", "fair-enough")), 1)
        self.assertEqual([urlsplit(call.args[0].full_url).path for call in self.open.call_args_list],
                         ["/evaluations", "/api/check/metrics_all"])
        self.assertIn("Saved 1/2 assessment results", self.stdout.getvalue())
        self.assertEqual(self.stderr.getvalue().split()[0], "fair-enough")
        self.assertEqual(len(self.stderr.getvalue().splitlines()), 1)

    def test_unknown_tool_is_rejected_before_assessing(self):
        self.input.write_text(FIRST, encoding="utf-8")
        with self.assertRaises(SystemExit) as exc:
            self.run_cli(extra=("--tools", "unsupported"))
        self.assertEqual(exc.exception.code, 2)
        self.assertIn("invalid choice: 'unsupported'", self.stderr.getvalue())
        self.open.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_nonempty_output_is_never_overwritten(self):
        self.input.write_text(FIRST, encoding="utf-8")
        self.output.mkdir()
        existing = self.output / "datasets.tsv"
        existing.write_bytes(b"previous run\n")

        self.assertEqual(self.run_cli(), 2)
        self.open.assert_not_called()
        self.assertEqual(existing.read_bytes(), b"previous run\n")

    def test_invalid_input_line_is_reported_without_sending_requests_for_it(self):
        self.input.write_text(f"not a URL\n{SECOND}\n", encoding="utf-8")
        self.open.side_effect = self.respond

        self.assertEqual(self.run_cli(), 1)
        self.assertEqual(self.open.call_count, 3)
        self.assertEqual(self.stderr.getvalue().count("not a URL"), 3)
        first, second = self.manifest()
        self.assertEqual(list((self.output / first["directory"]).iterdir()), [])
        self.assertEqual(len(list((self.output / second["directory"]).iterdir())), 3)


if __name__ == "__main__":
    unittest.main()
