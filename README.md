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

## Demo Mission Control (`echo_demo.py`)

```
python3 echo_demo.py --preview quadro.png [--unavailable]     # fixture sintética: sem USB, sem SQLite
python3 echo_demo.py --usb --channel-id ID --ombro-dir PASTA --screen-released [--interval 1.0] [--flip]
```

Quadro Mission Control 1280x720 (canal, líder em destaque, membros, homônimos marcados `nome · homônimo i/n`,
`WORKING`/`UNKNOWN`), girado no computador para os 720x1280 do painel (`ROTATE_270`; `--flip` usa `ROTATE_90`),
como no Ombro. Só é enviado quando muda. Fonte indisponível, banco trocado ou Echo encerrando geram um quadro
de aviso (estados ocultados, nunca `IDLE`): o último quadro nunca fica parecendo atual.

`--usb` (modo físico, **exige liberação humana da tela no Ombro**; `--screen-released` só declara isso, não prova):
1. carrega do Ombro apenas `tur_usb.py`, `usb_direto.py` e `logging_config.py`, de `--ombro-dir`, com SHA-256
   pinado para a referência `f48d6a44…` (os bytes conferidos são os executados; sem `sys.path`, sem cópia, sem
   alterar o Ombro) e usa só `procurar`, `problema_nos_descritores`, `TransporteUsb` e `TelaTurUsb`; sem
   `GerenteDeTelas`, tela legada/3,5", brilho, reinício ou firmware;
2. lê a composição **uma vez** (`_read_openbot` + `_roster_query`, mesmos controles do `--openbot-roster`);
3. exige exatamente um 1cbe:0050 com descritores válidos (zero ou vários: recusa; ocupado: recusa, sem
   derrubar processos) e só então assume a interface;
4. (modo estático) a cada ciclo uma leitura curta de atividade (`Q_ROSTER_ACTIVE`, só o canal e os membros carregados, por
   identidade interna; sem reler a composição, sem tabelas ou colunas novas, sem tocar no watch de 500 ms);
5. Ctrl-C (saída 0) ou falha libera a interface depois de um quadro "ECHO ENCERRADO". Desconexão (saída 7) não
   reconecta sozinha: reconectar e reiniciar manualmente. Saídas: 3 caminho inseguro, 4 fonte indisponível no início,
   5 erro de dados, 6 recusa/USB ocupada ou ausente.

Cadência: **proposta inicial de 1 s** (`--interval`, finito e `>= 0,5`; recuo até 5 s com a fonte
indisponível), a validar e aprovar antes do uso real. A composição não é relida: membro que entra ou sai só
aparece ao reiniciar. O ID do canal é entrada explícita e nunca é impresso nem desenhado.

Dependências do modo físico estático (007): Pillow, PyUSB 1.3.1, PyCryptodome 3.24.1 e libusb (Homebrew ou
`libusb-package` 1.0.30.1, que traz só `importlib_resources`); NÃO são necessários numpy, psutil nem pyserial. A
prévia estática precisa só do Pillow. Os acentos usam Arial/Helvetica do macOS; sem elas, o texto cai para ASCII.

### Modo Mascotinhos (`--mascots`)

```
VENV/bin/python echo_demo.py --preview quadro.png --mascots [--at SEGUNDOS] [--unavailable]   # sintético
VENV/bin/python echo_demo.py --usb --mascots --channel-id ID --ombro-dir PASTA --screen-released [--fps 10] [--metrics]
```

Cada agente tem um mascote do pacote `mascotinhos` 0.2.0 (pacote `vivo`, 1x), com um `Animador` persistente, cor e
fase próprias. A forma, a cor e a fase vêm do ID interno por hash (nunca exibido): até 12 agentes, 12 formas
distintas; acima disso as formas se repetem de modo equilibrado, com outro matiz. O líder fica em destaque.
`WORKING` usa a camada nativa (olhos, piscadas, deformações, extras e a transição de entrada); `UNKNOWN` é estático
(pose NEUTRO, sem extras, cor atenuada). Retratos iguais não reiniciam a animação. Fonte indisponível oculta a
atividade antiga.

**CP 017, expressão de trabalho (Entusiasmado + Curioso):** só o Echo carrega `anim-echo/trabalhando.json` por cima do
pacote `vivo` (olhos redondos com brilho, olhar à frente com espiadas suaves para os lados, piscadas, corpo leve e
engrenagem). Os demais estados e outros usuários do pacote não mudam; o instalador copia a pasta.

**CP 017-B, cochilo decorativo:** depois de 5 minutos seguidos sem atividade observada, com a fonte saudável, o
mascote passa ao `ocioso` nativo (respiração, espiada com um olho e fila de z), em cor atenuada e com fase própria.
É só desenho: o rótulo continua `UNKNOWN`, sem afirmar `IDLE`. Atividade nova tira o cochilo na leitura seguinte;
fonte perdida ou mudada volta à pose neutra. A contagem vive só na memória e recomeça ao reiniciar o Echo,
reconectar a tela, perder a fonte ou após um intervalo longo entre leituras (como o sono do Mac).
`anim-echo/ocioso.json` só baixa um pouco a fila de z para ela não tocar o topo da camada.

Composição (Mission Control Orbital): sem cartões individuais. O líder comprovado fica no eixo central, com anel
dourado e selo "LÍDER"; os demais (até 7) ficam em órbitas elípticas discretas, cada um com anel próprio e nome e
estado abaixo. As elipses são só estrutura fixa, nunca conexões. Camada dinâmica de ligações: linhas finas com
brilho suave e pulso; no máximo 4 simultâneas. Cada ligação segue uma curva que desvia de anéis, nomes e estados de
terceiros; sem rota segura, a ligação não é desenhada nem listada na faixa (podem aparecer menos de 4). `--links`
gera ligações ilustrativas, apenas em prévia/fixture, rotuladas como "não são dados".

**Associação operacional** (só neste modo): dois membros são ligados quando um é dono de uma tarefa do canal cuja
tarefa pai, no mesmo canal, é do outro, com as duas em `queued`, `running` ou `waiting`. Não depende de `WORKING` e
não indica mensagem, direção nem comunicação: sem seta; a faixa lista `Nome / Nome` (nomes longos são encurtados).
Leitura: na mesma conexão e transação da atividade (e depois dela), revalida os membros atuais (máximo 64), cruza
com os exibidos e lê de `projection_channel_tasks` só `channel_id`, `task_id`, `$.parentTaskId`, `$.ownerAgentId`
e `$.state`, pelo índice `channel_tasks_channel` e pela chave primária. Nenhum texto de tarefa é devolvido,
registrado ou gravado. Pares em ordem binária dos IDs internos, sem repetição, os 4 primeiros.

- **Teto de 4.096 linhas por canal**, contando pais e histórico concluído. Acima disso não há nenhuma ligação (nem
  parcial). **Limitação conhecida:** um canal maduro fica sem ligações enquanto o histórico exceder o teto.
- **Falha só das associações** (esquema, membros, SQL, JSON inválido, teto ou subprazo de 100 ms): a atividade
  continua na tela e a faixa diz "indisponível nesta leitura"; a próxima tentativa é o ciclo normal.
- **Falha da fonte ou troca do banco:** vale o aviso de sempre, sem ligações.
- **Exceção aceita pelo Tech Lead (CP010 r3):** só no estresse sintético de 4.096 tarefas de 8 KiB, todas ativas
  (com 6 ou 64 membros, com ou sem desenho em paralelo), o p95 integral pode passar de 100 ms e algumas leituras
  ficam sem ligações, com a atividade preservada. Teto, subprazo de 100 ms e limite global de 500 ms não mudam; nos
  demais cenários o p95 <= 100 ms continua exigido. Ensaio:
  `VENV/bin/python -B tests/bench_associations.py [amostras] [--render]`.

Rodapé "Provider Usage" (vigente desde o CP 015, ver a seção "CP 015"): altura fixa de 166 px, um cartão por provedor
distinto, sem duplicar e sem janelas presumidas; sem dado, o cartão mostra "indisponível". Acima de 7 satélites, ou se a
órbita não couber, entra a grade de cartões, sem omitir ninguém. A faixa de aviso fica reservada.

Arquitetura: uma thread lê a atividade a cada 1 s (`--interval` não vale neste modo), independente do envio, e
publica o retrato mais recente num único slot (sem fila). O laço de quadros é o único que fala com a tela:
15 FPS por padrão (`--fps 10` ou `--fps 15`), prazo vencido é descartado, quadro estático idêntico não é reenviado.
Ao sair, a thread é encerrada (join), um quadro "ECHO ENCERRADO" é enviado e a interface é liberada.

`--metrics` imprime, a cada 5 s e ao final, um JSON agregado em stderr (sem IDs, nomes ou conteúdo): quadros
aceitos pelo driver (proxy do USB, **não** é a taxa visual), CPU, RSS, intervalo de aquisição, tempos de desenho e
envio (p50/p95), mudanças de estado e prazos descartados.

Ambiente: venv isolada, Python >= 3.9, `python3 -m venv VENV && VENV/bin/python -m pip install --require-hashes -r
requirements-demo.txt` (Mascotinhos 0.2.0 wheel SHA-256 `d648df6d…9871`, Pillow >= 10, mais as dependências do USB).
O Mascotinhos é instalado, nunca copiado. Sem ele, só o modo estático funciona; os testes dos mascotes são pulados.
Testes: `VENV/bin/python -B -m unittest discover -s tests`.

### Feedback visual sob demanda (CP 010-B, `--capture`)

Opt-in, só no modo `--usb --mascots`. O Echo guarda em memória uma cópia do último quadro **aceito pelo driver** e
atende o `echoctl` por um socket Unix no próprio processo. Nada é gravado sem pedido.

```
VENV/bin/python echo_demo.py --usb --mascots ... --capture
./echoctl screenshot
./echoctl capture --duration 5 --fps 2
```

Saída: caminhos dos PNGs (1280x720, mesma orientação de leitura com ou sem `--flip`) e de um `manifest.json` com nome
do arquivo, número do quadro, horários UTC de renderização e amostragem e uma geração opaca da sessão. Números de
quadro repetidos são amostras do mesmo quadro estático. Códigos: 0 ok, 1 recusado, 2 Echo não alcançado.

- **Limites:** um pedido por vez (o segundo é recusado), até 5 s, 2 FPS e 10 imagens; 20 PNGs e 32 MiB no total.
  Na prática cabem **duas sequências completas** até a primeira expirar (15 min) ou o Echo reiniciar.
- **Recusa:** fonte indisponível ou trocada, mais de 2 s sem leitura válida, falha da tela, encerramento. Quadros de
  aviso nunca são capturados. Uma interrupção durante a sequência descarta o lote inteiro, mesmo que a fonte volte.
  A falha só das associações é um quadro válido (sem linhas).
- **Arquivos:** `~/Library/Application Support/Echo/visual-feedback`, diretórios 0700, socket e arquivos 0600, sem
  links simbólicos. Os lotes expiram em 15 min, são apagados ao encerrar e as sobras de uma queda no próximo início.
  Se o serviço não puder iniciar, a tela segue normalmente e o Echo avisa "captura desativada".
- **Limitação:** o PNG prova o quadro que o driver aceitou, **não** o que o painel físico mostrou.

Ensaio sintético (sem USB, SQLite nem a raiz acima; roda e termina):

```
VENV/bin/python -B tests/capture_harness.py --out DIR_NOVO     # ambiente sem permissão de socket: acrescente --sem-bind
VENV/bin/python -B tests/bench_capture.py                      # pareado, cerca de 11 min; idem para --sem-bind
```

`--sem-bind` roda o código do `echoctl` no próprio processo, por socketpair: não prova o socket.

Avisos de terceiros em `THIRD_PARTY_NOTICES.md`.

## CP 011 r2: escala +10%, nomes compactos, cor do perfil, UNKNOWN

- **Geometria +10%** (1280×720): anéis 2 px, ligações neutras 2,2 px, faixa 16 pt, nomes 15–21 pt, rodapé +6 px
  em relação ao protótipo (descrição histórica do CP 011; o rodapé atual é o do CP 015). Constantes em `echo_mascots.py` e `echo_orbit.py`.
  Com 6 satélites os encaixes laterais ficam em ±177/354/532 para manter folga ≥ 11 px entre pegadas.
  (Histórico: o rodapé compacto de 3 linhas deste checkpoint foi substituído no CP 015.)
- **Nomes compactos** (só exibição, `echo_demo.display_name`): Engineering Maestro→Maestro, Senior Developer / Builder→Builder,
  Senior Code Reviewer→Reviewer, Research & Benchmark Engineer→Research, Knowledge Manager→Knowledge, Visual Designer→Designer.
  Colisões após o mapeamento recebem o sufixo estável `(i/n)` na órbita, na faixa e no fallback.
- **Cor do perfil**: `echo_observer` lê só `avatarColor`/`avatarHue` dos IDs pré-selecionados, uma vez por sessão
  (mesma consulta guardada somente leitura, verificação de geração), fora do polling de 1 s. Precedência: `avatarColor`
  hex minúsculo estrito `#rrggbb` > `avatarHue` inteiro da tabela oficial (0,30,55,100,150,185,215,245,280,320) >
  paleta determinística. Tipos malformados (booleano, real, texto) são rejeitados. Nada é exportado, persistido ou registrado.
  A forma continua pelo hash do ID; a cor do perfil só substitui a cor.
- **UNKNOWN**: anel e rótulo neutros e estáticos, com contraste maior que o anterior e distinto de WORKING.
- **Testes**: `tests/test_echo_cp011.py` (novo) + ampliações em `test_echo_observer.py`; ajustes em `test_echo_mascots.py`
  apenas para as constantes aprovadas (margem, rodapé de 88 px e linhas do rodapé, valores históricos; o CP 015 os trocou por 166 px).
- **Benchmark pareado** (base × candidata, sem/com captura, 3×60 s, ordem alternada, régua ≤ 1,25, medianas):
  `python -B tests/bench_cp011.py --base DIR_BASE --candidata DIR_CANDIDATA` (sem `--sem-bind` usa o socket Unix real;
  `--sem-bind` = socketpair, resultado PARCIAL). Saída 0 OK, 1 falhou, 3 inconclusivo.

## CP 012 r2: serviço autônomo e instalador (macOS, usuário, sem sudo)

Um único processo (`echo_runtime.py`) roda o Mission Control existente de forma contínua. Layout, controles e Visual Feedback
não mudam; o `--usb` manual continua, agora com a mesma trava por usuário.

**Estados em espera (dentro do processo, sem render, sem SQLite, sem quadros, sem log repetido):**
tela **ausente** (nenhum 1cbe:0050), tela **ocupada** (presente, mas outro processo, p. ex. o Ombro, a segura) e tela **com erro**
(descritores inválidos, mais de uma tela, falha de enumeração/dependências). Backoff de 1 s até 5 s (reinicia no sucesso);
o log só registra mudança de situação. Perda do USB: invalida as capturas, fecha o socket e a aquisição, solta a interface e
reenumera. Perda da fonte: invalida na hora, mostra aviso seguro e, ao voltar, relê a composição (nova geração) sem soltar a tela.
SIGTERM em qualquer estado: fecha tudo e sai com 0 (o `launchd` não relança saída 0; falhas inesperadas saem != 0 e são relançadas
com `ThrottleInterval` 10 s; não há supervisor extra, e um erro persistente reinicia a cada 10 s, limitação aceita).

**Instalar / remover** (nada roda sem você pedir; rede só para o `pip` com hashes). **Pré-requisito: Python >= 3.11** (o Pillow 13.0.0 pinado exige 3.11); o `/usr/bin/python3` da Apple (3.9) não serve. Instale um, p. ex. `brew install python`. Sem `--python`, o instalador escolhe o primeiro Python >= 3.11 entre `/opt/homebrew/bin/python3`, `/usr/local/bin/python3`, o instalador oficial, o `python3` do PATH e `/usr/bin/python3`; se nenhum servir, para antes de mudar qualquer coisa, com a instrução. `--python` sempre prevalece, também validado:

    ./install.sh --channel-id ID --ombro-src /caminho/do/ombro-screen [--python /caminho/python3] [--flip] [--no-capture]
    ./uninstall.sh

O instalador valida argumentos, confere o SHA-256 dos 3 arquivos do driver (de novo a cada carga), cria uma cópia privada em
`~/Library/Application Support/Echo` (independente deste checkout e do Ombro), venv com `--require-hashes` e o plist
`~/Library/LaunchAgents/local.echo.runtime.plist` (KeepAlive `SuccessfulExit=false`, ThrottleInterval 10, caminhos absolutos).
Só ativa depois de tudo validado; se a ativação falhar, restaura a versão anterior. Reinstalar é idempotente. O desinstalador
desativa o job antes e remove só o que é do Echo (plist de outro programa e arquivos alheios ficam).

**Controle:** `echoctl status|start|stop|restart|logs [--lines N]` (0 ativo/ok, 3 parado, 4 não instalado, 1 falha) mais os
`screenshot` e `capture` de sempre. `stop` é `launchctl bootout` no domínio `gui/UID`; `start` usa `bootstrap`.

**Variáveis (só ensaio isolado):** `ECHO_HOME`, `ECHO_LAUNCH_AGENTS`, `ECHO_LAUNCHCTL`, `ECHO_GUI_UID`.

**Testes:** `VENV/bin/python -B -m unittest discover -s tests` (sintéticos; instalador com `launchctl` falso).
`tests/bench_runtime.py ativo|ocioso` mede o gate de desempenho com driver simulado.

**Lacunas conhecidas (só se prova fisicamente):** classificação real "ocupada" (errno do `abrir()`), custo real da enumeração
periódica do USB, reconexão física, `launchd` real (KeepAlive/ThrottleInterval em execução, ativação no login).

## Atualização do serviço (transição limitada)

`install.sh` descarrega o job anterior e espera (até 30 s) ele sair do launchd **antes** de alterar qualquer arquivo; se não sair, aborta sem mudar nada e orienta `echoctl restart`. A ativação nova e a reativação do rollback repetem `bootstrap` dentro do mesmo prazo, e os erros do launchctl são mostrados resumidos e sem caminhos. Carregado não basta: o processo precisa estar em execução e manter o mesmo pid por 5 s (lido de `launchctl print`, saída que a Apple não garante entre versões do macOS; se o formato mudar, a atualização é recusada e a versão anterior volta). Erro de comando, Ctrl-C ou SIGTERM no meio da troca também restauram a versão anterior. `kill -9` e queda de energia não são tratados na hora; a execução seguinte recupera a cópia anterior se a atual estiver faltando. Se a versão anterior não reativar, a mensagem indica `echoctl start`.\n\n`echoctl start|restart` segue a mesma regra: repete `bootstrap` por até 30 s, não o repete sobre um job já registrado e só informa "Echo ativo" com o mesmo processo de pé por 5 s. `echoctl stop|restart` e `uninstall.sh` esperam (até 30 s) o job sair do launchd; se não sair, falham, e o desinstalador não remove nada.

## CP 013: franquia do Grok no rodapé

Só no serviço (`echo_runtime.py`), e só quando `--grok-bin` é informado. O `install.sh` sempre informa
(`$HOME/.grok/bin/grok`, ou `--grok-bin /caminho/absoluto`). O `--usb` manual continua sem consulta.

**Consulta:** `grok usage --json`, sem shell, sem inferência e sem leitura de credenciais pelo Echo. Começa quando o Echo
assume a tela e se repete a cada 120 s; prazo de 5 s; saída limitada a 16 KiB; `stderr` descartado. Nunca há duas ao mesmo
tempo. Ao perder a tela ou encerrar, a consulta em curso é encerrada (só o processo dela, não o serviço do Grok). Em
reconexões em sequência há um piso de 10 s entre consultas. Só ficam em memória o percentual restante, a janela e o reset;
a resposta não é gravada nem registrada. O log tem apenas uma frase fixa por mudança (`consumo Grok: ...`).

**Cartão:** percentual restante, janela (semanal ou mensal) e tempo até o reset. Verde acima de 50, amarelo acima de 20
até 50, vermelho de 0 a 20. A cor indica franquia, não falha do provedor.

| Situação | Cartão |
| --- | --- |
| amostra válida | percentual, barra e, se couber, janela e reset |
| mais de 240 s sem sucesso, ou passou do reset | "desatualizado", sem percentual |
| CLI ausente, falha, resposta inválida ou sem plano | "consumo indisponível", sem barra |

Com a consulta ligada, o cartão do Grok aparece mesmo sem agente Grok em trabalho, então conta como mais um provedor na
divisão do rodapé. Não aparece com aviso de fonte indisponível nem na grade (mais de 7 satélites), que não tem rodapé.
(Descrição do CP 013; a apresentação atual é a do CP 015.)

**Limites conhecidos:** o formato real da resposta não foi conferido com a CLI real neste desenvolvimento (testes com
respostas simuladas); se a CLI mudar o formato, o cartão fica neutro. Uma queda brusca do Echo pode deixar a consulta em
curso (curta) terminar sozinha.

## CP 014-A: franquia do Antigravity no rodapé

Só no serviço, e só quando `--agy-bin` é informado. O `install.sh` sempre informa (`$HOME/.local/bin/agy`, ou
`--agy-bin /caminho/absoluto`). O cartão do Grok (CP 013) não muda e os dois funcionam juntos ou separados.

**Consulta:** `agy usage --json`, mesmas salvaguardas do Grok (sem shell, `stderr` descartado, 5 s, 16 KiB, ciclo de 120 s só
enquanto o Echo tem a tela, piso de 10 s entre reconexões, cancelamento do próprio processo, estado independente do Grok,
nada gravado além de uma frase fixa por mudança: `consumo Antigravity: ...`). Nenhuma credencial é lida pelo Echo.

**Leitura:** `command.data.groups[].buckets[]` com `id`, `name`, `window` (`5h` ou `weekly`), `remaining_fraction` (0 a 1) e,
opcionalmente, `reset_time` (ISO-8601 com fuso). Fração inválida, não finita ou fora de 0..1 descarta o bucket; percentual
arredondado para baixo; reset ausente ou inválido mantém o percentual sem contagem regressiva. Por janela vale o **menor**
restante válido (desempate pelo menor `id`); no máximo **2 cartões** (5h e semanal), cada um com o rótulo compacto do grupo
(`Antigravity · <grupo>`; no CP 015 o grupo vai no canto do cartão do provedor). O grupo de origem é sempre exibido; grupos distintos nunca são fundidos, mesmo com ids de bucket iguais (o Echo não
infere escopo compartilhado). O percentual é do grupo mostrado, nunca da conta inteira, e limites não são somados.

| Situação | Cartão |
| --- | --- |
| amostra válida | uma janela (5h, semanal) no cartão do provedor (CP 015; no CP 014-A eram cartões separados) |
| mais de 240 s sem sucesso, ou janela passou do reset | "desatualizado" (a janela vencida isoladamente) |
| CLI ausente, falha, resposta inválida ou sem franquia válida | um cartão neutro "Antigravity" |

**Limites conhecidos:** o contrato foi informado pelo Maestro; o desenvolvimento usou apenas respostas simuladas escritas à
mão. Empate de percentual: menor id do bucket e, persistindo, menor nome de grupo.

## CP 014-B: franquia do ChatGPT/Codex no rodapé

Só no serviço, e só quando `--codex-bin` é informado. O `install.sh` sempre informa (o `codex` do `PATH`, se for caminho
absoluto, senão `$HOME/.local/bin/codex`; ou `--codex-bin /caminho/absoluto`). Sem `--codex-bin` o comportamento é idêntico
ao do CP 014-A. Grok e Antigravity não mudam e os três funcionam juntos ou separados.

**Consulta:** `codex app-server --stdio` (o argv é exatamente esse), um processo de vida curta por consulta, JSON-RPC por linhas:
`initialize` (com `clientInfo`), notificação `initialized` e `account/rateLimits/read`, somente leitura, com a autenticação já
existente da CLI. Respostas casam por id; notificações e pedidos do servidor são ignorados; o stdin é fechado ao fim e só o filho
próprio é encerrado/recolhido. Prazo total 5 s, saída limitada a 64 KiB (excedeu = cartão neutro), `stderr` descartado, nunca
duas consultas ao mesmo tempo, ciclo de 120 s só enquanto o Echo tem a tela, piso de 10 s entre reconexões, estado independente.
Nenhuma inferência, reset, renovação, contratação ou crédito; nada da resposta é gravado. Log: uma frase fixa por mudança
(`consumo Codex: ...`); identificadores de conta e plano nunca são lidos para exibição nem registrados.

**Leitura:** `result.rateLimits.{primary,secondary}` com `usedPercent` (0..100, número finito, não booleano),
`windowDurationMins` (`300` = `5h`, `10080` = `semanal`; outras durações são ignoradas) e `resetsAt` (epoch Unix em segundos;
ISO, texto ou fora de faixa só oculta a contagem e mantém o percentual). Restante = `floor(100 - usado)`, nunca arredondado a
favor. No máximo **2 cartões** (`Codex 5h` e `Codex semanal`); uma janela, um cartão; repetida fica a de menor restante;
`rateLimits` ausente, vazio ou inválido: um cartão neutro "Codex". Os cartões **substituem** o rótulo genérico "Codex" quando a
consulta está ligada (nunca um cartão genérico a mais).

| Situação | Cartão |
| --- | --- |
| amostra válida | uma janela (5h, semanal) no cartão do provedor (CP 015; no CP 014-B eram cartões separados) |
| mais de 240 s sem sucesso, ou janela passou do reset | "desatualizado" |
| CLI ausente, falha, resposta inválida/grande ou sem janela reconhecida | um cartão neutro "Codex" |

**Desempenho:** as consultas dos provedores saem **defasadas em 5 s** (Grok, Antigravity, Codex) na primeira consulta de cada
tomada de tela, pelo próprio worker (atributo `delay`), sem serviço nem agendador novos; depois cada um segue a 120 s. 15 FPS e
aquisição de 1 s ficam como estão.

**Contrato observado:** CLI `codex` 0.173.0; o `app-server` é **experimental** e o esquema foi gerado localmente
(`codex app-server generate-json-schema`). Não atualize a CLI durante este checkpoint. A CLI é um script `node` e o launchd só
dá `/usr/bin:/bin`: o filho recebe a pasta da própria CLI à frente do `PATH` (instalação usual com `node` ao lado). A conferência
saneada do contrato real (só nomes e tipos) é `tests/check_codex_fields.py /caminho/absoluto/codex`.

**Limites conhecidos (histórico CP 014-B; com 11 entradas por janela no rodapé antigo):** a legibilidade a ~3 palmos é um aceite técnico provisório; o refinamento visual fica para um checkpoint próprio.

## CP 015: Provider Usage redesenhado (rodapé de 166 px)

Só a apresentação mudou: coleta, cadências (atividade 1 s, franquias 120 s, 15 FPS), Mascotinhos, associações, captura,
runtime e reconexão são os dos checkpoints anteriores. Os cartões por janela dos CP 013 a 014-B acima são histórico:
hoje as janelas de um mesmo provedor são fundidas num único cartão. Módulo: `echo_provider_usage.py`; geometria em
`echo_mascots.py` (`FOOTER`, `provider_slots`).

- **Rodapé fixo de 166 px** (1232×166, a partir de y=540), com cartões de 134 px de altura. A área orbital foi comprimida
  (a folga entre o rótulo do líder e o satélite central é de 2 px, antes 11 px); os tamanhos dos Mascotinhos não mudaram.
- **Um cartão por provedor**: nome no topo, grupo de modelos discreto no canto (ou "grupos distintos" se as janelas vêm de
  grupos diferentes; grupos nunca são somados).
- **Anéis concêntricos independentes**: anel externo = janela mais curta (5H), interno = semanal (7D); janela única = um
  anel só. Cada anel tem cor própria, pelos limites existentes (>50% verde, 21–50% âmbar, ≤20% vermelho). Os rótulos
  "5H" e "7D" vêm dos dados coletados, nada é presumido.
- **Percentuais grandes e em negrito**: 36 px com até 4 provedores, 31 px com 5.
- **Renovação em 16 px**, alinhada à direita, de alto contraste (ex.: `5H 1h22m · 7D 6d 2h`); sem horário de reset, a
  contagem é omitida em vez de inventada.
- **Layout 1–5**: 1 provedor fica centralizado (largura máxima 460 px); 2 a 5 dividem a largura em linha única centralizada
  (5 cartões = 236×134 px).
- **Dado vencido ou ausente**: janela vencida ou sem sucesso há mais de 240 s mostra "—" e "desatualizado", **nunca o
  percentual antigo**; sem coleta: anel tracejado, "—" e "indisponível". As regras de validade são as de antes.
- **Mais de 5 provedores**: contingência de chips compactos em duas linhas, sem omitir ninguém (hoje inalcançável com as
  integrações existentes).
- **Ordem**: a da vista (alfabética pelo nome do provedor).
- **Testes**: `tests/test_echo_provider_usage.py` (novo) e atualizações em `test_echo_mascots.py`, `test_echo_cp011.py`,
  `test_echo_agy_usage.py`, `test_echo_codex_usage.py`; `tests/render_cp015.py` gera capturas sintéticas. O instalador copia
  `echo_provider_usage.py` (teste de regressão em `test_echo_installer.py`).
- **Limites conhecidos**: a legibilidade a ~3 palmos na TURZX física é aceite humano, ainda não medido por testes.

## CP 014-C: franquia do OpenCode Go no rodapé

Fonte: endpoint documentado pelo provedor, `GET https://opencode.ai/inference/go/v1/usage`
([documentação](https://opencode.ai/docs/go)). Somente leitura, sem inferência, a cada 120 s. Janelas de 5H, semanal e
mensal, percentual restante (100 menos o usado informado) e horário de renovação. O escopo é a assinatura Go: não cobre
modelos gratuitos nem saldo avulso do workspace. Estatísticas locais de tokens (`opencode stats`) não são usadas.

**Ativação (opcional).** O Echo usa só uma chave guardada por você no Porta-chaves; não lê arquivos do OpenCode. No
Terminal (a chave é pedida na tela e não fica no histórico):

```sh
security add-generic-password -a "$USER" -s echo-opencode-go -T /usr/bin/security -w
```

Para desligar: `security delete-generic-password -s echo-opencode-go`. Sem o item, nada muda no rodapé e nada é
consultado na rede. A documentação não descreve chave somente leitura: a mesma chave também autoriza inferência. Prefira
uma chave própria para o Echo, que possa ser revogada sem afetar o restante (no Go Teams, a chave pessoal do membro).

| Situação | Rodapé |
|---|---|
| sem chave no Porta-chaves | como antes (cartão genérico, só se houver agente OpenCode) |
| chave recusada (401) ou sem assinatura Go (403) | cartão neutro "OpenCode" |
| falha, prazo de 5 s ou resposta inválida | mantém a última amostra até 240 s; depois "desatualizado" |
