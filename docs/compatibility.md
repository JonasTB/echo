# Compatibility

Declared requirements and checked environments are not the same thing.

## Declared for v1.0.0

- Apple silicon Mac.
- Python 3.11 or newer, from Homebrew. `/usr/bin/python3` is too old for the documented install.
- One TURZX 5.2 inch panel.
- Ombro Screen at `f48d6a44bbb059930d7a136ab64c4a6363cdff53`.
- Dependency hashes in `requirements-demo.txt` for macOS on Apple silicon.

The install document states those requirements. It does not claim other operating systems or other CPU architectures.

## Checked for the reference install

The full reference install of this release was checked on:

- Apple silicon (M4).
- macOS 27.3.
- Python 3.14.7 for the installed service.

That is the environment this tree may call validated. No other Python version and no other platform is claimed here, even if a unit test once ran there.

## What CI still has to prove

A future CI job, not this checkpoint, should show:

- the unit suite, with no unexpected skips;
- `verify-driver` against the pinned Ombro checkout, obtained without a private machine path;
- hash-pinned installs for the runner platform, or an explicit skip when the wheel hashes do not match that platform;
- tests that run with mocks and fixtures and do not open a physical panel, the operational OpenBot database, or provider credentials;
- asset and installer checks in a simulated home directory.

Until that job exists, those items stay unchecked. Benchmarks and manual tools stay outside the required CI gate.

## Português

O que o projeto declara não é o que já foi comprovado.

Declarado: Mac Apple silicon, Python 3.11 ou mais novo, uma TURZX de 5,2 polegadas, Ombro no commit pinado e hashes de dependência para macOS em Apple silicon.

Comprovado na instalação completa de referência: Apple silicon (M4), macOS 27.3 e Python 3.14.7 no serviço. Não há afirmação de suporte para outra versão de Python nem para outra plataforma.

A CI futura é quem deve provar a suíte, o driver pinado, os hashes da plataforma do runner e os testes sem tela física, sem banco operacional e sem credencial. Isso não faz parte deste checkpoint.
