"""Widgets reutilizáveis da IHM (somente apresentação)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

# Paleta
BG = "#15181d"
PANEL = "#1f242b"
BORDER = "#323a45"
TEXT = "#e6e9ee"
MUTED = "#8b95a3"
OK = "#1f9d55"
NOK = "#d64545"
WARN = "#e0a526"
INFO = "#2f7fd1"

APP_STYLE = f"""
QWidget {{ background: {BG}; color: {TEXT}; font-family: 'Segoe UI', 'Noto Sans', Arial; font-size: 13px; }}
QGroupBox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px;
            margin-top: 14px; padding: 8px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}
QPushButton {{ background: #2a313b; border: 1px solid {BORDER}; border-radius: 5px;
              padding: 7px 14px; font-weight: 600; }}
QPushButton:hover {{ background: #343d49; }}
QPushButton:pressed {{ background: #222830; }}
QPushButton:disabled {{ color: #5b6470; }}
QPushButton:checked {{ background: #1f6e43; border-color: #2fa866; }}
QPushButton#primary {{ background: {INFO}; border-color: {INFO}; }}
QPushButton#danger  {{ background: #7a2a2a; border-color: #94403f; }}
QPushButton#sim     {{ background: #3a2f12; border-color: #6b5520; }}
QPushButton#sim:disabled {{ background: #1f242b; border-color: {BORDER}; color: #5b6470; }}
QPushButton#simNext {{ background: {WARN}; border: 2px solid #ffffff; color: #15181d; }}
QStatusBar {{ background: {PANEL}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ background: transparent; padding: 2px 6px; }}
QScrollArea {{ border: none; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 4px; }}
QTabBar::tab {{ background: {PANEL}; padding: 6px 16px; border: 1px solid {BORDER};
               border-bottom: none; border-top-left-radius: 4px; border-top-right-radius: 4px; }}
QTabBar::tab:selected {{ background: #2a313b; }}
QTableWidget {{ background: {PANEL}; gridline-color: {BORDER}; border: 1px solid {BORDER}; }}
QHeaderView::section {{ background: #2a313b; color: {MUTED}; border: none; padding: 5px; font-weight: 600; }}
QPlainTextEdit {{ background: #0f1115; border: 1px solid {BORDER}; font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 12px; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: #0f1115; border: 1px solid {BORDER};
              border-radius: 4px; padding: 4px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
"""


class Led(QWidget):
    """LED + texto, usado para os sinais Modbus."""

    def __init__(self, text: str, on_color: str = OK, parent=None):
        super().__init__(parent)
        self.on_color = on_color
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        self.dot = QLabel()
        self.dot.setFixedSize(14, 14)
        self.lbl = QLabel(text)
        self.lbl.setStyleSheet(f"color: {TEXT}; background: transparent;")
        lay.addWidget(self.dot)
        lay.addWidget(self.lbl, 1)
        self.setStyleSheet("background: transparent;")
        self.lbl.ensurePolished()
        # altura mínima pela fonte real: nunca sobrepõe com zoom do Windows
        self.setMinimumHeight(self.lbl.fontMetrics().height() + 8)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.set_on(False)

    def set_on(self, on: bool) -> None:
        color = self.on_color if on else "#38404b"
        self.dot.setStyleSheet(f"background: {color}; border-radius: 7px; border: 1px solid #0b0d10;")


class StatusChip(QLabel):
    """Etiqueta de status no cabeçalho (câmera, Modbus, calibração)."""

    def set_status(self, text: str, color: str) -> None:
        self.setText(text)
        self.setStyleSheet(f"background: {PANEL}; border: 1px solid {color}; color: {color};"
                           f"border-radius: 10px; padding: 3px 10px; font-weight: 600;")


class ResultBanner(QFrame):
    """Painel grande de resultado: AGUARDANDO / INSPECIONANDO / APROVADO / REPROVADO / FALHA."""

    STYLES = {
        "aguardando": ("#2a313b", MUTED),
        "inspecionando": ("#1d3f66", "#ffffff"),
        "aprovado": (OK, "#ffffff"),
        "reprovado": (NOK, "#ffffff"),
        "falha": ("#7a4b00", "#ffffff"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        self.title = QLabel("AGUARDANDO")
        self.title.setAlignment(Qt.AlignCenter)
        self.sub = QLabel("")
        self.sub.setAlignment(Qt.AlignCenter)
        self.sub.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addWidget(self.sub)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.set_result("aguardando", "AGUARDANDO", "")

    def set_result(self, kind: str, title: str, subtitle: str = "") -> None:
        bg, fg = self.STYLES.get(kind, self.STYLES["aguardando"])
        self.setStyleSheet(f"QFrame {{ background: {bg}; border-radius: 8px; }}")
        self.title.setStyleSheet(f"background: transparent; color: {fg}; font-size: 28px; font-weight: 800;")
        self.sub.setStyleSheet(f"background: transparent; color: {fg}; font-size: 13px;")
        self.title.setText(title)
        self.sub.setText(subtitle)
