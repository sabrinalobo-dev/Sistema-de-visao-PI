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
"""
import argparse
import json
import os
import sys
import time

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)
from pyModbusTCP.client import ModbusClient
from pyModbusTCP.server import ModbusServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from models.config_model import DEFAULT_CONFIG  # noqa: E402

STATE_AGUARDANDO_FRESA = 4


class Link:
    """Abstrai o acesso às coils nos dois modos (mestre / escravo)."""

    def __init__(self, mode, host, port, unit_id):
        self.mode = mode
        if mode == "mestre":
            self.cli = ModbusClient(host=host, port=port, unit_id=unit_id, timeout=1.0, auto_open=True)
        else:
            self.srv = ModbusServer(host=host, port=port, no_block=True)
            self.srv.start()

    def write_coil(self, addr, value):
        if self.mode == "mestre":
            return bool(self.cli.write_single_coil(addr, value))
        self.srv.data_bank.set_coils(addr, [value])
        return True

    def read_coils(self, addr, n):
        if self.mode == "mestre":
            return self.cli.read_coils(addr, n)
        return self.srv.data_bank.get_coils(addr, n)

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

    def wait_output(self, name, value, timeout=30):
        t0 = time.time()
        while self.running and time.time() - t0 < timeout:
            outs = self.sim.read_outputs()
            if outs and outs.get(name) == value:
                return outs
            time.sleep(0.1)
        raise TimeoutError(f"timeout aguardando '{name}'={value}")

    def step(self, signal, stage):
        self.wait_output("pronto", True)
        self.log.emit(f"Robô coloca peça ({stage}) -> pulso '{signal}'")
        self.sim.pulse(signal)
        outs = self.wait_output("concluida", True)
        res = "APROVADO" if outs["aprovado"] else "REPROVADO"
        self.log.emit(f"   resultado {stage}: {res}")
        time.sleep(1.0)
        self.log.emit("Robô remove a peça -> pulso 'peca_removida'")
        self.sim.pulse("peca_removida")
        self.wait_output("concluida", False)
        return outs["aprovado"]

    def run(self):
        try:
            for c in range(1, self.cycles + 1):
                if not self.running:
                    break
                self.log.emit(f"===== CICLO {c}/{self.cycles} =====")
                self.step("inspecao_torno", "torno")
                time.sleep(0.3)
                regs = self.sim.link.read_regs(self.sim.reg_base, 1)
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
        self.inputs, self.outputs = cfg["inputs"], cfg["outputs"]
        self.reg_base = int(cfg.get("registers_base", 0))
        host = args.host if args.modo == "mestre" else (args.host or "0.0.0.0")
        self.link = Link(args.modo, host, args.porta, int(cfg.get("unit_id", 1)))
        self.auto = None

        lay = QVBoxLayout(self)
        g_in = QGroupBox("Sinais do robô -> PC (pulso de 0,5 s)")
        gi = QHBoxLayout(g_in)
        for name in self.inputs:
            b = QPushButton(name)
            b.clicked.connect(lambda _=False, n=name: self.pulse(n))
            gi.addWidget(b)
        lay.addWidget(g_in)

        g_out = QGroupBox("Saídas do sistema de visão (PC -> robô)")
        go = QGridLayout(g_out)
        self.leds = {}
        for i, name in enumerate(self.outputs):
            led = QLabel(f"● {name}")
            self.leds[name] = led
            go.addWidget(led, i // 4, i % 4)
        self.lbl_regs = QLabel("registers: —")
        go.addWidget(self.lbl_regs, 2, 0, 1, 4)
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

    def pulse(self, name):
        addr = int(self.inputs[name])
        if self.link.write_coil(addr, True):
            QTimer.singleShot(500, lambda: self.link.write_coil(addr, False))
        else:
            self.add_log(f"Falha ao escrever '{name}' (sem comunicação?)")

    def read_outputs(self):
        addrs = list(self.outputs.values())
        first, n = min(addrs), max(addrs) - min(addrs) + 1
        bits = self.link.read_coils(first, n)
        if bits is None:
            return None
        return {k: bool(bits[a - first]) for k, a in self.outputs.items()}

    def refresh(self):
        outs = self.read_outputs()
        colors = {"aprovado": "#1f9d55", "reprovado": "#d64545", "erro": "#d64545",
                  "ocupado": "#e0a526"}
        for name, led in self.leds.items():
            on = bool(outs and outs.get(name))
            c = colors.get(name, "#1f9d55") if on else "#888"
            led.setStyleSheet(f"color: {c}; font-weight: {'700' if on else '400'};")
        regs = self.link.read_regs(self.reg_base, 25)
        self.lbl_regs.setText("sem comunicação" if outs is None else f"registers: {regs}")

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
