"""Run three FAIR assessments for each dataset URL and save the native responses."""

import argparse
import base64
import csv
import hashlib
import json
import math
import os
import sys
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class AssessmentError(Exception):
    """An assessment could not be completed or its response was invalid."""


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Preserve POST semantics and keep F-UJI credentials on the configured host.
        return None


def http_url(value):
    try:
        parsed = urlsplit(value)
        parsed.port  # Detect a malformed port before making a request.
    except ValueError as exc:
        raise AssessmentError("expected a valid HTTP(S) URL") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise AssessmentError("expected a valid HTTP(S) URL without embedded credentials")
    return parsed


def api_base(variable, default=""):
    base = os.environ.get(variable, default).strip().rstrip("/")
    if not base:
        raise AssessmentError(f"set {variable} to an approved or self-hosted API base URL")
    try:
        http_url(base)
        if "?" in base or "#" in base:
            raise AssessmentError("query strings and fragments are not allowed")
    except AssessmentError as exc:
        raise AssessmentError(f"invalid {variable}: {exc}") from exc
    return base


def invalid_json_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def request_json(url, timeout, *, status=200, payload=None, authorization=None):
    headers = {"Accept": "application/json"}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if authorization is not None:
        headers["Authorization"] = authorization
    request = Request(url, data=body, headers=headers)

    try:
        with build_opener(NoRedirects()).open(request, timeout=timeout) as response:
            if response.status != status:
                raise AssessmentError(f"expected HTTP {status}, received HTTP {response.status}")
            content = response.read()
    except HTTPError as exc:
        exc.close()
        raise AssessmentError(f"HTTP {exc.code}") from exc
    except URLError as exc:
        raise AssessmentError(f"network error: {exc.reason}") from exc
    except TimeoutError as exc:
        raise AssessmentError("request timed out") from exc
    except (OSError, HTTPException, ValueError, OverflowError) as exc:
        raise AssessmentError(f"request failed: {exc}") from exc

    try:
        result = json.loads(content, parse_constant=invalid_json_constant)
    except (ValueError, RecursionError) as exc:
        raise AssessmentError("response was not valid JSON") from exc
    return content, result


def assess_fuji(url, timeout):
    base = api_base("FUJI_API_URL", "http://127.0.0.1:1071/fuji/api/v1")
    username = os.environ.get("FUJI_USERNAME")
    password = os.environ.get("FUJI_PASSWORD")
    if not username or not password or ":" in username:
        raise AssessmentError("set FUJI_USERNAME (without a colon) and FUJI_PASSWORD")
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    version = os.environ.get("FUJI_METRIC_VERSION", "0.5").strip()
    if not version:
        raise AssessmentError("FUJI_METRIC_VERSION must be a non-empty metric version")
    content, result = request_json(
        f"{base}/evaluate",
        timeout,
        payload={"object_identifier": url, "metric_version": version, "use_datacite": True},
        authorization=f"Basic {credentials}",
    )
    if (
        not isinstance(result, dict)
        or not isinstance(result.get("results"), list)
        or not result["results"]
        or not isinstance(result.get("summary"), dict)
        or not isinstance(result.get("request"), dict)
        or result["request"].get("object_identifier") != url
    ):
        raise AssessmentError("response did not contain F-UJI results for the requested URL")
    return content


def assess_fair_checker(url, timeout):
    base = api_base("FAIR_CHECKER_API_URL")
    query = urlencode({"url": url})
    content, result = request_json(f"{base}/check/metrics_all?{query}", timeout)
    measurement = "http://www.w3.org/ns/dqv#QualityMeasurement"
    if not isinstance(result, list) or not any(
        isinstance(node, dict)
        and isinstance(node.get("@type"), list)
        and measurement in node["@type"]
        for node in result
    ):
        raise AssessmentError("response did not contain FAIR-Checker JSON-LD measurements")
    return content


def assess_fair_enough(url, timeout):
    base = api_base("FAIR_ENOUGH_API_URL")
    collection = os.environ.get("FAIR_ENOUGH_COLLECTION", "fair-enough-data").strip()
    if not collection:
        raise AssessmentError("FAIR_ENOUGH_COLLECTION must be a non-empty collection ID")
    content, result = request_json(
        f"{base}/evaluations", timeout, status=201, payload={"subject": url, "collection": collection}
    )
    if (
        not isinstance(result, dict)
        or not result.get("_id")
        or not isinstance(result.get("contains"), dict)
        or not result["contains"]
        or result.get("subject") != url
        or result.get("collection") != collection
    ):
        raise AssessmentError("response did not contain the completed FAIR Enough evaluation")
    return content


def save_result(path, content):
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def run_batch(entries, output, timeout):
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise OSError(f"output directory is not empty: {output}")
    tools = (
        ("fuji", "fuji.json", assess_fuji),
        ("fair-checker", "fair-checker.jsonld", assess_fair_checker),
        ("fair-enough", "fair-enough.json", assess_fair_enough),
    )
    failures = 0
    with (output / "datasets.tsv").open("x", encoding="utf-8", newline="") as manifest:
        mapping = csv.writer(manifest, delimiter="\t", lineterminator="\n")
        mapping.writerow(("directory", "input_line", "url"))
        for line_number, url in entries:
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
            name = f"dataset-{line_number:06d}-{digest}"
            directory = output / name
            directory.mkdir()
            mapping.writerow((name, line_number, url))
            manifest.flush()
            for tool, filename, assess in tools:
                try:
                    http_url(url)
                    save_result(directory / filename, assess(url, timeout))
                except (AssessmentError, OSError) as exc:
                    failures += 1
                    print(f"{tool} failed for line {line_number} ({url!r}): {exc}", file=sys.stderr)

    total = len(entries) * len(tools)
    print(f"Saved {total - failures}/{total} assessment results in {output}.")
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="UTF-8 file with one dataset URL per line")
    parser.add_argument("--output", type=Path, required=True, help="new or empty results directory")
    parser.add_argument(
        "--timeout", type=float, default=180, help="HTTP socket timeout in seconds (default: 180)"
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be a positive finite number")

    try:
        with args.input.open(encoding="utf-8-sig") as source:
            entries = [(number, url) for number, line in enumerate(source, 1) if (url := line.strip())]
        if not entries:
            parser.error("input file contains no dataset URLs")
        return run_batch(entries, args.output, args.timeout)
    except (OSError, UnicodeError) as exc:
        print(f"Batch could not run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
