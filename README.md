# FAIR Batch Runner

Run F-UJI, FAIR-Checker, and FAIR Enough sequentially for each dataset URL. The runner writes each tool's complete native response body to its own file. It requires Python 3.12 or later and uses only the standard library.

## Get started

Clone this repository and run the commands below from its root. Start the local F-UJI container, configure the other two service URLs, and replace the placeholder URLs in `example-urls.txt` with dataset landing page URLs or `https://doi.org/...` URLs that the services can reach. Use one URL per line in a UTF-8 file. Blank lines and surrounding whitespace are ignored. Duplicate URLs are assessed separately.

```bash
git clone https://github.com/pedropaulofb/fair-batch-runner.git
cd fair-batch-runner
python fair_batch_runner.py --input example-urls.txt --output results
```

### Run F-UJI locally

These commands use the upstream **F-UJI 4.0.1** Docker image and publish its API on loopback. Run them in Bash, then run the Python script from the same shell so it can read the credentials. Use a non-empty password for this instance.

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
) && docker run -d --name fair-batch-fuji \
  -p 127.0.0.1:1071:1071 \
  --mount "type=bind,source=$PWD/.fuji-users.py,target=/usr/src/app/fuji_server/config/users.py,readonly" \
  ghcr.io/pangaea-data-publisher/fuji:4.0.1
```

The upstream server reads the mounted `users.py` file and authenticates requests via HTTP Basic. Keep the file private and set the variables again when running from a new shell. Check startup with `docker logs fair-batch-fuji` and open [the local API docs](http://127.0.0.1:1071/fuji/api/v1/ui/). The server needs outbound access to the targets and metadata providers. See the upstream requirements for Chromium and Apache Tika if your deployment needs browser-based harvesting or file-format detection. [Image tags](https://github.com/pangaea-data-publisher/fuji/pkgs/container/fuji) · [F-UJI 4.0.1 deployment and prerequisites](https://github.com/pangaea-data-publisher/fuji/blob/v4.0.1/README.md) · [Authentication implementation](https://github.com/pangaea-data-publisher/fuji/blob/v4.0.1/fuji_server/controllers/authorization_controller.py)

### Configure FAIR-Checker and FAIR Enough

Permission for bulk use of the public deployments has not been established. Obtain operator approval and any request limits before setting the public URLs below. For self-hosted or institutionally managed instances, set the corresponding base URLs instead. The runner supports the upstream assessment endpoints as documented. A gateway requiring additional authentication needs separate access arrangements.

| Tool | Public API base for approved use | Self-hosted or institutional option |
| --- | --- | --- |
| FAIR-Checker | `https://fair-checker.france-bioinformatique.fr/api` | Follow the upstream installation with MongoDB and Playwright/Chromium. For the documented local service, use `http://127.0.0.1:5000/api`. [Deployment guide and contacts](https://github.com/IFB-ElixirFr/FAIR-checker#installation-and-deployment) |
| FAIR Enough | `https://api.fair-enough.semanticscience.org` | Follow the upstream Docker Compose and metric initialization instructions. For the documented local stack, use `http://localhost`. Verify that `GET /collections/fair-enough-data` on the chosen instance lists the dataset metrics. If the collection is missing, have the operator provision it or select an equivalent existing dataset collection. The evaluation backend must be able to reach the collection's metric services, including any external services it uses. [Deployment guide](https://github.com/MaastrichtU-IDS/fair-enough#-backend-local-development) · [Dataset collection definition](https://github.com/MaastrichtU-IDS/fair-enough/blob/0f167142be7cc3b3c03dea5ec8002b181a5b0a73/backend/app/db.py) |

Export the settings in the same shell as the runner. For example, for the documented local layouts:

```bash
export FAIR_CHECKER_API_URL=http://127.0.0.1:5000/api
export FAIR_ENOUGH_API_URL=http://localhost
```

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
| FAIR-Checker | `GET /api/check/metrics_all` with the `url` query parameter. No authentication required by the upstream route. | HTTP 200 JSON-LD, served as JSON by the API. This endpoint uses the instance's full set of FAIR metrics. [Swagger](https://fair-checker.france-bioinformatique.fr/swagger) · [Route implementation](https://github.com/IFB-ElixirFr/FAIR-checker/blob/25d7942ff577fca51e7dcacd7f0ee0a92a49a80e/app.py#L565-L603) |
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

Failed assessments are reported on standard error with the tool, input line, URL, and error. The corresponding result file is absent and the batch continues. A completed evaluation can include tool-reported metric failures or diagnostics. These remain in the original response bytes along with every other field.

| Exit code | Meaning |
| --- | --- |
| `0` | All assessments succeeded and their files were written. |
| `1` | At least one assessment failed. Successful result files are available. |
| `2` | The batch could not run, for example because of invalid arguments, an unreadable input file, or a non-empty output directory. |

## Run the tests

```bash
python -m unittest -v
```

The tests mock all assessment traffic. They require no credentials, Docker, or running services.
