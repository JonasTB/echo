# Architecture

Echo is a read-only display. One process owns the USB panel. It reads the selected OpenBot channel about once a second and draws the latest picture at 15 frames per second.

![Synthetic demo. Reference of the four visual states.](assets/states-gallery.png)

```mermaid
flowchart LR
  channel[OpenBot channel, read only] -->|about 1 s| stream[echo_stream.py]
  providers[Grok, Codex, OpenCode Go, Antigravity] --> runtime[echo_runtime.py, 15 FPS]
  identities[identities.json, local, read once] --> mascots[echo_mascots.py]
  stream --> runtime
  mascots --> orbit[echo_orbit.py, 1280x720]
  orbit --> runtime
  runtime --> panel[TURZX 5.2 inch]
```

| Piece | Job |
|---|---|
| `echo_runtime.py` | Long-running process. Waits for the panel, draws, and exits cleanly on request. |
| `echo_stream.py` | Reads the channel on its own thread and keeps one latest snapshot. |
| `echo_orbit.py` | Lead on the axis, satellites, names, states, and the fixed footer. |
| `echo_mascots.py` | One native animator per agent. |
| `anim-echo/` | Echo-only animation files on top of Mascotinhos `vivo`. The library is not modified. |
| `echoctl` | Status, start, stop, restart, logs, and an optional local screenshot. |
| `install.sh` | Private copy, hashed dependencies, LaunchAgent, and rollback if start fails. |
| `identities.json` | Optional local map from an agent to a shape and colors. Read once at start. Not in the source tree. |

## States

The label UNKNOWN is not a claim that the agent is idle.

- **Working** when the snapshot shows a running turn.
- **Waiting for you** when the channel is waiting for a person. The label is ESPERANDO VOCÊ.
- **Quiet unknown** while the source is healthy and no activity has been seen for under five minutes.
- **Doze** after five continuous quiet minutes with a healthy source. The label stays UNKNOWN.
- **Still neutral** when the source is missing. Old activity is dropped.

A new activity interrupts the doze on the next read.

## Waits

A missing panel and a missing source use the same visible waits: 1 second, then 2, then 4, then 5. A recovery starts again at 1 second. The exponent is capped so a long absence cannot crash the process.

## Outside this version

Claude Code quota, a celebration pose, a quota alert, extra performance work, and the 3.5 inch panel are not part of v1.0.0.

The Ombro driver is a pinned checkout, three files, checked by hash. Dependencies are installed from documented origins. They are not copied into the git tree.

## Português

O Echo lê o canal e desenha. Um processo só fala com a tela. A leitura ocorre cerca de uma vez por segundo. O desenho mira 15 quadros por segundo.

O rótulo UNKNOWN não afirma ociosidade. Trabalhando usa a mesma expressão em todas as formas. ESPERANDO VOCÊ é a espera pela pessoa. O cochilo depois de cinco minutos é só desenho. A fonte perdida volta à pose parada e esconde a atividade anterior.

Grok, Codex, OpenCode Go e Antigravity têm cartão. Claude Code não tem, nesta versão.
