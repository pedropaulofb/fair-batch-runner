# FAIR Batch Runner

Run F-UJI, FAIR-Checker, and FAIR Enough sequentially for each dataset URL. You can select one or more services. The runner writes each successful assessment's native response body to its own file. It requires Python 3.12 or later and uses only the standard library.

## Get started

Clone this repository and run the commands below from its root. Start the local F-UJI container and replace the placeholder URLs in `example-urls.txt` with dataset landing page URLs or `https://doi.org/...` URLs that the service can reach. Use one URL per line in a UTF-8 file. Blank lines and surrounding whitespace are ignored. Duplicate URLs are assessed separately.

```bash
git clone https://github.com/pedropaulofb/fair-batch-runner.git
cd fair-batch-runner
python fair_batch_runner.py --input example-urls.txt --output results/fuji-run --tools fuji
```

Omit `--tools` to run all three services, or list the services to run in order. A repeated service identifier runs once, at its first position. Only selected services require configuration and count toward the batch summary and exit code.

```bash
python fair_batch_runner.py --input urls.txt --output results/combined-run --tools fuji fair-checker
```

### Run F-UJI locally

The upstream **F-UJI 4.0.1** image failed during startup on Windows Docker Desktop because Playwright could not find its Chromium executable. A derivative image that installs Chromium and its Linux dependencies resolved the failure. The build and start commands below were validated on Windows PowerShell. The Bash commands provide the equivalent setup.

If you already have a working container, reuse it and your existing `.fuji-users.py`. Set `FUJI_USERNAME` and `FUJI_PASSWORD` in the shell that runs the batch, using the same credentials as the container. Start a stopped container with `docker start fair-batch-fuji` or restart it with `docker restart fair-batch-fuji`. Neither command rebuilds the image.

#### Windows PowerShell

For a fresh setup, open PowerShell in the repository root with Docker Desktop running Linux containers. Create the private credential file once. Use a non-empty password for this instance.

```powershell
$env:FUJI_USERNAME = 'fair-batch'
$secret = Read-Host 'F-UJI password' -AsSecureString
$env:FUJI_PASSWORD = [System.Net.NetworkCredential]::new('', $secret).Password
Remove-Variable secret
@'
import os
from pathlib import Path

username = os.environ["FUJI_USERNAME"]
password = os.environ.get("FUJI_PASSWORD")
if not password:
    raise SystemExit("F-UJI requires a non-empty password.")
with Path(".fuji-users.py").open("x", encoding="utf-8") as config:
    config.write(f"fuji_users = {{{username!r}: {password!r}}}\n")
'@ | python -
if ($LASTEXITCODE -ne 0) { throw 'F-UJI credential file was not created' }
```

Build the derivative image and start it. The port binding limits access to this computer.

```powershell
@'
FROM ghcr.io/pangaea-data-publisher/fuji:4.0.1
RUN python -m playwright install --with-deps chromium
'@ | docker build -t fair-batch-fuji:4.0.1-fixed -
if ($LASTEXITCODE -ne 0) { throw 'F-UJI image build failed' }
docker run -d --name fair-batch-fuji -p 127.0.0.1:1071:1071 --mount "type=bind,source=$((Resolve-Path .fuji-users.py).Path),target=/usr/src/app/fuji_server/config/users.py,readonly" fair-batch-fuji:4.0.1-fixed
```

#### Bash

For a fresh setup, run the following in the repository root. The image definition and loopback port binding are the same as in the PowerShell commands.

```bash
export FUJI_USERNAME=fair-batch
read -rsp 'F-UJI password: ' FUJI_PASSWORD
echo
export FUJI_PASSWORD

(
  umask 077
  python - <<'PY'
import os
from pathlib import Path

username = os.environ["FUJI_USERNAME"]
password = os.environ["FUJI_PASSWORD"]
if not password:
    raise SystemExit("F-UJI requires a non-empty password.")
with Path(".fuji-users.py").open("x", encoding="utf-8") as config:
    config.write(f"fuji_users = {{{username!r}: {password!r}}}\n")
PY
) && docker build -t fair-batch-fuji:4.0.1-fixed - <<'DOCKERFILE'
FROM ghcr.io/pangaea-data-publisher/fuji:4.0.1
RUN python -m playwright install --with-deps chromium
DOCKERFILE
```

After the build succeeds, start the container.

```bash
docker run -d --name fair-batch-fuji \
  -p 127.0.0.1:1071:1071 \
  --mount "type=bind,source=$PWD/.fuji-users.py,target=/usr/src/app/fuji_server/config/users.py,readonly" \
  fair-batch-fuji:4.0.1-fixed
```

#### Verify startup

Run `docker logs fair-batch-fuji` and check for `Playwright browser launched`, `Application startup complete.`, and Uvicorn listening on port `1071`. Then open the local API docs. [F-UJI Swagger UI](http://127.0.0.1:1071/fuji/api/v1/ui/)

F-UJI authenticates against the mounted `users.py` with HTTP Basic. Keep the credential file private and set the credentials again in each new runner shell. The service needs network access to assessment targets and metadata providers. Consult the upstream Apache Tika requirements if your deployment needs file-format detection. [Image tags](https://github.com/pangaea-data-publisher/fuji/pkgs/container/fuji) · [F-UJI 4.0.1 deployment and prerequisites](https://github.com/pangaea-data-publisher/fuji/blob/v4.0.1/README.md) · [Authentication implementation](https://github.com/pangaea-data-publisher/fuji/blob/v4.0.1/fuji_server/controllers/authorization_controller.py)

### Configure FAIR-Checker and FAIR Enough

Permission for bulk use of the public deployments has not been established. Obtain operator approval and any request limits before setting the public URLs below. For self-hosted or institutionally managed instances, set the corresponding base URLs instead. The runner supports the upstream assessment endpoints as documented. A gateway requiring additional authentication needs separate access arrangements.

| Tool | Public API base for approved use | Self-hosted or institutional option |
| --- | --- | --- |
| FAIR-Checker | `https://fair-checker.france-bioinformatique.fr/api` | Follow the upstream installation with MongoDB and Playwright/Chromium. For the documented local service, use `http://127.0.0.1:5000/api`. [Deployment guide and contacts](https://github.com/IFB-ElixirFr/FAIR-checker#installation-and-deployment) |
| FAIR Enough | `https://api.fair-enough.semanticscience.org` | The documented local backend uses `http://localhost`. Verify collection provisioning and metric-service access before running a batch. [Local deployment investigation](fair-enough-deployment.md) |

Export the settings in the same shell as the runner. For example, for the documented local layouts:

```bash
export FAIR_CHECKER_API_URL=http://127.0.0.1:5000/api
export FAIR_ENOUGH_API_URL=http://localhost
```

In Windows PowerShell, use `$env:FAIR_CHECKER_API_URL = 'http://127.0.0.1:5000/api'` and `$env:FAIR_ENOUGH_API_URL = 'http://localhost'` for those same local layouts.

#### FAIR Enough public service observation

On 14 December 2026, `GET /collections/fair-enough-data` returned HTTP 200 on the public service. Assessment submissions returned HTTP 502. A standalone `curl` request to `POST /evaluations` independently reproduced the HTTP 502 for `https://doi.org/10.1594/PANGAEA.908011`, an example resource in the upstream API documentation. The cause remains unknown. Increasing the client's socket timeout has no effect on a 502 already returned by the service. To continue with the other tools, use `--tools fuji fair-checker`, or use `--tools fuji` for F-UJI alone. [Investigation and deployment recommendation](fair-enough-deployment.md) · [Upstream example and route](https://github.com/MaastrichtU-IDS/fair-enough/blob/0f167142be7cc3b3c03dea5ec8002b181a5b0a73/backend/app/api/evaluations.py)

| Environment variable | Purpose | Default |
| --- | --- | --- |
| `FUJI_API_URL` | F-UJI API base, including `/fuji/api/v1` | `http://127.0.0.1:1071/fuji/api/v1` |
| `FUJI_USERNAME`, `FUJI_PASSWORD` | F-UJI HTTP Basic credentials | Required for F-UJI |
| `FUJI_METRIC_VERSION` | F-UJI dataset metric version available on the configured instance | `0.5` |
| `FAIR_CHECKER_API_URL` | FAIR-Checker API base, including `/api` | Required for FAIR-Checker |
| `FAIR_ENOUGH_API_URL` | FAIR Enough backend API base | Required for FAIR Enough |
| `FAIR_ENOUGH_COLLECTION` | ID of an existing FAIR Enough dataset collection | `fair-enough-data` |

Use the final API base URL after any redirects. Use HTTPS for remote F-UJI credentials. The command accepts `--timeout SECONDS` to set the socket timeout for each request (default `180` seconds).

## Assessment contracts

| Tool | Request and authentication | Result and metric selection |
| --- | --- | --- |
| F-UJI 4.0.1 | `POST /fuji/api/v1/evaluate` with JSON `object_identifier`, `metric_version`, and `use_datacite: true`. HTTP Basic authentication. | HTTP 200 JSON. Version `0.5` is the release's default FAIRsFAIR data-object metric set. [OpenAPI](https://github.com/pangaea-data-publisher/fuji/blob/v4.0.1/fuji_server/yaml/openapi.yaml) · [Metric set](https://github.com/pangaea-data-publisher/fuji/blob/v4.0.1/fuji_server/yaml/metrics_v0.5.yaml) |
| FAIR-Checker | `GET /api/check/metrics_all` with the `url` query parameter. No authentication required by the upstream route. | HTTP 200 JSON-LD, served as JSON by the API. The runner accepts expanded graphs containing FTR test results or DQV quality measurements. This endpoint uses the instance's full set of FAIR metrics. [Swagger](https://fair-checker.france-bioinformatique.fr/swagger) · [Route implementation](https://github.com/IFB-ElixirFr/FAIR-checker/blob/25d7942ff577fca51e7dcacd7f0ee0a92a49a80e/app.py#L565-L603) · [Result templates](https://github.com/IFB-ElixirFr/FAIR-checker/blob/25d7942ff577fca51e7dcacd7f0ee0a92a49a80e/metrics/util.py) |
| FAIR Enough | `POST /evaluations` with JSON `subject` and `collection`. Anonymous evaluation is supported. ORCID is used to create collections. | HTTP 201 JSON containing the complete evaluation, including metric responses in `contains`. The built-in `fair-enough-data` collection targets datasets and applies data maturity indicators. [API docs](https://api.fair-enough.semanticscience.org/docs) · [Evaluation implementation](https://github.com/MaastrichtU-IDS/fair-enough/blob/0f167142be7cc3b3c03dea5ec8002b181a5b0a73/backend/app/api/evaluations.py) |

All three endpoints return the assessment in the same HTTP response. FAIR Enough calls its metric services concurrently on the server and returns the completed evaluation. It also exposes `GET /evaluations/{id}` for later retrieval. The runner uses the complete creation response. The runner sends one assessment request at a time and makes no automatic retries.

## Output and exit codes

Choose a new or empty output directory for each run. Each dataset directory name contains the original input line number and the first 12 hexadecimal characters of the URL's SHA-256 digest. The root `datasets.tsv` maps each directory to the exact trimmed URL and input line.

```text
results/
  datasets.tsv
  dataset-000001-<url-digest>/
    fuji.json
    fair-checker.jsonld
    fair-enough.json
```

Only selected services produce result files. Failed assessments are reported on standard error with the tool, input line, URL, and error. The corresponding result file is absent and the batch continues. A completed evaluation can include tool-reported metric failures or diagnostics. These remain in the original response bytes along with every other field.

| Exit code | Meaning |
| --- | --- |
| `0` | All assessments succeeded and their files were written. |
| `1` | At least one assessment failed. Successful result files are available. |
| `2` | The batch could not run, for example because of invalid arguments, an unreadable input file, or a non-empty output directory. |

## Export existing F-UJI results to CSV

The exporter reads local results and needs neither network access nor a running F-UJI instance. Supply a directory containing `fuji.json` files at any depth and a new CSV path.

```bash
python export_fuji_csv.py --input results/fuji-run --output fuji-results.csv
```

The UTF-8 CSV contains one row per source file, including repeated assessments of the same URL. It records the source path relative to `--input`, assessment identifiers and timestamps, versions, DataCite use, and all available summary scores, statuses, and maturity values. Per-metric and per-test columns record their names, earned and maximum scores, reported statuses, and maturity. Metric and test identifiers determine column names, for example `metric.FsF-F1-01D.score_earned` and `test.FsF-F1-01D-1.status`. The union of observed fields determines the columns. Missing values are blank and zero scores and failure statuses keep their original values. Mixed software or metric specifications produce warnings because matching IDs alone do not establish comparable results.

The exporter preserves the original JSON, which contains detailed evidence, test requirements, diagnostics, and harvested metadata. Unusable files are named on standard error and other valid files are still exported. Exit code `0` means all discovered files were exported, `1` means one or more could not be exported, and `2` means an input, output, or command-line error. If no usable results are found, no CSV is created. Existing CSV files are never overwritten.

## Export existing FAIR-Checker results to CSV

Like the F-UJI exporter, the FAIR-Checker exporter runs offline. It finds `fair-checker.jsonld` files recursively under `--input` and writes one UTF-8 CSV row per file, including repeated assessments of the same resource. Choose a new CSV path. The original JSON-LD files remain unchanged.

```bash
python export_fair_checker_csv.py --input results/checker-batch --output fair-checker-results.csv
```

For a directory containing results from both tools, export them separately. Their tests and scoring structures differ.

```bash
python export_fuji_csv.py --input results/combined-batch --output fuji-results.csv
python export_fair_checker_csv.py --input results/combined-batch --output fair-checker-results.csv
```

### Supported results and columns

- The exporter reads the expanded JSON-LD node arrays produced by FAIR-Checker. It supports `ftr:TestResult` and verified legacy `dqv:QualityMeasurement` nodes with a per-test `dqv:isMeasurementOf` IRI. Aggregate DQV nodes are excluded. Compact JSON-LD, `@graph` wrappers, and files mixing FTR and DQV individual test results are outside this exporter's format. [FTR result template](https://github.com/IFB-ElixirFr/FAIR-checker/blob/25d7942ff577fca51e7dcacd7f0ee0a92a49a80e/metrics/util.py#L995-L1019) · [Legacy per-test and aggregate templates](https://github.com/IFB-ElixirFr/FAIR-checker/blob/v1.3.4/metrics/util.py)
- Each row records the relative source path, assessment target, test counts, and the earliest and latest reported test-generation timestamps. These timestamps describe the test results. A range is left blank when timestamps are invalid or combine offset-aware and offset-free values. Explicit `schema:softwareVersion` on result nodes and `dcat:version` on test descriptions are preserved when supplied.
- Tests are aligned by their full IRIs. The public FAIR-Checker namespace uses names such as `test.F1A.score` and `test.F1A.completion`. Other IRIs, including legacy dimension IRIs, use `test.iri:<full IRI>.<field>`. Every test has an `.iri` column. The union of tests in the usable input files determines which test columns appear.
- Per-test columns preserve the reported score and completion separately, result identifiers, generation timestamps, attribution, execution activities, references, and any available test descriptions, titles, FAIR principle links, and landing pages. Scores remain available when descriptions are absent. Missing fields are blank. A field with multiple distinct values contains a JSON array of expanded value or reference objects, preserving distinctions such as language and datatype. Files with conflicting targets or duplicate test results are reported as unusable.

### Derived scores

The `derived.*` columns are calculated by the exporter. `derived.test_count` counts the extracted tests. `derived.scored_test_count` counts tests with a single numerical score. `derived.FAIR.score_earned` sums those scores, including zero scores. Missing, non-numeric, and ambiguous multivalued scores contribute nothing to the count or sum. Their reported values remain in the test columns when present.

For the registered tests verified against upstream FAIR-Checker, the scale is 0, 1, or 2. A group has a maximum and percentage when every numerical score included in that group uses the verified scale. The maximum is twice the number of included scores, and the percentage is the sum divided by that maximum, multiplied by 100. Principle-level columns use verified FAIR-Checker test mappings and explicit links to FAIR principle terms. Tests with conflicting mappings contribute to the overall sum only. A test explicitly linked to multiple principles can contribute to each applicable principle, while it counts once overall. Percentages based on different sets of tests may differ in coverage, and the derived values carry no claim of equivalence to official FAIR-Checker summaries or F-UJI scores. [Upstream score enum](https://github.com/IFB-ElixirFr/FAIR-checker/blob/25d7942ff577fca51e7dcacd7f0ee0a92a49a80e/metrics/Evaluation.py#L19-L24) · [Registered tests](https://github.com/IFB-ElixirFr/FAIR-checker/blob/25d7942ff577fca51e7dcacd7f0ee0a92a49a80e/metrics/FAIRMetricsFactory.py) · [Legacy score enum](https://github.com/IFB-ElixirFr/FAIR-checker/blob/v1.3.4/metrics/Evaluation.py)

The exporter reports unusable files on standard error and continues with usable files. Exit code `0` means all discovered files were exported, `1` means at least one file was unusable, and `2` means an input, output, or command-line error. If there are no usable files, no CSV is created. Existing output files are never overwritten.

## Run the tests

```bash
python -m unittest -v
```

The tests mock all assessment traffic. They require no credentials, Docker, or running services.
