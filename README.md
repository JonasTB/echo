# echo

## Observador local Claude (primeiro provedor)

CLI somente leitura que mostra provedor, sessão e estado (`WORKING`, `WAITING`, `IDLE`, `UNKNOWN`)
a partir de registros `<pid>.json`. Python 3 e biblioteca padrão, sem dependências.

```
python3 echo_observer.py --dir DIRETORIO            # fixtures sintéticas: retrato
python3 echo_observer.py --dir DIRETORIO --watch    # imprime só as mudanças (Ctrl-C encerra)
python3 echo_observer.py --live                     # observação real, opt-in (rótulos opacos)
python3 echo_observer.py --live --watch
python3 -B -m unittest discover -s tests            # testes (fixtures sintéticas; -B evita __pycache__)
```

`--live` e `--dir` são mutuamente exclusivos. `--live` lê somente `~/.claude/sessions` (o diretório
padrão; `CLAUDE_CONFIG_DIR` não é usado) e exige que `~/.claude` e `~/.claude/sessions` sejam
diretórios reais do usuário, não links. `--dir` recusa os caminhos reais conhecidos (`~/.claude`,
`CLAUDE_CONFIG_DIR`) com saída 3.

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
