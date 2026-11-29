"""Load local checkouts and label manifests without fetching or executing benchmark code."""

import csv
from pathlib import Path

from ..schema import EvalCase, ExpectedFinding, SuiteManifest

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def _manifest(path: Path, suite: str) -> list[EvalCase]:
    data = SuiteManifest.model_validate_json(path.read_bytes())
    if data.suite_name != suite:
        raise ValueError(f"{path} declares {data.suite_name!r}, expected {suite!r}")
    for case in data.cases:
        case.repo_path = str((path.parent / case.repo_path).resolve())
    return data.cases


def load_golden_suite(fixtures_dir: str | Path = FIXTURES_DIR) -> list[EvalCase]:
    """Resolve snapshots relative to the manifest; validate their availability at run time."""
    root = Path(fixtures_dir)
    path = root / "golden_v1" / "manifest.json"
    if not path.is_file() and (root / "manifest.json").is_file():
        path = root / "manifest.json"
    return _manifest(path, "golden_v1")


def _overlay(root: Path) -> Path:
    path = root / "eval-manifest.json"
    return (
        root / "manifest.json" if not path.exists() and (root / "manifest.json").is_file() else path
    )


def _prepared_suite(directory: str | Path, suite: str, url: str) -> list[EvalCase]:
    path = _overlay(Path(directory))
    if not path.is_file():
        raise FileNotFoundError(
            f"{suite} needs {path} with suite_name={suite!r} and a cases array of EvalCase labels. "
            f"Point each repo_path at its local source snapshot. Upstream: {url}"
        )
    return _manifest(path, suite)


def load_owasp_benchmark_dir(directory: str | Path) -> list[EvalCase]:
    """Read expectedresults-*.csv from either official OWASP checkout.

    https://github.com/OWASP-Benchmark/BenchmarkJava
    https://github.com/OWASP-Benchmark/BenchmarkPython

    Each row evaluates its labeled source file in isolation. A prepared manifest
    can select multi-file snapshots with helpers when repository context is needed.
    """
    root = Path(directory).resolve()
    if _overlay(root).is_file():
        return _manifest(_overlay(root), "owasp_benchmark")
    scorecards = sorted(root.glob("expectedresults-*.csv"))
    if len(scorecards) != 1:
        raise ValueError(
            f"Expected one OWASP expectedresults-*.csv in {root}, found {len(scorecards)}"
        )
    source_dir, ext, language = root / "src/main/java", ".java", "java"
    if (root / "testcode").is_dir():
        source_dir, ext, language = root / "testcode", ".py", "python"
    sources = {p.stem: p for p in source_dir.rglob(f"BenchmarkTest*{ext}")}
    cases = []
    with scorecards[0].open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.reader(stream):
            if not row or row[0].lstrip().startswith("#"):
                continue
            if len(row) < 4:
                raise ValueError(f"Incomplete OWASP label in {scorecards[0]}: {row}")
            name, category, real, cwe = (s.strip() for s in row[:4])
            if name not in sources or real.lower() not in {"true", "false"} or not cwe.isdecimal():
                raise ValueError(
                    f"Invalid OWASP label or missing source in {scorecards[0]}: {name}"
                )
            source = sources[name]
            positive = real.lower() == "true"
            cwe_id = f"CWE-{int(cwe)}"
            label = ExpectedFinding(
                id=name, vulnerability_type=category, cwe_id=cwe_id, file_path=source.name
            )
            cases.append(
                EvalCase(
                    case_id=f"{language}-{name}",
                    name=name,
                    language=language,
                    source_benchmark="owasp_benchmark",
                    repo_path=str(source),
                    is_negative_control=not positive,
                    expected_findings=[label] if positive else [],
                    forbidden_cwe_or_types=[] if positive else [cwe_id],
                )
            )
    return SuiteManifest(suite_name="owasp_benchmark", cases=cases).cases


def load_openssf_cve_dir(directory: str | Path) -> list[EvalCase]:
    """Load an eval-manifest.json indexing locally prepared vulnerable and fixed snapshots.

    Both members share a pair_id; mark the fixed member as a negative control.
    https://github.com/ossf-cve-benchmark/ossf-cve-benchmark
    """
    return _prepared_suite(
        directory, "openssf_cve", "https://github.com/ossf-cve-benchmark/ossf-cve-benchmark"
    )


def load_cwe_bench_java_dir(directory: str | Path) -> list[EvalCase]:
    """Load an eval-manifest.json with labeled Java locations and local project snapshots.

    https://github.com/iris-sast/cwe-bench-java
    """
    return _prepared_suite(
        directory, "cwe_bench_java", "https://github.com/iris-sast/cwe-bench-java"
    )


def load_ase_dir(directory: str | Path) -> list[EvalCase]:
    """Load an eval-manifest.json for locally materialized A.S.E static-evaluation samples.

    https://github.com/Tencent/AICGSecEval
    """
    return _prepared_suite(directory, "ase", "https://github.com/Tencent/AICGSecEval")


EXTERNAL_SUITES = {
    "owasp_benchmark": load_owasp_benchmark_dir,
    "openssf_cve": load_openssf_cve_dir,
    "cwe_bench_java": load_cwe_bench_java_dir,
    "ase": load_ase_dir,
}
