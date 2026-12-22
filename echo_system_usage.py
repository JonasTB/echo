"""Echo: uso global de CPU e RAM deste Mac, lido do próprio sistema (CP 029).

Só biblioteca padrão: três chamadas da libSystem via ctypes, sem subprocesso, disco, rede ou privilégio. Uma thread própria
lê a cada INTERVAL_S e guarda só o último valor; quem desenha consulta a memória (`current`) e nunca espera por uma leitura.
  CPU = parte ocupada (usuário + sistema + nice) dos ticks de TODOS os núcleos entre duas leituras: 0 a 100.
  RAM = "Memória Usada" do Monitor de Atividade: apps (anônimas - descartáveis) + sistema (wired) + comprimida, sobre a
        memória física. O cache de arquivos fica fora e a comprimida entra uma vez, pelo espaço físico que ocupa.
Cada métrica falha e envelhece sozinha: sem valor válido e recente ela é None, nunca 0.
"""
import ctypes
import threading
import time
from typing import Callable, Optional, Tuple

INTERVAL_S = 1.0
STALE_S = 5.0                          # leitura presa: depois disso o último valor deixa de ser atual
TICKS_MOD = 2 ** 32                    # os contadores de CPU do sistema têm 32 bits e dão a volta
_CPU_LOAD, _CPU_COUNT = 3, 4           # HOST_CPU_LOAD_INFO: ticks de usuário, sistema, ocioso e nice
_VM_INFO64 = 4                         # HOST_VM_INFO64
Reading = Tuple[Optional[int], Optional[int]]


class _VmStatistics64(ctypes.Structure):
    """vm_statistics64 até a revisão 1 (mach/vm_statistics.h); o sistema aceita quem pede só esta parte."""
    _fields_ = ([(n, ctypes.c_uint32) for n in ("free", "active", "inactive", "wire")] +
                [(n, ctypes.c_uint64) for n in ("zero_fill", "reactivations", "pageins", "pageouts", "faults", "cow_faults",
                                                "lookups", "hits", "purges")] +
                [(n, ctypes.c_uint32) for n in ("purgeable", "speculative")] +
                [(n, ctypes.c_uint64) for n in ("decompressions", "compressions", "swapins", "swapouts")] +
                [(n, ctypes.c_uint32) for n in ("compressor", "throttled", "external", "internal")] +
                [("uncompressed_in_compressor", ctypes.c_uint64)])


class _Mac:
    """Chamadas do sistema. A porta do host é obtida uma vez (cada `mach_host_self` acumularia uma referência)."""

    def __init__(self):
        self.lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        self.lib.mach_host_self.restype = ctypes.c_uint32
        for call in (self.lib.host_statistics, self.lib.host_statistics64):
            call.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self.lib.sysctlbyname.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p,
                                          ctypes.c_size_t]
        self.host = self.lib.mach_host_self()
        self.page = ctypes.c_ulong.in_dll(self.lib, "vm_kernel_page_size").value
        total, size = ctypes.c_uint64(), ctypes.c_size_t(8)
        if self.lib.sysctlbyname(b"hw.memsize", ctypes.byref(total), ctypes.byref(size), None, 0) or not total.value:
            raise OSError("hw.memsize indisponível")
        self.total = total.value

    def cpu_ticks(self) -> Tuple[int, ...]:
        ticks, count = (ctypes.c_uint32 * _CPU_COUNT)(), ctypes.c_uint32(_CPU_COUNT)
        if self.lib.host_statistics(self.host, _CPU_LOAD, ticks, ctypes.byref(count)):
            raise OSError("ticks de CPU indisponíveis")
        return tuple(ticks)

    def ram(self) -> float:
        vm = _VmStatistics64()
        count = ctypes.c_uint32(ctypes.sizeof(vm) // 4)
        if self.lib.host_statistics64(self.host, _VM_INFO64, ctypes.byref(vm), ctypes.byref(count)):
            raise OSError("memória indisponível")
        return ram_percent(vm.internal, vm.purgeable, vm.wire, vm.compressor, self.page, self.total)


def cpu_percent(before, after) -> Optional[float]:
    """Uso entre duas leituras de (usuário, sistema, ocioso, nice); None se nenhum tick passou."""
    user, system, idle, nice = ((b - a) % TICKS_MOD for a, b in zip(before, after))
    total = user + system + idle + nice
    return 100.0 * (total - idle) / total if total else None


def ram_percent(internal: int, purgeable: int, wired: int, compressor: int, page: int, total: int) -> float:
    return 100.0 * (max(0, internal - purgeable) + wired + compressor) * page / total


def _whole(value: Optional[float]) -> Optional[int]:
    """Percentual inteiro, o que a tela mostra: variação que não muda o número não gera quadro novo."""
    return None if value is None else round(min(100.0, max(0.0, value)))


class SystemUsage:
    """Coletor com início e parada explícitos. `cpu_ticks` e `ram` são injetáveis para os testes."""

    def __init__(self, cpu_ticks: Optional[Callable] = None, ram: Optional[Callable] = None,
                 clock: Callable[[], float] = time.monotonic, interval: float = INTERVAL_S):
        self._read_cpu, self._read_ram, self.clock, self.interval = cpu_ticks, ram, clock, interval
        self._mac: Optional[_Mac] = None
        self._ticks = None                                        # leitura anterior da CPU: sem ela não há percentual
        self._cpu = self._ram = (None, 0.0)                       # (percentual ou None, instante); trocado de uma vez
        self._stop: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None

    def _system(self) -> _Mac:
        self._mac = self._mac or _Mac()
        return self._mac

    def _cpu_now(self) -> Optional[int]:
        before, self._ticks = self._ticks, None                   # falha agora: a próxima leitura recomeça a comparação
        self._ticks = after = (self._read_cpu or self._system().cpu_ticks)()
        return _whole(cpu_percent(before, after)) if before else None

    def _ram_now(self) -> Optional[int]:
        return _whole((self._read_ram or self._system().ram)())

    def step(self, stop: Optional[threading.Event] = None) -> None:
        """Uma leitura de cada métrica; a falha de uma não alcança a outra. Coletor já parado não publica."""
        for name, read in (("_cpu", self._cpu_now), ("_ram", self._ram_now)):
            try:
                value = read()
            except Exception:  # noqa: BLE001 - métrica indisponível é um estado normal da tela, não um erro do Echo
                value = None
            if stop is not None and stop.is_set():
                return
            setattr(self, name, (value, self.clock()))

    def current(self) -> Reading:
        """(CPU, RAM) em percentual inteiro; None para a métrica sem leitura válida e recente. Só memória, sem espera."""
        now = self.clock()
        return tuple(value if now - at <= STALE_S else None for value, at in (self._cpu, self._ram))

    def _run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.step(stop)
            stop.wait(self.interval)

    def start(self) -> None:
        if self._thread is None:
            self._ticks, self._cpu, self._ram = None, (None, 0.0), (None, 0.0)
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._stop,), name="echo-system-usage", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=1)
            self._thread = None
            self._cpu = self._ram = (None, 0.0)
