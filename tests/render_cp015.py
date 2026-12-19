"""Capturas SINTÉTICAS do Provider Usage (CP 015): grava PNGs 1280x720 de cenários fictícios. Sem USB, sem coleta, sem rede.

Uso: python tests/render_cp015.py PASTA_DE_SAIDA   (precisa do pacote mascotinhos, como a prévia do Echo)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import echo_agy_usage as ea  # noqa: E402
import echo_demo as ed  # noqa: E402
import echo_grok_usage as eg  # noqa: E402
import echo_mascots as em  # noqa: E402

IDS = ["m1", "m2", "m3", "m4", "m5", "m6"]
MEMBERS = [("m1", "Engineering Maestro"), ("m2", "Senior Developer / Builder"), ("m3", "Senior Code Reviewer"),
           ("m4", "Research & Benchmark Engineer"), ("m5", "Knowledge Manager"), ("m6", "Visual Designer")]


def ok(pct, window, cd=""):
    return eg.Card("ok", pct, window, cd)


def two(name, group, a, b):
    """Cartões por janela, como a coleta os entrega (5h e semanal)."""
    out = []
    for window, card, g in (("5h", a, group), ("semanal", b, group)):
        if card is not None:
            out.append(ea.AgyCard("%s %s" % (name, window), "%s · %s" % (name, g) if g else name, card))
    return tuple(out)


def view(providers, usage_set, working=("m1",), links=()):
    v = ed.build_view("Echo", "m1", MEMBERS, {m: p for m, p in zip(working, ["codex", "claude", "grok"])}, links=links,
                      usage=usage_set)
    return ed.View(v.channel, v.members, v.banner, tuple(providers), v.links, v.tag, v.links_off, v.usage, v.agy)


SCENARIOS = {
    "1-provedor": lambda: view(["Antigravity 5h", "Antigravity semanal"], ea.UsageSet(None, two("Antigravity", "Gemini Models",
                               ok(95, "5h", "1h 22min"), ok(98, "semanal", "6d 2h")), ())),
    "3-provedores": lambda: view(["Antigravity 5h", "Antigravity semanal", "Codex 5h", "Codex semanal", "Grok"],
                                 ea.UsageSet(ok(93, "semanal", "6d 15h"),
                                             two("Antigravity", "Gemini Models", ok(95, "5h", "1h 22min"), ok(98, "semanal", "6d 2h")),
                                             two("Codex", "", ok(34, "5h", "1h 10min"), ok(88, "semanal", "4d 3h")))),
    "5-provedores-mistos": lambda: view(
        ["Antigravity 5h", "Antigravity semanal", "Codex 5h", "Codex semanal", "Grok", "Claude", "OpenCode"],
        ea.UsageSet(ok(93, "semanal", "6d 15h"),
                    two("Antigravity", "Gemini Models", ok(95, "5h", "1h 22min"), ok(98, "semanal", "6d 2h")),
                    two("Codex", "", ok(34, "5h", "1h 10min"), ok(88, "semanal", "4d 3h")))),
    "5-vencidos": lambda: view(
        ["Antigravity 5h", "Antigravity semanal", "Codex", "Grok", "Claude", "OpenCode"],
        ea.UsageSet(eg.STALE, two("Antigravity", "Gemini Models", eg.STALE, ok(98, "semanal", "6d 2h")),
                    (ea.AgyCard("Codex", "Codex", eg.UNAVAILABLE),))),
    "5-cheio-100": lambda: view(
        ["Antigravity 5h", "Antigravity semanal", "Codex 5h", "Codex semanal", "Grok", "Claude", "OpenCode"],
        ea.UsageSet(ok(100, "semanal", "23d 23h"), two("Antigravity", "Gemini 3 Pro Preview", ok(100, "5h", "4h 59min"), ok(100, "semanal", "6d 23h")),
                    two("Codex", "", ok(8, "5h", "59min"), ok(0, "semanal", "<1min")))),
}


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    mascots, geom = em.build(IDS, "m1")
    for m, mem in zip(mascots, ed.build_view("Echo", "m1", MEMBERS, {"m1": "codex"}).members):
        m.set_working(mem.state == "WORKING", 0.0)
    for name, make in SCENARIOS.items():
        ed.render_mascot_view(make(), mascots, geom, 1.0).save(out / ("cp015-%s.png" % name), "PNG")
        print("gravado", name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
