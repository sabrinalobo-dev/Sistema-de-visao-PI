"""
View: diálogo de configurações (abas Câmera, Processamento, Modbus,
Tolerâncias e Sistema).

Recebe uma CÓPIA do dicionário de configuração e devolve a versão editada
em ``get_config()``. Quem grava e aplica é o Controller.
"""
import copy

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from models.config_model import DATA_ITEMS, default_register_map
from models.inspection_flow_model import COMMAND_CODES, INPUT_TEXT, STATUS_TEXT
from views.part_diagram import DIAGRAM_LETTERS, PartDiagram
from views.widgets import APP_STYLE, MUTED


def _spin(value, lo, hi, step=1):
    w = QSpinBox()
    w.setRange(lo, hi)
    w.setSingleStep(step)
    w.setValue(int(value))
    return w


def _dspin(value, lo, hi, step=0.01, dec=3):
    w = QDoubleSpinBox()
    w.setRange(lo, hi)
    w.setDecimals(dec)
    w.setSingleStep(step)
    w.setValue(float(value))
    return w


def _combo(options, current):
    w = QComboBox()
    for o in options:
        w.addItem(o)
    i = w.findText(str(current))
    w.setCurrentIndex(max(0, i))
    return w


def _help(text):
    l = QLabel(text)
    l.setWordWrap(True)
    l.setStyleSheet(f"color: {MUTED}; background: transparent;")
    return l


class SettingsDialog(QDialog):
    scan_cameras_requested = Signal()     # o Controller faz a busca no hardware
    driver_settings_requested = Signal()  # abrir a janela do driver da câmera

    def __init__(self, config: dict, characteristics: dict, stages: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configurações do sistema")
        self.setMinimumSize(820, 620)
        self.setStyleSheet(APP_STYLE)
        self.cfg = copy.deepcopy(config)
        self.characteristics = characteristics
        self.stages = stages
        self._w = {}            # (seção, chave) -> widget
        self._tol_tables = {}   # etapa -> (tabela, [chaves])
        self._use_tol = {}      # etapa -> QCheckBox "usar tolerância"

        tabs = QTabWidget()
        tabs.addTab(self._scroll(self._tab_camera()), "Câmera")
        tabs.addTab(self._scroll(self._tab_processing()), "Processamento")
        tabs.addTab(self._scroll(self._tab_modbus()), "Modbus")
        tabs.addTab(self._scroll(self._tab_registers()), "Holding registers")
        tabs.addTab(self._scroll(self._tab_tolerances()), "Tolerâncias")
        tabs.addTab(self._scroll(self._tab_system()), "Sistema")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Salvar e aplicar")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    @staticmethod
    def _scroll(inner: QWidget) -> QScrollArea:
        """Coloca a aba numa área com rolagem vertical (aparece só se faltar espaço)."""
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(inner)
        return sc

    # ------------------------------------------------------------ abas
    def _tab_camera(self):
        c = self.cfg["camera"]
        w = QWidget()
        f = QFormLayout(w)
        src = QLineEdit(str(c["source"]))
        btn = QPushButton("Arquivo...")
        btn.clicked.connect(lambda: self._browse(src))
        row = QHBoxLayout()
        row.addWidget(src, 1)
        row.addWidget(btn)
        self._w[("camera", "source")] = src
        self._src_edit = src

        # --- lista de câmeras conectadas
        self.cmb_cams = QComboBox()
        self.cmb_cams.addItem("(clique em 'Procurar câmeras')", None)
        self.cmb_cams.activated.connect(self._on_camera_chosen)
        self.btn_scan = QPushButton("Procurar câmeras")
        self.btn_scan.clicked.connect(self._on_scan)
        row_cam = QHBoxLayout()
        row_cam.addWidget(self.cmb_cams, 1)
        row_cam.addWidget(self.btn_scan)
        f.addRow("Câmeras conectadas:", row_cam)

        name = QLineEdit(str(c.get("device_name", "")))
        name.setPlaceholderText("ex.: C270  (vazio = usar só o índice)")
        self._w[("camera", "device_name")] = name
        self._name_edit = name
        f.addRow("Nome da câmera (contém):", name)
        f.addRow("Índice ou arquivo:", row)
        f.addRow("", _help("Com o NOME preenchido, o sistema procura a câmera pelo nome ao iniciar "
                           "e usa o índice dela — não importa a porta USB. O índice só é usado se "
                           "o nome não for encontrado. Para testar sem câmera, informe o caminho "
                           "de uma imagem (.png/.jpg) ou vídeo."))
        # --- câmera opcional da etapa fresa (vista superior)
        f.addRow("", _help("ETAPA TORNO usa a câmera acima (vista LATERAL). Se a vista SUPERIOR "
                           "(etapa fresa) tiver uma SEGUNDA câmera, preencha abaixo; vazio = mesma câmera."))
        fsrc = QLineEdit(str(c.get("fresa_source", "")))
        fsrc.setPlaceholderText("vazio = mesma câmera")
        fbtn = QPushButton("Arquivo...")
        fbtn.clicked.connect(lambda: self._browse(fsrc))
        frow = QHBoxLayout()
        frow.addWidget(fsrc, 1)
        frow.addWidget(fbtn)
        self._w[("camera", "fresa_source")] = fsrc
        f.addRow("Fresa — índice ou arquivo:", frow)
        fname = QLineEdit(str(c.get("fresa_device_name", "")))
        fname.setPlaceholderText("vazio = mesma câmera")
        self._add(f, "camera", "fresa_device_name", "Fresa — nome da câmera:", fname)
        self._add(f, "camera", "backend", "Backend:", _combo(["auto", "dshow", "msmf", "v4l2"], c["backend"]))
        self._add(f, "camera", "width", "Largura (px):", _spin(c["width"], 160, 1920, 16))
        self._add(f, "camera", "height", "Altura (px):", _spin(c["height"], 120, 1080, 16))
        ae = QCheckBox("Exposição automática")
        ae.setChecked(bool(c["auto_exposure"]))
        self._add(f, "camera", "auto_exposure", "", ae)
        self._add(f, "camera", "exposure", "Exposição (manual):", _dspin(c["exposure"], -13, 10000, 1, 1))
        self._add(f, "camera", "brightness", "Brilho:", _dspin(c["brightness"], -255, 255, 1, 0))
        self._add(f, "camera", "contrast", "Contraste:", _dspin(c["contrast"], -255, 255, 1, 0))
        self._add(f, "camera", "gain", "Ganho:", _dspin(c["gain"], 0, 255, 1, 0))
        drv = QPushButton("Ajustes do driver da câmera (exposição, 60 Hz, balanço de branco)")
        drv.clicked.connect(self.driver_settings_requested.emit)
        f.addRow("", drv)
        f.addRow("", _help("Para medidas estáveis, na janela do driver: desligue a EXPOSIÇÃO "
                           "AUTOMÁTICA e fixe um valor, ajuste 'Frequência da rede / Anti-flicker' "
                           "para 60 Hz (Brasil) e desligue o balanço de branco automático."))
        return w

    def _tab_processing(self):
        p = self.cfg["processing"]
        w = QWidget()
        f = QFormLayout(w)
        self._add(f, "processing", "frames_per_inspection", "Quadros por inspeção (mediana):",
                  _spin(p["frames_per_inspection"], 1, 50))
        self._add(f, "processing", "live_window", "Vídeo ao vivo — mediana de N quadros:",
                  _spin(p.get("live_window", 15), 1, 60))
        self._add(f, "processing", "live_deadband_mm", "Vídeo ao vivo — zona morta (mm):",
                  _dspin(p.get("live_deadband_mm", 0.02), 0.0, 1.0, 0.005, 3))
        f.addRow("", _help("O número exibido só muda quando a medida varia mais que a zona morta. "
                           "Isso evita que os valores fiquem 'dançando' na tela."))
        self._add(f, "processing", "blur_kernel", "Filtro Gaussiano (ímpar):", _spin(p["blur_kernel"], 1, 15, 2))
        self._add(f, "processing", "threshold_mode", "Segmentação:",
                  _combo(["fundo", "otsu", "fixo"], p["threshold_mode"]))
        f.addRow("", _help("fundo (recomendado): peça = tudo que difere da cor do fundo, mais claro OU "
                           "mais escuro — funciona com metal iluminado pela frente. otsu/fixo: limiar "
                           "claro/escuro, ideal com luz de fundo (backlight). Use 'Ver máscara' na tela "
                           "principal para conferir o que o sistema enxerga como peça."))
        self._add(f, "processing", "background_min_diff", "Modo fundo — diferença mínima de cor:",
                  _spin(p.get("background_min_diff", 25), 5, 200))
        self._add(f, "processing", "shadow_suppression", "Modo fundo — suprimir sombras:",
                  _combo(["auto", "sim", "nao"], p.get("shadow_suppression", "auto")))
        f.addRow("", _help("Sombra = região só mais escura que o fundo, com o mesmo tom de cor. "
                           "'auto' desliga a supressão quando o fundo é muito claro (luz de fundo)."))
        self._add(f, "processing", "threshold_value", "Limiar fixo (0-255):", _spin(p["threshold_value"], 0, 255))
        self._add(f, "processing", "polarity", "Polaridade:",
                  _combo(["auto", "peca_clara", "peca_escura"], p["polarity"]))
        self._add(f, "processing", "min_part_area_px", "Área mínima da peça (px²):",
                  _spin(p["min_part_area_px"], 100, 5_000_000, 1000))
        self._add(f, "processing", "min_hole_area_px", "Área mínima de furo (px²):",
                  _spin(p["min_hole_area_px"], 5, 100000, 5))
        self._add(f, "processing", "min_hole_circularity", "Circularidade mínima do furo:",
                  _dspin(p["min_hole_circularity"], 0.1, 1.0, 0.05, 2))
        self._add(f, "processing", "caliper_min_gradient", "Gradiente mínimo borda do cubo:",
                  _dspin(p["caliper_min_gradient"], 1, 255, 1, 1))
        self._add(f, "processing", "side_max_width_variation",
                  "Vista lateral — variação máx. de largura:",
                  _dspin(p.get("side_max_width_variation", 0.03), 0.005, 0.5, 0.005, 3))
        self._add(f, "processing", "inspection_timeout_s", "Timeout da inspeção (s):",
                  _dspin(p["inspection_timeout_s"], 1, 120, 1, 1))
        lo = QCheckBox("Desenhar medições no vídeo ao vivo")
        lo.setChecked(bool(p["live_overlay"]))
        self._add(f, "processing", "live_overlay", "", lo)
        f.addRow("", _help("Recomendado: fundo escuro e fosco + iluminação difusa por cima "
                           "(ring light/domo). A peça deve ficar inteira no campo de visão."))
        return w

    def _tab_modbus(self):
        m = self.cfg["modbus"]
        w = QWidget()
        v = QVBoxLayout(w)
        top = QFormLayout()
        mode = _combo(["simulacao", "servidor", "cliente"], m["mode"])
        self._add(top, "modbus", "mode", "Modo:", mode)
        top.addRow("", _help(
            "simulacao: sem CLP, use os botões da IHM para testar.\n"
            "servidor: o PC é o ESCRAVO; o CLP do robô (mestre) escreve/lê os registradores no PC.\n"
            "cliente: o PC é o MESTRE; lê/escreve os registradores no CLP (informe o IP do CLP)."))
        self._add(top, "modbus", "host", "IP (escuta / CLP):", QLineEdit(str(m["host"])))
        self._add(top, "modbus", "port", "Porta TCP:", _spin(m["port"], 1, 65535))
        self._add(top, "modbus", "unit_id", "Unit ID (cliente):", _spin(m["unit_id"], 0, 255))
        self._add(top, "modbus", "poll_ms", "Ciclo de varredura (ms):", _spin(m["poll_ms"], 20, 5000, 10))
        self._add(top, "modbus", "timeout_s", "Timeout (s):", _dspin(m["timeout_s"], 0.1, 30, 0.1, 1))
        ac = QCheckBox("Zerar o registrador de comando após ler (confirmação de recebimento)")
        ac.setChecked(bool(m["auto_clear_inputs"]))
        self._add(top, "modbus", "auto_clear_inputs", "", ac)
        v.addLayout(top)
        v.addWidget(_help("Os endereços dos holding registers ficam na aba 'Holding registers'."))
        v.addStretch(1)
        return w

    def _tab_registers(self):
        """Endereço (holding register, base 0) de cada informação trocada com o CLP."""
        m = self.cfg["modbus"]
        rmap = m.get("register_map") or default_register_map(0)
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_help("Escolha o holding register (endereço base 0) de cada informação. "
                          "Desmarque 'Enviar' para não escrever a informação. Cada endereço só pode "
                          "ser usado uma vez. Endereços vizinhos são escritos juntos numa só mensagem."))
        wr = QCheckBox("Escrever os dados da inspeção (estado, resultado, contadores e medidas)")
        wr.setChecked(bool(m.get("write_registers", True)))
        self._w[("modbus", "write_registers")] = wr
        v.addWidget(wr)

        rows = [("command_register", "Comando", "CLP → PC",
                 "0 nenhum · " + " · ".join(f"{c} {INPUT_TEXT[n]}" for c, n in COMMAND_CODES.items()),
                 int(m.get("command_register", 100)), None),
                ("status_register", "Status", "PC → CLP",
                 " · ".join(f"{c} {t}" for c, t in STATUS_TEXT.items() if c),
                 int(m.get("status_register", 101)), None)]
        for key, (label, values, off) in DATA_ITEMS.items():
            e = rmap.get(key, {"address": off, "enabled": True})
            rows.append((key, label, "PC → CLP", values, int(e.get("address", off)),
                         bool(e.get("enabled", True))))

        t = QTableWidget(len(rows), 5)
        t.setHorizontalHeaderLabels(["Enviar", "Informação", "Direção", "Holding register", "Valores"])
        t.verticalHeader().setVisible(False)
        hh = t.horizontalHeader()
        for col, width in ((0, 60), (1, 290), (2, 90), (3, 120)):
            hh.setSectionResizeMode(col, QHeaderView.Interactive)
            t.setColumnWidth(col, width)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        t.setWordWrap(False)
        t.setTextElideMode(Qt.ElideRight)
        self._reg_rows = []
        for r, (key, label, direction, values, addr, enabled) in enumerate(rows):
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setAlignment(Qt.AlignCenter)
            chk = QCheckBox()
            chk.setChecked(True if enabled is None else enabled)
            chk.setEnabled(enabled is not None)        # comando/status: sempre usados
            cl.addWidget(chk)
            t.setCellWidget(r, 0, cell)
            for c, text in ((1, label), (2, direction), (4, values)):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemIsEnabled)
                it.setToolTip(text)
                t.setItem(r, c, it)
            sp = _spin(addr, 0, 65535)
            t.setCellWidget(r, 3, sp)
            self._reg_rows.append((key, chk, sp))
        for r in range(t.rowCount()):
            t.setRowHeight(r, 34)
        t.setMinimumHeight(34 * t.rowCount() + 40)
        v.addWidget(t)

        seq = QHBoxLayout()
        seq.addWidget(QLabel("Numerar os dados da inspeção em sequência a partir de:"))
        self.spin_seq = _spin(0, 0, 65000)
        seq.addWidget(self.spin_seq)
        btn = QPushButton("Aplicar")
        btn.clicked.connect(self._fill_sequence)
        seq.addWidget(btn)
        seq.addStretch(1)
        v.addLayout(seq)
        v.addWidget(_help("Cada medida tem 2 registradores, com a última inspeção da sua etapa:\n"
                          "• valor: mm × 100 (ex.: 123,45 mm -> 12345); quantidade de furos como "
                          "número inteiro (6); 0 se não foi medida.\n"
                          "• situação: 0 = não inspecionada (desmarcada como Ativo nas Tolerâncias ou "
                          "tolerância da etapa desligada), 1 = aprovada, 2 = reprovada."))
        v.addStretch(1)
        return w

    def _fill_sequence(self):
        """Dados da inspeção em endereços seguidos (comando/status não mudam)."""
        a = self.spin_seq.value()
        for key, _chk, sp in self._reg_rows:
            if key in DATA_ITEMS:
                sp.setValue(a)
                a += 1

    def _register_conflicts(self) -> list:
        used, msgs = {}, []
        write = self._w[("modbus", "write_registers")].isChecked()
        for key, chk, sp in self._reg_rows:
            if key in DATA_ITEMS and (not write or not chk.isChecked()):
                continue
            label = DATA_ITEMS[key][0] if key in DATA_ITEMS else (
                "Comando" if key == "command_register" else "Status")
            a = sp.value()
            if a in used:
                msgs.append(f"• {a}: '{used[a]}' e '{label}'")
            used.setdefault(a, label)
        return msgs

    def accept(self):
        conflicts = self._register_conflicts()
        if conflicts:
            QMessageBox.warning(self, "Holding registers",
                                "O mesmo holding register foi escolhido para mais de uma "
                                "informação:\n\n" + "\n".join(conflicts)
                                + "\n\nCorrija na aba 'Holding registers'.")
            return
        super().accept()

    def _tab_tolerances(self):
        w = QWidget()
        v = QVBoxLayout(w)
        ap = self.cfg.get("approval", {})
        box = QGroupBox("Aprovação por semelhança com o valor nominal")
        bl = QFormLayout(box)
        self.chk_pct = QCheckBox("Usar semelhança mínima (tolerância percentual)")
        self.chk_pct.setChecked(bool(ap.get("use_percent", True)))
        self.spin_pct = _dspin(ap.get("min_similarity_pct", 80.0), 0.0, 100.0, 1.0, 1)
        self.spin_pct.setSuffix(" %")
        bl.addRow(self.chk_pct)
        bl.addRow("Semelhança mínima:", self.spin_pct)
        bl.addRow(_help("Semelhança = 100% − |medido − nominal| / nominal. Com 80%, a faixa aceita é "
                        "nominal ±20% (ex.: Ø30 → 24,00 a 36,00 mm). Vale para medidas com nominal > 0; "
                        "desalinhamento e quantidade de furos usam a "
                        "tolerância da tabela abaixo. Para produção, prefira a tolerância em mm."))
        v.addWidget(box)
        v.addWidget(_help("Limites = Nominal + Tol. inferior  até  Nominal + Tol. superior "
                          "(quando a semelhança percentual estiver desligada). "
                          "Desmarque 'Ativo' para não avaliar a característica. "
                          "As letras do desenho correspondem às linhas da tabela."))
        inner = QTabWidget()
        use_tol = ap.get("use_tolerance", {}) or {}
        for stage, title in self.stages.items():
            tols = self.cfg["tolerances"][stage]
            letters = DIAGRAM_LETTERS.get(stage, {})
            keys = sorted(tols.keys(), key=lambda k: letters.get(k, "~"))
            page = QWidget()
            pv = QVBoxLayout(page)
            chk_use = QCheckBox("Usar as tolerâncias para APROVAR / REPROVAR a peça nesta etapa")
            chk_use.setChecked(bool(use_tol.get(stage, True)))
            chk_use.setStyleSheet("font-weight: 600;")
            pv.addWidget(chk_use)
            pv.addWidget(_help("Desmarcado: a peça é apenas MEDIDA — o resultado enviado ao CLP é "
                               "sempre APROVADO quando a peça é detectada (a tabela de medições "
                               "mostra 'medido' em vez de OK/NOK)."))
            self._use_tol[stage] = chk_use
            pv.addWidget(PartDiagram(stage))
            t = QTableWidget(len(keys), 5)
            t.setHorizontalHeaderLabels(["Ativo", "Característica", "Nominal", "Tol. inferior", "Tol. superior"])
            t.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
            t.verticalHeader().setVisible(False)
            for r, key in enumerate(keys):
                tol = tols[key]
                label, unit = self.characteristics.get(key, (key, ""))
                chk = QCheckBox()
                chk.setChecked(bool(tol["enabled"]))
                cell = QWidget()
                cl = QHBoxLayout(cell)
                cl.setContentsMargins(0, 0, 0, 0)
                cl.setAlignment(Qt.AlignCenter)
                cl.addWidget(chk)
                t.setCellWidget(r, 0, cell)
                letter = letters.get(key)
                item = QTableWidgetItem(f"{letter + ' — ' if letter else ''}{label} [{unit}]")
                item.setFlags(Qt.ItemIsEnabled)
                t.setItem(r, 1, item)
                t.setCellWidget(r, 2, _dspin(tol["nominal"], -1000, 1000, 0.01, 3))
                t.setCellWidget(r, 3, _dspin(tol["tol_inf"], -100, 100, 0.01, 3))
                t.setCellWidget(r, 4, _dspin(tol["tol_sup"], -100, 100, 0.01, 3))
                t.setRowHeight(r, 34)
                chk.setObjectName(f"chk_{stage}_{key}")
            t.setMinimumHeight(34 * len(keys) + 36)
            t.setEnabled(chk_use.isChecked())
            chk_use.toggled.connect(t.setEnabled)
            self._tol_tables[stage] = (t, keys)
            pv.addWidget(t)
            pv.addStretch(1)
            inner.addTab(page, title)
        v.addWidget(inner)
        return w

    def _tab_system(self):
        s = self.cfg["system"]
        w = QWidget()
        f = QFormLayout(w)
        pw = QLineEdit(str(s["password"]))
        pw.setEchoMode(QLineEdit.Password)
        self._add(f, "system", "password", "Senha das configurações:", pw)
        f.addRow("", _help("Deixe em branco para não pedir senha."))
        si = QCheckBox("Salvar imagem de cada inspeção")
        si.setChecked(bool(s["save_images"]))
        self._add(f, "system", "save_images", "", si)
        out = QLineEdit(str(s["output_dir"]))
        btn = QPushButton("Pasta...")
        btn.clicked.connect(lambda: self._browse_dir(out))
        row = QHBoxLayout()
        row.addWidget(out, 1)
        row.addWidget(btn)
        self._w[("system", "output_dir")] = out
        f.addRow("Pasta de resultados:", row)
        rr = QCheckBox("Peça REPROVADA no torno: após remoção, aguardar nova peça do torno")
        rr.setChecked(bool(s["restart_after_torno_reject"]))
        self._add(f, "system", "restart_after_torno_reject", "", rr)
        f.addRow("", _help("Se desmarcado, o fluxo segue para a etapa da fresadora mesmo "
                           "quando a peça foi reprovada no torno."))
        return w

    # ------------------------------------------------------------ câmeras
    def _on_scan(self):
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText("Procurando...")
        self.setCursor(QCursor(Qt.WaitCursor))
        self.repaint()
        self.scan_cameras_requested.emit()

    def set_camera_list(self, cams: list) -> None:
        """Chamado pelo Controller com o resultado da busca."""
        self.unsetCursor()
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("Procurar câmeras")
        self.cmb_cams.clear()
        if not cams:
            self.cmb_cams.addItem("Nenhuma câmera encontrada", None)
            return
        self.cmb_cams.addItem(f"{len(cams)} câmera(s) — selecione...", None)
        for c in cams:
            res = f"{c['width']}x{c['height']}" if c["ok"] else "não abriu"
            self.cmb_cams.addItem(f"[{c['index']}] {c['name']}  ({res})", c)
        # pré-seleciona a que corresponde ao nome configurado
        part = self._name_edit.text().strip().lower()
        for i in range(1, self.cmb_cams.count()):
            if part and part in self.cmb_cams.itemData(i)["name"].lower():
                self.cmb_cams.setCurrentIndex(i)
                break
        self.cmb_cams.showPopup()

    def _on_camera_chosen(self, i: int):
        c = self.cmb_cams.itemData(i)
        if not c:
            return
        self._src_edit.setText(str(c["index"]))
        generic = c["name"].startswith("Câmera ")
        self._name_edit.setText("" if generic else c["name"])

    # ------------------------------------------------------------ helpers
    def _add(self, form, section, key, label, widget):
        self._w[(section, key)] = widget
        form.addRow(label, widget)

    def _browse(self, line: QLineEdit):
        path, _ = QFileDialog.getOpenFileName(self, "Escolher imagem/vídeo de teste", "",
                                              "Imagens/vídeos (*.png *.jpg *.jpeg *.bmp *.avi *.mp4)")
        if path:
            line.setText(path)

    def _browse_dir(self, line: QLineEdit):
        path = QFileDialog.getExistingDirectory(self, "Pasta de resultados")
        if path:
            line.setText(path)

    @staticmethod
    def _value(w):
        if isinstance(w, QCheckBox):
            return w.isChecked()
        if isinstance(w, QComboBox):
            return w.currentText()
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            return w.value()
        if isinstance(w, QLineEdit):
            return w.text().strip()
        return None

    def get_config(self) -> dict:
        cfg = copy.deepcopy(self.cfg)
        for (section, key), w in self._w.items():
            cfg[section][key] = self._value(w)
        cfg.setdefault("approval", {})
        cfg["approval"]["use_percent"] = self.chk_pct.isChecked()
        cfg["approval"]["min_similarity_pct"] = self.spin_pct.value()
        cfg["approval"]["use_tolerance"] = {st: chk.isChecked() for st, chk in self._use_tol.items()}
        for key, chk, sp in self._reg_rows:
            if key in DATA_ITEMS:
                cfg["modbus"].setdefault("register_map", {})[key] = {
                    "address": sp.value(), "enabled": chk.isChecked()}
            else:
                cfg["modbus"][key] = sp.value()
        for stage, (t, keys) in self._tol_tables.items():
            for r, key in enumerate(keys):
                chk = t.cellWidget(r, 0).findChild(QCheckBox)
                cfg["tolerances"][stage][key] = {
                    "enabled": chk.isChecked(),
                    "nominal": t.cellWidget(r, 2).value(),
                    "tol_inf": t.cellWidget(r, 3).value(),
                    "tol_sup": t.cellWidget(r, 4).value(),
                }
        return cfg
