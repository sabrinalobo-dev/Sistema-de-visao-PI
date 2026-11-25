"""
Controller de comunicação Modbus TCP com o CLP do robô.

Roda em uma QThread própria (ciclo de varredura a cada ``poll_ms``) para não
travar a interface. Três modos:

* ``simulacao`` — não abre rede. As entradas vêm dos botões da IHM
  (``simulate_pulse``). Serve para testar o fluxo sem o CLP.
* ``servidor``  — o PC é o ESCRAVO (servidor Modbus TCP). O CLP (mestre)
  escreve o registrador de comando e lê o de status no PC.
* ``cliente``   — o PC é o MESTRE. Lê o registrador de comando NO CLP e
  escreve o de status no CLP.

Operação e status são trocados por 2 HOLDING REGISTERS (base 0, configuráveis):

  command_register (padrão 100)  CLP -> PC
      0 nenhum | 1 peça do torno | 2 peça da fresa | 3 peça removida
      O CLP escreve o código; o PC executa e zera o registrador
      (confirmação), se ``auto_clear_inputs`` estiver ligado.
  status_register  (padrão 101)  PC -> CLP
      1 aguardando | 2 ocupado | 3 aprovado | 4 reprovado | 5 falha
      (códigos em models/inspection_flow_model.py: COMMAND_CODES, STATUS_TEXT)

  Holding registers de dados (a partir de ``registers_base``, padrão 0):
  +0 estado do fluxo | +1 resultado (0 nenhum, 1 aprovado, 2 reprovado)
  +2 etapa (1 torno, 2 fresa) | +3..+6 contadores | +10..+24 medições x100
  (ordem: REGISTER_ORDER em models/config_model.py)

Internamente o comando vira um pulso nas "entradas" (dict nome -> bool), e o
flow model continua detectando a borda de subida como antes.
"""
import threading
import time
from typing import Dict, List

from PySide6.QtCore import QThread, Signal

from models.config_model import REGISTER_ORDER
from models.inspection_flow_model import ACTIVE_INPUTS, COMMAND_CODES

try:
    from pyModbusTCP.client import ModbusClient
    from pyModbusTCP.server import ModbusServer
    PYMODBUS_OK = True
except ImportError:  # permite rodar em modo simulação sem a biblioteca
    PYMODBUS_OK = False

DATA_REGISTERS = 10 + len(REGISTER_ORDER)   # tamanho do bloco de dados (estado + medições)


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
        self._cmd_addr = int(cfg.get("command_register", 100))
        self._status_addr = int(cfg.get("status_register", 101))
        self._status = 0
        self._registers: List[int] = []
        self._sim_inputs: Dict[str, float] = {}   # nome -> instante de fim do pulso
        self._last_inputs: Dict[str, bool] = {}
        self._last_cmd = 0
        self._connected = None

    # ------------------------------------------------- API (thread-safe)
    def set_status(self, code: int) -> None:
        with self._lock:
            self._status = int(max(0, min(65535, code)))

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
            return self._status, list(self._registers)

    def _publish_inputs(self, inputs: Dict[str, bool]) -> None:
        # Emite sempre que houver mudança (o flow model detecta as bordas)
        if inputs != self._last_inputs:
            self._last_inputs = dict(inputs)
            self.inputs_changed.emit(dict(inputs))

    def _publish_command(self, cmd: int) -> None:
        """Converte o valor do registrador de comando em entradas (pulso)."""
        if cmd and cmd not in COMMAND_CODES and cmd != self._last_cmd:
            self.log.emit(f"Modbus: comando desconhecido {cmd} no registrador "
                          f"{self._cmd_addr} (ignorado)")
        self._last_cmd = cmd
        name = COMMAND_CODES.get(cmd)
        self._publish_inputs({n: n == name for n in ACTIVE_INPUTS})

    def _check_addresses(self) -> None:
        base = int(self.cfg.get("registers_base", 0))
        if self._cmd_addr == self._status_addr:
            self.log.emit("Modbus: AVISO — registrador de comando e de status no mesmo endereço")
        if self.cfg.get("write_registers", True):
            for name, a in (("comando", self._cmd_addr), ("status", self._status_addr)):
                if base <= a < base + DATA_REGISTERS:
                    self.log.emit(f"Modbus: AVISO — registrador de {name} ({a}) dentro do bloco "
                                  f"de dados {base}..{base + DATA_REGISTERS - 1}")

    # ------------------------------------------------- laço principal
    def run(self) -> None:
        poll = max(20, int(self.cfg.get("poll_ms", 100))) / 1000.0
        if self.mode in ("servidor", "cliente") and not PYMODBUS_OK:
            self._set_connected(False, "biblioteca pyModbusTCP não instalada")
            return
        if self.mode in ("servidor", "cliente"):
            self._check_addresses()
        runner = {"servidor": self._run_server, "cliente": self._run_client}.get(
            self.mode, self._run_simulation)
        try:
            runner(poll)
        except Exception as exc:  # nunca derrubar a aplicação por erro de rede
            self._set_connected(False, f"erro: {exc}")

    # ---- modo simulação ------------------------------------------------
    def _run_simulation(self, poll: float) -> None:
        self._set_connected(True, "modo SIMULAÇÃO (sem CLP)")
        while self._running:
            now = time.monotonic()
            with self._lock:
                inputs = {n: self._sim_inputs.get(n, 0) > now for n in ACTIVE_INPUTS}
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
        auto_clear = bool(self.cfg.get("auto_clear_inputs", True))
        base = int(self.cfg.get("registers_base", 0))
        cmd_addr, status_addr = self._cmd_addr, self._status_addr
        try:
            while self._running:
                val = db.get_holding_registers(cmd_addr, 1)
                cmd = int(val[0]) if val else 0
                self._publish_command(cmd)
                if cmd and auto_clear:
                    db.set_holding_registers(cmd_addr, [0])   # confirma o comando
                status, regs = self._snapshot()
                if regs and self.cfg.get("write_registers", True):
                    db.set_holding_registers(base, regs)
                db.set_holding_registers(status_addr, [status])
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
        auto_clear = bool(self.cfg.get("auto_clear_inputs", True))
        base = int(self.cfg.get("registers_base", 0))
        cmd_addr, status_addr = self._cmd_addr, self._status_addr
        last_status = None
        last_full_write = 0.0
        while self._running:
            val = client.read_holding_registers(cmd_addr, 1)
            if not val:
                self._set_connected(False, f"sem comunicação com CLP {host}:{port}")
                client.close()
                last_status = None
                time.sleep(1.0)   # tenta reconectar a cada 1 s
                continue
            self._set_connected(True, f"CLIENTE conectado ao CLP {host}:{port}")
            cmd = int(val[0])
            self._publish_command(cmd)
            if cmd and auto_clear:
                client.write_single_register(cmd_addr, 0)   # confirma o comando

            status, regs = self._snapshot()
            now = time.monotonic()
            full = now - last_full_write > 1.0     # reescreve tudo a cada 1 s
            if full or status != last_status:
                if client.write_single_register(status_addr, status):
                    last_status = status
            if full:
                last_full_write = now
                if regs and self.cfg.get("write_registers", True):
                    client.write_multiple_registers(base, regs)
            time.sleep(poll)
        client.close()
