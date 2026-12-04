# echo

## Observador local Claude (primeiro provedor)

CLI somente leitura que mostra provedor, sessão e estado (`WORKING`, `WAITING`, `IDLE`, `UNKNOWN`)
a partir de registros `<pid>.json` de um diretório informado explicitamente. Python 3 e biblioteca
padrão, sem dependências.

```
python3 echo_observer.py --dir DIRETORIO            # retrato
python3 echo_observer.py --dir DIRETORIO --watch    # imprime só as mudanças (Ctrl-C encerra)
python3 -m unittest discover -s tests               # testes (fixtures sintéticas)
```

Limites desta primeira entrega:

- Validada somente com fixtures sintéticas. A leitura do diretório real do Claude (`~/.claude`
  ou `CLAUDE_CONFIG_DIR`) é recusada até que os campos presentes nos registros reais sejam
  comprovados antes da leitura (condição do plano r1). O código do Ombro indica que registros
  reais podem ter campos além do mínimo (por exemplo `cwd`); o Echo não os guarda nem imprime.
- Atribuição a agente ou canal do OpenBot não é comprovada: a saída diz isso e nada é inferido.
- Estado ausente, desconhecido ou mais velho que `--stale-after` (hipótese, padrão 600 s) é
  `UNKNOWN`, nunca `IDLE`. PID vivo confirma presença, não atividade.
- Latência não medida.

Avisos de terceiros em `THIRD_PARTY_NOTICES.md`.
