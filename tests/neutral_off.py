"""CP 019: o UNKNOWN com fonte válida agora anima (`neutral=True`). Estes testes cobrem o caminho que continua estático
(fonte inválida/banner, quadro idêntico não reenviado): `static_unknown` roda o teste com o neutro animado desligado."""
import functools
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import echo_mascots as em  # noqa: E402


def static_unknown(test):
    original = em.Mascot.set_working

    def forced(self, working, now, dozing=False, waiting=False, neutral=False):
        return original(self, working, now, dozing, waiting, False)

    @functools.wraps(test)
    def wrapper(*args, **kwargs):
        with mock.patch.object(em.Mascot, "set_working", forced):
            return test(*args, **kwargs)
    return wrapper
