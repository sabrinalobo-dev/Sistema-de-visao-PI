"""
Teste de integração da aplicação COMPLETA (Model + View + Controller),
sem câmera e sem CLP reais:

  Fase A: modo SIMULAÇÃO (pulsos como os botões da IHM)
  Fase B: modo SERVIDOR Modbus TCP real na porta 5020, com um cliente
          pyModbusTCP fazendo o papel do CLP do robô.

    python tests/integracao_app.py          (abre a janela durante o teste)
    QT_QPA_PLATFORM=offscreen python tests/integracao_app.py
"""
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from pyModbusTCP.client import ModbusClient  # noqa: E402

from controllers.main_controller import MainController  # noqa: E402
from gerar_imagens_teste import generate  # noqa: E402
from main import INPUT_LABELS, OUTPUT_LABELS  # noqa: E402
from models import (COMMAND_CODES, FLOW_STEPS, STAGES, ConfigModel, FlowState, HistoryModel,  # noqa: E402
                    InspectionFlowModel, MeasurementModel)
from views.main_view import MainView  # noqa: E402

PORT = 5020
app = QApplication.instance() or QApplication(sys.argv)
tmp = tempfile.mkdtemp()
imgs = generate(os.path.join(tmp, "imgs"), ppm=10.0)
errors = []


def wait(cond, timeout=10.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def check(label, ok):
    print(f"  [{'OK ' if ok else 'ERRO'}] {label}")
    if not ok:
        errors.append(label)


def build(mode):
    cfg = ConfigModel(os.path.join(tmp, f"cfg_{mode}.json"))
    cfg.data["camera"]["source"] = imgs["torno_ok"]          # vista lateral
    cfg.data["camera"]["fresa_source"] = imgs["fresa_ok"]    # 2ª "câmera": vista superior
    cfg.data["calibration"]["torno"]["pixels_per_mm"] = 10.0
    cfg.data["calibration"]["fresa"]["pixels_per_mm"] = 10.0
    cfg.data["modbus"].update(mode=mode, host="127.0.0.1", port=PORT, poll_ms=50)
    cfg.data["processing"]["frames_per_inspection"] = 3
    # o roteiro testa a reprovação de um furo 12% maior: usa tolerância em mm
    cfg.data["approval"]["use_percent"] = False
    cfg.data["system"]["output_dir"] = os.path.join(tmp, f"res_{mode}")
    cfg.save()
    m = MeasurementModel({"torno": 10.0, "fresa": 10.0})
    flow = InspectionFlowModel(True)
    hist = HistoryModel(cfg.output_dir(), True)
    view = MainView(STAGES, INPUT_LABELS, OUTPUT_LABELS, [t for t, _ in FLOW_STEPS])
    view.resize(1500, 880)
    view.show()
    ctl = MainController(cfg, m, flow, hist, view)
    return cfg, flow, view, ctl


def swap_image(ctl, name, key="fresa_source"):
    ctl.config.data["camera"][key] = imgs[name]
    ctl._ensure_camera(ctl.flow.current_stage)
    wait(lambda: ctl.camera.last_frame() is not None)


# ------------------------------------------------------------------ Fase A
print("FASE A — modo simulação")
cfg, flow, view, ctl = build("simulacao")
check("câmera (imagem de teste) aberta", wait(lambda: ctl.camera.last_frame() is not None))
time.sleep(0.2)

ctl._on_simulate("inspecao_torno")
check("inspecionou torno -> RESULTADO_TORNO", wait(lambda: flow.state == FlowState.RESULTADO_TORNO))
check("torno aprovado", flow.last_result is True)
check("saídas aprovado+concluida", flow.outputs()["aprovado"] and flow.outputs()["concluida"])
ctl._on_simulate("inspecao_fresa")   # fora de sequência -> deve ser ignorado
wait(lambda: False, 0.6)
check("sinal fora de sequência ignorado", flow.state == FlowState.RESULTADO_TORNO)
ctl._on_simulate("peca_removida")
check("aguardando fresa", wait(lambda: flow.state == FlowState.AGUARDANDO_FRESA))
check("trocou automaticamente para a câmera da fresa",
      wait(lambda: "fresa_ok" in view.chip_camera.text(), 5))

swap_image(ctl, "fresa_nok_furo")
ctl._on_simulate("inspecao_fresa")
check("inspecionou fresa -> RESULTADO_FRESA", wait(lambda: flow.state == FlowState.RESULTADO_FRESA))
check("fresa reprovada (furo)", flow.last_result is False)
_regs = ctl._build_registers()
check(f"fresa: situação furo central {_regs['res_diametro_furo_central']} (1), qtd {_regs['res_quantidade_furos']} (1), "
      f"Ø furos {_regs['res_diametro_furos']} (2 = reprovada)",
      (_regs["res_diametro_furo_central"], _regs["res_quantidade_furos"], _regs["res_diametro_furos"]) == (1, 1, 2))
check(f"fresa: valores furo central {_regs['val_diametro_furo_central']} (~1200), "
      f"qtd furos {_regs['val_quantidade_furos']} (6), Ø furos {_regs['val_diametro_furos']} (~560)",
      1190 <= _regs["val_diametro_furo_central"] <= 1210 and _regs["val_quantidade_furos"] == 6
      and 550 <= _regs["val_diametro_furos"] <= 570)
check("valores do torno mantidos após a fresa (largura flange ~6000, situação 1)",
      5990 <= _regs["val_largura_flange"] <= 6010 and _regs["res_largura_flange"] == 1)
check("tabela mostra Ø furos NOK", any("NOK" == (view.table.item(r, 6).text() if view.table.item(r, 6) else "")
      and "Furos" in view.table.item(r, 0).text() for r in range(view.table.rowCount())))
wait(lambda: False, 0.5)
view.grab().save(os.path.join(ROOT, "docs", "ihm_screenshot.png"))
ctl._on_simulate("peca_removida")
check("ciclo completo -> aguardando torno", wait(lambda: flow.state == FlowState.AGUARDANDO_TORNO))
check("voltou para a câmera do torno (lateral)", wait(lambda: "torno_ok" in view.chip_camera.text(), 5))
csvs = [f for f in os.listdir(cfg.output_dir()) if f.endswith(".csv")]
check("CSV de histórico gravado", len(csvs) == 1)
# mesmo furo (5,6 mm, nominal 5,0 = 88% de semelhança) no modo 80%: aprovado
from models.image_io import imread as _imread  # noqa: E402
_f = ctl.camera.inspector.analyze(_imread(imgs["fresa_nok_furo"]), "superior")
_r = ctl.measurement.evaluate(_f, "fresa", cfg.section("tolerances")["fresa"],
                              {"use_percent": True, "min_similarity_pct": 80.0})
check("modo 80%: furo 12% maior é aprovado (faixa ±20%)", _r.approved)
ctl.cleanup()
view.close()

# ------------------------------------------------------------------ Fase B
print("FASE B — Modbus TCP real (sistema = servidor, cliente = CLP)")
cfg, flow, view, ctl = build("servidor")
wait(lambda: ctl.camera.last_frame() is not None)
CMD_REG = cfg.data["modbus"]["command_register"]
STS_REG = cfg.data["modbus"]["status_register"]
CMD = {name: code for code, name in COMMAND_CODES.items()}
AGUARD, OCUP, APROV, REPROV = 1, 2, 3, 4
log = []
plc_done = threading.Event()


def plc_script():
    c = ModbusClient(host="127.0.0.1", port=PORT, unit_id=1, timeout=2, auto_open=True)

    def status():
        r = c.read_holding_registers(STS_REG, 1)
        return None if not r else r[0]

    def wait_status(val, t=10):
        t0 = time.time()
        while time.time() - t0 < t:
            if status() == val:
                return val
            time.sleep(0.05)
        raise TimeoutError(f"status {val} (último: {status()})")

    try:
        wait_status(AGUARD)
        log.append(("CLP lê status 'aguardando' (1)", True))
        c.write_single_register(CMD_REG, CMD["inspecao_torno"])
        wait_status(APROV)
        log.append(("CLP leu status 'aprovado' (3) no torno", True))
        regs = c.read_holding_registers(0, 29)
        log.append((f"registers {regs[:3]} / largura flange x100 = {regs[10]}",
                    regs[0] == 3 and regs[1] == 1 and 5990 <= regs[10] <= 6010))
        # torno: valores em 10..15 e situação (1 = aprovada) em 20..25
        log.append((f"situação das medidas do torno (regs 20..25) = {regs[20:26]}",
                    regs[20:26] == [1] * 6))
        log.append(("registrador de comando zerado pelo PC (auto_clear)",
                    c.read_holding_registers(CMD_REG, 1) == [0]))
        c.write_single_register(CMD_REG, CMD["inspecao_fresa"])   # fora de sequência
        time.sleep(0.5)
        log.append(("comando fora de sequência ignorado (status segue 'aprovado')",
                    status() == APROV))
        c.write_single_register(CMD_REG, CMD["peca_removida"])
        wait_status(AGUARD)
        log.append(("estado AGUARDANDO_FRESA no register", c.read_holding_registers(0, 1) == [4]))
    except Exception as exc:
        log.append((f"script CLP: {exc}", False))
    finally:
        c.close()
        plc_done.set()


threading.Thread(target=plc_script, daemon=True).start()
wait(plc_done.is_set, 25)
for label, ok in log:
    check(label, ok)
check("flow chegou em AGUARDANDO_FRESA", flow.state == FlowState.AGUARDANDO_FRESA)
ctl.cleanup()
view.close()

# ------------------------------------------------------------------ Fase C
print("FASE C — Modbus TCP real (sistema = CLIENTE, servidor = CLP escravo)")
from pyModbusTCP.server import ModbusServer  # noqa: E402
plc = ModbusServer(host="127.0.0.1", port=PORT + 1, no_block=True)
plc.start()
db = plc.data_bank
cfg, flow, view, ctl = build("cliente")
ctl.modbus.stop()
cfg.data["modbus"]["port"] = PORT + 1
ctl._start_modbus()
wait(lambda: ctl.camera.last_frame() is not None)
check("PC (cliente) escreveu status 'aguardando' no CLP",
      wait(lambda: db.get_holding_registers(STS_REG, 1) == [AGUARD], 5))
db.set_holding_registers(CMD_REG, [CMD["inspecao_torno"]])
check("inspeção disparada pelo CLP", wait(lambda: flow.state == FlowState.RESULTADO_TORNO))
check("PC zerou o comando no CLP", db.get_holding_registers(CMD_REG, 1) == [0])
check("CLP recebeu status 'aprovado'",
      wait(lambda: db.get_holding_registers(STS_REG, 1) == [APROV], 5))
db.set_holding_registers(CMD_REG, [CMD["peca_removida"]])
check("aguardando fresa", wait(lambda: flow.state == FlowState.AGUARDANDO_FRESA))
check("CLP viu status voltar a 'aguardando'",
      wait(lambda: db.get_holding_registers(STS_REG, 1) == [AGUARD], 5))
db.set_holding_registers(CMD_REG, [CMD["inspecao_fresa"]])
check("CLP viu status 'ocupado' ou resultado da fresa",
      wait(lambda: db.get_holding_registers(STS_REG, 1)[0] in (OCUP, APROV, REPROV), 5))
check("inspeção da fresa concluída", wait(lambda: flow.state == FlowState.RESULTADO_FRESA))
flow.fault("falha de teste")
check("CLP recebeu status 'falha' (5)", wait(lambda: db.get_holding_registers(STS_REG, 1) == [5], 5))
db.set_holding_registers(CMD_REG, [CMD["reset_falha"]])
check("reset via Modbus (comando 4) -> aguardando torno",
      wait(lambda: flow.state == FlowState.AGUARDANDO_TORNO, 5))
check("status voltou a 'aguardando' após o reset",
      wait(lambda: db.get_holding_registers(STS_REG, 1) == [AGUARD], 5))
ctl.flow.fault("falha de teste 2")
ctl.reset_fault()                                     # botão "Reset falha" da IHM
check("reset pela IHM continua funcionando", flow.state == FlowState.AGUARDANDO_TORNO)
plc.stop()
check("detecta perda de comunicação", wait(lambda: "sem comunicação" in view.chip_modbus.text(), 8))
ctl.cleanup()
view.close()

print("\nRESULTADO:", "TODOS OS TESTES PASSARAM" if not errors else f"{len(errors)} FALHA(S): {errors}")
sys.exit(1 if errors else 0)
