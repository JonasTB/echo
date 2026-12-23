# Install, customize, operate

English first. A seção em português vem depois.

These steps install the v1.2.1 tree for one user. They do not need sudo. Run them once.

## Requirements

- Apple silicon Mac. Checked on an M4 and macOS 27.3.
- Python 3.11 or newer. `brew install python`. The Apple `/usr/bin/python3` is too old. The service was checked on 3.14.7.
- A TURZX 5.2 inch panel, plugged in and not held by another program.
- A clean Ombro Screen checkout at `f48d6a44bbb059930d7a136ab64c4a6363cdff53`.

## Install

```sh
git clone https://github.com/jvrodrigs/ombro-screen.git
git -C ombro-screen checkout --detach f48d6a44bbb059930d7a136ab64c4a6363cdff53
git -C ombro-screen status --short
brew install python
git clone --branch v1.2.1 https://github.com/JonasTB/echo.git
cd echo
./install.sh --channel-id CHANNEL --ombro-src ../ombro-screen
```

`CHANNEL` is the OpenBot channel whose members this panel should show. It defines who appears, not where activity counts: the state of each member covers every channel and private chat. It is not printed on the panel.

The installer copies Echo to `~/Library/Application Support/Echo`, installs pinned dependencies, and only then swaps the LaunchAgent. If the new process does not stay up, the previous version returns.

`--opencode-go` and capture are included unless you pass `--no-capture`. Paths to the Grok, Antigravity, and Codex tools can be set with `--grok-bin`, `--agy-bin`, and `--codex-bin`.

## Update or go back

Run the installer of the version you want, from its tag. From an existing clone with no local changes:

```sh
git fetch --tags
git checkout --detach v1.2.1
./install.sh --channel-id CHANNEL --ombro-src ../ombro-screen
```

Pass the same options as before. The installer does not remember them. To go back, use `v1.2.0` in the same steps. `identities.json` and the logs stay in both directions. Do not uninstall to change versions. `echoctl status --verbose` does not exist in v1.0.0.

## Customize

Shapes and colors are optional. Create `~/Library/Application Support/Echo/identities.json` with mode `0600` before you start, or restart once after you change it. The file is read only at start.

```json
{
  "agents": {
    "agent-00000000-0000-4000-8000-000000000001": {"shape": "orbita"},
    "agent-00000000-0000-4000-8000-000000000002": {"shape": "ombro-cloud", "color": "#f49029"}
  }
}
```

`shape` is one of the twelve Mascotinhos names in the catalog. `color` always wins. `fallback_color` is used only when the profile has no color. A bad entry is ignored. The uninstall keeps this file.

## Commands

From `~/Library/Application Support/Echo/app`:

| Command | Result |
|---|---|
| `echoctl status` | `Echo ativo.` and exit 0. Exit 3 means installed and stopped. Exit 4 means not installed. |
| `echoctl status --verbose` | The same status and exit codes, plus service facts and the last event logged for each provider. That event is history. It does not show whether a provider works now. See [Diagnostics](../README.md#diagnostics). |
| `echoctl start` | Loads the agent and waits until the same process stays up for 5 seconds. |
| `echoctl stop` | Unloads the agent. |
| `echoctl restart` | Stop, then start. |
| `echoctl logs` | The end of `echo.log`, and `launchd.err` when that file exists. |
| `echoctl screenshot` | One PNG of the last frame the driver accepted. Requires capture. |

## Uninstall

```sh
./uninstall.sh
```

This unloads the agent first and removes only Echo's app, virtualenv, and logs. `identities.json` stays. Do not use sudo.

## Troubleshooting

| What you see | What to do |
|---|---|
| `echoctl logs` mentions `launchd.err` | Read the age of the file. An old file is not a current failure. |
| Panel says the source is unavailable | OpenBot is not running, or this channel is not available. Echo keeps running. Open OpenBot again. |
| Mascots look generic | `identities.json` is missing, unreadable, or was added after the process started. Fix the file, then `echoctl restart` once. |
| Install fails | The installer restores the previous version. Run `echoctl status` and `echoctl logs`. |
| USB was unplugged | Plug it back. Echo waits and returns. You do not reinstall. |
| Another program holds the panel | Leave the panel free in Ombro, then `echoctl restart` once. |

## Português

Instale uma vez, sem sudo.

```sh
git clone https://github.com/jvrodrigs/ombro-screen.git
git -C ombro-screen checkout --detach f48d6a44bbb059930d7a136ab64c4a6363cdff53
brew install python
git clone --branch v1.2.1 https://github.com/JonasTB/echo.git
cd echo
./install.sh --channel-id CANAL --ombro-src ../ombro-screen
```

`CANAL` é o canal do OpenBot cujos integrantes a tela deve mostrar. Ele define quem aparece, não onde a atividade conta: o estado de cada integrante vale em todos os canais e conversas privadas. Ele não é impresso na tela.

Para atualizar, rode o instalador da versão desejada a partir da tag, em um clone sem alterações locais:

```sh
git fetch --tags
git checkout --detach v1.2.1
./install.sh --channel-id CANAL --ombro-src ../ombro-screen
```

Repita as mesmas opções de antes; o instalador não as guarda. Para voltar, use `v1.2.0` nos mesmos passos. O `identities.json` e os logs ficam nos dois sentidos. Não desinstale para trocar de versão. `echoctl status --verbose` não existe na v1.0.0.

A personalização fica em `~/Library/Application Support/Echo/identities.json`, modo `0600`. O Echo lê esse arquivo só na partida. O exemplo acima usa identificadores fictícios.

Os comandos são `echoctl status`, `start`, `stop`, `restart`, `logs` e `screenshot`. `echoctl status --verbose` acrescenta fatos do serviço e o último evento registrado de cada provedor. Esse evento é histórico e não mostra se o provedor funciona agora. Veja [Diagnóstico](../README.pt-BR.md#diagnóstico). `./uninstall.sh` tira o serviço e preserva o `identities.json`.

Se a fonte sumir, o Echo continua: os Mascotinhos ficam parados, e CPU e RAM seguem atualizando. Abra o OpenBot de novo. Se a USB sair, reconecte. Não reinstale.
