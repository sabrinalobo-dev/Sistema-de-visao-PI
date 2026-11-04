"""
Controller de comunicação Modbus TCP com o CLP do robô.

Roda em uma QThread própria (ciclo de varredura a cada ``poll_ms``) para não
travar a interface. Três modos:

* ``simulacao`` — não abre rede. As entradas vêm dos botões da IHM
  (``simulate_pulse``). Serve para testar o fluxo sem o CLP.
* ``servidor``  — o PC é o ESCRAVO (servidor Modbus TCP). O CLP (mestre)
  escreve as coils de entrada e lê as coils de saída / holding registers.
* ``cliente``   — o PC é o MESTRE. Lê as coils de entrada NO CLP e escreve as
  coils de saída no CLP.

Mapa (padrão, endereços base 0 — configuráveis):

  Entradas (CLP -> PC)           Saídas (PC -> CLP)
  coil 0  inspecao_torno         coil 10 pronto
  coil 1  peca_removida          coil 11 ocupado
  coil 2  inspecao_fresa         coil 12 aprovado
  coil 3  reset_falha            coil 13 reprovado
                                 coil 14 concluida
                                 coil 15 erro
                                 coil 16 heartbeat (pisca 1 Hz)

  Holding registers (a partir de ``registers_base``):
  +0 estado do fluxo | +1 resultado (0 nenhum, 1 aprovado, 2 reprovado)
  +2 etapa (1 torno, 2 fresa) | +3..+6 contadores | +10..+24 medições x100
  (ordem: REGISTER_ORDER em models/config_model.py)
"""
import threading
import time
from typing import Dict, List

from PySide6.QtCore import QThread, Signal

from models.inspection_flow_model import INPUT_NAMES

try:
    from pyModbusTCP.client import ModbusClient
    from pyModbusTCP.server import ModbusServer
    PYMODBUS_OK = True
except ImportError:  # permite rodar em modo simulação sem a biblioteca
    PYMODBUS_OK = False


class ModbusController(QThread):
    inputs_changed = Signal(dict)            # {nome_entrada: bool}
    connection_changed = Signal(bool, str)   # (conectado, mensagem)
    log = Signal(str)

    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.mode = cfg.get("mode", "simulacao")
        self._running = True
        self._lock = threading.Lock()
        self._outputs: Dict[str, bool] = {n: False for n in cfg["outputs"]}
        self._registers: List[int] = []
        self._sim_inputs: Dict[str, float] = {}   # nome -> instante de fim do pulso
        self._last_inputs: Dict[str, bool] = {}
        self._connected = None

    # ------------------------------------------------- API (thread-safe)
    def set_outputs(self, outputs: Dict[str, bool]) -> None:
        with self._lock:
            for k, v in outputs.items():
                if k in self._outputs and k != "heartbeat":
                    self._outputs[k] = bool(v)

    def set_registers(self, values: List[int]) -> None:
        with self._lock:
            self._registers = [int(max(0, min(65535, v))) for v in values]

    def simulate_pulse(self, name: str, duration_s: float = 0.3) -> None:
        """Gera um pulso numa entrada (só tem efeito no modo simulação)."""
        with self._lock:
            self._sim_inputs[name] = time.monotonic() + duration_s

    def stop(self) -> None:
        self._running = False
        self.wait(3000)

    # ------------------------------------------------- utilidades
    def _set_connected(self, ok: bool, msg: str) -> None:
        if ok != self._connected:
            self._connected = ok
            self.connection_changed.emit(ok, msg)
            self.log.emit(f"Modbus: {msg}")

    def _snapshot(self):
        with self._lock:
            return dict(self._outputs), list(self._registers)

    def _publish_inputs(self, inputs: Dict[str, bool]) -> None:
        # Emite sempre que houver mudança (o flow model detecta as bordas)
        if inputs != self._last_inputs:
            self._last_inputs = dict(inputs)
            self.inputs_changed.emit(dict(inputs))

    # ------------------------------------------------- laço principal
    def run(self) -> None:
        poll = max(20, int(self.cfg.get("poll_ms", 100))) / 1000.0
        if self.mode in ("servidor", "cliente") and not PYMODBUS_OK:
            self._set_connected(False, "biblioteca pyModbusTCP não instalada")
            return
        runner = {"servidor": self._run_server, "cliente": self._run_client}.get(
            self.mode, self._run_simulation)
        try:
            runner(poll)
        except Exception as exc:  # nunca derrubar a aplicação por erro de rede
            self._set_connected(False, f"erro: {exc}")

    def _heartbeat(self) -> bool:
        return int(time.monotonic() * 2) % 2 == 0   # alterna a cada 0,5 s (1 Hz)

    # ---- modo simulação ------------------------------------------------
    def _run_simulation(self, poll: float) -> None:
        self._set_connected(True, "modo SIMULAÇÃO (sem CLP)")
        while self._running:
            now = time.monotonic()
            with self._lock:
                inputs = {n: self._sim_inputs.get(n, 0) > now for n in INPUT_NAMES}
            self._publish_inputs(inputs)
            time.sleep(poll)

    # ---- modo servidor (PC escravo) -------------------------------------
    def _run_server(self, poll: float) -> None:
        host, port = self.cfg.get("host", "0.0.0.0"), int(self.cfg.get("port", 502))
        server = ModbusServer(host=host, port=port, no_block=True)
        try:
            server.start()
        except Exception as exc:
            self._set_connected(False, f"não foi possível abrir {host}:{port} ({exc})")
            return
        self._set_connected(True, f"SERVIDOR ativo em {host}:{port}")
        db = server.data_bank
        in_map, out_map = self.cfg["inputs"], self.cfg["outputs"]
        auto_clear = bool(self.cfg.get("auto_clear_inputs", True))
        base = int(self.cfg.get("registers_base", 0))
        try:
            while self._running:
                inputs = {}
                for name, addr in in_map.items():
                    val = db.get_coils(int(addr), 1)
                    v = bool(val[0]) if val else False
                    inputs[name] = v
                    if v and auto_clear:
                        db.set_coils(int(addr), [False])   # confirma o comando
                self._publish_inputs(inputs)
                # Após publicar a borda, a próxima leitura volta a False
                outputs, regs = self._snapshot()
                outputs["heartbeat"] = self._heartbeat()
                for name, addr in out_map.items():
                    db.set_coils(int(addr), [bool(outputs.get(name, False))])
                if regs and self.cfg.get("write_registers", True):
                    db.set_holding_registers(base, regs)
                time.sleep(poll)
        finally:
            server.stop()
            self._set_connected(False, "servidor parado")

    # ---- modo cliente (PC mestre) ---------------------------------------
    def _run_client(self, poll: float) -> None:
        host, port = self.cfg.get("host", "192.168.0.10"), int(self.cfg.get("port", 502))
        client = ModbusClient(host=host, port=port, unit_id=int(self.cfg.get("unit_id", 1)),
                              timeout=float(self.cfg.get("timeout_s", 1.0)),
                              auto_open=True, auto_close=False)
        in_map, out_map = self.cfg["inputs"], self.cfg["outputs"]
        base = int(self.cfg.get("registers_base", 0))
        addrs = [int(a) for a in in_map.values()]
        first, count = min(addrs), max(addrs) - min(addrs) + 1
        last_written: Dict[str, bool] = {}
        last_full_write = 0.0
        while self._running:
            bits = client.read_coils(first, count)
            if bits is None:
                self._set_connected(False, f"sem comunicação com CLP {host}:{port}")
                client.close()
                last_written.clear()
                time.sleep(1.0)   # tenta reconectar a cada 1 s
                continue
            self._set_connected(True, f"CLIENTE conectado ao CLP {host}:{port}")
            self._publish_inputs({n: bool(bits[int(a) - first]) for n, a in in_map.items()})

            outputs, regs = self._snapshot()
            outputs["heartbeat"] = self._heartbeat()
            now = time.monotonic()
            full = now - last_full_write > 1.0     # reescreve tudo a cada 1 s
            for name, addr in out_map.items():
                v = bool(outputs.get(name, False))
                if full or last_written.get(name) != v:
                    if client.write_single_coil(int(addr), v):
                        last_written[name] = v
            if full:
                last_full_write = now
                if regs and self.cfg.get("write_registers", True):
                    client.write_multiple_registers(base, regs)
            time.sleep(poll)
        client.close()
