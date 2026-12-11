"""
View principal (IHM).

Regra do MVC: esta classe NÃO toma decisões. Ela
  * emite sinais quando o operador interage (botões), e
  * oferece métodos ``set_*`` / ``show_*`` que o Controller chama para
    atualizar a tela.

Layout:
┌──────────────────────────── cabeçalho: status + botões ──────────────────────────┐
│ ┌─ Ao vivo | Última inspeção ─────────────────────┐ ┌─ Resultado ─────────────┐ │
│ │                                                 │ │  APROVADO / REPROVADO   │ │
│ │                vídeo da peça                    │ ├─ Fluxo de inspeção ─────┤ │
│ │                                                 │ │  1..8 passos            │ │
│ └─────────────────────────────────────────────────┘ ├─ Sinais Modbus ─────────┤ │
│ ┌─ Medições ───────────────────┐ ┌─ Log ──────────┐ │  entradas / saídas      │ │
│ │ tabela nominal/medido/status │ │                │ ├─ Simulação do CLP ──────┤ │
│ └──────────────────────────────┘ └────────────────┘ └─────────────────────────┘ │
└──────────────────────────────────────────────────────────────────────────────────┘
"""
from datetime import datetime

from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QFrame, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QScrollArea, QStatusBar, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from views.widgets import (APP_STYLE, BORDER, INFO, MUTED, NOK, OK, WARN, Led,
                           ResultBanner, StatusChip)


class VideoLabel(QLabel):
    """
    QLabel que redimensiona a imagem mantendo a proporção, com LUPA opcional:
    com a lupa ligada, um círculo ampliado acompanha o mouse (rodinha = zoom).
    A ampliação usa a imagem na resolução ORIGINAL da câmera, não a reduzida
    da tela — dá para ver os pixels reais da borda dos furos.
    """
    LOUPE_RADIUS = 120              # raio do círculo da lupa na tela (px)
    ZOOM_MIN, ZOOM_MAX = 2.0, 12.0

    def __init__(self, text: str):
        super().__init__(text)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setMinimumSize(480, 270)
        self.setStyleSheet(f"background: #0b0d10; border: 1px solid {BORDER}; color: {MUTED};")
        self.setMouseTracking(True)
        self._pixmap = None
        self._loupe = False
        self._zoom = 4.0
        self._mouse = None

    def set_image(self, img: QImage) -> None:
        if img is None or img.isNull():
            return
        self._pixmap = QPixmap.fromImage(img)
        self._rescale()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rescale()

    def _rescale(self):
        if self._pixmap is not None and self.width() > 10:
            self.setPixmap(self._pixmap.scaled(self.size(), Qt.KeepAspectRatio,
                                               Qt.SmoothTransformation))

    # ---- lupa ---------------------------------------------------------
    def set_loupe(self, on: bool) -> None:
        self._loupe = bool(on)
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        self.update()

    def _image_rect(self):
        """Retângulo (na tela) onde a imagem reduzida está desenhada."""
        pm = self.pixmap()
        if pm is None or pm.isNull():
            return None
        return QRect((self.width() - pm.width()) // 2, (self.height() - pm.height()) // 2,
                     pm.width(), pm.height())

    def mouseMoveEvent(self, e):
        self._mouse = e.position().toPoint()
        if self._loupe:
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._mouse = None
        self.update()
        super().leaveEvent(e)

    def wheelEvent(self, e):
        if not self._loupe:
            return super().wheelEvent(e)
        step = 1.25 if e.angleDelta().y() > 0 else 1 / 1.25
        self._zoom = min(self.ZOOM_MAX, max(self.ZOOM_MIN, self._zoom * step))
        self.update()
        e.accept()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self._loupe or self._mouse is None or self._pixmap is None:
            return
        r = self._image_rect()
        m = self._mouse
        if r is None or not r.contains(m):
            return
        # ponto sob o mouse na imagem ORIGINAL
        k = self._pixmap.width() / max(1, r.width())          # px originais por px da tela
        sx, sy = (m.x() - r.x()) * k, (m.y() - r.y()) * k
        R = self.LOUPE_RADIUS
        half = R * k / self._zoom                              # meia-janela (px originais)
        src = QRectF(sx - half, sy - half, 2 * half, 2 * half)
        dst = QRectF(m.x() - R, m.y() - R, 2 * R, 2 * R)

        p = QPainter(self)
        clip = QPainterPath()
        clip.addEllipse(dst)
        p.setClipPath(clip)
        p.fillRect(dst, QColor("#0b0d10"))
        p.drawPixmap(dst, self._pixmap, src)                   # sem suavizar: pixels reais
        p.setClipping(False)
        p.setPen(QPen(QColor(INFO), 3))
        p.drawEllipse(dst)
        p.setPen(QPen(QColor(255, 220, 0, 200), 1))
        p.drawLine(m.x() - 10, m.y(), m.x() + 10, m.y())
        p.drawLine(m.x(), m.y() - 10, m.x(), m.y() + 10)
        label = f"{self._zoom:.1f}x  (rodinha = zoom)"
        p.setPen(QColor(INFO))
        p.drawText(QRectF(m.x() - R, m.y() + R + 2, 2 * R, 20), Qt.AlignCenter, label)
        p.end()


class MainView(QMainWindow):
    # ---- sinais emitidos para o Controller
    settings_clicked = Signal()
    calibration_clicked = Signal()
    manual_inspection_clicked = Signal(str)     # etapa: "torno" | "fresa"
    reset_clicked = Signal()
    save_image_clicked = Signal()
    simulate_signal = Signal(str)               # nome da entrada a pulsar
    live_stage_changed = Signal(str)
    mask_view_toggled = Signal(bool)

    def __init__(self, stages: dict, input_labels: dict, output_labels: dict,
                 flow_steps: list):
        super().__init__()
        self.setWindowTitle("Sistema de Visão — Inspeção de Flange | Projeto Integrador")
        self.setMinimumSize(1024, 640)
        self.setStyleSheet(APP_STYLE)
        self._stages = stages
        self._step_labels = []
        self._in_leds, self._out_leds = {}, {}
        self._sim_buttons = {}
        self._build(input_labels, output_labels, flow_steps)

    # ================================================================ UI
    def _build(self, input_labels, output_labels, flow_steps):
        root = QWidget()
        main = QVBoxLayout(root)
        main.setContentsMargins(10, 8, 10, 8)
        main.setSpacing(8)
        main.addLayout(self._build_header())
        main.addLayout(self._build_status_row())

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self._build_left())
        split.addWidget(self._build_right(input_labels, output_labels, flow_steps))
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([950, 380])
        main.addWidget(split, 1)
        self.setCentralWidget(root)

        # Barra de status: diz ao operador o que o sistema espera
        self.status = QStatusBar()
        self.lbl_status = QLabel("")
        self.status.addWidget(self.lbl_status, 1)
        self.setStatusBar(self.status)

    def _build_header(self):
        h = QHBoxLayout()
        title = QLabel("INSPEÇÃO DE FLANGE")
        title.setStyleSheet("font-size: 18px; font-weight: 800; letter-spacing: 1px;")
        title.setMinimumWidth(title.sizeHint().width() + 10)
        h.addWidget(title)
        h.addStretch(1)

        h.addWidget(QLabel("Etapa:"))
        self.cmb_stage = QComboBox()
        for key, text in self._stages.items():
            self.cmb_stage.addItem(text, key)
        self.cmb_stage.setToolTip("Etapa usada na inspeção manual e na sobreposição ao vivo")
        self.cmb_stage.currentIndexChanged.connect(
            lambda _: self.live_stage_changed.emit(self.cmb_stage.currentData()))
        h.addWidget(self.cmb_stage)

        self.btn_manual = QPushButton("▶ Inspeção manual")
        self.btn_manual.setObjectName("primary")
        self.btn_manual.setToolTip("Executa uma inspeção sem enviar resultado ao CLP")
        self.btn_manual.clicked.connect(
            lambda: self.manual_inspection_clicked.emit(self.cmb_stage.currentData()))
        self.btn_mask = QPushButton("Ver máscara")
        self.btn_mask.setCheckable(True)
        self.btn_mask.setToolTip("Pinta de verde o que o sistema enxerga como peça (ajuste de luz e fundo)")
        self.btn_mask.toggled.connect(self.mask_view_toggled.emit)
        self.btn_save = QPushButton("Salvar imagem")
        self.btn_save.clicked.connect(self.save_image_clicked.emit)
        self.btn_calib = QPushButton("Calibração")
        self.btn_calib.clicked.connect(self.calibration_clicked.emit)
        self.btn_settings = QPushButton("⚙ Configurações")
        self.btn_settings.clicked.connect(self.settings_clicked.emit)
        self.btn_reset = QPushButton("Reset falha")
        self.btn_reset.setObjectName("danger")
        self.btn_reset.clicked.connect(self.reset_clicked.emit)
        for b in (self.btn_manual, self.btn_mask, self.btn_save, self.btn_calib, self.btn_settings,
                  self.btn_reset):
            h.addWidget(b)
        return h

    def _build_status_row(self):
        h = QHBoxLayout()
        self.chip_camera, self.chip_modbus, self.chip_calib = StatusChip(), StatusChip(), StatusChip()
        for chip in (self.chip_camera, self.chip_modbus, self.chip_calib):
            h.addWidget(chip)
        self.chip_camera.set_status("Câmera: --", MUTED)
        self.chip_modbus.set_status("Modbus: --", MUTED)
        self.chip_calib.set_status("Não calibrado", NOK)
        h.addStretch(1)
        return h

    def _build_left(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.video_live = VideoLabel("Aguardando câmera...")
        self.video_last = VideoLabel("Nenhuma inspeção realizada")
        self.tabs.addTab(self.video_live, "Ao vivo")
        self.tabs.addTab(self.video_last, "Última inspeção")
        self.btn_loupe = QPushButton("🔍 Lupa")
        self.btn_loupe.setCheckable(True)
        self.btn_loupe.setToolTip("Amplia a imagem em volta do mouse (ao vivo e última inspeção).\n"
                                  "Rodinha do mouse: aumenta/diminui o zoom.")
        self.btn_loupe.toggled.connect(self._on_loupe)
        self.tabs.setCornerWidget(self.btn_loupe, Qt.TopRightCorner)

        vsplit = QSplitter(Qt.Vertical)
        vsplit.addWidget(self.tabs)

        bottom = QWidget()
        hb = QHBoxLayout(bottom)
        hb.setContentsMargins(0, 0, 0, 0)

        g_meas = QGroupBox("Medições")
        gm = QVBoxLayout(g_meas)
        self.lbl_meas_title = QLabel("—")
        self.lbl_meas_title.setStyleSheet(f"color: {MUTED}; background: transparent;")
        gm.addWidget(self.lbl_meas_title)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Característica", "Nominal", "Mín", "Máx", "Medido",
                                              "Semelh.", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, 7):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        gm.addWidget(self.table)
        hb.addWidget(g_meas, 3)

        g_log = QGroupBox("Eventos")
        gl = QVBoxLayout(g_log)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        gl.addWidget(self.log)
        hb.addWidget(g_log, 2)

        vsplit.addWidget(bottom)
        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 2)
        vsplit.setSizes([420, 360])
        v.addWidget(vsplit)
        return w

    @staticmethod
    def _line(text: str, style: str = "") -> QLabel:
        """
        Linha de texto com ALTURA MÍNIMA garantida (calculada pela fonte real,
        inclusive com zoom de 125%/150% do Windows). Sem isso, quando falta
        espaço o Qt espreme as linhas umas sobre as outras.
        """
        lbl = QLabel(text)
        lbl.setStyleSheet("background: transparent;" + style)
        lbl.ensurePolished()
        lbl.setMinimumHeight(lbl.fontMetrics().height() + 8)
        lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        return lbl

    @staticmethod
    def _scroll_page(inner: QWidget) -> QScrollArea:
        """Coloca a página numa área com rolagem (aparece só se faltar espaço)."""
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(inner)
        return sc

    def _build_right(self, input_labels, output_labels, flow_steps):
        # Resultado FIXO no topo + abas "Fluxo" e "Sinais Modbus" abaixo.
        outer = QWidget()
        outer.setMinimumWidth(380)
        outer.setMaximumWidth(480)
        ov = QVBoxLayout(outer)
        ov.setContentsMargins(0, 0, 0, 0)
        ov.setSpacing(6)
        self.banner = ResultBanner()
        ov.addWidget(self.banner)

        self.right_tabs = QTabWidget()
        ov.addWidget(self.right_tabs, 1)

        # ---------------- aba FLUXO (passos + contadores + simulação)
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(2)
        self.lbl_state = self._line("—", "font-weight: 700; font-size: 14px;")
        v.addWidget(self.lbl_state)
        v.addSpacing(4)
        for text in flow_steps:
            lbl = self._line(text)
            v.addWidget(lbl)
            self._step_labels.append((text, lbl))
        self.lbl_counters = self._line("", f"color: {MUTED};")
        v.addSpacing(4)
        v.addWidget(self.lbl_counters)

        self.g_sim = QGroupBox("Simulação do CLP (modo teste)")
        gs = QGridLayout(self.g_sim)
        gs.setVerticalSpacing(6)
        # o reset fica no botão "Reset falha" da barra (no CLP: comando 4)
        sims = [("Peça do torno", "inspecao_torno"), ("Peça da fresa", "inspecao_fresa"),
                ("Peça removida", "peca_removida")]
        for i, (text, name) in enumerate(sims):
            b = QPushButton(text)
            b.setObjectName("sim")
            b.setMinimumHeight(b.fontMetrics().height() + 16)
            b.clicked.connect(lambda _=False, n=name: self.simulate_signal.emit(n))
            self._sim_buttons[name] = b
            gs.addWidget(b, i // 2, i % 2)
        self.lbl_sim_hint = self._line("", f"color: {MUTED};")
        gs.addWidget(self.lbl_sim_hint, 2, 0, 1, 2)
        v.addSpacing(8)
        v.addWidget(self.g_sim)
        v.addStretch(1)
        self.right_tabs.addTab(self._scroll_page(page), "Fluxo")

        # ---------------- aba SINAIS MODBUS
        page_io = QWidget()
        vio = QVBoxLayout(page_io)
        vio.setContentsMargins(8, 8, 8, 8)
        vio.setSpacing(2)
        vio.addWidget(self._line("Entradas (CLP → PC)", f"color: {MUTED}; font-weight: 600;"))
        for name, text in input_labels.items():
            led = Led(text, INFO)
            self._in_leds[name] = led
            vio.addWidget(led)
        vio.addSpacing(10)
        vio.addWidget(self._line("Saídas (PC → CLP)", f"color: {MUTED}; font-weight: 600;"))
        colors = {"aprovado": OK, "reprovado": NOK, "erro": NOK, "ocupado": WARN}
        for name, text in output_labels.items():
            led = Led(text, colors.get(name, OK))
            self._out_leds[name] = led
            vio.addWidget(led)
        vio.addStretch(1)
        self.right_tabs.addTab(self._scroll_page(page_io), "Sinais Modbus")
        return outer

    # ================================================================ API
    def display_frame(self, img: QImage) -> None:
        self.video_live.set_image(img)

    def display_inspection_image(self, img: QImage, show_tab: bool = True) -> None:
        self.video_last.set_image(img)
        if show_tab:
            self.tabs.setCurrentIndex(1)

    def show_live_tab(self) -> None:
        self.tabs.setCurrentIndex(0)

    def set_result(self, kind: str, title: str, subtitle: str = "") -> None:
        self.banner.set_result(kind, title, subtitle)

    def set_flow(self, state_text: str, current_index: int, fault: bool = False) -> None:
        self.lbl_state.setText(state_text)
        self.lbl_state.setStyleSheet(
            f"font-weight: 700; font-size: 14px; background: transparent; color: {NOK if fault else '#ffffff'};")
        for i, (text, lbl) in enumerate(self._step_labels):
            if fault or current_index < 0:
                style, prefix = f"color: {MUTED};", "  "
            elif i < current_index:
                style, prefix = f"color: {OK};", "✓ "
            elif i == current_index:
                style, prefix = (f"color: #ffffff; background: {INFO}; border-radius: 4px;"
                                 f" padding: 3px; font-weight: 700;"), "▶ "
            else:
                style, prefix = f"color: {MUTED};", "  "
            lbl.setText(prefix + text)
            lbl.setStyleSheet(style if "background" in style else style + " background: transparent;")

    def set_counters(self, c: dict) -> None:
        self.lbl_counters.setText(
            f"Torno: {c['torno_ok']} OK / {c['torno_nok']} NOK    "
            f"Fresa: {c['fresa_ok']} OK / {c['fresa_nok']} NOK")

    def set_inputs(self, inputs: dict) -> None:
        for name, led in self._in_leds.items():
            led.set_on(bool(inputs.get(name, False)))

    def set_outputs(self, outputs: dict) -> None:
        for name, led in self._out_leds.items():
            led.set_on(bool(outputs.get(name, False)))

    def set_camera_status(self, ok: bool, msg: str) -> None:
        self.chip_camera.set_status(f"Câmera: {msg}", OK if ok else NOK)

    def set_modbus_status(self, ok: bool, msg: str) -> None:
        self.chip_modbus.set_status(f"Modbus: {msg}", OK if ok else NOK)

    def set_calibration_status(self, ppm_by_stage: dict) -> None:
        """Mostra a escala de cada etapa; vermelho se alguma não estiver calibrada."""
        parts = []
        for st, text in self._stages.items():
            p = ppm_by_stage.get(st, 0.0)
            parts.append(f"{text}: {p:.3f} px/mm" if p > 0 else f"{text}: NÃO calibrado")
        all_ok = all(ppm_by_stage.get(st, 0.0) > 0 for st in self._stages)
        self.chip_calib.set_status("Calibração — " + "  |  ".join(parts), OK if all_ok else NOK)

    def set_expected_signals(self, expected: set, hint: str = "") -> None:
        """Habilita/destaca só os botões de simulação válidos no estado atual."""
        for name, b in self._sim_buttons.items():
            ok = name in expected
            b.setEnabled(ok)
            nxt = ok and name != "reset_falha"
            b.setObjectName("simNext" if nxt else "sim")
            b.style().unpolish(b)
            b.style().polish(b)
        self.lbl_sim_hint.setText(hint)

    def show_status(self, text: str, kind: str = "info") -> None:
        color = {"info": "#e6e9ee", "warn": WARN, "error": NOK, "ok": OK}.get(kind, "#e6e9ee")
        self.lbl_status.setStyleSheet(f"color: {color}; background: transparent; font-weight: 600;")
        self.lbl_status.setText(text)

    def set_simulation_visible(self, visible: bool) -> None:
        self.g_sim.setVisible(visible)

    def set_stage_selector(self, stage: str) -> None:
        idx = self.cmb_stage.findData(stage)
        if idx >= 0 and idx != self.cmb_stage.currentIndex():
            self.cmb_stage.blockSignals(True)
            self.cmb_stage.setCurrentIndex(idx)
            self.cmb_stage.blockSignals(False)

    def show_measurements(self, title: str, rows: list) -> None:
        """
        ``rows``: lista de dicts com label, nominal, lower, upper, value, ok, enabled, unit.
        """
        self.lbl_meas_title.setText(title)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            unit = row["unit"]
            fmt = (lambda x: f"{x:.0f}") if unit == "un" else (lambda x: f"{x:.3f}")
            cells = [
                f"{row['label']} [{unit}]",
                fmt(row["nominal"]), fmt(row["lower"]), fmt(row["upper"]),
                row["value_text"],
                "—" if row.get("similarity") is None else f"{row['similarity']:.1f}%",
                ("desab." if not row["enabled"] else
                 "medido" if not row.get("judged", True) else
                 "OK" if row["ok"] else "NOK"),
            ]
            judged = row["enabled"] and row.get("judged", True)
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignVCenter | (Qt.AlignLeft if c == 0 else Qt.AlignCenter))
                if c == 6:
                    item.setForeground(QColor("#ffffff"))
                    item.setBackground(QColor(OK if row["ok"] else NOK) if judged else QColor("#38404b"))
                elif not row["enabled"]:
                    item.setForeground(QColor(MUTED))
                self.table.setItem(r, c, item)

    def _on_loupe(self, on: bool) -> None:
        self.video_live.set_loupe(on)
        self.video_last.set_loupe(on)

    def ask_password(self):
        """Retorna a senha digitada ou None se cancelado."""
        text, ok = QInputDialog.getText(self, "Acesso às configurações", "Senha:",
                                        QLineEdit.Password)
        return text if ok else None

    def show_message(self, title: str, text: str, error: bool = False) -> None:
        (QMessageBox.warning if error else QMessageBox.information)(self, title, text)

    def ask_yes_no(self, title: str, text: str, parent=None) -> bool:
        """Pergunta Sim/Não (padrão: Não). Retorna True se o operador clicar Sim."""
        ans = QMessageBox.warning(parent or self, title, text,
                                  QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        return ans == QMessageBox.Yes

    def append_log(self, msg: str) -> None:
        self.log.appendPlainText(f"[{datetime.now():%H:%M:%S}] {msg}")
