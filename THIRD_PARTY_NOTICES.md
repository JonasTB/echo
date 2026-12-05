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

`echo_demo.py` não copia código do Ombro: em tempo de execução, e só no modo `--usb`, carrega de uma pasta
indicada pelo usuário os arquivos `tur_usb.py`, `usb_direto.py` e `logging_config.py` (mesma referência
f48d6a44bbb059930d7a136ab64c4a6363cdff53, mesma licença MIT acima, SHA-256 pinados no código). Se esses arquivos
forem redistribuídos junto com o Echo, o aviso MIT acima deve acompanhá-los.
