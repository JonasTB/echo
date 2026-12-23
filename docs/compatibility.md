# Compatibility

Declared requirements and checked environments are not the same thing.

## Declared for v1.2.1

- Apple silicon Mac.
- Python 3.11 or newer, from Homebrew. `/usr/bin/python3` is too old for the documented install.
- One TURZX 5.2 inch panel.
- Ombro Screen at `f48d6a44bbb059930d7a136ab64c4a6363cdff53`.
- Dependency hashes in `requirements-demo.txt` for macOS on Apple silicon.

The install document states those requirements. It does not claim other operating systems or other CPU architectures.

## Checked for the reference install

The full reference install of v1.0.0 was checked on:

- Apple silicon (M4).
- macOS 27.3.
- Python 3.14.7 for the installed service.

That is the only validated environment. No other Python version and no other platform is claimed here, even if a unit test once ran there.

v1.1.0, v1.2.0, and v1.2.1 keep the same installer options, driver, and dependencies. What was checked on the panel is in the notes of each release.

## What CI checks

The hosted workflow, on macOS arm64 with Python 3.14.7, checks:

- the unit suite, with no unexpected skips;
- the three driver files of the pinned Ombro checkout, obtained from its public repository;
- hash-pinned installs for the runner platform;
- tests that run with mocks and fixtures and do not open a physical panel, the operational OpenBot database, or provider credentials;
- assets, and the installer in a simulated home directory.

CI does not prove a real panel, a real LaunchAgent, or a real provider. Benchmarks and manual tools stay outside the required gate. Details: [ci.md](ci.md).

## Português

O que o projeto declara não é o que já foi comprovado.

Declarado: Mac Apple silicon, Python 3.11 ou mais novo, uma TURZX de 5,2 polegadas, Ombro no commit pinado e hashes de dependência para macOS em Apple silicon.

Comprovado na instalação completa de referência da v1.0.0: Apple silicon (M4), macOS 27.3 e Python 3.14.7 no serviço. Não há afirmação de suporte para outra versão de Python nem para outra plataforma. A v1.1.0, a v1.2.0 e a v1.2.1 mantêm as opções do instalador, o driver e as dependências. O que foi conferido na tela está nas notas de cada release.

A CI hospedada, em macOS arm64 com Python 3.14.7, verifica a suíte, o driver pinado, os hashes da plataforma do runner, os assets e o instalador em uma pasta simulada, sem tela física, sem banco operacional e sem credencial. Ela não prova uma tela, um LaunchAgent nem um provedor reais. Detalhes: [ci.md](ci.md).
