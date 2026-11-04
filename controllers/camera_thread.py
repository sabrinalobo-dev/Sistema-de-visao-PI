"""
Controller de aquisição de imagem (thread da câmera).

- Abre a Logitech C270 (ou outro índice) ou um ARQUIVO de imagem/vídeo
  (modo de teste sem câmera).
- Envia cada quadro para a View (vídeo ao vivo), opcionalmente com a
  sobreposição das medições.
- Quando o MainController pede uma análise (``request_analysis``), coleta os
  próximos N quadros, analisa cada um com o FlangeInspector (Model) e devolve
  a mediana das medidas pelo sinal ``analysis_ready``.

Todo o processamento pesado acontece AQUI (fora da thread da interface),
então a IHM nunca congela.
"""
import os
import sys
import threading
from collections import deque

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from models.config_model import STAGE_VIEW
from models.flange_inspector import FlangeInspector
from models.image_io import imread
from models.stabilizer import LiveStabilizer

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")

BACKENDS = {
    "auto": None,
    "dshow": cv2.CAP_DSHOW,
    "msmf": cv2.CAP_MSMF,
    "v4l2": cv2.CAP_V4L2,
}


def bgr_to_qimage(frame: np.ndarray) -> QImage:
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    return QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()


class CameraThread(QThread):
    frame_ready = Signal(QImage)                       # vídeo ao vivo
    analysis_ready = Signal(str, object, object)       # (tag, frame_bgr, FlangeFeatures)
    status_changed = Signal(bool, str)                 # (câmera ok, mensagem)

    def __init__(self, cam_cfg: dict, proc_cfg: dict):
        super().__init__()
        self.cam_cfg = dict(cam_cfg)
        self.inspector = FlangeInspector(proc_cfg)
        self.live_overlay = bool(proc_cfg.get("live_overlay", True))
        # Números do vídeo ao vivo: mediana móvel + zona morta (não "dançam")
        self.stabilizer = LiveStabilizer(FlangeInspector.median_features,
                                         int(proc_cfg.get("live_window", 15)),
                                         float(proc_cfg.get("live_deadband_mm", 0.02)))
        self._open_driver_dialog = False
        self.show_mask = False        # "Ver máscara": pinta de verde o que é peça
        self.backgrounds = {}         # {etapa: imagem do fundo vazio}
        self.ppm = {}                 # escala por etapa {"torno": px/mm, ...}
        self.live_stage = "torno"
        self._running = True
        self._lock = threading.Lock()
        self._requests = deque()      # fila de pedidos (tag, n_quadros, vista)
        self._last_frame = None
        self._last_overlay = None
        self._live_feats = None

    # ----------------------------------------------------- API thread-safe
    def request_analysis(self, tag: str, n_frames: int, view: str = "superior") -> None:
        with self._lock:
            self._requests.append((tag, max(1, int(n_frames)), view))

    def set_ppm(self, ppm_by_stage: dict) -> None:
        self.ppm = dict(ppm_by_stage)

    def set_live_stage(self, stage: str) -> None:
        if stage != self.live_stage:
            self.stabilizer.reset()
            self._live_feats = None
        self.live_stage = stage

    def set_backgrounds(self, backgrounds: dict) -> None:
        self.backgrounds = dict(backgrounds)

    @staticmethod
    def _stage_of(tag: str) -> str:
        """'auto:torno' / 'manual:fresa' / 'calib:torno' -> etapa."""
        return tag.split(":", 1)[1] if ":" in tag else ""

    def set_show_mask(self, on: bool) -> None:
        self.show_mask = bool(on)

    def _mask_preview(self, frame):
        """Pinta de verde o que o sistema considera PEÇA (ajuste de luz/fundo)."""
        blurred = self.inspector._prepare(frame)
        mask, _ = self.inspector._segment(frame, blurred, self.backgrounds.get(self.live_stage))
        tinted = frame.copy()
        sel = mask > 0
        tinted[sel] = (0.45 * frame[sel] + 0.55 * np.array([0, 255, 0])).astype(np.uint8)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(tinted, cnts, -1, (0, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(tinted, "MASCARA: verde = o que o sistema enxerga como peca", (12, frame.shape[0] - 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2, cv2.LINE_AA)
        return tinted

    def open_driver_settings(self) -> None:
        """Abre a janela de ajustes do DRIVER da câmera (DirectShow/Windows):
        exposição manual, anti-flicker 60 Hz, balanço de branco..."""
        self._open_driver_dialog = True

    def last_frame(self):
        with self._lock:
            return None if self._last_frame is None else self._last_frame.copy()

    def last_overlay(self):
        """Último quadro COM as medições desenhadas (o que está na tela)."""
        with self._lock:
            return None if self._last_overlay is None else self._last_overlay.copy()

    def stop(self) -> None:
        self._running = False
        self.wait(3000)

    # ----------------------------------------------------- abertura
    def _open_source(self):
        """Retorna (captura ou None, imagem estática ou None, descrição)."""
        src = str(self.cam_cfg.get("source", "0")).strip()
        if self.cam_cfg.get("missing_device"):
            return None, None, f"'{self.cam_cfg['missing_device']}' não encontrada"

        if not src.isdigit():                       # arquivo para testes
            if src.lower().endswith(IMAGE_EXT):
                img = imread(src)          # aceita caminho com acentos
                if img is None:
                    return None, None, f"Imagem não encontrada: {src}"
                return None, img, f"Imagem de teste: {os.path.basename(src)}"
            cap = cv2.VideoCapture(src)
            if cap.isOpened():
                return cap, None, f"Vídeo de teste: {os.path.basename(src)}"
            return None, None, f"Não foi possível abrir: {src}"

        index = int(src)
        backend = BACKENDS.get(self.cam_cfg.get("backend", "auto"))
        if backend is None and sys.platform.startswith("win"):
            backend = cv2.CAP_DSHOW      # DirectShow: abre a C270 mais rápido no Windows
        cap = cv2.VideoCapture(index, backend) if backend is not None else cv2.VideoCapture(index)
        if not cap.isOpened():
            return None, None, f"Câmera {index} não encontrada"
        self._apply_camera_settings(cap)
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.release()
            return None, None, f"Câmera {index} abriu mas não envia imagem"
        w, h = frame.shape[1], frame.shape[0]
        label = self.cam_cfg.get("device_label") or f"Câmera {index}"
        return cap, None, f"{label} [índice {index}, {w}x{h}]"

    def _apply_camera_settings(self, cap) -> None:
        c = self.cam_cfg
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(c.get("width", 1280)))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(c.get("height", 720)))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        # Exposição: em DirectShow 0.75 = automática, 0.25 = manual
        if c.get("auto_exposure", True):
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)
        else:
            cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
            cap.set(cv2.CAP_PROP_EXPOSURE, float(c.get("exposure", -6)))
        cap.set(cv2.CAP_PROP_BRIGHTNESS, float(c.get("brightness", 128)))
        cap.set(cv2.CAP_PROP_CONTRAST, float(c.get("contrast", 32)))
        cap.set(cv2.CAP_PROP_GAIN, float(c.get("gain", 0)))

    # ----------------------------------------------------- laço
    def run(self) -> None:
        cap, still, desc = self._open_source()
        if cap is None and still is None:
            self.status_changed.emit(False, desc)
            # Mantém a thread viva para responder pedidos de análise com erro
            while self._running:
                self._serve_request_without_camera(desc)
                self.msleep(100)
            return
        self.status_changed.emit(True, desc)

        collected, current_req = [], None
        frame_count, fails = 0, 0
        while self._running:
            if still is not None:
                frame = still.copy()
                self.msleep(66)          # ~15 fps simulados
            else:
                ok, frame = cap.read()
                if not ok or frame is None:
                    fails += 1
                    if fails == 30:
                        self.status_changed.emit(False, "Câmera parou de enviar imagens")
                    if still is None and not str(self.cam_cfg.get("source")).isdigit():
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)   # vídeo de teste em loop
                    self.msleep(30)
                    continue
                if fails >= 30:
                    self.status_changed.emit(True, desc)
                fails = 0

            if self._open_driver_dialog:
                self._open_driver_dialog = False
                if cap is not None and not cap.set(cv2.CAP_PROP_SETTINGS, 1):
                    self.status_changed.emit(True, desc + " — ajustes do driver indisponíveis "
                                             "(use o backend 'dshow' no Windows)")
            with self._lock:
                self._last_frame = frame
                if current_req is None and self._requests:
                    current_req = self._requests.popleft()
                    collected = []

            # --- pedido de análise (inspeção / calibração)
            if current_req is not None:
                tag, n, view = current_req
                bg = self.backgrounds.get(self._stage_of(tag))
                collected.append(self.inspector.analyze(frame, view, bg))
                if len(collected) >= n:
                    feats = FlangeInspector.median_features(collected)
                    self.analysis_ready.emit(tag, frame.copy(), feats)
                    current_req, collected = None, []

            # --- vídeo ao vivo: analisa a cada 2 quadros, mas DESENHA em todos
            # (com a última análise) — a imagem não pisca.
            frame_count += 1
            base = self._mask_preview(frame) if self.show_mask else frame
            show = base
            if self.live_overlay:
                st = self.live_stage
                ppm = self.ppm.get(st, 0.0)
                if current_req is None and frame_count % 2 == 0:
                    feats = self.inspector.analyze(frame, STAGE_VIEW.get(st, "superior"),
                                                   self.backgrounds.get(st))
                    self._live_feats = self.stabilizer.update(feats, ppm)
                if self._live_feats is not None:
                    show = FlangeInspector.draw_overlay(base, self._live_feats, st, ppm)
                with self._lock:
                    self._last_overlay = show
            self.frame_ready.emit(bgr_to_qimage(show))

        if cap is not None:
            cap.release()

    def _serve_request_without_camera(self, desc: str) -> None:
        from models.flange_inspector import FlangeFeatures
        from models.side_inspector import SideFeatures
        with self._lock:
            req = self._requests.popleft() if self._requests else None
        if req is not None:
            blank = np.zeros((480, 640, 3), np.uint8)
            cls = SideFeatures if req[2] == "lateral" else FlangeFeatures
            self.analysis_ready.emit(req[0], blank, cls(message=f"Sem câmera: {desc}"))
