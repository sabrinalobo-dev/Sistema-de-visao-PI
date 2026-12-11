"""
View: diálogo de calibração (escala px/mm) — UMA ESCALA POR ETAPA.

A vista lateral (torno) e a vista superior (fresa) ficam a distâncias
diferentes da câmera, então cada etapa é calibrada separadamente:

  * Torno (vista LATERAL): peça-padrão vista de lado; a referência é a
    LARGURA do retângulo maior (= Ø externo da flange-padrão) ou a largura
    de um bloco-padrão.
  * Fresa (vista SUPERIOR): peça-padrão vista de cima; a referência é o
    Ø EXTERNO.

Procedimento: escolha a etapa, (1) capture o fundo, (2) opcionalmente
planifique a imagem com um TABULEIRO XADREZ (corrige a distorção da lente e a
perspectiva da câmera), (3) posicione a referência, informe a medida real
(micrômetro/paquímetro), clique em "Medir referência" e em "Aplicar".

A área "Erro de medição" mostra o erro da planificação (cantos do tabuleiro
x grade ideal) e o erro da peça-padrão medida com a escala atual (medido x
real), além da repetibilidade entre os quadros.

A vista superior é PLANIFICADA automaticamente (o contorno externo, que é
um círculo, é usado para desfazer a inclinação da câmera), então a
referência também é medida já planificada.

O diálogo só emite sinais; a medição é feita pelo Controller/Model.
"""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from views.widgets import APP_STYLE, MUTED, NOK, OK

REF_TEXT = {
    "lateral": ("Largura real da referência:",
                "Vista LATERAL: posicione a peça-padrão de lado, na mesma posição das peças.\n"
                "A referência é a LARGURA do retângulo maior (Ø externo da peça-padrão)."),
    "superior": ("Ø externo real da referência:",
                 "Vista SUPERIOR: posicione a peça-padrão vista de cima, no mesmo plano das peças.\n"
                 "A referência é o Ø EXTERNO."),
}


def _help(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet(f"color: {MUTED}; background: transparent;")
    return lbl


class CalibrationDialog(QDialog):
    measure_requested = Signal(str, float)     # (etapa, medida real em mm)
    apply_requested = Signal(str, float)       # (etapa, px/mm)
    stage_changed = Signal(str)                # para o Controller trocar câmera/vista
    capture_background_requested = Signal(str) # etapa
    clear_background_requested = Signal(str)   # etapa
    rectify_requested = Signal(str, int, int, float)   # (etapa, casas horiz., casas vert., casa mm)
    clear_rectify_requested = Signal(str)              # etapa

    def __init__(self, ppm_by_stage: dict, ref_by_stage: dict, stages: dict,
                 stage_views: dict, initial_stage: str = "torno", parent=None,
                 hints: dict = None):
        super().__init__(parent)
        self.setWindowTitle("Calibração da escala (px/mm)")
        self.setMinimumSize(680, 480)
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

        # --- planificação com tabuleiro xadrez
        self.rect_info = {}     # etapa -> relatório da planificação (ou None)
        self.boards = {}        # etapa -> {"cols", "rows", "square_mm"} (nº de CASAS)
        self.checks = {}        # etapa -> último erro de medição da peça-padrão
        self.spin_cols = QSpinBox()
        self.spin_cols.setRange(4, 40)
        self.spin_cols.setSuffix(" casas")
        self.spin_rows = QSpinBox()
        self.spin_rows.setRange(4, 40)
        self.spin_rows.setSuffix(" casas")
        self.spin_sq = QDoubleSpinBox()
        self.spin_sq.setRange(1.0, 200.0)
        self.spin_sq.setDecimals(3)
        self.spin_sq.setSuffix(" mm")
        board_form = QFormLayout()
        board_form.addRow("Casas na horizontal:", self.spin_cols)
        board_form.addRow("Casas na vertical:", self.spin_rows)
        board_form.addRow("Tamanho de uma casa:", self.spin_sq)
        self.btn_rect = QPushButton("Calcular planificação")
        self.btn_rect.setObjectName("primary")
        self.btn_rect.setToolTip("Coloque o tabuleiro xadrez no PLANO de medição (onde fica a peça), "
                                 "inteiro na imagem, e clique.")
        self.btn_rect.clicked.connect(self._on_rectify)
        self.btn_rect_clear = QPushButton("Remover planificação")
        self.btn_rect_clear.clicked.connect(lambda: self.clear_rectify_requested.emit(self.stage()))
        self.btn_board_ppm = QPushButton("Usar escala do tabuleiro")
        self.btn_board_ppm.setToolTip("Preenche a nova escala (aba 3) com a escala (px/mm) calculada "
                                      "pelo tabuleiro. Vale se a peça ficar na MESMA altura do tabuleiro.")
        self.btn_board_ppm.clicked.connect(self._on_board_ppm)
        rect_btns = QHBoxLayout()
        rect_btns.addWidget(self.btn_rect)
        rect_btns.addWidget(self.btn_rect_clear)
        rect_btns.addStretch(1)
        rect_btns.addWidget(self.btn_board_ppm)
        self.lbl_rect = QLabel("—")
        self.lbl_rect.setWordWrap(True)

        # --- erro de medição
        self.lbl_err_rect = QLabel("—")
        self.lbl_err_rect.setWordWrap(True)
        self.lbl_err_ref = QLabel("—")
        self.lbl_err_ref.setWordWrap(True)
        self.lbl_err_ref_scale = QLabel("—")      # o mesmo resumo, na aba Escala
        self.lbl_err_ref_scale.setWordWrap(True)

        # ================= abas =================
        self.tabs = QTabWidget()

        # ---- 1. Fundo
        t1 = QWidget()
        v1 = QVBoxLayout(t1)
        v1.addWidget(_help("Retire a peça e clique em 'Capturar fundo': o sistema guarda a imagem da "
                           "mesa VAZIA desta etapa e passa a comparar cada pixel com ela para separar "
                           "a peça do fundo. Recomendado com luz de frente. Capture de novo sempre que "
                           "a iluminação ou a câmera mudarem."))
        v1.addLayout(bg_row)
        v1.addWidget(self.lbl_bg)
        v1.addStretch(1)
        self.tabs.addTab(t1, "1. Fundo")

        # ---- 2. Planificação
        t2 = QWidget()
        v2 = QVBoxLayout(t2)
        v2.addWidget(_help("Opcional. Corrige a distorção da lente e a inclinação da câmera: depois "
                           "dela, 1 mm vale o mesmo número de pixels em toda a imagem e em X e Y.\n"
                           "Coloque o tabuleiro xadrez impresso (docs/tabuleiro_*.png) no PLANO da "
                           "peça, inteiro na imagem e sem reflexo. Informe o número de CASAS e o "
                           "tamanho de uma casa medido com paquímetro.\n"
                           "Depois de calcular ou remover, refaça a escala (aba 3)."))
        v2.addLayout(board_form)
        v2.addLayout(rect_btns)
        v2.addWidget(self.lbl_rect)
        v2.addStretch(1)
        self.tabs.addTab(t2, "2. Planificação")

        # ---- 3. Escala
        t3 = QWidget()
        v3 = QVBoxLayout(t3)
        v3.addWidget(self.info)
        form = QFormLayout()
        form.addRow("Escala atual:", self.lbl_current)
        form.addRow(self.lbl_ref, self.spin_ref)
        form.addRow("", self.lbl_hint)
        form.addRow("Medido:", self.lbl_measured)
        form.addRow("Nova escala:", self.lbl_new)
        form.addRow("Ou digitar manualmente:", self.spin_manual)
        form.addRow("Erro de medição:", self.lbl_err_ref_scale)
        v3.addLayout(form)
        self.btn_measure = QPushButton("Medir referência")
        self.btn_measure.setObjectName("primary")
        self.btn_measure.clicked.connect(self._on_measure)
        self.btn_apply = QPushButton("Aplicar nesta etapa")
        self.btn_apply.clicked.connect(self._on_apply)
        row = QHBoxLayout()
        row.addWidget(self.btn_measure)
        row.addStretch(1)
        row.addWidget(self.btn_apply)
        v3.addLayout(row)
        v3.addStretch(1)
        self.tabs.addTab(t3, "3. Escala")

        # ---- Erro de medição
        t4 = QWidget()
        v4 = QVBoxLayout(t4)
        ef = QFormLayout()
        ef.addRow("Planificação:", self.lbl_err_rect)
        ef.addRow("Peça-padrão:", self.lbl_err_ref)
        v4.addLayout(ef)
        v4.addWidget(_help("Planificação: cada canto do tabuleiro, depois de planificado, é comparado "
                           "com a grade ideal (erro médio e máximo em mm) e o tamanho de cada casa com "
                           "o valor informado.\n"
                           "Peça-padrão: em 'Medir referência' (aba 3) a referência é medida com a "
                           "escala ATUAL e comparada com a medida real (verde até 0,5%). "
                           "Repetibilidade = desvio-padrão entre os quadros. Depois de aplicar uma "
                           "nova escala, meça de novo para confirmar que o erro ficou perto de zero."))
        v4.addStretch(1)
        self.tabs.addTab(t4, "Erro de medição")

        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(btn_close)

        top = QFormLayout()
        top.addRow("Etapa:", self.cmb_stage)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.tabs, 1)
        lay.addLayout(bottom)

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
        self.info.setText(info + "\nInforme a medida real (micrômetro/paquímetro), clique em "
                          "'Medir referência' e depois em 'Aplicar nesta etapa'.")
        self.spin_ref.setValue(float(self.refs.get(st, 60.0)))
        self.lbl_hint.setText(self.hints.get(st, ""))
        p = self.ppm.get(st, 0.0)
        self.lbl_current.setText(f"{p:.4f} px/mm" if p > 0 else "não calibrada")
        self.spin_manual.setValue(p)
        self.lbl_measured.setText("—")
        self.lbl_measured.setStyleSheet("background: transparent;")
        self.lbl_new.setText("—")
        self._show_bg_status()
        self._show_rect_status()
        self._show_check()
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

    def _on_rectify(self):
        self.btn_rect.setEnabled(False)
        self.lbl_rect.setText("procurando o tabuleiro...")
        self.lbl_rect.setStyleSheet("background: transparent;")
        self.repaint()
        self.rectify_requested.emit(self.stage(), self.spin_cols.value(), self.spin_rows.value(),
                                    self.spin_sq.value())

    def _on_board_ppm(self):
        rep = self.rect_info.get(self.stage())
        if rep and rep.get("ppm"):
            self.spin_manual.setValue(float(rep["ppm"]))
            self.lbl_new.setText(f"{rep['ppm']:.4f} px/mm   (escala do tabuleiro)")
            self.tabs.setCurrentIndex(2)      # aba "3. Escala": conferir e aplicar

    def _show_rect_status(self):
        st = self.stage()
        b = self.boards.get(st) or {}
        self.spin_cols.setValue(int(b.get("cols", 10)))
        self.spin_rows.setValue(int(b.get("rows", 7)))
        self.spin_sq.setValue(float(b.get("square_mm", 25.0)))
        self.btn_rect.setEnabled(True)
        rep = self.rect_info.get(st)
        self.btn_rect_clear.setEnabled(bool(rep))
        self.btn_board_ppm.setEnabled(bool(rep and rep.get("ppm")))
        if rep:
            self.lbl_rect.setText(f"ATIVA — escala do tabuleiro {rep.get('ppm', 0):.4f} px/mm, "
                                  f"inclinação da câmera {rep.get('tilt_deg', 0):.1f}°")
            self.lbl_rect.setStyleSheet(f"color: {OK}; background: transparent;")
            rms = rep.get("rms_px")
            self.lbl_err_rect.setText(
                f"erro médio {rep.get('mean_err_mm', 0):.3f} mm  |  máximo {rep.get('max_err_mm', 0):.3f} mm"
                f"\nerro no tamanho da casa: até {rep.get('square_err_mm', 0):.3f} mm"
                + (f"  |  ajuste da lente {rms:.2f} px (RMS)" if rms is not None else ""))
            self.lbl_err_rect.setStyleSheet("background: transparent;")
        else:
            self.lbl_rect.setText("não planificada — imagem usada como a câmera entrega")
            self.lbl_rect.setStyleSheet(f"color: {MUTED}; background: transparent;")
            self.lbl_err_rect.setText("— (sem planificação por tabuleiro)")
            self.lbl_err_rect.setStyleSheet(f"color: {MUTED}; background: transparent;")

    def _show_check(self):
        c = self.checks.get(self.stage()) or {}
        if not c:
            for lbl in (self.lbl_err_ref, self.lbl_err_ref_scale):
                lbl.setText("— (clique em 'Medir referência')")
                lbl.setStyleSheet(f"color: {MUTED}; background: transparent;")
            return
        if c.get("measured_mm") is None:
            txt = (f"real {c['ref_mm']:.3f} mm — sem escala atual para calcular o erro "
                   "(aplique uma escala e meça de novo)")
            color = MUTED
        else:
            txt = (f"real {c['ref_mm']:.3f} mm  |  medido {c['measured_mm']:.3f} mm  |  "
                   f"erro {c['error_mm']:+.3f} mm ({c['error_pct']:+.2f}%)")
            color = OK if abs(c["error_pct"]) <= 0.5 else NOK
        if c.get("std_mm") is not None:
            txt += f"\nrepetibilidade (σ, {c.get('n', 0)} quadros): {c['std_mm']:.3f} mm"
        if c.get("date"):
            txt += f"  —  {c['date']}"
        for lbl in (self.lbl_err_ref, self.lbl_err_ref_scale):
            lbl.setText(txt)
            lbl.setStyleSheet(f"color: {color}; background: transparent;")

    # ------------------------------------------------------------ Controller
    def set_rectify_info(self, info: dict, boards: dict) -> None:
        """``info``: {etapa: relatório ou None}; ``boards``: {etapa: tabuleiro}."""
        self.rect_info = dict(info)
        self.boards = dict(boards)
        self.btn_rect.setEnabled(True)
        self._show_rect_status()

    def show_rectify_error(self, message: str) -> None:
        self.btn_rect.setEnabled(True)
        self.lbl_rect.setText(message)
        self.lbl_rect.setStyleSheet(f"color: {NOK}; background: transparent;")

    def set_checks(self, checks: dict) -> None:
        self.checks = dict(checks)
        self._show_check()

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
