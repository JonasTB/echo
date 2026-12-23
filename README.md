# OpenBot Echo

Every agent. Every event. In sight.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/echo-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/echo-logo-light.svg">
  <img alt="OpenBot Echo" src="docs/assets/echo-logo-light.svg" width="320">
</picture>

Echo is a local, read-only monitor for one TURZX 5.2 inch USB panel. It draws the members of one OpenBot channel as orbital Mission Control, with the state of each agent in any channel or private chat. It does not send prompts, change tasks, or keep conversation text.

![Synthetic demo. Mission Control with six agents, and CPU and RAM in the channel bar. The four supported cards are Antigravity, Codex, Grok, and OpenCode Go. Claude is shown as unavailable.](docs/assets/hero-mission-control.png)

![Synthetic demo, 2 frames per second. The same panel in motion.](docs/assets/mission-control.gif)

All pictures are drawn by the Echo v1.2.0 renderer with sample data. They are not live captures.

## Synthetic episodes

These two loops show the other states.

![Synthetic demo. Waiting, quiet, doze, and transitions.](docs/assets/demo-mission-control.gif)

![Synthetic demo. Source unavailable, then automatic recovery.](docs/assets/demo-source-recovery.gif)

Shapes and states: [docs/mascotinhos.md](docs/mascotinhos.md).

## On the panel

| On screen | Meaning |
|---|---|
| Working | The agent has a turn running, in any channel or private chat. Same expression on every shape. |
| ESPERANDO VOCÊ | The agent has a question waiting for you, in any channel or private chat. |
| UNKNOWN | Quiet for five minutes, then a decorative doze. The label stays UNKNOWN. |
| Source unavailable | Still pose. Previous activity is hidden. Echo keeps running. |
| Provider Usage | Grok, Codex, OpenCode Go, and Antigravity. |

The live footer can also show Claude as unavailable. Claude is not a supported provider in v1.2.1.

## How it fits

The channel you choose defines who is on the panel. States are global for each agent. The lines between agents show only work inside the chosen channel.

```mermaid
flowchart LR
  channel[Members of one OpenBot channel, active anywhere] --> read[About once a second]
  read --> picture[Orbital picture]
  tools[Grok, Codex, OpenCode Go, Antigravity] --> picture
  picture --> panel[TURZX 5.2 inch]
```

One process owns the panel. [docs/architecture.md](docs/architecture.md).

## Install

Apple silicon, Python 3.11 or newer, Ombro Screen `f48d6a44`. Steps, customization, commands, and uninstall: [docs/install.md](docs/install.md).

```sh
./install.sh --channel-id CHANNEL --ombro-src ../ombro-screen
```

Optional shapes stay on that Mac, in `identities.json`, mode `0600`.

## Diagnostics

`echoctl status --verbose` adds service facts and the last event Echo logged for each provider. Synthetic example:

```text
Echo ativo.

Serviço agora:
  arquivo do serviço: encontrado
  registro no launchd: encontrado
  processo: em execução
  log atual: lido

Provedores (o último evento é histórico e não comprova o estado atual):
  Grok
    último evento registrado: consulta bem-sucedida
    estado atual: sem informação
  Antigravity
    último evento registrado: falha: tempo esgotado
    estado atual: sem informação
  Codex
    último evento registrado: recuperação: consulta bem-sucedida depois de uma falha registrada
    estado atual: sem informação
  OpenCode Go
    último evento registrado: sem informação
    estado atual: sem informação
```

- **History, not current state.** An old success does not prove that a provider works now, so the current state (`estado atual`) is always `sem informação` (no information). The command never contacts a provider.
- **Only changes are logged.** A repeated result adds no line. The event is not the last query, and no time is shown.
- **Short memory.** Only the end of the current `echo.log` is read, at most 64 KiB and 500 lines. Log rotation or many newer lines can hide an event, which then reads `sem informação`.
- **Fixed labels.** Log text is never repeated. Unknown or damaged lines are ignored.

Without `--verbose`, the output is unchanged. Exit codes are the same in both forms. Service setup and commands: [docs/install.md](docs/install.md).

## Limits

No Claude Code card. No 3.5 inch panel. No Intel Mac. A missing panel or source waits 1, 2, 4, then 5 seconds.

## License

MIT. `Copyright (c) 2026 Jonas Timbaúba`. Credits: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Portuguese: [README.pt-BR.md](README.pt-BR.md).
