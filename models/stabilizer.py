"""
Model: estabilizador das medidas mostradas no VÍDEO AO VIVO.

Problema: cada quadro da webcam dá uma medida um pouco diferente (ruído do
sensor, exposição automática, cintilação de 60 Hz, vibração). Mostrando quadro
a quadro, os números "dançam" na tela.

Solução em duas etapas:
 1. MEDIANA MÓVEL: o valor mostrado é a mediana das últimas ``window`` análises
    (não de um quadro isolado). A mediana ignora quadros ruins.
 2. ZONA MORTA (trava): o valor na tela só é atualizado quando a mediana se
    afasta mais que ``deadband_mm`` do valor exibido. Abaixo disso a variação é
    ruído e o número fica PARADO.

Se a peça for trocada (salto grande) ou sair da imagem, o estabilizador
reinicia imediatamente — não mistura medidas de peças diferentes.

Python puro (o cálculo da mediana dos quadros é do FlangeInspector).
"""
import copy
from collections import deque
from typing import Callable, Optional

# Medidas que não são comprimentos (tratamento próprio na zona morta)
COUNT_KEYS = {"quantidade_furos"}
ANGLE_KEYS = {"erro_passo_angular"}


class LiveStabilizer:
    def __init__(self, median_fn: Callable, window: int = 15, deadband_mm: float = 0.02,
                 reset_jump_mm: float = 0.2, deadband_deg: float = 0.2):
        self.median_fn = median_fn          # FlangeInspector.median_features
        self.window = max(1, int(window))
        self.deadband_mm = float(deadband_mm)
        self.reset_jump_mm = float(reset_jump_mm)
        self.deadband_deg = float(deadband_deg)
        self._buf = deque(maxlen=self.window)
        self._shown = None
        self._view = None
        self._pending = None      # 1º quadro de um possível salto (troca de peça)

    def configure(self, window: int, deadband_mm: float) -> None:
        self.window = max(1, int(window))
        self.deadband_mm = float(deadband_mm)
        self._buf = deque(self._buf, maxlen=self.window)

    def reset(self) -> None:
        self._buf.clear()
        self._shown = None
        self._pending = None

    @staticmethod
    def _numeric(feats) -> dict:
        return {k: v for k, v in feats.to_px_dict().items()
                if isinstance(v, (int, float)) and v is not None}

    def _differs(self, a: dict, b: dict, limit_px: float) -> bool:
        for k, va in a.items():
            vb = b.get(k)
            if vb is None:
                return True
            if k in COUNT_KEYS:
                if va != vb:
                    return True
            elif k in ANGLE_KEYS:
                if abs(va - vb) > self.deadband_deg:
                    return True
            elif abs(va - vb) > limit_px:
                return True
        return set(a) != set(b)

    # ---- trava INDIVIDUAL por medida --------------------------------------
    @staticmethod
    def _near(a, b, tol) -> bool:
        """Compara números, tuplas ou círculos (cx, cy, r) dentro de ``tol``."""
        if a is None or b is None:
            return a is b
        if hasattr(a, "r"):
            return abs(a.cx - b.cx) <= tol and abs(a.cy - b.cy) <= tol and abs(a.r - b.r) <= tol
        if isinstance(a, (tuple, list)):
            return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))
        return abs(a - b) <= tol

    def _hold(self, med, shown, tol_px: float):
        """
        Monta o que será exibido: cada medida da mediana só substitui a
        exibida se tiver variado mais que a zona morta. As demais ficam
        PARADAS — uma medida que mudou não "arrasta" as outras.
        """
        out = copy.copy(med)
        if getattr(med, "view", "") == "lateral":
            for attr in ("flange_w", "flange_h", "hub_w", "hub_h", "total_h", "misalignment",
                         "flange_rect", "hub_rect"):
                if self._near(getattr(med, attr), getattr(shown, attr), tol_px):
                    setattr(out, attr, getattr(shown, attr))
            return out
        # vista superior
        for attr in ("outer", "bore", "pcd", "hub_circle"):
            if self._near(getattr(med, attr), getattr(shown, attr), tol_px):
                setattr(out, attr, getattr(shown, attr))
        if self._near(med.hex_across_flats, shown.hex_across_flats, tol_px):
            for attr in ("hex_across_flats", "hex_rotation_deg", "hub_center", "hub_points"):
                setattr(out, attr, getattr(shown, attr))
        if self._near(med.pitch_error_deg, shown.pitch_error_deg, self.deadband_deg):
            out.pitch_error_deg = shown.pitch_error_deg
        if len(med.holes) == len(shown.holes) and all(
                self._near(h, g, tol_px) for h, g in zip(med.holes, shown.holes)):
            out.holes = shown.holes
        return out

    def update(self, feats, ppm: float):
        """Recebe a análise do quadro atual e devolve o que deve ser EXIBIDO."""
        view = getattr(feats, "view", "")
        if not feats.found:
            self.reset()                      # peça saiu: não segura valor antigo
            return feats
        if view != self._view:
            self.reset()
            self._view = view

        ppm_eff = ppm if ppm > 0 else 10.0    # sem calibração: só para a lógica interna

        # Peça trocada / movida: salto > reset_jump_mm confirmado em 2 quadros
        # seguidos -> reinicia já com eles (um quadro ruim isolado é ignorado).
        jump = self.reset_jump_mm * ppm_eff
        cur = self._numeric(feats)
        if self._buf and self._differs(cur, self._numeric(self._buf[-1]), jump):
            if self._pending is not None and not self._differs(cur, self._numeric(self._pending), jump):
                first = self._pending
                self.reset()
                self._buf.append(first)
            else:
                self._pending = feats         # aguarda confirmação no próximo quadro
                return self._shown if self._shown is not None else feats
        self._pending = None

        self._buf.append(feats)
        med = self.median_fn(list(self._buf))
        if self._shown is None or not self._shown.found:
            self._shown = med
        else:
            self._shown = self._hold(med, self._shown, self.deadband_mm * ppm_eff)
        return self._shown

    @property
    def filled(self) -> int:
        return len(self._buf)
