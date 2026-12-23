# Architecture

Echo is a read-only display. One process owns the USB panel. It reads the activity of the members of the selected OpenBot channel about once a second and draws the latest picture at 15 frames per second. It does not send prompts, approve actions, or store conversation text.

![Synthetic demo. Reference of the four visual states.](assets/states-gallery.png)

```mermaid
flowchart LR
  db[OpenBot SQLite, read only] --> openbot[echo_openbot.py]
  openbot --> stream[echo_stream.py]
  grok[grok usage] --> usage[echo_grok_usage.py]
  agy[agy usage] --> usage2[echo_agy_usage.py]
  codex[codex app-server] --> usage3[echo_codex_usage.py]
  go[OpenCode Go usage] --> usage4[echo_opencode_usage.py]
  base[echo_usage_base.py, shared by the four collectors] --> usage
  base --> usage2
  base --> usage3
  base --> usage4
  usage --> view[echo_view.py]
  usage2 --> view
  usage3 --> view
  usage4 --> view
  stream --> runtime[echo_runtime.py]
  view --> paneldraw[echo_provider_usage.py]
  identities[identities.json, local, read once] --> mascots[echo_mascots.py]
  mascots --> orbit[echo_orbit.py]
  paneldraw --> orbit
  mac[macOS counters, CPU and RAM] --> sys[echo_system_usage.py]
  sys --> stream
  stream --> orbit
  orbit --> runtime
  runtime --> screen[echo_screen.py]
  screen --> driver[pinned Ombro USB driver]
  driver --> panel[TURZX 5.2 inch]
  runtime --> capture[echo_capture.py]
```

| Piece | Job |
|---|---|
| `echo_runtime.py` | Long-running process. Owns the panel, draws, backs off, and exits cleanly on request. |
| `echo_stream.py` | Reads the activity on its own thread and keeps one latest snapshot. |
| `echo_openbot.py` | Read-only query for the channel members and their activity, including a structured question that is still unanswered. It imports no other Echo module. |
| `echo_observer.py` | Diagnostic command: local Claude sessions and one-off or watched OpenBot listings. The service does not load it. |
| `echo_orbit.py` | Header and channel bar with CPU and RAM, lead on the axis, satellites, names, states, and the fixed footer. |
| `echo_system_usage.py` | CPU and RAM of this Mac, about once a second, on its own thread. Standard library only. |
| `echo_mascots.py` | One native animator per agent. Echo-only poses live in `anim-echo/`. Mascotinhos is not modified. |
| `echo_view.py` | Builds the view the drawers consume, including provider cards, and the still and Mascotinhos frames. |
| `echo_draw.py` | Fonts, pen, palette, and labels shared by every drawer. |
| `echo_screen.py` | Holds the pinned driver hashes, loads the driver, and takes the panel. |
| `echo_demo.py` | Command for the synthetic preview and the direct USB mode. No other module imports it. |
| `echo_provider_usage.py` | Draws the footer. It does not collect quota. |
| `echo_usage_base.py` | What the four collectors share: limits, card types, the bounded query, and the worker cycle. It imports no other Echo module. |
| `echo_grok_usage.py` | Grok quota from `grok usage --json` only. |
| `echo_agy_usage.py` | Antigravity quota from `agy usage --json` only. |
| `echo_codex_usage.py` | Codex quota from the official `account/rateLimits/read` method only. |
| `echo_opencode_usage.py` | OpenCode Go quota from the documented usage endpoint only. |
| `echo_capture.py` | On-demand PNG of the last frame the driver accepted. Nothing is written until asked. |
| `echoctl` | Status, start, stop, restart, logs, and an optional local screenshot. `status --verbose` reads the end of `echo.log` and never contacts a provider. |
| `install.sh` | Private copy, hashed dependencies, LaunchAgent, and rollback if start fails. |
| `identities.json` | Optional local map from an agent to a shape and colors. Read once at start. Not in the source tree. |

## Acquisition

`echo_stream.py` asks `echo_openbot.py` for the activity of the panel members. That module reads the local OpenBot database. It does not write.

The selected channel defines the composition: which agents are drawn, and who leads. States are global for each agent: a turn or a question counts in any channel or private chat. An agent outside the composition is filtered in the query and never appears. Links between agents come only from tasks of the selected channel.

A structured question with no resolution marks its agent as waiting for a person, but only while the turn that asked it is still running. An answered, cancelled, or expired question, or one left by a finished turn, does not count. Native approval cards are not in that database, so Echo does not treat them as waiting.

The stream thread replaces one snapshot. The draw loop never waits on the database. A missing source uses the same waits as a missing panel: 1 second, then 2, then 4, then 5. Recovery starts again at 1 second. The exponent is capped so a long absence cannot crash the process.

`echo_system_usage.py` reads two system counters through `libSystem`, with no subprocess, network, or extra privilege. CPU is the busy share of every core between two readings, from 0 to 100. RAM follows Memory Used in Activity Monitor: app memory, wired, and compressed, over physical memory, without the file cache. The two values fail and expire on their own. A missing value is a dash, never 0%. They stay on screen when the OpenBot source is missing.

## Rendering

`echo_orbit.py` composes a 1280×720 frame: the lead, satellites, names, state labels, and the Provider Usage footer. `echo_mascots.py` runs one native animator per agent. `echo_provider_usage.py` paints a card only from values the collectors already returned. A missing window stays absent. A stale window does not keep showing an old percent.

The runtime copies that frame to the panel at 15 frames per second. One process is the only owner of the USB device.

## Capture

`echo_capture.py` keeps the last frame the driver accepted. A private Unix socket in the same process serves one request at a time. Encoding happens off the frame loop. The PNG is evidence of the accepted frame, not of what the physical panel showed. No file is written until `echoctl screenshot` or another local client asks.

## USB

The driver is three pinned files from Ombro Screen: `logging_config.py`, `usb_direto.py`, and `tur_usb.py`. `echo_screen.py` checks their SHA-256 before use. They are copied at install time. They are not stored in the Echo git tree. See [ombro-driver.md](ombro-driver.md).

## Concurrency

- The stream thread updates one snapshot. The frame loop reads that snapshot.
- The CPU and RAM thread keeps one latest value per metric. The frame loop reads memory only. A new number redraws a still frame and does not touch the animations.
- Each provider collector runs on its own worker and returns cards. The footer is redrawn only when those cards change, then copied each frame.
- Capture encodes outside the frame loop and handles one request at a time.
- Stopping the process releases the USB interface and stops collectors that are in flight.

## External sources

| Source | What Echo uses | What Echo does not do |
|---|---|---|
| OpenBot database | Channel membership, turn activity of the members in any chat, tasks of the selected channel, unanswered structured questions | Write, send prompts, approve, or read command text for display |
| Grok CLI | `grok usage --json` | Infer quota or read the credential file |
| Antigravity CLI | `agy usage --json` | Infer quota or read the credential file |
| Codex app-server | `account/rateLimits/read` | Reset, renew, or add credit |
| OpenCode Go | Documented usage endpoint | Infer quota |
| macOS | Global CPU ticks and memory counters | List processes, keep history, or send them anywhere |
| Ombro driver | Push pixels to one TURZX 5.2 inch panel | Talk to any other display |

Claude Code quota is not a source in v1.2.1.

## States

The label UNKNOWN is not a claim that the agent is idle. With several activities at once, an agent keeps one Mascotinho, and Waiting wins over Working.

- **Working** when the agent has a running turn, in any channel or private chat.
- **Waiting for you** when a structured question of a running turn is unanswered, in any channel or private chat. The label is ESPERANDO VOCÊ.
- **Quiet unknown** while the source is healthy and no activity has been seen for under five minutes.
- **Doze** after five continuous quiet minutes with a healthy source. The label stays UNKNOWN.
- **Still neutral** when the source is missing. Old activity is dropped.

A new activity interrupts the doze on the next read.

## Outside this version

Claude Code quota, a celebration pose, a quota alert, extra performance work, and the 3.5 inch panel are not part of v1.2.1.

## Português

O Echo lê e desenha. Um processo é o único dono da tela USB. A leitura da atividade ocorre cerca de uma vez por segundo. O desenho mira 15 quadros por segundo. O Echo não envia pedidos, não aprova ações e não guarda texto de conversa.

O canal escolhido define a composição: quais agentes aparecem e quem lidera. Os estados são globais por agente: um turno ou uma pergunta vale em qualquer canal ou conversa privada. Quem está fora da composição é filtrado na consulta e nunca aparece. As ligações entre agentes vêm só das tarefas do canal escolhido.

A leitura fica em `echo_openbot.py` e `echo_stream.py`. O `echo_observer.py` é só um comando de diagnóstico, que o serviço não carrega. A thread de leitura troca um único snapshot. O laço de desenho não espera o banco. As esperas de fonte ou tela ausente são 1, 2, 4 e depois 5 segundos. Uma recuperação recomeça em 1 segundo.

CPU e RAM vêm de `echo_system_usage.py`, só com a biblioteca padrão, cerca de uma vez por segundo e em thread própria. CPU é a parte ocupada de todos os núcleos, de 0 a 100. RAM segue a Memória Usada do Monitor de Atividade: apps, sistema e comprimida, sem o cache de arquivos. Cada valor falha e envelhece sozinho; sem valor, a tela mostra um travessão, nunca 0%. Os dois seguem na tela sem a fonte do OpenBot.

O desenho está em `echo_orbit.py`, `echo_mascots.py` e `echo_provider_usage.py`. O modelo do quadro fica em `echo_view.py`; fontes, cores e rótulos, em `echo_draw.py`. O rodapé só pinta o que os coletores devolveram. Os coletores são `echo_grok_usage.py`, `echo_agy_usage.py`, `echo_codex_usage.py` e `echo_opencode_usage.py`. O que eles têm em comum fica em `echo_usage_base.py`, que não importa outro módulo do Echo. Cada um usa só a consulta oficial do próprio provedor. Claude Code não é fonte nesta versão.

`echo_capture.py` guarda o último quadro aceito pelo driver e grava um PNG só quando alguém pede. O PNG não prova o que a tela física mostrou.

O USB usa três arquivos pinados do Ombro Screen, conferidos por SHA-256 em `echo_screen.py`. Eles não entram na árvore Git do Echo.

O rótulo UNKNOWN não afirma ociosidade. Trabalhando usa a mesma expressão em todas as formas. ESPERANDO VOCÊ vale para uma pergunta estruturada ainda sem resposta, só enquanto o turno que a fez está em curso; perguntas respondidas, canceladas, expiradas ou de turnos encerrados não contam. Com várias atividades ao mesmo tempo, o agente tem um só Mascotinho, e ESPERANDO VOCÊ vence Trabalhando. O cochilo depois de cinco minutos é só desenho. A fonte perdida volta à pose parada e esconde a atividade anterior.
