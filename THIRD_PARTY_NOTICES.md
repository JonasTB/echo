# Avisos de terceiros

`echo_observer.py` adapta ideias (identidade da sessão com sufixo por PID e verificação de
vida do processo) de `ColetorClaude._sessoes` em `coletores/claude.py` do Ombro
v0.9.0-beta.4 (commit f48d6a44bbb059930d7a136ab64c4a6363cdff53), licença MIT:

```
MIT License

Copyright (c) 2026 Ombro Screen contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

`echo_screen.py` não copia código do Ombro: em tempo de execução, e só no modo `--usb`, carrega de uma pasta
indicada pelo usuário os arquivos `tur_usb.py`, `usb_direto.py` e `logging_config.py` (mesma referência
f48d6a44bbb059930d7a136ab64c4a6363cdff53, mesma licença MIT acima, SHA-256 pinados no código). Se esses arquivos
forem redistribuídos junto com o Echo, o aviso MIT acima deve acompanhá-los.

`echo_mascots.py` usa, em tempo de execução, o pacote `mascotinhos` 0.2.0 (PyPI, wheel SHA-256
`d648df6de5bcd72d953afa82a2f9dc1f44124de8b89e2375b66002c7fc759871`), instalado em venv isolada a partir de
`requirements-demo.txt`; nenhum código ou forma dele é copiado para este repositório; a única
animação derivada é a descrita no fim deste arquivo. O pacote é
distribuído sob MIT AND OFL-1.1: MIT para o código e as formas derivadas do projeto upstream open-bot-avatar (com o
`NOTICE` que o acompanha) e SIL OFL-1.1 para a fonte JetBrains Mono. Quem redistribuir o pacote junto com o Echo
deve levar os arquivos `LICENSE`, `NOTICE` e a licença OFL-1.1 da fonte, como vêm no wheel.

`anim-echo/trabalhando.json` é uma variante da animação `trabalhando` do pacote `vivo` do mascotinhos 0.2.0 (mesmo
formato e mesma engrenagem; olhos, movimento, olhares e piscadas alterados para o Echo). `anim-echo/ocioso.json` é a animação `ocioso` do mesmo
pacote com um único ajuste (a fila de z começa 12 unidades de palco mais baixa). Licença do original:

```
MIT License

Copyright (c) 2026 Jonas Timbaúba, João Vitor Lima e Gilson Bezerra
Portions Copyright (c) 2026 Ombro Screen contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
