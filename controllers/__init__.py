"""
Camada CONTROLLER: liga Models e Views e gerencia o hardware.

- camera_thread     -> aquisição e análise de imagens (QThread)
- modbus_controller -> comunicação com o CLP do robô (QThread)
- main_controller   -> orquestra o sistema
"""
from .camera_thread import CameraThread
from .modbus_controller import ModbusController
from .main_controller import MainController

__all__ = ["CameraThread", "ModbusController", "MainController"]
