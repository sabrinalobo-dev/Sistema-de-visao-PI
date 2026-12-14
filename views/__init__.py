"""
Camada VIEW: somente interface gráfica (PySide6).
As views emitem sinais e exibem dados; não contêm regras de negócio.
"""
from .main_view import MainView
from .settings_dialog import SettingsDialog
from .calibration_dialog import CalibrationDialog

__all__ = ["MainView", "SettingsDialog", "CalibrationDialog"]
