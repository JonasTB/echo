# Continuous integration

Quality validation only. The workflow `.github/workflows/ci.yml` does not deploy, install, release, publish, or write to the repository. It runs on one hosted runner, `macos-15` (Apple silicon), with Python `3.14.7`, the version the full install was checked on.

Triggers: a push to `main` or to any `maintenance/**` branch, which is the acceptance run, and a pull request that targets one of them, which is advisory. Tags do not start it, so a release tag must point to a commit that already passed on `main`.

## What it checks

| Step | Gate |
|---|---|
| Install | Wheels from `requirements-demo.txt`, `--require-hashes --only-binary=:all:`, in a fresh venv. No new dependency. |
| Helper self-tests | `ci/test_ci_suite.py`: the gate itself is tested, including the negative cases. |
| Preflight | Darwin/arm64, Python exactly 3.14.7, the six pinned wheels, Ombro commit `f48d6a44bbb059930d7a136ab64c4a6363cdff53` clean and detached, the three driver files equal to `OMBRO_PINS`. Anything missing is a failure, never a skip. |
| Static | Python syntax of every tracked module, `bash -n` of the shell scripts, JSON validity, `docs/assets/SHA256SUMS`. |
| Suite | `unittest` discovery of `tests/`: exactly the total and the per-module counts in `ci/expected.json`. Failures, errors, unexpected skips, and expected-failure markers fail the run. Counters, the ten slowest tests, informative line coverage, and timing go to the job summary. |
| Clean tree | The tests must leave the working tree untouched. |

Installer tests run inside the suite, against a fake `launchctl` and temporary directories. No real service, USB device, credential, or operating database is used. Benchmarks and physical checks (`tests/bench_*.py`, `check_*launchagent.py`, `capture_harness.py`, `render_cp015.py`, `neutral_off.py`) are not collected by `test_*.py` and stay manual.

## Changing an expectation

`ci/expected.json` holds the case count, the per-module counts, the allowed skips (empty), the Python version, and the Ombro commit. The Ombro commit also appears as `ref:` in the workflow; a self-test fails if the two differ. A change to any of these is a reviewed edit, never an automatic one. The driver hashes live only in `echo_screen.py`, and the wheel pins only in `requirements-demo.txt`.

## Coverage

Line coverage is a reference, with no minimum. It uses `sys.monitoring` from the standard library, so no dependency is added. It measures the top-level `echo_*.py` modules in the test process only. Code that runs in subprocesses is not counted.

## Português

Integração contínua só de validação: sem deploy, instalação, release, publicação ou escrita no repositório. Um runner `macos-15` (Apple silicon) com Python `3.14.7`. Ela roda em push para `main` ou para qualquer branch `maintenance/**` (a execução de aceite) e em pull request para uma delas (informativa). Tags não a disparam; por isso, a tag de uma release deve apontar para um commit já aprovado na `main`. O driver do Ombro é obtido no commit pinado e conferido pelos três SHA-256; se faltar, a execução falha antes da suíte. A suíte deve descobrir exatamente os casos listados em `ci/expected.json` e não pode ter falhas, erros nem skips inesperados. A cobertura é só uma referência, sem piso. Para mudar uma expectativa, edite `ci/expected.json` em uma revisão.
