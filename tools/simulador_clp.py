"""
SIMULADOR DE CLP (robô) — testa a comunicação Modbus TCP REAL com o sistema
de visão, antes de ligar o robô.

Modos:
  --modo mestre  (padrão) o simulador é o MESTRE e se conecta ao PC.
                 Use com o sistema de visão em  Modbus > modo = "servidor".
  --modo escravo o simulador é um SERVIDOR (como um CLP escravo).
                 Use com o sistema de visão em  Modbus > modo = "cliente"
                 e IP do CLP = IP desta máquina (127.0.0.1 se for o mesmo PC).

Exemplos (mesmo PC):
  python tools/simulador_clp.py --host 127.0.0.1 --porta 5020
  python tools/simulador_clp.py --modo escravo --porta 5020

Obs.: no Linux, portas < 1024 (ex.: 502) exigem privilégios; para testes use 5020.
Os endereços são lidos do mesmo config/config.json do sistema.
A troca é feita por 2 holding registers: comando (CLP -> PC) e status (PC -> CLP).
"""
import argparse
import json
import os
import sys
import time

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QGroupBox, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)
from pyModbusTCP.client import ModbusClient
from pyModbusTCP.server import ModbusServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from models.config_model import DATA_ITEMS, DEFAULT_CONFIG, default_register_map  # noqa: E402
from models.inspection_flow_model import (COMMAND_CODES, STATUS_AGUARDANDO,  # noqa: E402
                                          STATUS_APROVADO, STATUS_FALHA, STATUS_OCUPADO,
                                          STATUS_REPROVADO, STATUS_TEXT)

STATE_AGUARDANDO_FRESA = 4
CMD = {name: code for code, name in COMMAND_CODES.items()}   # nome -> código
STATUS_COLORS = {STATUS_AGUARDANDO: "#1f6fd6", STATUS_OCUPADO: "#e0a526",
                 STATUS_APROVADO: "#1f9d55", STATUS_REPROVADO: "#d64545",
                 STATUS_FALHA: "#d64545"}


class Link:
    """Abstrai o acesso aos holding registers nos dois modos (mestre / escravo)."""

    def __init__(self, mode, host, port, unit_id):
        self.mode = mode
        if mode == "mestre":
            self.cli = ModbusClient(host=host, port=port, unit_id=unit_id, timeout=1.0, auto_open=True)
        else:
            self.srv = ModbusServer(host=host, port=port, no_block=True)
            self.srv.start()

    def write_reg(self, addr, value):
        if self.mode == "mestre":
            return bool(self.cli.write_single_register(addr, value))
        self.srv.data_bank.set_holding_registers(addr, [value])
        return True

    def read_regs(self, addr, n):
        if self.mode == "mestre":
            return self.cli.read_holding_registers(addr, n)
        return self.srv.data_bank.get_holding_registers(addr, n)

    def close(self):
        if self.mode == "mestre":
            self.cli.close()
        else:
            self.srv.stop()


class AutoCycle(QThread):
    """Executa N ciclos completos do robô automaticamente."""
    log = Signal(str)

    def __init__(self, sim, cycles):
        super().__init__()
        self.sim, self.cycles, self.running = sim, cycles, True

    def wait_status(self, codes, timeout=30):
        t0 = time.time()
        while self.running and time.time() - t0 < timeout:
            st = self.sim.read_status()
            if st in codes:
                return st
            time.sleep(0.1)
        names = " / ".join(STATUS_TEXT[c] for c in codes)
        raise TimeoutError(f"timeout aguardando status '{names}'")

    def step(self, command, stage):
        self.wait_status({STATUS_AGUARDANDO})
        self.log.emit(f"Robô coloca peça ({stage}) -> comando {CMD[command]} '{command}'")
        self.sim.send(command)
        st = self.wait_status({STATUS_APROVADO, STATUS_REPROVADO})
        self.log.emit(f"   resultado {stage}: {STATUS_TEXT[st].upper()}")
        time.sleep(1.0)
        self.log.emit(f"Robô remove a peça -> comando {CMD['peca_removida']} 'peca_removida'")
        self.sim.send("peca_removida")
        self.wait_status({STATUS_AGUARDANDO})
        return st == STATUS_APROVADO

    def run(self):
        try:
            for c in range(1, self.cycles + 1):
                if not self.running:
                    break
                self.log.emit(f"===== CICLO {c}/{self.cycles} =====")
                self.step("inspecao_torno", "torno")
                time.sleep(0.3)
                regs = self.sim.link.read_regs(self.sim.state_addr, 1)
                if regs and regs[0] == STATE_AGUARDANDO_FRESA:
                    time.sleep(1.0)   # "fresando"
                    self.step("inspecao_fresa", "fresa")
                else:
                    self.log.emit("   sistema voltou a aguardar o torno (peça refugada)")
            self.log.emit("Ciclo automático finalizado.")
        except Exception as exc:
            self.log.emit(f"ERRO no ciclo automático: {exc}")


class Simulator(QWidget):
    def __init__(self, args, cfg):
        super().__init__()
        self.setWindowTitle(f"Simulador de CLP — modo {args.modo} ({args.host}:{args.porta})")
        self.cmd_addr = int(cfg.get("command_register", 100))
        self.status_addr = int(cfg.get("status_register", 101))
        rmap = cfg.get("register_map") or default_register_map(int(cfg.get("registers_base", 0)))
        # informação -> endereço (só as enviadas pelo PC)
        self.data_addr = {k: int(v["address"]) for k, v in rmap.items()
                          if k in DATA_ITEMS and v.get("enabled", True)}
        self.state_addr = self.data_addr.get("estado", 0)
        host = args.host if args.modo == "mestre" else (args.host or "0.0.0.0")
        self.link = Link(args.modo, host, args.porta, int(cfg.get("unit_id", 1)))
        self.auto = None

        lay = QVBoxLayout(self)
        g_in = QGroupBox(f"Comandos do robô -> PC (holding register {self.cmd_addr})")
        gi = QHBoxLayout(g_in)
        for code, name in COMMAND_CODES.items():
            b = QPushButton(f"{code} — {name}")
            b.clicked.connect(lambda _=False, n=name: self.send(n))
            gi.addWidget(b)
        lay.addWidget(g_in)

        g_out = QGroupBox(f"Sistema de visão -> robô (status no holding register {self.status_addr})")
        go = QVBoxLayout(g_out)
        self.lbl_status = QLabel("status: —")
        go.addWidget(self.lbl_status)
        self.lbl_cmd = QLabel("comando: —")
        go.addWidget(self.lbl_cmd)
        self.lbl_regs = QLabel("registers de dados: —")
        self.lbl_regs.setWordWrap(True)
        go.addWidget(self.lbl_regs)
        lay.addWidget(g_out)

        row = QHBoxLayout()
        row.addWidget(QLabel("Ciclos automáticos:"))
        self.spin = QSpinBox()
        self.spin.setRange(1, 1000)
        self.spin.setValue(3)
        row.addWidget(self.spin)
        b_auto = QPushButton("Iniciar ciclo automático")
        b_auto.clicked.connect(self.start_auto)
        b_stop = QPushButton("Parar")
        b_stop.clicked.connect(self.stop_auto)
        row.addWidget(b_auto)
        row.addWidget(b_stop)
        lay.addLayout(row)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        lay.addWidget(self.log)
        self.resize(760, 480)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(150)

    def add_log(self, msg):
        self.log.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {msg}")

    def send(self, name):
        """Escreve o código do comando; o PC zera o registrador ao receber."""
        if not self.link.write_reg(self.cmd_addr, CMD[name]):
            self.add_log(f"Falha ao escrever comando '{name}' (sem comunicação?)")

    def read_status(self):
        regs = self.link.read_regs(self.status_addr, 1)
        return None if not regs else int(regs[0])

    def refresh(self):
        st = self.read_status()
        if st is None:
            self.lbl_status.setText("status: sem comunicação")
            self.lbl_status.setStyleSheet("font-size: 16px; font-weight: 700; color: #888;")
            return
        self.lbl_status.setText(f"status: {st} — {STATUS_TEXT.get(st, 'desconhecido')}")
        self.lbl_status.setStyleSheet("font-size: 16px; font-weight: 700; "
                                      f"color: {STATUS_COLORS.get(st, '#888')};")
        cmd = self.link.read_regs(self.cmd_addr, 1)
        self.lbl_cmd.setText(f"comando: {cmd[0] if cmd else '—'}  (0 = recebido pelo PC)")
        parts = []
        for k, a in sorted(self.data_addr.items(), key=lambda x: x[1]):
            r = self.link.read_regs(a, 1)
            parts.append(f"{a} {k}={r[0] if r else '—'}")
        self.lbl_regs.setText("registers de dados: " + " | ".join(parts))
        self.lbl_regs.setWordWrap(True)

    def start_auto(self):
        self.stop_auto()
        self.auto = AutoCycle(self, self.spin.value())
        self.auto.log.connect(self.add_log)
        self.auto.start()

    def stop_auto(self):
        if self.auto is not None:
            self.auto.running = False
            self.auto.wait(3000)
            self.auto = None

    def closeEvent(self, e):
        self.stop_auto()
        self.link.close()
        super().closeEvent(e)


def load_modbus_cfg():
    path = os.path.join(ROOT, "config", "config.json")
    cfg = DEFAULT_CONFIG["modbus"]
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg = {**cfg, **json.load(f).get("modbus", {})}
    return cfg


if __name__ == "__main__":
    cfg = load_modbus_cfg()
    ap = argparse.ArgumentParser(description="Simulador de CLP para testar o Modbus")
    ap.add_argument("--modo", choices=["mestre", "escravo"], default="mestre")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--porta", type=int, default=int(cfg.get("port", 502)))
    a = ap.parse_args()
    if a.modo == "escravo" and a.host == "127.0.0.1":
        a.host = "0.0.0.0"
    app = QApplication(sys.argv)
    w = Simulator(a, cfg)
    w.show()
    sys.exit(app.exec())
