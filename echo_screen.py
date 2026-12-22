"""Echo: posse da tela USB TURZX 5,2" pelo driver pinado do Ombro, e a cadência de leitura.

O driver do Ombro (MIT, ver THIRD_PARTY_NOTICES.md) é carregado por caminho explícito, sem copiar nem alterar
o repositório dele: os três arquivos usados (tur_usb, usb_direto, logging_config) têm SHA-256 pinado, são lidos uma vez,
conferidos e executados a partir desses mesmos bytes. Só se usa procurar, problema_nos_descritores, TransporteUsb e
TelaTurUsb; nada de GerenteDeTelas, tela legada, brilho, reinício ou firmware.
"""
import hashlib
import sys
import types
from pathlib import Path
from typing import Dict, List, Optional

import echo_openbot as odb

OMBRO_COMMIT = "f48d6a44bbb059930d7a136ab64c4a6363cdff53"
OMBRO_PINS = {   # SHA-256 dos arquivos do Ombro nessa referência
    "logging_config.py": "3c04b58a88b6abfc5d830636db276176284eea5e32e94d18baaa3d3317080638",
    "usb_direto.py": "0b8f43fa6969e2d1e51be2bc7409dad362af26894ea4393379060ccd74fd16ee",
    "tur_usb.py": "3638a709b49e2f8a8c402e5396f0fcad04aa3bdd3712ecf5240d8729bd099567",
}
DEFAULT_INTERVAL_S = 1.0      # cadência inicial PROPOSTA (precisa de aprovação para uso real)
MIN_INTERVAL_S = 0.5
BACKOFF_MAX_S = 5.0


# ---------------------------------------------------------------- driver do Ombro (referência pinada)
class Refused(Exception):
    """Recusa segura: nada foi assumido."""


def load_ombro(directory: Path, pins: Optional[Dict[str, str]] = None) -> types.SimpleNamespace:
    """Lê uma vez os arquivos pinados do Ombro, confere o SHA-256 e executa esses mesmos bytes (sem sys.path, sem pycache)."""
    pins = OMBRO_PINS if pins is None else pins
    directory = Path(directory)
    sources = {}
    for name, digest in pins.items():
        f = directory / name
        if f.is_symlink() or not f.is_file():
            raise Refused("referência do Ombro incompleta")
        data = f.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise Refused("referência do Ombro diferente da pinada")
        sources[name[:-3]] = (str(f), data)
    loaded: List[str] = []
    try:
        for mod_name in ("logging_config", "usb_direto", "tur_usb"):
            if mod_name not in sources:
                continue
            path, data = sources[mod_name]
            module = types.ModuleType(mod_name)
            module.__file__ = path
            sys.modules[mod_name] = module
            loaded.append(mod_name)
            exec(compile(data, path, "exec"), module.__dict__)   # noqa: S102 - bytes já conferidos pelo hash
    except ImportError:
        for mod_name in loaded:
            sys.modules.pop(mod_name, None)
        raise Refused("dependência do driver ausente (Pillow)") from None
    tur = sys.modules["tur_usb"]
    return types.SimpleNamespace(procurar=tur.procurar, problema_nos_descritores=tur.problema_nos_descritores,
                                 TransporteUsb=tur.TransporteUsb, TelaTurUsb=tur.TelaTurUsb, problema=tur.problema)


def acquire_screen(ombro):
    """Exatamente uma TURZX 5,2" válida; zero, várias ou ocupada: recusa. Nunca derruba processo, reinicia ou muda brilho."""
    if ombro.problema():
        raise Refused("dependências USB ausentes (PyUSB, libusb ou PyCryptodome)")
    valid = [dev for dev in ombro.procurar() if ombro.problema_nos_descritores(dev) is None]
    if not valid:
        raise Refused("nenhuma TURZX 1cbe:0050 válida encontrada")
    if len(valid) > 1:
        raise Refused("mais de uma TURZX 1cbe:0050 válida: recusado")
    tela = ombro.TelaTurUsb(ombro.TransporteUsb(valid[0]))
    try:
        tela.abrir()          # em falha, o driver já libera o que abriu
    except Exception:  # noqa: BLE001 - ocupada, sem permissão ou sem resposta: recusa, sem insistir
        raise Refused("tela ocupada ou sem resposta: recusado (libere-a no Ombro e tente de novo)") from None
    return tela


def start(args, err, ombro=None):
    """Passos iniciais comuns (driver pinado, composição lida UMA vez, tela assumida). Devolve (código, None) se recusou,
    ou (None, (tela, cid, canal, líder, membros, ids, geração))."""
    cid = args.channel_id
    try:
        ombro = ombro or load_ombro(args.ombro_dir)
        gen0, (channel, lead, members) = odb._read_openbot(odb._roster_query(("id", cid)))
        ids = [m[0] for m in members]
        tela = acquire_screen(ombro)
    except Refused as e:
        print("recusado: %s." % e, file=err)
        return 6, None
    except PermissionError:
        print("recusado: caminho do banco do OpenBot sem os controles exigidos.", file=err)
        return 3, None
    except odb.SourceUnavailable as e:
        print("INDISPONÍVEL: fonte do OpenBot (%s); nada foi assumido." % e, file=err)
        return 4, None
    except odb.SourceError as e:
        print("erro: %s." % e, file=err)
        return 5, None
    return None, (tela, cid, channel, lead, members, ids, gen0)
