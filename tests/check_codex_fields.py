"""CP 014-B: conferência SANEADA do contrato real do `codex app-server` (só NOMES e TIPOS; nada é guardado nem impresso além disso).

    VENV/bin/python -B tests/check_codex_fields.py /caminho/absoluto/codex

Roda a mesma consulta do Echo (`app-server --stdio`, `initialize`, `account/rateLimits/read`, leitura somente) com a autenticação
já existente da CLI e imprime, por janela (primary/secondary): presença e tipo de usedPercent, windowDurationMins e resetsAt,
se a duração é uma das mapeadas (300 ou 10080), se o percentual e o reset passam nas validações do Echo, e quais cartões
resultariam (rótulos fixos). NÃO imprime percentuais, instantes, identificadores de conta, plano nem créditos.
Saída: 0 consulta feita, 1 falhou (nota fixa), 2 uso incorreto.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import echo_codex_usage as ec  # noqa: E402
import echo_grok_usage as eg  # noqa: E402


def kind(value):
    return type(value).__name__ if value is not None else "ausente"


def main(argv):
    if len(argv) != 2 or not os.path.isabs(argv[1]):
        print("uso: check_codex_fields.py /caminho/absoluto/codex", file=sys.stderr)
        return 2
    try:
        result = ec.fetch(argv[1], threading.Event())
    except eg.Failure as e:
        print(json.dumps({"consulta": "falhou", "nota": e.note}, ensure_ascii=False))
        return 1
    snap = result.get("rateLimits")
    report = {"consulta": "ok", "rateLimits": kind(snap), "janelas": {}}
    if isinstance(snap, dict):
        for key in ("primary", "secondary"):
            w = snap.get(key)
            if not isinstance(w, dict):
                report["janelas"][key] = kind(w)
                continue
            report["janelas"][key] = {
                "usedPercent": kind(w.get("usedPercent")), "usedPercent_valido": ec._used(w.get("usedPercent")) is not None,
                "windowDurationMins": kind(w.get("windowDurationMins")),
                "duracao_mapeada": w.get("windowDurationMins") in ec.WINDOWS if not isinstance(w.get("windowDurationMins"), bool) else False,
                "resetsAt": kind(w.get("resetsAt")), "resetsAt_valido": ec._reset(w.get("resetsAt")) is not None}
    try:
        cards = ec.cards_of(ec.parse(result, time.monotonic(), time.time()), time.monotonic(), time.time())
    except (eg.Failure, ec.NoData):
        cards = ec.cards_of(None, 0, 0)
    report["cartoes"] = [c.slot for c in cards]
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
