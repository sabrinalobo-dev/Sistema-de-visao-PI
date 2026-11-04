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
  (distância entre o eixo do cubo e o eixo da flange).

A peça pode estar em QUALQUER orientação na imagem (em pé, deitada, girada).

Algoritmo:
 1. Silhueta (segmentação do FlangeInspector) e maior contorno que não toca
    a borda.
 2. ORIENTAÇÃO: o retângulo mínimo da silhueta dá o eixo aproximado. As duas
    orientações possíveis são testadas e escolhe-se aquela em que a parte
    estreita (cubo) fica de UM lado só da parte larga (flange). Depois, ajuste
    fino do ângulo pelas 4 bordas paralelas ao eixo.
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
    angle_deg: float = 0.0              # rotação total aplicada para alinhar o eixo
    center: Tuple[float, float] = (0.0, 0.0)
    m_inv: Optional[np.ndarray] = None  # 2x3: coords. alinhadas -> imagem original
    score: float = 1e9                  # qualidade da orientação (menor = melhor)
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
    end_y: Optional[float] = None       # extremidade da peça do lado do cubo (coords. alinhadas)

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

    def _pick(self, mask):
        """Maior contorno que NÃO toca a borda da imagem."""
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        H, W = mask.shape[:2]
        min_area = float(self.params.get("min_part_area_px", 20000)) * 0.25
        best, best_area, touching = None, 0.0, False
        for c in cnts:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            x, y, w, h = cv2.boundingRect(c)
            if x <= 1 or y <= 1 or x + w >= W - 2 or y + h >= H - 2:
                touching = True
                continue
            if area > best_area:
                best, best_area = c, area
        if best is not None:
            return best, "OK"
        return None, ("Peça fora do campo de visão (tocando a borda)" if touching
                      else "Peça ausente ou muito pequena")

    def _estimate_angle(self, mask: np.ndarray) -> float:
        """Inclinação residual (graus) pelas bordas paralelas ao eixo vertical."""
        ys = np.flatnonzero(mask.any(axis=1))
        if ys.size == 0:
            return 0.0
        rows = np.arange(ys.min(), ys.max() + 1)
        left = np.full(rows.size, np.nan)
        right = np.full(rows.size, np.nan)
        for k, y in enumerate(rows):
            r = np.flatnonzero(mask[y])
            if r.size:
                left[k], right[k] = r[0], r[-1]
        width = right - left
        # Divide o perfil em TRECHOS de largura constante (cada degrau da peça)
        # e ajusta a inclinação das bordas de cada trecho separadamente: um
        # salto de largura entre degraus não "entorta" a reta.
        slopes, weights = [], []
        start = 0
        valid = ~np.isnan(width)
        for k in range(1, rows.size + 1):
            end_run = (k == rows.size or not valid[k] or not valid[start] or
                       abs(width[k] - width[start]) > max(0.04 * width[start], 3.0))
            if not end_run:
                continue
            a, b = start, k - 1
            start = k
            if b - a < 10:
                continue
            m = max(1, (b - a) // 5)          # foge dos cantos/chanfros
            yy = rows[a + m:b - m + 1]
            if yy.size < 5:
                continue
            for edge in (left, right):
                slopes.append(np.polyfit(yy, edge[a + m:b - m + 1], 1)[0])
                weights.append(yy.size)
        if not slopes:
            return 0.0
        return float(np.degrees(np.arctan(np.average(slopes, weights=weights))))

    def analyze(self, mask: np.ndarray, contrast: np.ndarray) -> SideFeatures:
        cnt, msg = self._pick(mask)
        if cnt is None:
            return SideFeatures(message=msg)
        solid = np.zeros_like(mask)
        cv2.drawContours(solid, [cnt], -1, 255, -1)
        (cx, cy), _, rect_ang = cv2.minAreaRect(cnt)
        center = (float(cx), float(cy))

        # Testa as 2 orientações do eixo (cada lado do retângulo mínimo)
        results = [self._measure_oriented(solid, contrast, center, base)
                   for base in (rect_ang, rect_ang + 90.0)]
        ok = [f for f in results if f.found]
        if ok:
            return min(ok, key=lambda f: f.score)
        # nenhuma orientação válida: devolve a mensagem mais informativa
        bad = [f for f in results if f.score < 1e8] or results
        return min(bad, key=lambda f: f.score)

    def _measure_oriented(self, solid, contrast, center, base_angle) -> SideFeatures:
        """Gira a imagem para o eixo candidato ficar VERTICAL e mede."""
        f = SideFeatures()
        H, W = solid.shape[:2]
        m0 = cv2.getRotationMatrix2D(center, base_angle, 1.0)
        rot = cv2.warpAffine(solid, m0, (W, H), flags=cv2.INTER_NEAREST)
        fine = self._estimate_angle(rot)
        total = base_angle - fine
        M = cv2.getRotationMatrix2D(center, total, 1.0)
        solid_r = cv2.warpAffine(solid, M, (W, H), flags=cv2.INTER_NEAREST)
        g = cv2.warpAffine(contrast.astype(np.float32), M, (W, H), flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_REPLICATE)
        f.angle_deg, f.center = float(((total + 90) % 180) - 90), center
        f.m_inv = cv2.invertAffineTransform(M)

        # ---- largura por linha -> flange x cubo
        ys = np.flatnonzero(solid_r.any(axis=1))
        if ys.size < 10:
            f.message = "Silhueta muito pequena"
            return f
        y_top, y_bot = int(ys.min()), int(ys.max())
        if y_top <= 1 or y_bot >= H - 2:
            f.message = "Peça fora do campo de visão (tocando a borda)"
            return f
        rows = np.arange(y_top, y_bot + 1)
        left = np.zeros(rows.size)
        right = np.zeros(rows.size)
        for k, yy in enumerate(rows):
            r = np.flatnonzero(solid_r[yy])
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
        above = is_hub.copy()
        above[fa:] = False
        below = is_hub.copy()
        below[:fb + 1] = False
        ra, rb = _longest_run(above)
        rc, rd = _longest_run(below)
        n_above = int(above.sum())
        n_below = int(below.sum())
        f.hub_on_top = n_above >= n_below
        # O "cubo" é SÓ o degrau vizinho da flange, com largura constante.
        # (Peças com mais degraus: os seguintes entram só na altura total.)
        order = range(fa - 1, -1, -1) if f.hub_on_top else range(fb + 1, rows.size)
        seq = [k for k in order if width[k] > 2]
        if len(seq) < 6:
            f.message = "Não foi possível separar os 2 retângulos (cubo não encontrado)"
            return f
        ref = float(np.median([width[k] for k in seq[2:8]]))
        tol_w = max(0.06 * ref, 3.0)
        run, misses = [], 0
        for k in seq:
            if abs(width[k] - ref) <= tol_w or len(run) < 2:
                run.append(k)
                misses = 0
            else:
                misses += 1
                if misses > 2:        # tolera 2 linhas ruins (reflexo/rebarba)
                    break
        ha, hb = min(run), max(run)
        if hb - ha < 3:
            f.message = "Não foi possível separar os 2 retângulos (cubo não encontrado)"
            return f

        # ---- larguras sub-pixel (linhas centrais de cada retângulo)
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
            w = xr - xl
            return float(np.median(w)), float(np.median(xl)), float(np.median(xr)), \
                float(np.std(w) / max(np.mean(w), 1e-6))

        wf, wh = widths(fa, fb), widths(ha, hb)
        if wf is None or wh is None:
            f.message = "Bordas laterais sem contraste suficiente"
            return f
        f.flange_w, fxl, fxr, cv_f = wf
        f.hub_w, hxl, hxr, cv_h = wh
        f.misalignment = abs((hxl + hxr) / 2 - (fxl + fxr) / 2)

        # ---- alturas sub-pixel (por coluna)
        y_f_far = rows[fa] if not f.hub_on_top else rows[fb]      # face livre da flange
        y_shoulder = rows[fb] if not f.hub_on_top else rows[fa]   # ombro flange/cubo
        y_h_far = rows[ha] if f.hub_on_top else rows[hb]          # topo livre do cubo

        def vertical_edges(cols, y_approx, outward):
            """
            Borda horizontal perto de ``y_approx``, só nas colunas onde ela
            EXISTE: peça de um lado (4 px para dentro) e fundo do outro
            (4 px para fora, no sentido ``outward`` = +1 para baixo / -1 para cima).
            """
            out = []
            yi = int(round(y_approx))
            y_in, y_out = yi - 4 * outward, yi + 4 * outward
            if not (0 <= y_in < H and 0 <= y_out < H):
                return np.array(out)
            for c in cols:
                c = int(round(c))
                if not (3 <= c < W - 3) or solid_r[y_in, c] == 0:
                    continue
                if solid_r[y_out, c - 3:c + 4].any():   # folga: longe de cantos/degraus
                    continue
                a0 = max(0, yi - self.W)
                e = _subpixel_edge(g[a0:yi + self.W + 1, c], a0)
                if e is not None:
                    out.append((c, e))
            return np.array(out).reshape(-1, 2)

        def line_at(pts, x):
            """
            Ajusta uma RETA aos pontos da borda (com rejeição de pontos
            espúrios) e devolve o y dela na posição x. Medir entre retas no
            eixo da peça torna as alturas imunes a um resíduo de inclinação.
            """
            xs, ys = pts[:, 0], pts[:, 1]
            if xs.size < 3 or np.ptp(xs) < 4:
                return float(np.median(ys))
            a, b = np.polyfit(xs, ys, 1)
            for _ in range(2):
                res = ys - (a * xs + b)
                mad = np.median(np.abs(res - np.median(res))) * 1.4826 + 0.05
                keep = np.abs(res) <= 3 * mad
                if keep.sum() < 3:
                    break
                a, b = np.polyfit(xs[keep], ys[keep], 1)
            return float(a * x + b)

        down = 1 if f.hub_on_top else -1       # sentido "para fora" da face livre da flange
        flange_cols = np.linspace(fxl + 0.05 * (fxr - fxl), fxr - 0.05 * (fxr - fxl), 40)
        hub_cols = np.linspace(hxl + 0.05 * (hxr - hxl), hxr - 0.05 * (hxr - hxl), 40)
        e_far = vertical_edges(flange_cols, y_f_far, down)     # face livre da flange
        e_sh = vertical_edges(flange_cols, y_shoulder, -down)  # ombro (só fora do cubo)
        e_hub = vertical_edges(hub_cols, y_h_far, -down)       # fim do cubo
        # extremidade da peça do lado do cubo (pode haver outros degraus)
        k_end = 0 if f.hub_on_top else rows.size - 1
        k_in = min(max(k_end + (3 if f.hub_on_top else -3), 0), rows.size - 1)
        el, er = left[k_in], right[k_in]
        e_end = vertical_edges(np.linspace(el + 0.1 * (er - el), er - 0.1 * (er - el), 20),
                               rows[k_end], -down)
        if min(len(e_far), len(e_sh), len(e_hub)) < 3:
            f.message = "Bordas sem contraste suficiente (topo/base)"
            return f
        xc = (hxl + hxr) / 2.0          # todas as alturas medidas no eixo do cubo
        yf, ys_, yh = line_at(e_far, xc), line_at(e_sh, xc), line_at(e_hub, xc)
        y_end = line_at(e_end, xc) if len(e_end) >= 3 else yh
        f.flange_h = abs(yf - ys_)
        f.hub_h = abs(yh - ys_)
        # altura total = comprimento total da peça (inclui degraus extras)
        f.total_h = max(abs(yh - yf), abs(y_end - yf))
        f.end_y = y_end if abs(y_end - yf) >= abs(yh - yf) else yh
        top_f, bot_f = sorted([yf, ys_])
        top_h, bot_h = sorted([yh, ys_])
        f.flange_rect = (fxl, fxr, top_f, bot_f)
        f.hub_rect = (hxl, hxr, top_h, bot_h)

        # ---- qualidade da orientação: o cubo deve ficar de UM lado só da
        # flange (na orientação errada aparecem "cubos" dos dois lados) e as
        # larguras devem ser constantes.
        one_sided = min(n_above, n_below) / max(n_above, n_below, 1)
        f.score = 10.0 * one_sided + cv_f + cv_h
        # ---- VERIFICAÇÃO DE QUALIDADE: numa peça torneada as bordas são retas
        # e a largura de cada degrau é constante. Silhueta irregular = imagem
        # ruim (sombra, reflexo, peça confundida com o fundo) -> RECUSA a
        # medida em vez de devolver um número errado com "confiança".
        max_cv = float(self.params.get("side_max_width_variation", 0.03))
        if cv_f > max_cv or cv_h > max_cv or one_sided > 0.10:
            f.message = ("Silhueta irregular — verifique iluminação/fundo (use 'Ver máscara'). "
                         f"Variação de largura: flange {cv_f * 100:.1f}%, cubo {cv_h * 100:.1f}% "
                         f"(máx {max_cv * 100:.0f}%)")
            return f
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
                           center=base.center, hub_on_top=base.hub_on_top, m_inv=base.m_inv)
        for attr in ("flange_w", "flange_h", "hub_w", "hub_h", "total_h", "misalignment", "end_y"):
            setattr(out, attr, float(np.median([getattr(f, attr) for f in good])))
        out.flange_rect = tuple(np.median([f.flange_rect for f in good], axis=0))
        out.hub_rect = tuple(np.median([f.hub_rect for f in good], axis=0))
        return out

    # ---------------------------------------------------------------- desenho
    @staticmethod
    def draw(frame_bgr: np.ndarray, f: SideFeatures, ppm: float = 0.0,
             char_results: Optional[list] = None) -> np.ndarray:
        """Desenha sobre a imagem ORIGINAL (as cotas acompanham a peça girada)."""
        img = frame_bgr.copy()
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        GREEN, RED, CYAN, YELLOW = (0, 200, 0), (0, 0, 255), (255, 200, 0), (0, 220, 255)
        if not f.found:
            cv2.putText(img, f.message or "Peca nao detectada", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, RED, 2, cv2.LINE_AA)
            return img
        Minv = f.m_inv if f.m_inv is not None else np.float64([[1, 0, 0], [0, 1, 0]])

        def T(x, y):
            """coordenadas alinhadas -> imagem original"""
            return (Minv[0, 0] * x + Minv[0, 1] * y + Minv[0, 2],
                    Minv[1, 0] * x + Minv[1, 1] * y + Minv[1, 2])

        status = {c.key: c.ok for c in (char_results or []) if c.enabled}

        def col(key):
            return (GREEN if status[key] else RED) if key in status else CYAN

        def fmt(px):
            # Sem calibração não existe medida em mm: nunca mostra pixels
            return f"{px / ppm:.2f} mm" if ppm > 0 else "--- mm"

        S = 16

        def poly(pts, color, thick=2):
            p = (np.array([T(x, y) for x, y in pts]) * S).astype(np.int32)
            cv2.polylines(img, [p], True, color, thick, cv2.LINE_AA, shift=4)

        def line(p0, p1, color):
            a, b = T(*p0), T(*p1)
            cv2.line(img, (int(a[0] * S), int(a[1] * S)), (int(b[0] * S), int(b[1] * S)),
                     color, 1, cv2.LINE_AA, shift=4)

        fx0, fx1, fy0, fy1 = f.flange_rect
        hx0, hx1, hy0, hy1 = f.hub_rect
        poly([(fx0, fy0), (fx1, fy0), (fx1, fy1), (fx0, fy1)], col("largura_flange"))
        poly([(hx0, hy0), (hx1, hy0), (hx1, hy1), (hx0, hy1)], col("largura_cubo"))
        # eixos de simetria
        cf, ch = (fx0 + fx1) / 2, (hx0 + hx1) / 2
        end_y = f.end_y if f.end_y is not None else (hy0 if f.hub_on_top else hy1)
        y_min, y_max = min(fy0, hy0, end_y), max(fy1, hy1, end_y)
        line((cf, y_min - 15), (cf, y_max + 15), YELLOW)
        line((ch, y_min - 15), (ch, y_max + 15), col("desalinhamento_cubo"))
        # Quadro de medidas no canto (com a peça girada, textos presos à peça
        # se sobrepõem). Na peça ficam só os contornos e os eixos.
        items = [
            ("largura_flange", "Larg. flange", f.flange_w),
            ("altura_flange", "Alt. flange", f.flange_h),
            ("largura_cubo", "Larg. cubo", f.hub_w),
            ("altura_cubo", "Alt. cubo", f.hub_h),
            ("altura_total", "Alt. total", f.total_h),
            ("desalinhamento_cubo", "Desalinh.", f.misalignment),
        ]
        scale = max(0.55, min(0.9, img.shape[1] / 1600))
        texts = [f"{name}: {fmt(val)}" for _, name, val in items]
        tw = max(cv2.getTextSize(t, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)[0][0] for t in texts)
        th = cv2.getTextSize("Ag", cv2.FONT_HERSHEY_SIMPLEX, scale, 2)[0][1]
        pad, lh = 10, th + 12
        top = 48 if ppm <= 0 else 10          # abaixo da faixa "não calibrada"
        box = img.copy()
        cv2.rectangle(box, (8, top), (8 + tw + 2 * pad, top + pad + lh * len(items)), (20, 20, 20), -1)
        img[:] = cv2.addWeighted(box, 0.75, img, 0.25, 0)
        for i, (key, name, val) in enumerate(items):
            y = top + pad + lh * (i + 1) - 6
            cv2.putText(img, f"{name}: {fmt(val)}", (8 + pad, y), cv2.FONT_HERSHEY_SIMPLEX,
                        scale, col(key), 2, cv2.LINE_AA)
        # inclinação em relação à posição mais próxima (em pé ou deitada)
        tilt = f.angle_deg if abs(f.angle_deg) <= 45 else f.angle_deg - np.sign(f.angle_deg) * 90
        if abs(tilt) > 0.5:
            cv2.putText(img, f"Peca inclinada {tilt:+.1f} graus (compensado)", (12, img.shape[0] - 14),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, YELLOW, 2, cv2.LINE_AA)
        return img
