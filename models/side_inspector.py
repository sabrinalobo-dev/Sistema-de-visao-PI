"""
Model de visão — VISTA LATERAL (inspeção após o torno).

De lado, a silhueta da flange é formada por DOIS RETÂNGULOS grudados:

        ┌──────┐            <- cubo   (estreito e alto)
        │      │
  ┌─────┴──────┴─────┐      <- ombro (degrau flange/cubo)
  │                  │      <- flange (largo e baixo)
  └──────────────────┘

Medidas (em PIXELS — a conversão para mm é feita no MeasurementModel):
  largura_flange (= Ø externo), altura_flange (espessura), largura_cubo
  (= Ø do cubo), altura_cubo, altura_total e desalinhamento_cubo
  (distância horizontal entre o centro do cubo e o centro da flange).

Algoritmo:
 1. Silhueta (Otsu, polaridade automática) e maior contorno.
 2. ENDIREITAMENTO: o ângulo da peça é estimado pelas bordas laterais da
    flange; se ela estiver inclinada, a imagem é girada para ficar alinhada.
 3. Para cada linha da imagem mede-se a largura da silhueta. Linhas com
    largura >= 90% da maior largura pertencem à FLANGE; as demais, ao CUBO.
    Isso funciona com a flange embaixo OU em cima.
 4. Refinamento SUB-PIXEL de todas as bordas (pico do gradiente com
    interpolação parabólica) — larguras por linha, alturas por coluna.
 5. Mediana dos valores (robusto contra rebarbas e reflexos).
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np


@dataclass
class SideFeatures:
    """Resultado bruto (em pixels) da análise lateral de UM quadro."""
    found: bool = False
    message: str = ""
    view: str = "lateral"
    angle_deg: float = 0.0              # rotação aplicada para endireitar
    center: Tuple[float, float] = (0.0, 0.0)
    hub_on_top: bool = True
    # Retângulos (no sistema da imagem ENDIREITADA): x_esq, x_dir, y_sup, y_inf
    flange_rect: Optional[Tuple[float, float, float, float]] = None
    hub_rect: Optional[Tuple[float, float, float, float]] = None
    flange_w: Optional[float] = None
    flange_h: Optional[float] = None
    hub_w: Optional[float] = None
    hub_h: Optional[float] = None
    total_h: Optional[float] = None
    misalignment: Optional[float] = None

    def to_px_dict(self) -> dict:
        return {
            "largura_flange": self.flange_w,
            "altura_flange": self.flange_h,
            "largura_cubo": self.hub_w,
            "altura_cubo": self.hub_h,
            "altura_total": self.total_h,
            "desalinhamento_cubo": self.misalignment,
        }


# ---------------------------------------------------------------------------
# Auxiliares
# ---------------------------------------------------------------------------
def _subpixel_edge(profile: np.ndarray, start: int) -> Optional[float]:
    """
    Posição sub-pixel da borda (pico do |gradiente|) em um perfil 1D.
    ``start`` é a coordenada do primeiro elemento do perfil na imagem.
    """
    if profile.size < 4:
        return None
    g = np.abs(np.diff(profile.astype(np.float32)))
    i = int(np.argmax(g))
    if g[i] < 5.0 or i == 0 or i == g.size - 1:
        return None
    y0, y1, y2 = g[i - 1], g[i], g[i + 1]
    den = y0 - 2 * y1 + y2
    off = 0.5 * (y0 - y2) / den if abs(den) > 1e-9 else 0.0
    # diff[i] fica entre os pixels i e i+1  ->  +0.5
    return start + i + 0.5 + off


def _longest_run(mask_1d: np.ndarray) -> Tuple[int, int]:
    """Maior sequência contínua de True: retorna (início, fim inclusive)."""
    best, cur_start, best_rng = 0, None, (-1, -1)
    for i, v in enumerate(list(mask_1d) + [False]):
        if v and cur_start is None:
            cur_start = i
        elif not v and cur_start is not None:
            if i - cur_start > best:
                best, best_rng = i - cur_start, (cur_start, i - 1)
            cur_start = None
    return best_rng


def _rotate(img: np.ndarray, center, angle_deg: float, interp=cv2.INTER_LINEAR) -> np.ndarray:
    m = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    return cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), flags=interp,
                          borderMode=cv2.BORDER_REPLICATE)


def draw_not_calibrated(img: np.ndarray) -> np.ndarray:
    """Faixa de aviso no topo da imagem quando a etapa não está calibrada."""
    h, w = img.shape[:2]
    band = max(36, h // 14)
    overlay = img.copy()
    cv2.rectangle(overlay, (0, 0), (w, band), (0, 0, 180), -1)
    img = cv2.addWeighted(overlay, 0.85, img, 0.15, 0)
    msg = "ETAPA NAO CALIBRADA - clique em 'Calibracao' para medir em mm"
    scale = max(0.5, min(1.0, w / 1400))
    (tw, th), _ = cv2.getTextSize(msg, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
    cv2.putText(img, msg, ((w - tw) // 2, (band + th) // 2), cv2.FONT_HERSHEY_SIMPLEX,
                scale, (255, 255, 255), 2, cv2.LINE_AA)
    return img


# ---------------------------------------------------------------------------
# Inspetor lateral
# ---------------------------------------------------------------------------
class SideInspector:
    W = 5            # meia-janela (px) para o refinamento de bordas
    FLANGE_RATIO = 0.90

    def __init__(self, params: dict, binarize):
        self.params = params
        self._binarize = binarize   # reutiliza a binarização do FlangeInspector

    def _largest_contour(self, mask):
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not cnts:
            return None
        return max(cnts, key=cv2.contourArea)

    def _estimate_angle(self, mask: np.ndarray) -> float:
        """Inclinação (graus) pelas bordas esquerda/direita das linhas da flange."""
        ys, xs = np.nonzero(mask)
        if xs.size == 0:
            return 0.0
        y0, y1 = ys.min(), ys.max()
        rows = np.arange(y0, y1 + 1)
        left = np.full(rows.size, np.nan)
        right = np.full(rows.size, np.nan)
        for k, y in enumerate(rows):
            r = np.flatnonzero(mask[y])
            if r.size:
                left[k], right[k] = r[0], r[-1]
        width = right - left
        wmax = np.nanpercentile(width, 95)
        is_fl = width >= self.FLANGE_RATIO * wmax
        is_hub = (~is_fl) & (width > 2)
        # As 4 bordas verticais (2 da flange + 2 do cubo) são paralelas:
        # a inclinação é a média ponderada das inclinações de todas elas.
        slopes, weights = [], []
        for sel in (is_fl, is_hub):
            a, b = _longest_run(sel)
            if b - a < 6:
                continue
            m = max(1, (b - a) // 5)          # foge dos cantos/chanfros
            yy = rows[a + m:b - m + 1]
            if yy.size < 3:
                continue
            for edge in (left, right):
                slopes.append(np.polyfit(yy, edge[a + m:b - m + 1], 1)[0])
                weights.append(yy.size)
        if not slopes:
            return 0.0
        # dx/dy das bordas verticais -> ângulo da peça
        return float(np.degrees(np.arctan(np.average(slopes, weights=weights))))

    def analyze(self, gray_blur: np.ndarray) -> SideFeatures:
        p = self.params
        f = SideFeatures()
        H, W = gray_blur.shape[:2]

        mask = self._binarize(gray_blur)
        cnt = self._largest_contour(mask)
        if cnt is None or cv2.contourArea(cnt) < float(p.get("min_part_area_px", 20000)) * 0.25:
            f.message = "Peça ausente ou muito pequena"
            return f
        x, y, w, h = cv2.boundingRect(cnt)
        if x <= 1 or y <= 1 or x + w >= W - 2 or y + h >= H - 2:
            f.message = "Peça fora do campo de visão (tocando a borda)"
            return f
        solid = np.zeros_like(mask)
        cv2.drawContours(solid, [cnt], -1, 255, -1)

        # ---- 2. endireitamento
        M = cv2.moments(cnt)
        center = (M["m10"] / M["m00"], M["m01"] / M["m00"])
        angle = self._estimate_angle(solid)
        if abs(angle) > 0.05:
            # rotação positiva no OpenCV = anti-horária; a borda inclinada
            # dx/dy = tan(a) é corrigida girando por -a (no sistema y p/ baixo)
            gray_blur = _rotate(gray_blur, center, -angle)
            solid = _rotate(solid, center, -angle, cv2.INTER_NEAREST)
        f.angle_deg, f.center = angle, center
        g = gray_blur.astype(np.float32)

        # ---- 3. largura por linha -> flange x cubo
        ys = np.flatnonzero(solid.any(axis=1))
        y_top, y_bot = int(ys.min()), int(ys.max())
        rows = np.arange(y_top, y_bot + 1)
        left = np.zeros(rows.size)
        right = np.zeros(rows.size)
        for k, yy in enumerate(rows):
            r = np.flatnonzero(solid[yy])
            if r.size:
                left[k], right[k] = r[0], r[-1]
        width = right - left + 1
        wmax = np.percentile(width, 95)
        is_flange = width >= self.FLANGE_RATIO * wmax
        fa, fb = _longest_run(is_flange)
        is_hub = (~is_flange) & (width > 2)
        if fb - fa < 3:
            f.message = "Flange não identificada na vista lateral"
            return f
        # cubo: maior sequência de linhas estreitas adjacente à flange
        above = is_hub.copy()
        above[fa:] = False
        below = is_hub.copy()
        below[:fb + 1] = False
        ra, rb = _longest_run(above)
        rc, rd = _longest_run(below)
        if (rb - ra) >= (rd - rc):
            ha, hb, f.hub_on_top = ra, rb, True
        else:
            ha, hb, f.hub_on_top = rc, rd, False
        if ha < 0 or hb - ha < 3:
            f.message = "Não foi possível separar os 2 retângulos (cubo não encontrado)"
            return f

        # ---- 4a. larguras sub-pixel (linhas centrais de cada retângulo)
        def widths(a, b):
            m = max(1, (b - a) // 5)
            xl, xr = [], []
            for k in range(a + m, b - m + 1):
                yy = rows[k]
                l0, r0 = int(left[k]), int(right[k])
                el = _subpixel_edge(g[yy, max(0, l0 - self.W):l0 + self.W], max(0, l0 - self.W))
                er = _subpixel_edge(g[yy, r0 - self.W + 1:r0 + self.W + 1], r0 - self.W + 1)
                if el is not None and er is not None:
                    xl.append(el)
                    xr.append(er)
            if len(xl) < 2:
                return None
            xl, xr = np.array(xl), np.array(xr)
            return float(np.median(xr - xl)), float(np.median(xl)), float(np.median(xr))

        wf, wh = widths(fa, fb), widths(ha, hb)
        if wf is None or wh is None:
            f.message = "Bordas laterais sem contraste suficiente"
            return f
        f.flange_w, fxl, fxr = wf
        f.hub_w, hxl, hxr = wh
        f.misalignment = abs((hxl + hxr) / 2 - (fxl + fxr) / 2)

        # ---- 4b. alturas sub-pixel (por coluna)
        y_f_far = rows[fa] if not f.hub_on_top else rows[fb]      # face livre da flange
        y_shoulder = rows[fb] if not f.hub_on_top else rows[fa]   # ombro flange/cubo
        y_h_far = rows[ha] if f.hub_on_top else rows[hb]          # topo livre do cubo

        def vertical_edges(cols, y_approx):
            out = []
            for c in cols:
                c = int(round(c))
                a0 = max(0, int(y_approx) - self.W)
                e = _subpixel_edge(g[a0:int(y_approx) + self.W + 1, c], a0)
                if e is not None:
                    out.append(e)
            return np.array(out)

        # colunas só-flange (entre a borda da flange e a do cubo, dos 2 lados)
        gap_l = np.linspace(fxl + 0.15 * (hxl - fxl), hxl - 0.15 * (hxl - fxl), 12)
        gap_r = np.linspace(hxr + 0.15 * (fxr - hxr), fxr - 0.15 * (fxr - hxr), 12)
        only_flange = np.concatenate([gap_l, gap_r])
        hub_cols = np.linspace(hxl + 0.2 * (hxr - hxl), hxr - 0.2 * (hxr - hxl), 16)
        all_cols = np.linspace(fxl + 0.2 * (fxr - fxl), fxr - 0.2 * (fxr - fxl), 24)

        e_far = vertical_edges(all_cols, y_f_far)
        e_sh = vertical_edges(only_flange, y_shoulder)
        e_hub = vertical_edges(hub_cols, y_h_far)
        if min(e_far.size, e_sh.size, e_hub.size) < 3:
            f.message = "Bordas horizontais sem contraste suficiente"
            return f
        yf, ys_, yh = float(np.median(e_far)), float(np.median(e_sh)), float(np.median(e_hub))
        f.flange_h = abs(yf - ys_)
        f.hub_h = abs(yh - ys_)
        f.total_h = abs(yh - yf)

        top_f, bot_f = sorted([yf, ys_])
        top_h, bot_h = sorted([yh, ys_])
        f.flange_rect = (fxl, fxr, top_f, bot_f)
        f.hub_rect = (hxl, hxr, top_h, bot_h)
        f.found, f.message = True, "OK"
        return f

    # ---------------------------------------------------------------- mediana
    @staticmethod
    def median(list_feats: List[SideFeatures]) -> SideFeatures:
        good = [f for f in list_feats if f.found]
        if not good:
            return list_feats[-1] if list_feats else SideFeatures(message="Sem quadros")
        base = good[-1]
        out = SideFeatures(found=True, message="OK", angle_deg=base.angle_deg,
                           center=base.center, hub_on_top=base.hub_on_top)
        for attr in ("flange_w", "flange_h", "hub_w", "hub_h", "total_h", "misalignment"):
            setattr(out, attr, float(np.median([getattr(f, attr) for f in good])))
        out.flange_rect = tuple(np.median([f.flange_rect for f in good], axis=0))
        out.hub_rect = tuple(np.median([f.hub_rect for f in good], axis=0))
        return out

    # ---------------------------------------------------------------- desenho
    @staticmethod
    def draw(frame_bgr: np.ndarray, f: SideFeatures, ppm: float = 0.0,
             char_results: Optional[list] = None) -> np.ndarray:
        img = frame_bgr.copy()
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        GREEN, RED, CYAN, YELLOW = (0, 200, 0), (0, 0, 255), (255, 200, 0), (0, 220, 255)
        if not f.found:
            cv2.putText(img, f.message or "Peca nao detectada", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, RED, 2, cv2.LINE_AA)
            return img
        if abs(f.angle_deg) > 0.05:      # desenha sobre a imagem endireitada
            img = _rotate(img, f.center, -f.angle_deg)

        status = {c.key: c.ok for c in (char_results or []) if c.enabled}

        def col(key):
            return (GREEN if status[key] else RED) if key in status else CYAN

        def fmt(px):
            # Sem calibração não existe medida em mm: nunca mostra pixels
            return f"{px / ppm:.2f} mm" if ppm > 0 else "--- mm"

        S = 16

        def rect(r, color):
            x0, x1, y0, y1 = r
            cv2.rectangle(img, (int(x0 * S), int(y0 * S)), (int(x1 * S), int(y1 * S)),
                          color, 2, cv2.LINE_AA, shift=4)

        def text(t, x, y, color, scale=0.75):
            # texto colorido sobre caixa escura: legível com fundo claro (backlight)
            (tw, th), base = cv2.getTextSize(t, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
            x, y = int(np.clip(x, 2, img.shape[1] - tw - 4)), int(np.clip(y, th + 4, img.shape[0] - 4))
            cv2.rectangle(img, (x - 3, y - th - 4), (x + tw + 3, y + base + 1), (25, 25, 25), -1)
            cv2.putText(img, t, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, 2, cv2.LINE_AA)

        fx0, fx1, fy0, fy1 = f.flange_rect
        hx0, hx1, hy0, hy1 = f.hub_rect
        rect(f.flange_rect, col("largura_flange"))
        rect(f.hub_rect, col("largura_cubo"))

        # cotas
        text(f"Larg. flange {fmt(f.flange_w)}", fx0, (fy1 + 30) if f.hub_on_top else (fy0 - 12),
             col("largura_flange"))
        text(f"Larg. cubo {fmt(f.hub_w)}", hx0, (hy0 - 12) if f.hub_on_top else (hy1 + 30),
             col("largura_cubo"))
        text(f"Alt. flange {fmt(f.flange_h)}", fx1 + 8, (fy0 + fy1) / 2 + 5, col("altura_flange"))
        text(f"Alt. cubo {fmt(f.hub_h)}", hx1 + 8, (hy0 + hy1) / 2 + 5, col("altura_cubo"))
        text(f"Alt. total {fmt(f.total_h)}", fx1 + 8,
             (min(fy0, hy0) - 14) if f.hub_on_top else (max(fy1, hy1) + 30), col("altura_total"))
        # eixos de simetria (desalinhamento)
        cf, ch = (fx0 + fx1) / 2, (hx0 + hx1) / 2
        y_min, y_max = min(fy0, hy0), max(fy1, hy1)
        cv2.line(img, (int(cf), int(y_min) - 15), (int(cf), int(y_max) + 15), YELLOW, 1, cv2.LINE_AA)
        cv2.line(img, (int(ch), int(y_min) - 15), (int(ch), int(y_max) + 15), col("desalinhamento_cubo"),
                 1, cv2.LINE_AA)
        text(f"Desalinh. {fmt(f.misalignment)}", cf + 6, y_max + 64 if f.hub_on_top else y_min - 44,
             col("desalinhamento_cubo"))
        if abs(f.angle_deg) > 0.05:
            text(f"(imagem endireitada {f.angle_deg:+.2f} graus)", 12, img.shape[0] - 12, YELLOW, 0.6)
        return img
