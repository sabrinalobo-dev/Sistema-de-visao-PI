"""
Camada MODEL: regras de negócio e dados. Não importa nada de Qt/PySide6.

- config_model          -> leitura/gravação da configuração (JSON)
- flange_inspector      -> visão: vista SUPERIOR (medidas em pixels)
- side_inspector        -> visão: vista LATERAL, 2 retângulos (pixels)
- measurement_model     -> calibração, conversão p/ mm e tolerâncias
- inspection_flow_model -> máquina de estados do fluxo com o robô/CLP
- history_model         -> registro CSV + imagens
- stabilizer            -> estabiliza os números do vídeo ao vivo
- rectifier             -> planificação com tabuleiro xadrez (lente + perspectiva)
"""
from .config_model import ConfigModel, CHARACTERISTICS, STAGES, STAGE_VIEW, REGISTER_ORDER
from .flange_inspector import FlangeInspector, FlangeFeatures, Circle
from .side_inspector import SideInspector, SideFeatures
from .measurement_model import MeasurementModel, InspectionResult, CharacteristicResult
from .inspection_flow_model import (InspectionFlowModel, FlowState, STATE_TEXT,
                                    FLOW_STEPS, INPUT_NAMES, INPUT_TEXT, OUTPUT_NAMES,
                                    ACTIVE_INPUTS, ACTIVE_OUTPUTS, COMMAND_CODES,
                                    STATUS_TEXT)
from .history_model import HistoryModel
from .stabilizer import LiveStabilizer
from .rectifier import PlaneRectifier, RectifyError

__all__ = [
    "ConfigModel", "CHARACTERISTICS", "STAGES", "STAGE_VIEW", "REGISTER_ORDER",
    "SideInspector", "SideFeatures",
    "FlangeInspector", "FlangeFeatures", "Circle",
    "MeasurementModel", "InspectionResult", "CharacteristicResult",
    "InspectionFlowModel", "FlowState", "STATE_TEXT", "FLOW_STEPS",
    "INPUT_NAMES", "INPUT_TEXT", "OUTPUT_NAMES", "ACTIVE_INPUTS", "ACTIVE_OUTPUTS",
    "COMMAND_CODES", "STATUS_TEXT",
    "HistoryModel", "LiveStabilizer", "PlaneRectifier", "RectifyError",
]
