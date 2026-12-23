# Ombro driver

v1.2.1 does not update the driver. The pin is the same as in v1.0.0, v1.1.0, and v1.2.0: Ombro Screen `f48d6a44bbb059930d7a136ab64c4a6363cdff53`. Echo copies three files and checks SHA-256. It does not vendor them.

| File | SHA-256 in v1.0.0, v1.1.0, v1.2.0, and v1.2.1 |
|---|---|
| `logging_config.py` | `3c04b58a88b6abfc5d830636db276176284eea5e32e94d18baaa3d3317080638` |
| `usb_direto.py` | `0b8f43fa6969e2d1e51be2bc7409dad362af26894ea4393379060ccd74fd16ee` |
| `tur_usb.py` | `3638a709b49e2f8a8c402e5396f0fcad04aa3bdd3712ecf5240d8729bd099567` |

The same map is `OMBRO_PINS` in `echo_screen.py`. `install.sh` copies those files, then `echo_runtime.py verify-driver` refuses any other bytes. Python wheels in `requirements-demo.txt` stay hash-pinned for the platform that was checked: macOS on Apple silicon.

## Later update

Do this only in a future checkpoint, with a clean checkout and a review. Do not point the installed app at an unpinned tree.

1. Clone Ombro Screen if needed and check out the chosen commit in detached HEAD. `git status --short` must be empty. Record the full commit id.
2. Hash the three files above. Compare them with `OMBRO_PINS`. If they differ, stop. Do not install.
3. Read the Ombro license and `THIRD_PARTY_NOTICES.md`. Keep the MIT credit and the new commit id.
4. In a candidate change, replace `OMBRO_PINS` with the new hashes and update `requirements-demo.txt` only for wheels that actually changed. Hashes are per platform. Do not reuse an Apple silicon hash on another platform.
5. Run `python echo_runtime.py verify-driver PATH` on that checkout. It must print that the driver matches.
6. Run the unit tests that do not open the USB device. A physical panel check is a separate, supervised step.
7. Install only after that review. The installer already keeps the previous app and restores it if the new process does not stay up. `echoctl status` and `echoctl logs` confirm which copy is running.

## Rollback

- Before any install: leave `OMBRO_PINS`, `requirements-demo.txt`, and the installed app untouched.
- After a failed install: the installer restores the previous app. Confirm with `echoctl status`. Do not delete the previous copy by hand while the service is up.
- After a published pin change that must be undone: restore the previous three hashes and the previous requirements file from the last good commit, review, then install that tree again. Do not mix new driver files with old hashes.

## Português

A v1.2.1 não atualiza o driver. O pin é o mesmo da v1.0.0, da v1.1.0 e da v1.2.0: `f48d6a44bbb059930d7a136ab64c4a6363cdff53`. São três arquivos, conferidos por SHA-256, fora da árvore Git do Echo.

Uma atualização futura começa por um checkout destacado e limpo. Se o hash divergir, pare. Atualize os pins e os hashes de dependência só no candidato, rode `verify-driver` e os testes sem USB, e só então instale. Se a partida falhar, o instalador devolve a cópia anterior. Para desfazer um pin já publicado, volte aos hashes do último commit bom e instale de novo essa árvore. Não misture arquivos novos com hashes antigos.
