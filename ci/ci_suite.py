#!/usr/bin/env python3
"""Echo CI quality gate (CP 025). Standard library only; never imported by the product.

Subcommands (run from anywhere; the repository root is this file's parent's parent):
  preflight  runner, exact Python, pinned wheels, pinned Ombro commit and driver hashes
  static     syntax of Python and shell, JSON files, docs/assets/SHA256SUMS
  suite      preflight + discovery check + full unittest run + counters + informative coverage

Exit code 0 = every gate passed; 1 = a gate failed; 2 = bad usage.
A missing driver or dependency is always a failure, never a skip.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
import time
import unittest
from collections import defaultdict
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
DRIVER_FILES = ("logging_config.py", "usb_direto.py", "tur_usb.py")


class Gate(Exception):
    """A quality gate failed."""


def load_expected() -> dict:
    return json.loads((HERE / "expected.json").read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tracked_files(repo: Path = REPO) -> List[str]:
    if not (repo / ".git").exists():   # pre-commit candidate copy only; in CI the checkout always has .git
        skip = {".git", "__pycache__", "ombro-src"}
        return sorted(str(p.relative_to(repo)) for p in repo.rglob("*") if p.is_file() and not skip & set(p.relative_to(repo).parts))
    out = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in out.stdout.decode().split("\0") if p]


# ------------------------------------------------------------------ preflight
def parse_requirements(text: str) -> Dict[str, str]:
    pins = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+)==(\S+)\s", line)
        if m:
            pins[m.group(1)] = m.group(2)
    return pins


def ombro_pins(echo_demo: Path) -> Dict[str, str]:
    """OMBRO_PINS read by AST from the product source, so there is a single source of truth."""
    for node in ast.parse(echo_demo.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "OMBRO_PINS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise Gate("OMBRO_PINS não encontrado em echo_demo.py")


def check_runner(expected: dict, system: Optional[str] = None, machine: Optional[str] = None) -> str:
    system, machine = system or platform.system(), machine or platform.machine()
    want = expected["runner"]
    if (system, machine) != (want["system"], want["machine"]):
        raise Gate(f"runner inesperado: {system}/{machine}; esperado {want['system']}/{want['machine']}")
    return f"{system}/{machine}"


def check_python(expected: dict, version: Optional[str] = None) -> str:
    version = version or platform.python_version()
    if version != expected["python"]:
        raise Gate(f"Python {version}; esperado exatamente {expected['python']}")
    return version


def check_requirements(pins: Dict[str, str], lookup: Callable[[str], str] = importlib.metadata.version) -> List[str]:
    if not pins:
        raise Gate("nenhum pin lido de requirements-demo.txt")
    seen = []
    for name, want in sorted(pins.items()):
        try:
            got = lookup(name)
        except importlib.metadata.PackageNotFoundError:
            raise Gate(f"dependência obrigatória ausente: {name}=={want}") from None
        if got != want:
            raise Gate(f"dependência {name}: instalada {got}; pinada {want}")
        seen.append(f"{name}=={got}")
    return seen


def check_ombro(directory: Optional[str], pins: Dict[str, str], commit: str, git_check: bool = True) -> str:
    if not directory:
        raise Gate("ECHO_OMBRO_SRC não definido: driver do Ombro ausente")
    d = Path(directory)
    if not d.is_dir():
        raise Gate(f"driver do Ombro ausente: {d} não é uma pasta")
    for name in DRIVER_FILES:
        if name not in pins:
            raise Gate(f"OMBRO_PINS não lista {name}")
    for name, want in pins.items():
        f = d / name
        if f.is_symlink() or not f.is_file():
            raise Gate(f"driver do Ombro incompleto: falta {name}")
        if sha256_file(f) != want:
            raise Gate(f"driver do Ombro: SHA-256 de {name} difere do pino")
    if git_check:
        if not (d / ".git").exists():
            raise Gate("checkout do Ombro sem .git: não dá para provar o commit")
        head = subprocess.run(["git", "-C", str(d), "rev-parse", "HEAD"], capture_output=True, text=True)
        if head.returncode != 0 or head.stdout.strip() != commit:
            raise Gate(f"Ombro em {head.stdout.strip() or '?'}; esperado {commit}")
        dirty = subprocess.run(["git", "-C", str(d), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True)
        if dirty.returncode != 0 or dirty.stdout.strip():
            raise Gate("checkout do Ombro não está limpo")
    return commit


def preflight(expected: Optional[dict] = None, repo: Path = REPO, ombro: Optional[str] = None) -> List[str]:
    expected = expected or load_expected()
    ombro = ombro if ombro is not None else os.environ.get("ECHO_OMBRO_SRC")
    lines = ["runner " + check_runner(expected), "python " + check_python(expected)]
    lines += check_requirements(parse_requirements((repo / "requirements-demo.txt").read_text(encoding="utf-8")))
    sys.path.insert(0, str(repo))
    try:
        import echo_mascots  # noqa: PLC0415
        if not echo_mascots.available():
            raise Gate("pacote mascotinhos instalado, mas indisponível para o Echo")
    except ImportError as e:
        raise Gate(f"módulo obrigatório não importa: {e}") from None
    lines.append("echo_mascots.available() = True")
    commit = check_ombro(ombro, ombro_pins(repo / "echo_demo.py"), expected["ombro_commit"])
    lines.append(f"ombro {commit} + 3 SHA-256 conferidos")
    return lines


# --------------------------------------------------------------------- static
def check_python_syntax(repo: Path, files: Iterable[str]) -> int:
    n = 0
    for rel in files:
        p = repo / rel
        if p.is_symlink() or not p.is_file():
            continue
        head = p.read_bytes()[:200].split(b"\n", 1)[0]
        if rel.endswith(".py") or (head.startswith(b"#!") and b"python" in head):
            try:
                compile(p.read_text(encoding="utf-8"), rel, "exec")
            except SyntaxError as e:
                raise Gate(f"sintaxe Python inválida em {rel}: linha {e.lineno}") from None
            n += 1
    return n


def check_shell_syntax(repo: Path, files: Iterable[str]) -> int:
    n = 0
    for rel in files:
        p = repo / rel
        if p.is_symlink() or not p.is_file():
            continue
        head = p.read_bytes()[:100].split(b"\n", 1)[0]
        if rel.endswith(".sh") or (head.startswith(b"#!") and (b"bash" in head or head.endswith(b"/sh"))):
            r = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
            if r.returncode != 0:
                raise Gate(f"sintaxe shell inválida em {rel}: {r.stderr.strip()[:200]}")
            n += 1
    return n


def check_json(repo: Path, files: Iterable[str]) -> int:
    n = 0
    for rel in files:
        if rel.endswith(".json"):
            try:
                json.loads((repo / rel).read_text(encoding="utf-8"))
            except ValueError as e:
                raise Gate(f"JSON inválido em {rel}: {e}") from None
            n += 1
    return n


def check_assets(assets: Path) -> int:
    sums = assets / "SHA256SUMS"
    if not sums.is_file():
        raise Gate("docs/assets/SHA256SUMS ausente")
    listed: Dict[str, str] = {}
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        m = re.match(r"^([0-9a-f]{64})  ([^/\\]+)$", line)
        if not m:
            raise Gate(f"linha inválida em SHA256SUMS: {line[:80]!r}")
        listed[m.group(2)] = m.group(1)
    present = {p.name for p in assets.iterdir() if p.is_file() and p.name != "SHA256SUMS"}
    if present != set(listed):
        raise Gate(f"ativos divergem de SHA256SUMS: sem soma {sorted(present - set(listed))}, sem arquivo {sorted(set(listed) - present)}")
    for name, want in listed.items():
        if sha256_file(assets / name) != want:
            raise Gate(f"SHA-256 do ativo {name} difere de SHA256SUMS")
    return len(listed)


def static(repo: Path = REPO) -> List[str]:
    files = tracked_files(repo)
    return [f"python {check_python_syntax(repo, files)} arquivos", f"shell {check_shell_syntax(repo, files)} scripts (bash -n)",
            f"json {check_json(repo, files)} arquivos", f"ativos {check_assets(repo / 'docs' / 'assets')} conferidos"]


# ------------------------------------------------------------------- coverage
class LineCoverage:
    """Informative in-process line coverage using sys.monitoring (3.12+). Subprocesses are not measured."""

    def __init__(self, repo: Path, names: Iterable[str]):
        self.targets = {os.path.realpath(repo / n): n for n in names}
        self.hits: Dict[str, set] = defaultdict(set)
        self._cache: Dict[str, Optional[str]] = {}
        self._mon = sys.monitoring

    def _line(self, code, line):
        fn = code.co_filename
        if fn not in self._cache:
            self._cache[fn] = self.targets.get(os.path.realpath(fn)) if os.path.isabs(fn) else None
        name = self._cache[fn]
        if name is not None:
            self.hits[name].add(line)
        return self._mon.DISABLE

    def start(self):
        m = self._mon
        m.use_tool_id(m.COVERAGE_ID, "echo-ci-coverage")
        m.register_callback(m.COVERAGE_ID, m.events.LINE, self._line)
        m.set_events(m.COVERAGE_ID, m.events.LINE)

    def stop(self):
        m = self._mon
        m.set_events(m.COVERAGE_ID, 0)
        m.register_callback(m.COVERAGE_ID, m.events.LINE, None)
        m.free_tool_id(m.COVERAGE_ID)

    @staticmethod
    def executable_lines(source: str, name: str) -> set:
        lines: set = set()

        def walk(code):
            lines.update(l for _, _, l in code.co_lines() if l)
            for c in code.co_consts:
                if hasattr(c, "co_lines"):
                    walk(c)
        walk(compile(source, name, "exec"))
        return lines

    def report(self, repo: Path) -> Tuple[List[Tuple[str, int, int]], float]:
        rows = []
        for real, name in sorted(self.targets.items(), key=lambda kv: kv[1]):
            execl = self.executable_lines((repo / name).read_text(encoding="utf-8"), name)
            rows.append((name, len(execl & self.hits.get(name, set())), len(execl)))
        total_hit, total = sum(r[1] for r in rows), sum(r[2] for r in rows)
        return rows, (100.0 * total_hit / total if total else 0.0)


# ---------------------------------------------------------------------- suite
def flatten(suite) -> Iterable[unittest.TestCase]:
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from flatten(t)
        else:
            yield t


def discover(tests_dir: Path) -> List[unittest.TestCase]:
    loader = unittest.TestLoader()
    suite = loader.discover(str(tests_dir))   # same as: python -m unittest discover -s tests
    if loader.errors:
        raise Gate(f"descoberta falhou em {len(loader.errors)} módulo(s): {loader.errors[0].strip().splitlines()[-1][:160]}")
    cases = list(flatten(suite))
    broken = [c.id() for c in cases if type(c).__name__ == "_FailedTest" or c.id().startswith("unittest.loader.")]
    if broken:
        raise Gate(f"casos de descoberta quebrados: {broken[:3]}")
    return cases


def check_discovery(cases: List[unittest.TestCase], total: int, per_module: Optional[Dict[str, int]]) -> Dict[str, int]:
    counts: Dict[str, int] = defaultdict(int)
    for c in cases:
        counts[type(c).__module__] += 1
    if len(cases) != total:
        raise Gate(f"descobertos {len(cases)} casos; esperado {total}")
    if per_module is not None and dict(counts) != per_module:
        diff = {m: (counts.get(m, 0), per_module.get(m)) for m in sorted(set(counts) | set(per_module)) if counts.get(m, 0) != per_module.get(m)}
        raise Gate(f"contagem por módulo diverge (obtido, esperado): {diff}")
    return dict(counts)


class _Result(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.skip_detail: List[Tuple[str, str]] = []

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.skip_detail.append((test.id(), reason))


def run_suite(tests_dir: Path, total: int, per_module: Optional[Dict[str, int]], allowed_skips: List[dict],
              stream=None, coverage: Optional[LineCoverage] = None) -> dict:
    cases = discover(tests_dir)
    modules = check_discovery(cases, total, per_module)
    suite = unittest.TestSuite(cases)
    runner = unittest.TextTestRunner(stream=stream or sys.stdout, verbosity=2, resultclass=_Result, durations=10)
    t0 = time.monotonic()
    if coverage:
        coverage.start()
    try:
        res = runner.run(suite)
    finally:
        if coverage:
            coverage.stop()
    dur = time.monotonic() - t0
    skipped = len(res.skipped)
    xfail, xpass = len(res.expectedFailures), len(res.unexpectedSuccesses)
    passed = res.testsRun - len(res.failures) - len(res.errors) - skipped - xfail - xpass
    allowed = {(a["id"], a["reason"]) for a in allowed_skips}
    unexpected = [(i, r) for i, r in res.skip_detail if (i, r) not in allowed]
    report = {"discovered": len(cases), "ran": res.testsRun, "passed": passed, "failures": len(res.failures),
              "errors": len(res.errors), "skipped": skipped, "expected_failures": xfail, "unexpected_successes": xpass,
              "unexpected_skips": [{"id": i, "reason": r} for i, r in unexpected], "duration_s": round(dur, 1),
              "modules": modules}
    problems = []
    if res.testsRun != len(cases):
        problems.append(f"executados {res.testsRun} de {len(cases)} descobertos")
    if res.failures or res.errors:
        problems.append(f"{len(res.failures)} falhas e {len(res.errors)} erros")
    if xpass or xfail:
        problems.append("expectedFailure/unexpectedSuccess não previstos")
    if unexpected:
        problems.append(f"{len(unexpected)} skip(s) inesperado(s): {unexpected[:3]}")
    report["problems"] = problems
    return report


def summary_markdown(report: dict, pre: List[str], stat: List[str], cov: Optional[Tuple[list, float]]) -> str:
    r = report
    out = ["## Echo CI (CP 025)", "", "| Contador | Valor |", "|---|---|"]
    for k, label in (("discovered", "Descobertos"), ("ran", "Executados"), ("passed", "Aprovados"), ("failures", "Falhas"),
                     ("errors", "Erros"), ("skipped", "Ignorados"), ("expected_failures", "Falhas esperadas"),
                     ("unexpected_successes", "Sucessos inesperados")):
        out.append(f"| {label} | {r[k]} |")
    out.append(f"| Skips inesperados | {len(r['unexpected_skips'])} |")
    out.append(f"| Duração da suíte | {r['duration_s']} s |")
    out += ["", "**Preflight**: " + "; ".join(pre), "", "**Estático**: " + "; ".join(stat)]
    if r["unexpected_skips"]:
        out += ["", "**Skips inesperados**:"] + [f"- `{s['id']}`: {s['reason']}" for s in r["unexpected_skips"]]
    out += ["", "**Por módulo**: " + ", ".join(f"{m.replace('test_echo_', '')}={n}" for m, n in sorted(r["modules"].items()))]
    if cov:
        rows, pct = cov
        out += ["", f"### Cobertura de linhas (informativa, em processo, sem piso): {pct:.1f}%", "", "| Arquivo | Linhas cobertas | Executáveis |", "|---|---|---|"]
        out += [f"| `{n}` | {h} | {t} |" for n, h, t in rows]
    return "\n".join(out) + "\n"


def cmd_suite(args) -> int:
    expected = load_expected()
    t0 = time.monotonic()
    pre = preflight(expected)
    stat = static()
    sys.path.insert(0, str(REPO))
    os.chdir(REPO)
    prod = [f for f in tracked_files() if f.endswith(".py") and "/" not in f]
    cov = LineCoverage(REPO, prod)
    report = run_suite(REPO / "tests", expected["tests_total"], expected["tests_per_module"], expected["allowed_skips"], coverage=cov)
    report["total_workflow_step_s"] = round(time.monotonic() - t0, 1)
    covrep = cov.report(REPO)
    md = summary_markdown(report, pre, stat, covrep)
    print("\n" + md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(md)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
    if report["problems"]:
        print("GATE FALHOU: " + " | ".join(report["problems"]))
        return 1
    print("GATE OK")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight")
    sub.add_parser("static")
    s = sub.add_parser("suite")
    s.add_argument("--json", help="write the machine-readable report to this path")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "preflight":
            print("\n".join(preflight()))
        elif args.cmd == "static":
            print("\n".join(static()))
        else:
            return cmd_suite(args)
    except Gate as e:
        print(f"::error::GATE FALHOU: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
