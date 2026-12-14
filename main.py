"""
Ponto de entrada do Sistema de Visão (arquitetura MVC).

    python main.py

Aqui apenas MONTAMOS as peças: cria os Models, a View e entrega tudo ao
Controller, que faz as ligações.
"""
import os
import sys

# Garante que os pacotes models/views/controllers sejam encontrados
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication

from controllers.main_controller import MainController
from models.config_model import STAGES, ConfigModel
from models.history_model import HistoryModel
from models.inspection_flow_model import (ACTIVE_INPUTS, ACTIVE_OUTPUTS, FLOW_STEPS,
                                          InspectionFlowModel)
from models.measurement_model import MeasurementModel
from views.main_view import MainView

ALL_INPUT_LABELS = {
    "inspecao_torno": "Inspeção pós-torno",
    "inspecao_fresa": "Inspeção pós-fresa",
    "peca_removida": "Peça removida",
    "reset_falha": "Reset falha",          # comando 4 no Modbus
}
ALL_OUTPUT_LABELS = {
    "pronto": "Aguardando",
    "ocupado": "Ocupado",
    "aprovado": "Aprovado",
    "reprovado": "Reprovado",
    "concluida": "Inspeção concluída",     # sem uso no Modbus
    "erro": "Erro",                        # sem uso no Modbus
    "heartbeat": "Heartbeat",              # sem uso no Modbus
}
# A IHM mostra apenas os sinais ativos
INPUT_LABELS = {n: ALL_INPUT_LABELS[n] for n in ACTIVE_INPUTS}
OUTPUT_LABELS = {n: ALL_OUTPUT_LABELS[n] for n in ACTIVE_OUTPUTS}


def main():
    app = QApplication(sys.argv)

    # 1. Models
    config = ConfigModel()
    cal = config.section("calibration")
    measurement = MeasurementModel({st: cal[st]["pixels_per_mm"] for st in STAGES})
    flow = InspectionFlowModel(config.section("system")["restart_after_torno_reject"])
    history = HistoryModel(config.output_dir(), config.section("system")["save_images"])
    try:
        history.create_result_folders()   # Aprovada/Reprovada x torno/fresa
    except OSError as exc:
        print(f"[HISTÓRICO] Não foi possível criar as pastas de imagens: {exc}")

    # 2. View
    view = MainView(STAGES, INPUT_LABELS, OUTPUT_LABELS, [text for text, _ in FLOW_STEPS])

    # 3. Controller (faz as ligações entre Models e View)
    controller = MainController(config, measurement, flow, history, view)

    view.showMaximized()   # ocupa a tela inteira (notebook ou monitor da célula)
    app.aboutToQuit.connect(controller.cleanup)   # encerra as threads com segurança
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
