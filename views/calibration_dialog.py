"""
View: diálogo de calibração (escala px/mm).

Procedimento:
 1. Coloque no berço uma peça-padrão (ou disco) com Ø EXTERNO conhecido,
    medido com micrômetro/paquímetro.
 2. Informe o Ø real e clique em "Medir referência".
 3. Confira a escala calculada e clique em "Aplicar".

O diálogo só emite sinais; a medição é feita pelo Controller/Model.
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout)

from views.widgets import APP_STYLE, MUTED, NOK, OK


class CalibrationDialog(QDialog):
    measure_requested = Signal(float)      # Ø real da referência (mm)
    apply_requested = Signal(float)        # px/mm a aplicar

    def __init__(self, current_ppm: float, reference_mm: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Calibração da escala (px/mm)")
        self.setMinimumWidth(460)
        self.setStyleSheet(APP_STYLE)
        self._new_ppm = 0.0

        info = QLabel("1. Posicione a peça-padrão de Ø externo conhecido.\n"
                      "2. Informe o diâmetro real e clique em 'Medir referência'.\n"
                      "3. Confira e clique em 'Aplicar'.")
        info.setStyleSheet(f"color: {MUTED}; background: transparent;")

        self.spin_ref = QDoubleSpinBox()
        self.spin_ref.setRange(1.0, 1000.0)
        self.spin_ref.setDecimals(3)
        self.spin_ref.setValue(reference_mm)
        self.spin_ref.setSuffix(" mm")

        self.lbl_current = QLabel(f"{current_ppm:.4f} px/mm" if current_ppm > 0 else "não calibrado")
        self.lbl_measured = QLabel("—")
        self.lbl_new = QLabel("—")
        self.lbl_new.setStyleSheet("font-weight: 700; font-size: 15px; background: transparent;")

        self.spin_manual = QDoubleSpinBox()
        self.spin_manual.setRange(0.0, 1000.0)
        self.spin_manual.setDecimals(4)
        self.spin_manual.setValue(current_ppm)
        self.spin_manual.setSuffix(" px/mm")

        form = QFormLayout()
        form.addRow("Escala atual:", self.lbl_current)
        form.addRow("Ø real da referência:", self.spin_ref)
        form.addRow("Ø medido:", self.lbl_measured)
        form.addRow("Nova escala:", self.lbl_new)
        form.addRow("Ou digitar manualmente:", self.spin_manual)

        self.btn_measure = QPushButton("Medir referência")
        self.btn_measure.setObjectName("primary")
        self.btn_measure.clicked.connect(self._on_measure)
        self.btn_apply = QPushButton("Aplicar")
        self.btn_apply.clicked.connect(self._on_apply)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.reject)

        row = QHBoxLayout()
        row.addWidget(self.btn_measure)
        row.addStretch(1)
        row.addWidget(self.btn_apply)
        row.addWidget(btn_close)

        lay = QVBoxLayout(self)
        lay.addWidget(info)
        lay.addLayout(form)
        lay.addLayout(row)

    def _on_measure(self):
        self.btn_measure.setEnabled(False)
        self.lbl_measured.setText("medindo...")
        self.measure_requested.emit(self.spin_ref.value())

    def _on_apply(self):
        ppm = self.spin_manual.value()
        if ppm > 0:
            self.apply_requested.emit(ppm)
            self.accept()

    # ---- chamado pelo Controller
    def show_measurement(self, diameter_px: float, ppm: float, error: str = "") -> None:
        self.btn_measure.setEnabled(True)
        if error:
            self.lbl_measured.setText(error)
            self.lbl_measured.setStyleSheet(f"color: {NOK}; background: transparent;")
            return
        self.lbl_measured.setText(f"{diameter_px:.2f} px")
        self.lbl_measured.setStyleSheet(f"color: {OK}; background: transparent;")
        self.lbl_new.setText(f"{ppm:.4f} px/mm   (1 px = {1 / ppm:.4f} mm)")
        self.spin_manual.setValue(ppm)

    def reference_mm(self) -> float:
        return self.spin_ref.value()
