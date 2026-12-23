# OpenBot Echo

Cada agente. Cada evento. À vista.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/echo-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/echo-logo-light.svg">
  <img alt="OpenBot Echo" src="docs/assets/echo-logo-light.svg" width="320">
</picture>

O Echo é um monitor local e só de leitura para um painel TURZX de 5,2 polegadas, em USB. Ele desenha os integrantes de um canal do OpenBot como um Mission Control orbital, com o estado de cada agente em qualquer canal ou conversa privada. Não envia pedidos, não altera tarefas e não guarda texto de conversa.

![Demo sintético. Mission Control com seis agentes, e CPU e RAM na barra do canal. Os quatro cartões suportados são Antigravity, Codex, Grok e OpenCode Go. Claude aparece como indisponível.](docs/assets/hero-mission-control.png)

![Demo sintético, 2 quadros por segundo. O mesmo painel em movimento.](docs/assets/mission-control.gif)

Todas as imagens são desenhadas pelo renderer do Echo v1.2.0 com dados de exemplo. Não são capturas ao vivo.

## Episódios sintéticos

Estes dois ciclos mostram os outros estados.

![Demo sintético. Espera, quieto, cochilo e transições.](docs/assets/demo-mission-control.gif)

![Demo sintético. Fonte indisponível e recuperação automática.](docs/assets/demo-source-recovery.gif)

Formas e estados: [docs/mascotinhos.md](docs/mascotinhos.md).

## Na tela

| Na tela | Significado |
|---|---|
| Trabalhando | O agente tem um turno em curso, em qualquer canal ou conversa privada. A mesma expressão vale para todas as formas. |
| ESPERANDO VOCÊ | O agente tem uma pergunta esperando você, em qualquer canal ou conversa privada. |
| UNKNOWN | Quieto por cinco minutos, depois um cochilo só visual. O rótulo continua UNKNOWN. |
| Sem fonte | Pose parada. A atividade anterior fica oculta. O Echo continua. |
| Provider Usage | Grok, Codex, OpenCode Go e Antigravity. |

O rodapé ao vivo também pode mostrar Claude como indisponível. Claude não é um provedor suportado na v1.2.1.

## Como se liga

O canal escolhido define quem aparece na tela. Os estados são globais por agente. As linhas entre agentes mostram só o trabalho dentro do canal escolhido.

```mermaid
flowchart LR
  canal[Integrantes de um canal do OpenBot, ativos em qualquer lugar] --> leitura[Cerca de uma vez por segundo]
  leitura --> quadro[Quadro orbital]
  ferramentas[Grok, Codex, OpenCode Go, Antigravity] --> quadro
  quadro --> painel[TURZX de 5,2 polegadas]
```

Um processo só fala com o painel. [docs/architecture.md](docs/architecture.md).

## Instalação

Apple silicon, Python 3.11 ou mais novo, Ombro Screen `f48d6a44`. Passos, personalização, comandos e desinstalação: [docs/install.md](docs/install.md).

```sh
./install.sh --channel-id CANAL --ombro-src ../ombro-screen
```

Formas opcionais ficam nesse Mac, em `identities.json`, modo `0600`.

## Diagnóstico

`echoctl status --verbose` acrescenta fatos do serviço e o último evento que o Echo registrou para cada provedor. Exemplo sintético, resumido:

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
```

- **Histórico, não estado atual.** Um sucesso antigo não prova que o provedor funciona agora. Por isso, o estado atual é sempre `sem informação`. O comando nunca consulta um provedor.
- **Só mudanças são registradas.** Um resultado repetido não gera linha nova. O evento não é a última consulta, e nenhum horário é mostrado.
- **Memória curta.** Só o fim do `echo.log` atual é lido, no máximo 64 KiB e 500 linhas. A rotação do log ou muitas linhas mais novas podem esconder um evento, que passa a aparecer como `sem informação`.
- **Rótulos fixos.** O texto do log nunca é repetido. Linhas desconhecidas ou danificadas são ignoradas.

Sem `--verbose`, a saída não muda. Os códigos de saída são os mesmos nas duas formas. Serviço e comandos: [docs/install.md](docs/install.md).

## Limites

Sem cartão do Claude Code. Sem painel de 3,5 polegadas. Sem Mac Intel. Sem painel ou sem fonte, a espera é 1, 2, 4 e depois 5 segundos.

## Licença

MIT. `Copyright (c) 2026 Jonas Timbaúba`. Créditos: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

English: [README.md](README.md).
