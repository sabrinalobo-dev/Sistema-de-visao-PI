"""
View: diálogo de calibração (escala px/mm) — UMA ESCALA POR ETAPA.

A vista lateral (torno) e a vista superior (fresa) ficam a distâncias
diferentes da câmera, então cada etapa é calibrada separadamente:

  * Torno (vista LATERAL): peça-padrão vista de lado; a referência é a
    LARGURA do retângulo maior (= Ø externo da flange-padrão) ou a largura
    de um bloco-padrão.
  * Fresa (vista SUPERIOR): peça-padrão vista de cima; a referência é o
    Ø EXTERNO.

Procedimento: escolha a etapa, posicione a referência, informe a medida
real (micrômetro/paquímetro), clique em "Medir referência" e em "Aplicar".

O diálogo só emite sinais; a medição é feita pelo Controller/Model.
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QVBoxLayout)

from views.widgets import APP_STYLE, MUTED, NOK, OK

REF_TEXT = {
    "lateral": ("Largura real da referência:",
                "Vista LATERAL: posicione a peça-padrão de lado, na mesma posição das peças.\n"
                "A referência é a LARGURA do retângulo maior (Ø externo da peça-padrão)."),
    "superior": ("Ø externo real da referência:",
                 "Vista SUPERIOR: posicione a peça-padrão vista de cima, no mesmo plano das peças.\n"
                 "A referência é o Ø EXTERNO."),
}


class CalibrationDialog(QDialog):
    measure_requested = Signal(str, float)     # (etapa, medida real em mm)
    apply_requested = Signal(str, float)       # (etapa, px/mm)
    stage_changed = Signal(str)                # para o Controller trocar câmera/vista
    capture_background_requested = Signal(str) # etapa
    clear_background_requested = Signal(str)   # etapa

    def __init__(self, ppm_by_stage: dict, ref_by_stage: dict, stages: dict,
                 stage_views: dict, initial_stage: str = "torno", parent=None,
                 hints: dict = None):
        super().__init__(parent)
        self.setWindowTitle("Calibração da escala (px/mm)")
        self.setMinimumWidth(520)
        self.setStyleSheet(APP_STYLE)
        self.ppm, self.refs = dict(ppm_by_stage), dict(ref_by_stage)
        self.stage_views = stage_views
        self.hints = hints or {}

        self.cmb_stage = QComboBox()
        for key, text in stages.items():
            self.cmb_stage.addItem(f"{text}  (vista {stage_views[key]})", key)
        self.cmb_stage.currentIndexChanged.connect(self._on_stage)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color: {MUTED}; background: transparent;")

        self.lbl_ref = QLabel()
        self.spin_ref = QDoubleSpinBox()
        self.spin_ref.setRange(1.0, 1000.0)
        self.spin_ref.setDecimals(3)
        self.spin_ref.setSuffix(" mm")
        self.lbl_hint = QLabel()
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet(f"color: {MUTED}; background: transparent; font-size: 11px;")

        self.lbl_current = QLabel()
        self.lbl_measured = QLabel("—")
        self.lbl_new = QLabel("—")
        self.lbl_new.setStyleSheet("font-weight: 700; font-size: 15px; background: transparent;")
        self.spin_manual = QDoubleSpinBox()
        self.spin_manual.setRange(0.0, 1000.0)
        self.spin_manual.setDecimals(4)
        self.spin_manual.setSuffix(" px/mm")

        # --- fundo de referência (antes de calibrar)
        self.lbl_bg = QLabel("—")
        self.lbl_bg.setWordWrap(True)
        self.btn_bg = QPushButton("Capturar fundo (SEM a peça)")
        self.btn_bg.setToolTip("Retire a peça e clique: o sistema guarda o fundo vazio desta etapa "
                               "e passa a comparar cada pixel com ele.")
        self.btn_bg.clicked.connect(lambda: self.capture_background_requested.emit(self.stage()))
        self.btn_bg_clear = QPushButton("Remover fundo")
        self.btn_bg_clear.clicked.connect(lambda: self.clear_background_requested.emit(self.stage()))
        bg_row = QHBoxLayout()
        bg_row.addWidget(self.btn_bg, 1)
        bg_row.addWidget(self.btn_bg_clear)
        self.bg_status = {}

        form = QFormLayout()
        form.addRow("Etapa:", self.cmb_stage)
        form.addRow("1. Fundo de referência:", bg_row)
        form.addRow("", self.lbl_bg)
        form.addRow("Escala atual:", self.lbl_current)
        form.addRow(self.lbl_ref, self.spin_ref)
        form.addRow("", self.lbl_hint)
        form.addRow("Medido:", self.lbl_measured)
        form.addRow("Nova escala:", self.lbl_new)
        form.addRow("Ou digitar manualmente:", self.spin_manual)

        self.btn_measure = QPushButton("Medir referência")
        self.btn_measure.setObjectName("primary")
        self.btn_measure.clicked.connect(self._on_measure)
        self.btn_apply = QPushButton("Aplicar nesta etapa")
        self.btn_apply.clicked.connect(self._on_apply)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.btn_measure)
        row.addStretch(1)
        row.addWidget(self.btn_apply)
        row.addWidget(btn_close)

        lay = QVBoxLayout(self)
        lay.addWidget(self.info)
        lay.addLayout(form)
        lay.addLayout(row)

        idx = self.cmb_stage.findData(initial_stage)
        self.cmb_stage.setCurrentIndex(max(0, idx))
        self._on_stage()

    # ------------------------------------------------------------ interno
    def stage(self) -> str:
        return self.cmb_stage.currentData()

    def _on_stage(self, *_):
        st = self.stage()
        label, info = REF_TEXT[self.stage_views[st]]
        self.lbl_ref.setText(label)
        self.info.setText(info + "\n\n1) Retire a peça e capture o fundo (recomendado com luz de frente)."
                          "\n2) Coloque a peça-padrão, informe a medida real e clique em 'Medir referência'.")
        self.spin_ref.setValue(float(self.refs.get(st, 60.0)))
        self.lbl_hint.setText(self.hints.get(st, ""))
        p = self.ppm.get(st, 0.0)
        self.lbl_current.setText(f"{p:.4f} px/mm" if p > 0 else "não calibrada")
        self.spin_manual.setValue(p)
        self.lbl_measured.setText("—")
        self.lbl_measured.setStyleSheet("background: transparent;")
        self.lbl_new.setText("—")
        self._show_bg_status()
        self.stage_changed.emit(st)

    def _on_measure(self):
        self.btn_measure.setEnabled(False)
        self.lbl_measured.setText("medindo...")
        self.measure_requested.emit(self.stage(), self.spin_ref.value())

    def _on_apply(self):
        ppm = self.spin_manual.value()
        if ppm > 0:
            st = self.stage()
            self.ppm[st] = ppm
            self.refs[st] = self.spin_ref.value()
            self.apply_requested.emit(st, ppm)
            self.lbl_current.setText(f"{ppm:.4f} px/mm  ✓ aplicada")

    def _show_bg_status(self):
        txt = self.bg_status.get(self.stage(), "")
        ok = txt.startswith("capturado")
        self.lbl_bg.setText(txt or "não capturado — usando modelo de gradiente da moldura")
        self.lbl_bg.setStyleSheet(f"color: {OK if ok else MUTED}; background: transparent;")

    # ------------------------------------------------------------ Controller
    def set_background_status(self, status_by_stage: dict) -> None:
        self.bg_status = dict(status_by_stage)
        self._show_bg_status()
    def show_measurement(self, measured_px: float, ppm: float, error: str = "") -> None:
        self.btn_measure.setEnabled(True)
        if error:
            self.lbl_measured.setText(error)
            self.lbl_measured.setStyleSheet(f"color: {NOK}; background: transparent;")
            return
        self.lbl_measured.setText(f"{measured_px:.2f} px")
        self.lbl_measured.setStyleSheet(f"color: {OK}; background: transparent;")
        self.lbl_new.setText(f"{ppm:.4f} px/mm   (1 px = {1 / ppm:.4f} mm)")
        self.spin_manual.setValue(ppm)

    def reference_mm(self) -> float:
        return self.spin_ref.value()
