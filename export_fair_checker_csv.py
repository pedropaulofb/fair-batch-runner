"""Consolidate existing native FAIR-Checker JSON-LD results into one CSV file."""

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from urllib.parse import urlsplit


FTR = "https://w3id.org/ftr#"
DQV = "http://www.w3.org/ns/dqv#"
PROV = "http://www.w3.org/ns/prov#"
DCT = "http://purl.org/dc/terms/"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
DCAT = "http://www.w3.org/ns/dcat#"
SKOS = "http://www.w3.org/2004/02/skos/core#"
XSD = "http://www.w3.org/2001/XMLSchema#"
IMPLEMENTATION = "http://semanticscience.org/resource/SIO_000233"
CHECKER_AGENT = "https://github.com/IFB-ElixirFr/fair-checker"
TEST_NAMESPACE = "https://w3id.org/fairchecker/test/"
FAIR_TERMS = "https://w3id.org/fair/principles/terms/"

# The upstream factory registers these tests and their implementations return Result scores (0, 1, 2).
VERIFIED_PRINCIPLES = {
    "F1A": "F", "F1B": "F", "F2A": "F", "F2B": "F",
    "A11": "A", "A12": "A", "I1": "I", "I2": "I", "I3": "I",
    "R11": "R", "R12": "R", "R13": "R",
}
LEGACY_NAMESPACES = (
    "https://fair-checker.france-bioinformatique.fr/eval/",
    "https://fair-checker.france-bioinformatique.fr/data/",
)
INTEGER_TYPES = {
    XSD + name for name in (
        "integer", "int", "long", "short", "byte",
        "nonNegativeInteger", "positiveInteger", "nonPositiveInteger", "negativeInteger",
        "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte",
    )
}
NUMERIC_TYPES = INTEGER_TYPES | {XSD + "decimal", XSD + "float", XSD + "double"}
RESULT_PROPERTIES = (
    ("generated_at", PROV + "generatedAtTime", "@value"),
    ("attributed_to", PROV + "wasAttributedTo", "@id"),
    ("execution_activity", PROV + "wasGeneratedBy", "@id"),
    ("reference", RDFS + "seeAlso", "@id"),
)
DESCRIPTION_PROPERTIES = (
    ("title", DCT + "title", SKOS + "prefLabel", "@value"),
    ("description", DCT + "description", SKOS + "definition", "@value"),
    ("fair_principle", IMPLEMENTATION, RDFS + "seeAlso", "@id"),
    ("landing_page", DCAT + "landingPage", DCAT + "landingPage", "@id"),
)
FIXED_COLUMNS = (
    "source_file", "assessment_target", "earliest_test_generated_at", "latest_test_generated_at",
    "derived.test_count", "derived.scored_test_count",
    *(f"derived.{group}.score_{field}" for group in ("FAIR", "F", "A", "I", "R")
      for field in ("earned", "total", "percent")),
)


def invalid_json_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def unique_json_properties(pairs):
    properties = {}
    for key, value in pairs:
        if key in properties:
            raise ValueError(f"duplicate JSON property {key!r}")
        properties[key] = value
    return properties


def is_iri(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s]+", value) is not None


def is_node_id(value):
    return is_iri(value) or isinstance(value, str) and re.fullmatch(r"_:[^\s]+", value) is not None


def encode_term(term):
    # Keep exact JSON numbers when serializing JSON-LD value objects into a multivalued CSV cell.
    fields = (
        json.dumps(key) + ":" + (str(value) if isinstance(value, Decimal) else json.dumps(value, ensure_ascii=False))
        for key, value in sorted(term.items())
    )
    return "{" + ",".join(fields) + "}"


def property_terms(nodes, predicate, key):
    terms = {}
    for node in nodes:
        values = node.get(predicate, [])
        if not isinstance(values, list):
            raise ValueError(f"{predicate} must be an expanded JSON-LD array")
        for term in values:
            if not isinstance(term, dict) or key not in term:
                raise ValueError(f"{predicate} must contain expanded JSON-LD {key} objects")
            value = term[key]
            if key == "@id" and not is_node_id(value):
                raise ValueError(f"{predicate} contains an invalid node identifier")
            if any(not isinstance(part, (str, bool, int, Decimal)) for part in term.values()):
                raise ValueError(f"{predicate} contains an unsupported non-scalar value object")
            terms[encode_term(term)] = term
    return [terms[encoded] for encoded in sorted(terms)]


def csv_cell(terms, key):
    if not terms:
        return None
    if len(terms) == 1:
        return terms[0][key]
    return "[" + ",".join(encode_term(term) for term in terms) + "]"


def one_iri(node, predicate):
    identifiers = {term["@id"] for term in property_terms([node], predicate, "@id")}
    if len(identifiers) != 1:
        raise ValueError(f"{predicate} must identify exactly one IRI")
    identifier = identifiers.pop()
    if not is_iri(identifier):
        raise ValueError(f"{predicate} must identify an absolute IRI")
    return identifier


def result_nodes(graph):
    results = []
    descriptions = {}
    for node in graph:
        if not isinstance(node, dict):
            raise ValueError("expanded JSON-LD graph entries must be node objects")
        types = node.get("@type", [])
        if not isinstance(types, list) or not all(isinstance(kind, str) for kind in types):
            raise ValueError("expanded JSON-LD @type must be an array of IRIs")
        if FTR + "TestResultSet" in types:
            continue
        if FTR + "TestResult" in types:
            results.append((node, FTR))
        elif DQV + "QualityMeasurement" in types:
            if any(PROV + rel in node for rel in ("wasDerivedFrom", "hadMember")):
                continue
            if DQV + "isMeasurementOf" not in node:
                raise ValueError("unsupported DQV measurement without dqv:isMeasurementOf")
            results.append((node, DQV))
        if any(kind in types for kind in (FTR + "Test", DQV + "Dimension")) and is_iri(node.get("@id")):
            descriptions.setdefault(node["@id"], []).append(node)

    if not results:
        raise ValueError("no supported FAIR-Checker individual test results (FTR or per-test DQV)")
    if len({representation for _, representation in results}) > 1:
        raise ValueError("mixed FTR and DQV individual results cannot be aligned in one assessment")
    return results, descriptions


def test_column_prefix(iri):
    short = iri.removeprefix(TEST_NAMESPACE)
    if iri.startswith(TEST_NAMESPACE) and re.fullmatch(r"[A-Za-z0-9_-]+", short):
        return f"test.{short}"
    return f"test.iri:{iri}"


def verified_group(iri, representation, attributions):
    if representation == FTR and iri.startswith(TEST_NAMESPACE):
        return VERIFIED_PRINCIPLES.get(iri.removeprefix(TEST_NAMESPACE))
    if representation == DQV:
        for namespace in LEGACY_NAMESPACES:
            if iri.startswith(namespace):
                return VERIFIED_PRINCIPLES.get(iri.removeprefix(namespace))
    if any(term["@id"] == CHECKER_AGENT for term in attributions):
        parsed = urlsplit(iri)
        marker = "/test/" if representation == FTR else "/eval/"
        if parsed.scheme in ("http", "https") and not (parsed.query or parsed.fragment) and marker in parsed.path:
            return VERIFIED_PRINCIPLES.get(parsed.path.rsplit(marker, 1)[1])
    return None


def declared_groups(terms):
    groups = set()
    for term in terms:
        iri = term["@id"]
        name = iri.removeprefix(FAIR_TERMS)
        if iri.startswith(FAIR_TERMS) and re.fullmatch(r"[FAIR](?:[1-9][0-9]*(?:\.[0-9]+)*)?", name):
            groups.add(name[0])
    return groups


def numerical_score(terms):
    if len(terms) != 1:
        return None
    term = terms[0]
    value = term["@value"]
    datatype = term.get("@type")
    if isinstance(value, str):
        if datatype not in NUMERIC_TYPES:
            return None
        value = value.strip()
        integer = r"[+-]?[0-9]+"
        decimal = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
        pattern = integer if datatype in INTEGER_TYPES else decimal
        if datatype in (XSD + "float", XSD + "double"):
            pattern += r"(?:[Ee][+-]?[0-9]+)?"
        if not re.fullmatch(pattern, value):
            return None
    elif type(value) is not int and not isinstance(value, Decimal):
        return None
    try:
        score = Decimal(value)
    except InvalidOperation:
        return None
    if not score.is_finite() or datatype in INTEGER_TYPES and score != score.to_integral_value():
        return None
    return score


def time_range(values, warnings):
    if not values:
        return None, None
    try:
        if not all(isinstance(value, str) and "T" in value for value in values):
            raise ValueError
        timestamps = sorted((datetime.fromisoformat(value), value) for value in values)
    except (ValueError, TypeError, OverflowError):
        warnings.append("test timestamps are invalid or mix offset-aware and offset-free values; range omitted")
        return None, None
    return timestamps[0][1], timestamps[-1][1]


def sum_scores(values):
    scores = [score for score, _ in values if score]
    if not scores:
        return Decimal(0)
    with localcontext() as context:
        largest = max(score.adjusted() for score in scores)
        smallest = min(score.as_tuple().exponent for score in scores)
        if largest > context.Emax or smallest < context.Emin:
            raise ValueError("a numerical score is outside the supported decimal range")
        context.prec = max(context.prec, largest - smallest + 1 + len(str(len(scores))))
        return sum(scores)


def assessment_row(path, source_file):
    with path.open(encoding="utf-8-sig") as handle:
        graph = json.load(
            handle, parse_float=Decimal, parse_constant=invalid_json_constant, object_pairs_hook=unique_json_properties
        )
    if not isinstance(graph, list) or not graph:
        raise ValueError("expected a non-empty expanded JSON-LD node array")
    results, descriptions = result_nodes(graph)
    row = dict.fromkeys(FIXED_COLUMNS)
    row["source_file"] = source_file
    scores = {group: [] for group in ("FAIR", "F", "A", "I", "R")}
    seen_tests = set()
    seen_results = set()
    timestamps = set()
    warnings = []

    for result, representation in results:
        legacy = representation == DQV
        target = one_iri(result, DQV + "computedOn" if legacy else FTR + "assessmentTarget")
        if row["assessment_target"] not in (None, target):
            raise ValueError("individual test results refer to different assessment targets")
        row["assessment_target"] = target
        iri = one_iri(result, DQV + "isMeasurementOf" if legacy else FTR + "outputFromTest")
        if iri in seen_tests:
            raise ValueError(f"multiple individual results for test {iri}")
        seen_tests.add(iri)
        identifier = result.get("@id")
        if identifier is not None:
            if not is_node_id(identifier):
                raise ValueError("invalid individual result @id")
            if identifier in seen_results:
                raise ValueError(f"individual result @id reused across tests: {identifier}")
            seen_results.add(identifier)

        prefix = test_column_prefix(iri)
        row[f"{prefix}.iri"] = iri
        row[f"{prefix}.result_id"] = identifier
        reported = property_terms([result], DQV + "value" if legacy else PROV + "value", "@value")
        row[f"{prefix}.score"] = csv_cell(reported, "@value")
        completion = [] if legacy else property_terms([result], FTR + "completion", "@value")
        row[f"{prefix}.completion"] = csv_cell(completion, "@value")
        provenance = {name: property_terms([result], predicate, key) for name, predicate, key in RESULT_PROPERTIES}
        for name, _, key in RESULT_PROPERTIES:
            row[f"{prefix}.{name}"] = csv_cell(provenance[name], key)
        timestamps.update(term["@value"] for term in provenance["generated_at"])

        test_nodes = descriptions.get(iri, [])
        metadata = {}
        for name, ftr_predicate, legacy_predicate, key in DESCRIPTION_PROPERTIES:
            metadata[name] = property_terms(test_nodes, legacy_predicate if legacy else ftr_predicate, key)
            row[f"{prefix}.{name}"] = csv_cell(metadata[name], key)

        test_versions = property_terms(test_nodes, DCAT + "version", "@value")
        if test_versions:
            row[f"{prefix}.version"] = csv_cell(test_versions, "@value")

        score = numerical_score(reported)
        if score is None:
            if reported:
                warnings.append(f"score for {iri} is multivalued or non-numeric; excluded from aggregates")
            continue
        group = verified_group(iri, representation, provenance["attributed_to"])
        verified_scale = group is not None and score in (0, 1, 2)
        if group and not verified_scale:
            warnings.append(f"score for {iri} falls outside 0/1/2; maximum and percentage unavailable for its groups")
        declared = declared_groups(metadata["fair_principle"])
        if group and declared and group not in declared:
            warnings.append(f"conflicting FAIR principle mapping for {iri}; omitted from principle aggregates")
            declared.clear()
        elif group:
            declared.add(group)

        scores["FAIR"].append((score, verified_scale))
        for category in declared:
            scores[category].append((score, verified_scale))

    row["derived.test_count"] = len(seen_tests)
    row["derived.scored_test_count"] = len(scores["FAIR"])
    for group, values in scores.items():
        if values:
            earned = sum_scores(values)
            row[f"derived.{group}.score_earned"] = earned
            if all(verified for _, verified in values):
                maximum = 2 * len(values)
                row[f"derived.{group}.score_total"] = maximum
                row[f"derived.{group}.score_percent"] = earned * 100 / maximum

    row["earliest_test_generated_at"], row["latest_test_generated_at"] = time_range(timestamps, warnings)
    versions = {}
    for namespace in ("http://schema.org/", "https://schema.org/"):
        for term in property_terms([node for node, _ in results], namespace + "softwareVersion", "@value"):
            versions[encode_term(term)] = term
    if versions:
        row["software_version"] = csv_cell([versions[key] for key in sorted(versions)], "@value")
    return row, warnings


def export_assessments(source, output):
    if not source.is_dir():
        raise OSError(f"input is not a directory: {source}")
    paths = sorted(
        (item for item in source.rglob("fair-checker.jsonld", case_sensitive=True) if item.is_file()),
        key=lambda item: item.relative_to(source).as_posix(),
    )
    if not paths:
        raise OSError(f"no fair-checker.jsonld assessment files found in {source}")

    rows = []
    for path in paths:
        source_file = path.relative_to(source).as_posix()
        try:
            row, warnings = assessment_row(path, source_file)
        except (OSError, ValueError, RecursionError, ArithmeticError) as exc:
            print(f"Could not export {source_file!r}: {exc}", file=sys.stderr)
            continue
        rows.append(row)
        for warning in sorted(set(warnings)):
            print(f"Warning for {source_file!r}: {warning}", file=sys.stderr)

    if rows:
        fields = set().union(*(row.keys() for row in rows))
        columns = (*FIXED_COLUMNS, *sorted(fields.difference(FIXED_COLUMNS)))
        with output.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        print(f"Exported {len(rows)}/{len(paths)} FAIR-Checker assessments to {output}.")
    else:
        print(f"Could not export any of the {len(paths)} FAIR-Checker assessment files.", file=sys.stderr)
    return 0 if len(rows) == len(paths) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="directory to search recursively for fair-checker.jsonld")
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
