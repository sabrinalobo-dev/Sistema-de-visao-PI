"""
View: diálogo de configurações (abas Câmera, Processamento, Modbus,
Tolerâncias e Sistema).

Recebe uma CÓPIA do dicionário de configuração e devolve a versão editada
em ``get_config()``. Quem grava e aplica é o Controller.
"""
import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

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

        tabs = QTabWidget()
        tabs.addTab(self._tab_camera(), "Câmera")
        tabs.addTab(self._tab_processing(), "Processamento")
        tabs.addTab(self._tab_modbus(), "Modbus")
        tabs.addTab(self._tab_tolerances(), "Tolerâncias")
        tabs.addTab(self._tab_system(), "Sistema")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Salvar e aplicar")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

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
        f.addRow("Fonte (índice ou arquivo):", row)
        f.addRow("", _help("Use 0, 1, 2... para a webcam (C270). Para testar sem câmera, "
                           "informe o caminho de uma imagem (.png/.jpg) ou vídeo."))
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
        f.addRow("", _help("Para medição, prefira EXPOSIÇÃO MANUAL: a exposição automática "
                           "muda o brilho entre quadros e desloca levemente as bordas."))
        return w

    def _tab_processing(self):
        p = self.cfg["processing"]
        w = QWidget()
        f = QFormLayout(w)
        self._add(f, "processing", "frames_per_inspection", "Quadros por inspeção (mediana):",
                  _spin(p["frames_per_inspection"], 1, 50))
        self._add(f, "processing", "blur_kernel", "Filtro Gaussiano (ímpar):", _spin(p["blur_kernel"], 1, 15, 2))
        self._add(f, "processing", "threshold_mode", "Limiarização:", _combo(["otsu", "fixo"], p["threshold_mode"]))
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
            "servidor: o PC é o ESCRAVO; o CLP do robô (mestre) escreve/lê as coils no PC.\n"
            "cliente: o PC é o MESTRE; lê/escreve as coils no CLP (informe o IP do CLP)."))
        self._add(top, "modbus", "host", "IP (escuta / CLP):", QLineEdit(str(m["host"])))
        self._add(top, "modbus", "port", "Porta TCP:", _spin(m["port"], 1, 65535))
        self._add(top, "modbus", "unit_id", "Unit ID (cliente):", _spin(m["unit_id"], 0, 255))
        self._add(top, "modbus", "poll_ms", "Ciclo de varredura (ms):", _spin(m["poll_ms"], 20, 5000, 10))
        self._add(top, "modbus", "timeout_s", "Timeout (s):", _dspin(m["timeout_s"], 0.1, 30, 0.1, 1))
        ac = QCheckBox("Servidor: zerar a coil de comando após ler (CLP envia pulso)")
        ac.setChecked(bool(m["auto_clear_inputs"]))
        self._add(top, "modbus", "auto_clear_inputs", "", ac)
        wr = QCheckBox("Escrever estado e medições em holding registers (x100)")
        wr.setChecked(bool(m["write_registers"]))
        self._add(top, "modbus", "write_registers", "", wr)
        self._add(top, "modbus", "registers_base", "Endereço base dos registers:",
                  _spin(m["registers_base"], 0, 65000))
        v.addLayout(top)

        addr = QGroupBox("Endereços das coils (base 0)")
        g = QGridLayout(addr)
        g.addWidget(QLabel("Entradas (CLP → PC)"), 0, 0, 1, 2)
        g.addWidget(QLabel("Saídas (PC → CLP)"), 0, 2, 1, 2)
        for i, (name, a) in enumerate(m["inputs"].items(), start=1):
            g.addWidget(QLabel(name), i, 0)
            sp = _spin(a, 0, 65535)
            self._w[("modbus.inputs", name)] = sp
            g.addWidget(sp, i, 1)
        for i, (name, a) in enumerate(m["outputs"].items(), start=1):
            g.addWidget(QLabel(name), i, 2)
            sp = _spin(a, 0, 65535)
            self._w[("modbus.outputs", name)] = sp
            g.addWidget(sp, i, 3)
        v.addWidget(addr)
        v.addStretch(1)
        return w

    def _tab_tolerances(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_help("Limites = Nominal + Tol. inferior  até  Nominal + Tol. superior. "
                          "Desmarque 'Ativo' para não avaliar a característica."))
        inner = QTabWidget()
        for stage, title in self.stages.items():
            tols = self.cfg["tolerances"][stage]
            keys = list(tols.keys())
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
                item = QTableWidgetItem(f"{label} [{unit}]")
                item.setFlags(Qt.ItemIsEnabled)
                t.setItem(r, 1, item)
                t.setCellWidget(r, 2, _dspin(tol["nominal"], -1000, 1000, 0.01, 3))
                t.setCellWidget(r, 3, _dspin(tol["tol_inf"], -100, 100, 0.01, 3))
                t.setCellWidget(r, 4, _dspin(tol["tol_sup"], -100, 100, 0.01, 3))
                t.setRowHeight(r, 34)
                chk.setObjectName(f"chk_{stage}_{key}")
            self._tol_tables[stage] = (t, keys)
            inner.addTab(t, title)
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
            if section == "modbus.inputs":
                cfg["modbus"]["inputs"][key] = int(self._value(w))
            elif section == "modbus.outputs":
                cfg["modbus"]["outputs"][key] = int(self._value(w))
            else:
                cfg[section][key] = self._value(w)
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
