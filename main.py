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
from models.inspection_flow_model import FLOW_STEPS, InspectionFlowModel
from models.measurement_model import MeasurementModel
from views.main_view import MainView

INPUT_LABELS = {
    "inspecao_torno": "Inspeção pós-torno",
    "peca_removida": "Peça removida",
    "inspecao_fresa": "Inspeção pós-fresa",
    "reset_falha": "Reset falha",
}
OUTPUT_LABELS = {
    "pronto": "Pronto",
    "ocupado": "Ocupado",
    "aprovado": "Aprovado",
    "reprovado": "Reprovado",
    "concluida": "Inspeção concluída",
    "erro": "Erro",
    "heartbeat": "Heartbeat",
}


def main():
    app = QApplication(sys.argv)

    # 1. Models
    config = ConfigModel()
    cal = config.section("calibration")
    measurement = MeasurementModel(cal["pixels_per_mm"], cal["reference_diameter_mm"])
    flow = InspectionFlowModel(config.section("system")["restart_after_torno_reject"])
    history = HistoryModel(config.output_dir(), config.section("system")["save_images"])

    # 2. View
    view = MainView(STAGES, INPUT_LABELS, OUTPUT_LABELS, [text for text, _ in FLOW_STEPS])

    # 3. Controller (faz as ligações entre Models e View)
    controller = MainController(config, measurement, flow, history, view)

    view.showMaximized()   # ocupa a tela inteira (notebook ou monitor da célula)
    app.aboutToQuit.connect(controller.cleanup)   # encerra as threads com segurança
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
