# Mascotinhos Catalog & Visual States

English first. A versão em português vem logo abaixo.

Echo renders each OpenBot channel member using one of the 12 shapes from `mascotinhos 0.2.0` (native `vivo` engine), plus Echo's own local animation overlays under `anim-echo/`.

![Catalog of all 12 Mascotinhos shapes available for identities.json](assets/mascotinhos-catalog.png)

## Available Shapes (`identities.json`)

| Shape ID | Suggested HEX |
|---|---|
| `bolota` | `#E07A57` |
| `broto` | `#7FB77E` |
| `chevron` | `#6FA3A0` |
| `cubo` | `#79A9D8` |
| `fantasma` | `#6FA8DC` |
| `maestro` | `#E58FB0` |
| `nova` | `#E7C25E` |
| `ombro-cloud` | `#DF8559` |
| `orbita` | `#83B596` |
| `pixel` | `#C58AD8` |
| `scout` | `#E7AF5E` |
| `sereno` | `#D97757` |

## Customizing Local Identities (Private, Never in Git)

By default, Echo assigns a deterministic shape, color, and animation phase from each agent's identifier. To pin specific shapes or colors on your Mac, create `~/Library/Application Support/Echo/identities.json` with mode `0600` (read once when the service starts):

```json
{
  "agents": {
    "agent-00000000-0000-4000-8000-000000000001": {"shape": "orbita"},
    "agent-00000000-0000-4000-8000-000000000002": {"shape": "ombro-cloud", "color": "#f49029"},
    "agent-00000000-0000-4000-8000-000000000003": {"shape": "nova", "fallback_color": "#e152b0"}
  }
}
```

Use only your own local agent IDs on your machine. Never commit `identities.json` to Git.

## Visual States on the TURZX 5.2" Panel

![Reference sheet of Echo v1.2.0 visual states: Working, Waiting, Unknown (quiet and doze), and Source Unavailable](assets/states-gallery.png)

- **Working (`WORKING`):** uniform working expression across all 12 shapes and both sizes (lead and satellites) — round eyes with highlight, occasional glances, blinks, subtle body motion, activity bar, and gear.
- **Waiting (`ESPERANDO VOCÊ`):** attention pose when the snapshot reports a turn waiting for human input; takes precedence over decorative doze.
- **Unknown (`UNKNOWN`):** the on-screen label always remains `UNKNOWN` (it does not claim the agent is idle). With a healthy source, the mascot shows a quiet neutral animation for 5 minutes, then transitions to a decorative doze (gentle breathing, occasional one-eye peek, and `Zzz`). Any confirmed activity or source loss exits the doze immediately.
- **Source unavailable (`SEM FONTE`):** safe static neutral fallback with status banner and cleared stale provider cards while Echo reconnects automatically.

![Animated 15 FPS synthetic demo of source unavailability and automatic recovery using the other six Mascotinhos shapes](assets/demo-source-recovery.gif)

## Attribution

- `mascotinhos 0.2.0` is MIT and OFL-1.1. See [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
- JetBrains Mono is OFL-1.1. See [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

---

# Catálogo dos Mascotinhos e Estados Visuais (Português)

O Echo desenha cada integrante do canal OpenBot com uma das 12 formas do pacote `mascotinhos 0.2.0` (motor nativo `vivo`), somadas às animações locais do Echo em `anim-echo/`.

## Como personalizar identidades localmente (privado, fora do Git)

Sem configuração manual, o Echo escolhe forma, cor e fase de animação de maneira determinística a partir do identificador do agente. Para fixar formas e cores no seu Mac, crie `~/Library/Application Support/Echo/identities.json` com permissão `0600` (lido uma vez na partida do serviço), usando os IDs da tabela acima (`bolota` a `sereno`) e o formato JSON de exemplo mostrado na seção em inglês. Nunca versione esse arquivo no Git.

## Estados visuais na tela TURZX de 5,2"

- **Trabalhando (`WORKING`):** mesma expressão de trabalho em todas as 12 formas (líder e satélites), com olhos redondos com brilho, olhares ocasionais, piscadas, movimento leve de corpo, barra de atividade e engrenagem.
- **Esperando você (`ESPERANDO VOCÊ`):** pose de atenção quando há evidência de turno aguardando resposta humana; tem prioridade sobre o cochilo decorativo.
- **Desconhecido (`UNKNOWN`):** o rótulo exibido permanece `UNKNOWN` (não afirma ociosidade). Com a fonte saudável, o mascote fica em pose neutra animada por 5 minutos e depois entra em cochilo decorativo (respiração suave, espiada ocasional e `Zzz`). Qualquer atividade confirmada ou perda da fonte encerra o cochilo na hora.
- **Sem fonte (`SEM FONTE`):** degradação segura para pose neutra estática com aviso no topo enquanto o Echo tenta reconectar.

## Atribuição

- `mascotinhos 0.2.0` é MIT e OFL-1.1. Veja [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
- JetBrains Mono é OFL-1.1. Veja [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
