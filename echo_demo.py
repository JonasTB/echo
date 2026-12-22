"""Echo: demonstração terminal do Mission Control (prévia PNG e tela USB TURZX 5,2").

Dois modos, exclusivos:
  --preview ARQ.png   desenha um quadro de FIXTURE sintética (sem USB, sem SQLite) e grava o PNG.
  --usb               composição lida uma vez do OpenBot e atividade periódica de um canal, enviada à tela.

A tela USB usa o driver pinado do Ombro (ver echo_screen.py). O desenho está em echo_view.py. Quadro só quando muda.
Indisponibilidade nunca vira IDLE nem deixa o quadro antigo parecer atual. IDs nativos nunca são impressos nem desenhados.
"""
import argparse
import math
import sys
import time
from pathlib import Path
from typing import Callable, List, Optional

import echo_mascots as em  # noqa: F401 - parte da interface deste módulo
import echo_openbot as odb
# Interface preservada: quem usa estes nomes por echo_demo continua recebendo os mesmos objetos.
from echo_draw import (CARD, GOLD, GRAY, GREEN, H, RED, USAGE_RED, W, _Pen, state_label, usage_color,  # noqa: F401
                       waiting_note)
from echo_screen import (BACKOFF_MAX_S, DEFAULT_INTERVAL_S, MIN_INTERVAL_S, OMBRO_PINS, Refused,  # noqa: F401
                         acquire_screen, start)
from echo_view import (DISPLAY_NAMES, View, build_view, display_name, provider_labels, render_mascot_view,  # noqa: F401
                       render_view, to_native)

try:
    from PIL import Image
except ImportError:  # a prévia e a tela precisam do Pillow; o resto do Echo não
    Image = None


def fixture_view(kind: str = "normal") -> View:
    """Quadro SINTÉTICO: homônimos, líder, WORKING e UNKNOWN. `links` mostra ligações ILUSTRATIVAS (não são dados)."""
    members = [("m1", "Maestro"), ("m2", "Builder"), ("m3", "Reviewer"), ("m4", "Research"), ("m5", "Maestro"), ("m6", "Knowledge")]
    working = {"m1": "codex", "m3": "claude"}
    if kind == "unavailable":
        return build_view("Echo", "m1", members, None, "FONTE INDISPONÍVEL: dados anteriores ocultados", tag="FIXTURE")
    if kind == "links":
        return build_view("Echo", "m1", members, working, links=(("m1", "m3", True), ("m1", "m2", False)),
                          tag="FIXTURE · LIGAÇÕES ILUSTRATIVAS")
    return build_view("Echo", "m1", members, working, tag="FIXTURE")


def view_key(view: View):
    return (view.channel, view.banner, view.providers, view.links, view.links_off,
            tuple((m.name, m.lead, m.state, m.homonym) for m in view.members))


def _send(tela, view: View, flip: bool) -> None:
    tela.enviar_imagem(to_native(render_view(view), flip))


def run_usb(args, err, ombro=None, sleep: Callable[[float], None] = time.sleep) -> int:
    """Uma composição, depois atividade periódica de um canal. Ctrl-C ou falha liberam a tela. Sem reconexão automática."""
    code, started = start(args, err, ombro)
    if started is None:
        return code
    tela, cid, channel, lead, members, ids, gen0 = started
    code, last, fails = 0, None, 0
    try:
        while True:
            banner = None
            try:
                gen, working = odb.read_channel_activity(cid, ids)
                if gen != gen0:
                    banner, working = "FONTE MUDOU: composição pode estar defasada; reinicie o Echo", None
                fails = 0
            except odb.SourceUnavailable:
                banner, working = "FONTE INDISPONÍVEL: dados anteriores ocultados", None
                fails += 1
            except PermissionError:
                print("recusado: caminho do banco do OpenBot sem os controles exigidos.", file=err)
                code = 3
                break
            except odb.SourceError as e:
                print("erro: %s." % e, file=err)
                code = 5
                break
            view = build_view(channel, lead, members, working, banner)
            if view_key(view) != last:           # quadro só quando mudou
                if last is not None and banner:
                    print("fonte indisponível ou alterada; quadro de aviso enviado.", file=err)
                _send(tela, view, args.flip)
                last = view_key(view)
            sleep(args.interval if not fails else min(BACKOFF_MAX_S, args.interval * 2 ** fails))
    except KeyboardInterrupt:
        code = 0
    except OSError:
        print("falha na tela USB: desconectada ou recusou o envio; reconecte e reinicie manualmente.", file=err)
        code = 7
    finally:
        try:   # o último quadro não pode parecer atual depois que o Echo sai
            if tela.aberta and code != 7:
                _send(tela, build_view(channel, lead, members, None, "ECHO ENCERRADO: dados não são atuais"), args.flip)
        except BaseException:  # noqa: BLE001 - arrumação; a liberação abaixo é o que importa
            pass
        tela.fechar()
    return code


# ---------------------------------------------------------------- CLI
def main(argv: Optional[List[str]] = None, out=None, err=None, ombro=None, sleep=time.sleep) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    p = argparse.ArgumentParser(prog="echo_demo", description="Demonstração do Mission Control do Echo.")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", type=Path, metavar="ARQ.png", help="grava um quadro de fixture sintética (sem USB nem SQLite)")
    mode.add_argument("--usb", action="store_true", help="envia o Mission Control de um canal à TURZX 5,2\" (posse explícita)")
    p.add_argument("--unavailable", action="store_true", help="(prévia) desenha o quadro de fonte indisponível")
    p.add_argument("--links", action="store_true",
                   help="(prévia com --mascots) mostra ligações ILUSTRATIVAS entre agentes; não são dados reais")
    p.add_argument("--channel-id", help="ID estável do canal (com --usb)")
    p.add_argument("--ombro-dir", type=Path, help="pasta do Ombro na referência pinada (com --usb)")
    p.add_argument("--screen-released", action="store_true",
                   help="confirma que um humano liberou a tela no Ombro (exigido por --usb)")
    p.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S,
                   help="segundos entre leituras de atividade; finito e >= %s (padrão %s, proposto)" % (MIN_INTERVAL_S, DEFAULT_INTERVAL_S))
    p.add_argument("--flip", action="store_true", help="paisagem invertida (ROTATE_90 no lugar de ROTATE_270)")
    p.add_argument("--mascots", action="store_true",
                   help="Mascotinhos animados (precisa do pacote mascotinhos em venv isolada; ver requirements-demo.txt)")
    p.add_argument("--fps", type=int, choices=(10, 15), default=15, help="(com --mascots) quadros por segundo; padrão 15")
    p.add_argument("--at", type=float, default=0.0, help="(prévia com --mascots) instante da animação em segundos")
    p.add_argument("--metrics", action="store_true", help="(com --usb --mascots) imprime métricas agregadas a cada 5 s")
    p.add_argument("--capture", action="store_true",
                   help="(com --usb --mascots) atende o echoctl por socket Unix privado; PNG só sob demanda")
    args = p.parse_args(argv)
    if Image is None:
        p.error("falta o Pillow (pip install pillow)")
    if not args.mascots and (args.fps != 15 or args.at or args.metrics):
        p.error("--fps, --at e --metrics só valem com --mascots")
    if args.capture and not (args.usb and args.mascots):
        p.error("--capture só vale com --usb --mascots")
    if args.mascots:
        import echo_mascots
        if not echo_mascots.available():
            p.error("falta o pacote mascotinhos==0.2.0 (venv isolada: pip install --require-hashes -r requirements-demo.txt)")
        if args.at and (not args.preview or not math.isfinite(args.at) or args.at < 0):
            p.error("--at só vale com --preview e deve ser finito e >= 0")
        if args.metrics and not args.usb:
            p.error("--metrics só vale com --usb")
    if args.preview:
        if args.channel_id or args.ombro_dir or args.screen_released:
            p.error("--preview não aceita --channel-id, --ombro-dir nem --screen-released")
        if args.preview.suffix.lower() != ".png" or args.preview.exists():
            p.error("--preview exige um caminho .png que ainda não exista")
        if args.links and (not args.mascots or args.unavailable):
            p.error("--links só vale com --preview --mascots (sem --unavailable)")
        view = fixture_view("unavailable" if args.unavailable else "links" if args.links else "normal")
        if args.mascots:
            import echo_mascots
            ids = ["m1", "m2", "m3", "m4", "m5", "m6"]       # os IDs sintéticos da fixture
            mascots, geom = echo_mascots.build(ids, "m1")
            for m, member in zip(mascots, view.members):
                m.set_working(member.state == odb.WORKING, args.at)
            img = render_mascot_view(view, mascots, geom, args.at)
        else:
            img = render_view(view)
        img.save(args.preview, "PNG")
        print("prévia sintética gravada (%dx%d, paisagem)" % (W, H), file=out)
        return 0
    if args.unavailable or args.links:
        p.error("--unavailable e --links só valem com --preview")
    if not args.channel_id or not args.ombro_dir:
        p.error("--usb exige --channel-id e --ombro-dir")
    if not args.screen_released:
        p.error("--usb exige --screen-released: um humano precisa liberar a tela no Ombro antes")
    if not math.isfinite(args.interval) or args.interval < MIN_INTERVAL_S:
        p.error("--interval deve ser finito e >= %s s" % MIN_INTERVAL_S)
    import echo_runtime as rt         # import tardio: só o modo USB precisa do runtime
    lock = rt.InstanceLock()          # uma instância por usuário: o serviço instalado e este modo físico se excluem
    try:
        lock.acquire()
    except rt.InstanceBusy:
        print("recusado: outra instância do Echo (serviço instalado ou modo físico) já usa a tela.", file=err)
        return rt.EX_BUSY
    except OSError:
        print("recusado: diretório do Echo sem os controles exigidos.", file=err)
        return 3
    try:
        with rt.sigterm_as_interrupt():      # SIGTERM = Ctrl-C: limpeza normal e saída 0
            if args.mascots:
                import echo_stream
                import echo_system_usage
                args.system = echo_system_usage.SystemUsage()
                return echo_stream.run(args, err, ombro=ombro)
            return run_usb(args, err, ombro=ombro, sleep=sleep)
    except KeyboardInterrupt:
        return 0
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
