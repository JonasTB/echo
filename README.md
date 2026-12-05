# echo

## Observador local Claude (primeiro provedor)

CLI somente leitura que mostra provedor, sessão e estado (`WORKING`, `WAITING`, `IDLE`, `UNKNOWN`)
a partir de registros `<pid>.json`. Python 3 e biblioteca padrão, sem dependências.

```
python3 echo_observer.py --dir DIRETORIO            # fixtures sintéticas: retrato
python3 echo_observer.py --dir DIRETORIO --watch    # imprime só as mudanças (Ctrl-C encerra)
python3 echo_observer.py --live                     # observação real, opt-in (rótulos opacos)
python3 echo_observer.py --live --watch
python3 echo_observer.py --openbot                  # consulta pontual: turnos ativos do OpenBot
python3 echo_observer.py --openbot --watch          # leituras repetidas (padrão 0,5 s); imprime base e depois só diferenças
python3 echo_observer.py --openbot-roster --channel-id ID   # composição declarada de um canal (consulta pontual)
python3 -B -m unittest discover -s tests            # testes (fixtures sintéticas; -B evita __pycache__)
```

`--live`, `--dir` e `--openbot` são mutuamente exclusivos. `--live` lê somente `~/.claude/sessions` (o diretório
padrão; `CLAUDE_CONFIG_DIR` não é usado) e exige que `~/.claude` e `~/.claude/sessions` sejam
diretórios reais do usuário, não links. `--dir` recusa os caminhos reais conhecidos (`~/.claude`,
`CLAUDE_CONFIG_DIR`) com saída 3.

### `--openbot` (consulta pontual)

Uma única consulta somente leitura ao banco do OpenBot (`~/Library/Application Support/OpenBot/openbot.db`,
macOS), para todos os provedores, e sai. Mostra, por turno ativo (`status = running`), o provedor da
sessão vinculada ao turno (nunca o do cadastro do agente), o agente e o canal, sempre como `WORKING`:

```
openbot  codex  agente=NOME  canal=NOME  WORKING
-- N turno(s) ativo(s) (consulta pontual; ausência de turno não indica ociosidade)
```

- Não aceita `--watch`, `--interval` nem `--stale-after`. Sem polling, sem estado, sem persistência.
- Controles: caminho aberto componente a componente sem seguir links, arquivos (`-wal` e `-shm`
  inclusive) existentes, regulares e do usuário, e conferidos de novo (dispositivo/inode) depois da
  leitura; conexão `mode=ro` + `query_only`, sem `immutable`, sem criar arquivos, sem checkpoint;
  contagem e projeção na mesma transação de leitura; colunas exigidas validadas por `PRAGMA table_info`.
- Orçamento de 500 ms (espera por bloqueio de 250 ms) é cooperativo: o Echo interrompe a consulta e
  confere o relógio entre as etapas, mas não há garantia temporal.
- Saídas: `0` retrato (vazio inclusive: não é ociosidade); `3` caminho recusado (link, dono, controles);
  `4` `INDISPONÍVEL` (banco ou `-wal`/`-shm` ausentes, ocupado, interrompido ou arquivos que mudaram;
  com o OpenBot fechado é o resultado esperado); `5` erro explícito (mais de 32 turnos, sem truncar;
  turno `running` que nenhuma thread aponta; esquema incompatível).
- Provedor conhecido (`claude`, `codex`, `opencode`, `grok`, `gemini/antigravity`) ou `UNKNOWN`;
  agente ou canal ausente ou ambíguo é `UNKNOWN`. Nomes sem controles/ANSI, até 100 caracteres.
  O estado da sessão (`active`, `inactive`, `failed`) não filtra. IDs internos não são impressos.
- Limite de 32 turnos é restrição inicial do MVP. `WORKING` não distingue processamento, espera ou
  bloqueio. Cobertura operacional comprovada só para o que foi observado; os testes sintéticos não a provam.
- `--openbot --watch [--interval S]` (S finito, `>= 0,5`; `--live`/`--dir` seguem com piso 0,2 s e padrão
  2 s; `--stale-after` continua recusado): repete a mesma consulta, uma por vez e com novo acesso validado a
  cada ciclo, e espera o intervalo depois de fechar a leitura. Primeiro retrato válido é a base (zero
  turnos inclusive). Entre retratos válidos da mesma geração (`st_dev`,`st_ino` só de `openbot.db`) imprime
  `+` entrada, `-` saída do retrato (não é conclusão) e `~` mudança de provedor/agente/canal; retrato igual
  é silencioso. Turnos são distinguidos por geração + `turn_id`, mostrados só como rótulos opacos da execução
  (`t1`, `t2`...). Falha transitória (INDISPONÍVEL): um aviso, último retrato retido, sem saídas, recuo até
  5 s, um aviso na recuperação; mapa/geração iguais não reimprimem; mapa diferente após lacuna, ou geração
  nova, imprime nova base sem delta retroativo (o que ocorreu na lacuna não é reconstruído). Erro de
  evidência encerra com 5, caminho inseguro com 3, Ctrl-C com 0. Estado só em memória (até 32 turnos).
  Diferenças são entre amostras: atividade inteira entre duas leituras, reinício sem troca do arquivo e
  reutilização de inode não são detectados. O provedor é o do turno, não o do modelo.
- `--openbot-roster (--channel-id ID | --channel-name NOME)`: consulta pontual (um processo, sem watch,
  `--interval` nem `--stale-after`) da composição declarada do canal, com os mesmos controles de abertura,
  `mode=ro`/`query_only`, transação curta e orçamento cooperativo de 500 ms. O ID é a seleção estável; o nome
  é só filtro e dá erro (5) se mais de um canal corresponder ou nenhum. Participantes vêm de
  `channel_json.members[].agentId`, não de threads ou turnos: membro sem turno aparece. Líder (`leadAgentId`)
  só é marcado se for texto e pertencer à lista; senão `lider=UNKNOWN` e o roster segue. Por membro: rótulo
  opaco da execução, nome sanitizado (duplicados marcados), `modelo` da coluna `projection_agents.model`,
  `provedor_configurado=UNKNOWN` (sem fonte comprovada), `provedor_efetivo` do turno ativo do membro neste
  canal, e `estado=WORKING` só com turno `running` comprovado; senão `UNKNOWN` (nunca `IDLE`). Até 64 membros.
  Metadados inválidos (JSON, `members` não array, `agentId` não textual/duplicado/sem agente, modelo não
  textual, esquema) encerram com 5, sem roster parcial. Saídas 3 e 4 como no modo pontual. Superfície de
  dados lida: `projection_channels` (nome, `members[].agentId`, `leadAgentId`), `projection_agents`
  (`agent_id`, nome, `model`) e a ligação turno/thread/sessão; nunca instruções, memória, avatar ou
  conteúdo. IDs nativos nunca são impressos. Validado só em fixtures e, uma vez, em leitura pontual de
  cardinalidade; a projeção pode estar defasada em relação ao runtime.
- O banco é lido por caminho (a API do SQLite não abre por descritor): uma troca entre a checagem e a
  abertura não é totalmente eliminada. Risco residual aceito pelo Tech Lead.

Limites:

- O leitor recebe o registro completo de cada sessão (o do Claude real tem campos além do mínimo,
  como `cwd`) e retém só provedor, id, estado e idade. Nada é gravado, enviado ou impresso além disso.
  Minimização depois da leitura não é isolamento: a recusa de caminhos é portão de política, não
  barreira técnica, e um processo comprometido com acesso ao arquivo leria tudo.
- Em `--live` a saída usa rótulos opacos (`sess-xxxxxx`, aleatórios por execução), nunca o ID nativo.
  O caminho é aberto componente a componente a partir da home, cada nível relativo ao anterior, com
  `O_DIRECTORY|O_NOFOLLOW` e dono conferido no próprio descritor; o descritor validado é o que se lê
  (uma troca posterior do caminho não o altera). Os arquivos são abertos relativos a ele, sem seguir
  links, e revalidados (regular, tamanho). Sem esses controles no sistema, recusa (saída 3). A própria
  pasta home é a âncora de confiança.
- Atribuição a agente ou canal do OpenBot não é comprovada: a saída diz isso e nada é inferido.
- Estado ausente, desconhecido ou mais velho que `--stale-after` (hipótese, padrão 600 s) é
  `UNKNOWN`, nunca `IDLE`. PID vivo confirma presença, não atividade. A idade exibida é a do
  registro, não latência de detecção. Latência não medida.

Avisos de terceiros em `THIRD_PARTY_NOTICES.md`.
