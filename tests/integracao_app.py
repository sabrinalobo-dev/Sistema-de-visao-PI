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
from models import (FLOW_STEPS, STAGES, ConfigModel, FlowState, HistoryModel,  # noqa: E402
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
inp, out = cfg.data["modbus"]["inputs"], cfg.data["modbus"]["outputs"]
log = []
plc_done = threading.Event()


def plc_script():
    c = ModbusClient(host="127.0.0.1", port=PORT, unit_id=1, timeout=2, auto_open=True)

    def outs():
        bits = c.read_coils(min(out.values()), 7)
        return None if bits is None else {k: bits[a - min(out.values())] for k, a in out.items()}

    def wait_out(name, val, t=10):
        t0 = time.time()
        while time.time() - t0 < t:
            o = outs()
            if o and o[name] == val:
                return o
            time.sleep(0.05)
        raise TimeoutError(name)

    try:
        wait_out("pronto", True)
        hb = set()
        for _ in range(15):
            hb.add(outs()["heartbeat"])
            time.sleep(0.1)
        log.append(("heartbeat alternando", hb == {True, False}))
        c.write_single_coil(inp["inspecao_torno"], True)
        o = wait_out("concluida", True)
        log.append(("CLP leu aprovado (torno)", o["aprovado"] and not o["reprovado"]))
        regs = c.read_holding_registers(0, 25)
        log.append((f"registers {regs[:3]} / largura flange x100 = {regs[10]}",
                    regs[0] == 3 and regs[1] == 1 and 5990 <= regs[10] <= 6010))
        log.append(("coil de comando zerada pelo PC (auto_clear)",
                    c.read_coils(inp["inspecao_torno"], 1) == [False]))
        c.write_single_coil(inp["peca_removida"], True)
        wait_out("concluida", False)
        wait_out("pronto", True)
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
check("PC (cliente) escreveu 'pronto' no CLP",
      wait(lambda: db.get_coils(out["pronto"], 1) == [True], 5))
db.set_coils(inp["inspecao_torno"], [True])          # CLP mantém o sinal em nível
check("inspeção disparada pelo CLP", wait(lambda: flow.state == FlowState.RESULTADO_TORNO))
check("CLP recebeu 'aprovado'", wait(lambda: db.get_coils(out["aprovado"], 1) == [True], 5))
db.set_coils(inp["inspecao_torno"], [False])
db.set_coils(inp["peca_removida"], [True])
check("aguardando fresa", wait(lambda: flow.state == FlowState.AGUARDANDO_FRESA))
db.set_coils(inp["peca_removida"], [False])
check("CLP viu 'aprovado' desligar", wait(lambda: db.get_coils(out["aprovado"], 1) == [False], 5))
plc.stop()
check("detecta perda de comunicação", wait(lambda: "sem comunicação" in view.chip_modbus.text(), 8))
ctl.cleanup()
view.close()

print("\nRESULTADO:", "TODOS OS TESTES PASSARAM" if not errors else f"{len(errors)} FALHA(S): {errors}")
sys.exit(1 if errors else 0)
