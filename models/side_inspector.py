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
def _subpixel_edge(profile: np.ndarray, start: int, prefer: Optional[float] = None) -> Optional[float]:
    """
    Posição sub-pixel da borda (pico do |gradiente|) em um perfil 1D.
    ``start`` é a coordenada do primeiro elemento do perfil na imagem.
    ``prefer`` (índice no perfil, ex.: a borda da máscara): entre os picos
    FORTES (>= 50% do maior), escolhe o mais próximo dele. Numa peça metálica
    a faixa de reflexo dentro da borda cria um 2º degrau, às vezes maior que
    o da própria silhueta; a borda verdadeira é a que separa peça e fundo.
    """
    if profile.size < 4:
        return None
    g = np.abs(np.diff(profile.astype(np.float32)))
    i = int(np.argmax(g))
    if prefer is not None and g[i] >= 5.0:
        peaks = [j for j in range(1, g.size - 1)
                 if g[j] >= 0.5 * g[i] and g[j] >= g[j - 1] and g[j] >= g[j + 1]]
        if peaks:
            i = min(peaks, key=lambda j: abs(j + 0.5 - prefer))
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
    W = 8            # meia-janela (px) para o refinamento de bordas (imagem desfocada)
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

    @staticmethod
    def _row_edges(img_f: np.ndarray):
        """
        Bordas esquerda/direita SUB-PIXEL de cada linha de uma máscara suave
        (0..255, girada com interpolação): posição onde ela cruza 50%.
        (Vetorizado com NumPy.)
        """
        inside = img_f > 127.5
        cnt = inside.sum(axis=1)
        W = img_f.shape[1]
        i0 = np.argmax(inside, axis=1)
        i1 = W - 1 - np.argmax(inside[:, ::-1], axis=1)
        ok = (cnt >= 3) & (i0 > 0) & (i1 < W - 1)
        ys = np.flatnonzero(ok)
        i0, i1 = i0[ok], i1[ok]
        a0, b0 = img_f[ys, i0 - 1], img_f[ys, i0]
        a1, b1 = img_f[ys, i1], img_f[ys, i1 + 1]
        xl = (i0 - 1) + (127.5 - a0) / np.maximum(b0 - a0, 1e-6)
        xr = i1 + (a1 - 127.5) / np.maximum(a1 - b1, 1e-6)
        return ys.astype(float), xl, xr

    def _estimate_angle(self, soft: np.ndarray) -> float:
        """
        Inclinação residual (graus) do eixo em relação à vertical, pelas
        bordas SUB-PIXEL paralelas ao eixo. O perfil é dividido em TRECHOS de
        largura constante (cada degrau) e cada trecho é ajustado à parte, com
        rejeição de pontos espúrios: um salto de largura entre degraus, cantos
        e chanfros não "entortam" a reta.
        """
        rows, left, right = self._row_edges(soft)
        if rows.size < 10:
            return 0.0
        width = right - left
        slopes, weights = [], []
        start = 0
        for k in range(1, rows.size + 1):
            end_run = (k == rows.size or rows[k] != rows[k - 1] + 1 or
                       abs(width[k] - width[start]) > max(0.04 * width[start], 3.0))
            if not end_run:
                continue
            a, b = start, k - 1
            start = k
            if b - a < 10:
                continue
            m = max(2, (b - a) // 5)          # foge dos cantos/chanfros
            yy = rows[a + m:b - m + 1]
            if yy.size < 5:
                continue
            for edge in (left, right):
                ee = edge[a + m:b - m + 1]
                sl, ic = np.polyfit(yy, ee, 1)
                res = ee - (sl * yy + ic)          # rejeita pontos espúrios e reajusta
                keep = np.abs(res) <= 2.5 * (np.median(np.abs(res)) * 1.4826 + 0.05)
                if keep.sum() >= 5:
                    sl = np.polyfit(yy[keep], ee[keep], 1)[0]
                slopes.append(sl)
                weights.append(yy.size)
        if not slopes:
            return 0.0
        return float(np.degrees(np.arctan(np.average(slopes, weights=weights))))

    def analyze(self, mask: np.ndarray, contrast: np.ndarray) -> SideFeatures:
        cnt, msg = self._pick(mask)
        if cnt is None:
            return SideFeatures(message=msg)
        # Recorte em volta da peça (mais rápido e permite girar sem cortar)
        H0, W0 = mask.shape[:2]
        bx, by, bw, bh = cv2.boundingRect(cnt)
        mg = 30
        x0, y0 = max(0, bx - mg), max(0, by - mg)
        x1, y1 = min(W0, bx + bw + mg), min(H0, by + bh + mg)
        solid = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.drawContours(solid, [cnt - np.array([x0, y0])], -1, 255, -1)
        con = contrast[y0:y1, x0:x1]
        (cx, cy), _, rect_ang = cv2.minAreaRect(cnt)
        center = (float(cx - x0), float(cy - y0))
        offset = (x0, y0)

        # Testa as 2 orientações do eixo (cada lado do retângulo mínimo)
        results = [self._measure_oriented(solid, con, center, base, offset)
                   for base in (rect_ang, rect_ang + 90.0)]
        ok = [f for f in results if f.found]
        if ok:
            return min(ok, key=lambda f: f.score)
        # nenhuma orientação válida: devolve a mensagem mais informativa
        bad = [f for f in results if f.score < 1e8] or results
        return min(bad, key=lambda f: f.score)

    @staticmethod
    def _rot_matrix(center, angle, size):
        """Rotação em torno de ``center`` levando-o ao centro de um quadro
        quadrado ``size`` x ``size`` (grande o bastante: nada é cortado)."""
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        M[0, 2] += size / 2.0 - center[0]
        M[1, 2] += size / 2.0 - center[1]
        return M

    def _measure_oriented(self, solid, contrast, center, base_angle, offset=(0, 0)) -> SideFeatures:
        """Gira o recorte para o eixo candidato ficar VERTICAL e mede."""
        f = SideFeatures()
        h0, w0 = solid.shape[:2]
        size = int(np.ceil(np.hypot(h0, w0))) + 4
        H = W = size
        # máscara suavizada: girada com interpolação, as bordas ficam sub-pixel
        soft_src = cv2.GaussianBlur(solid, (3, 3), 0.7).astype(np.float32)
        total = base_angle
        for _ in range(2):            # 2 iterações: mede o resíduo após corrigir
            m0 = self._rot_matrix(center, total, size)
            rot = cv2.warpAffine(soft_src, m0, (W, H), flags=cv2.INTER_LINEAR)
            fine = self._estimate_angle(rot)
            total -= fine
            if abs(fine) < 0.02:
                break
        M = self._rot_matrix(center, total, size)
        solid_r = cv2.warpAffine(solid, M, (W, H), flags=cv2.INTER_NEAREST)
        g = cv2.warpAffine(contrast.astype(np.float32), M, (W, H), flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        f.angle_deg = float(((total + 90) % 180) - 90)
        f.center = (center[0] + offset[0], center[1] + offset[1])
        m_inv = cv2.invertAffineTransform(M)
        m_inv[0, 2] += offset[0]           # recorte -> imagem original
        m_inv[1, 2] += offset[1]
        f.m_inv = m_inv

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
        band = solid_r[y_top:y_bot + 1] > 0
        has = band.any(axis=1)
        left = np.where(has, np.argmax(band, axis=1), 0).astype(float)
        right = np.where(has, W - 1 - np.argmax(band[:, ::-1], axis=1), 0).astype(float)
        width = np.where(has, right - left + 1, 0)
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
        # largura de referência do degrau: o PRIMEIRO trecho de largura estável
        # a partir do ombro. A transição junto ao ombro (raio, chanfro,
        # reflexo) muda vários pixels por linha e pode ocupar muitas linhas num
        # cubo curto — "puxaria" uma mediana simples. Degraus seguintes (peça
        # com 3 degraus) ficam depois e não são considerados.
        ws = np.array([width[k] for k in seq], dtype=float)
        min_run = max(6, len(seq) // 5)
        ref, s = None, 0
        for k in range(1, len(ws) + 1):
            if k == len(ws) or abs(ws[k] - ws[s]) > max(0.04 * ws[s], 3.0):
                if k - s >= min_run:
                    ref = float(np.median(ws[s:k]))
                    break
                s = k
        if ref is None:   # nenhum trecho estável: comportamento anterior
            ref = float(np.median(ws[:max(8, len(ws) // 3)]))
        tol_w = max(0.06 * ref, 3.0)
        run, misses = [], 0
        for k in seq:
            if abs(width[k] - ref) <= tol_w:
                run.append(k)
                misses = 0
            elif not run:
                continue              # ainda na transição junto ao ombro: pula
            else:
                misses += 1
                if misses > 2:        # tolera 2 linhas ruins (reflexo/rebarba)
                    break
        if not run:
            f.message = "Não foi possível separar os 2 retângulos (cubo não encontrado)"
            return f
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
                sl, sr = max(0, l0 - self.W), r0 - self.W + 1
                el = _subpixel_edge(g[yy, sl:l0 + self.W], sl, prefer=l0 - 0.5 - sl)
                er = _subpixel_edge(g[yy, sr:r0 + self.W + 1], sr, prefer=r0 + 0.5 - sr)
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
        # face livre da flange = EXTREMIDADE da silhueta desse lado (se a ponta
        # for chanfrada/arredondada, ela fica além do trecho de largura máxima)
        y_f_far = rows[-1] if f.hub_on_top else rows[0]
        y_shoulder = rows[fb] if not f.hub_on_top else rows[fa]   # ombro flange/cubo
        y_h_far = rows[ha] if f.hub_on_top else rows[hb]          # topo livre do cubo

        def vertical_edges(cols, y_approx, outward, y_start=None, max_dev=None):
            """
            Borda horizontal de um degrau, coluna a coluna: a partir de um
            ponto DENTRO da peça (``y_start``), caminha no sentido ``outward``
            (+1 para baixo / -1 para cima) até a silhueta ACABAR; ali refina a
            borda sub-pixel. Funciona com degrau seco, chanfrado ou levemente
            curvo (perspectiva). Só aceita saídas a até ``max_dev`` px de
            ``y_approx`` (descarta colunas que atravessam outro degrau).
            """
            out = []
            cols = np.asarray(cols)
            if cols.size > 150:            # faixas largas: ~150 colunas bastam
                cols = cols[::cols.size // 150]
            ys0 = int(round(y_start if y_start is not None else y_approx - 6 * outward))
            dev = max_dev if max_dev is not None else 25
            for c in cols:
                c = int(round(c))
                if not (3 <= c < W - 3) or not (0 <= ys0 < H) or solid_r[ys0, c] == 0:
                    continue
                col_c = solid_r[ys0::outward, c] if outward > 0 else solid_r[ys0::-1, c]
                zero = np.flatnonzero(col_c == 0)
                if zero.size == 0:
                    continue
                y = ys0 + (int(zero[0]) - 1) * outward     # último pixel da peça
                yb = y + 0.5 * outward                 # transição peça -> fundo
                if abs(yb - y_approx) > dev:
                    continue
                y_chk = int(y + 4 * outward)           # além da borda: tem que ser fundo
                if not (0 <= y_chk < H) or solid_r[y_chk, c - 1:c + 2].any():
                    continue
                yi = int(round(yb))
                a0 = max(0, yi - self.W)
                e = _subpixel_edge(g[a0:yi + self.W + 1, c], a0)
                if e is not None and abs(e - yb) <= self.W:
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
        # uma coluna por pixel: degraus estreitos ainda têm pontos suficientes
        flange_cols = np.arange(np.ceil(fxl + 3), np.floor(fxr - 3) + 1)
        hub_cols = np.arange(np.ceil(hxl + 3), np.floor(hxr - 3) + 1)
        far_cols = np.arange(np.ceil(fxl + 0.25 * (fxr - fxl)), np.floor(fxr - 0.25 * (fxr - fxl)) + 1)
        y_mid_f = (rows[fa] + rows[fb]) / 2.0               # linha no meio da flange
        y_mid_h = (rows[ha] + rows[hb]) / 2.0               # linha no meio do cubo
        flange_len = rows[fb] - rows[fa]
        hub_len = max(rows[hb] - rows[ha], 1)
        e_far = vertical_edges(far_cols, y_f_far, down, y_mid_f,
                               max_dev=0.5 * flange_len + 25)    # face livre (colunas centrais)
        # ombro: só colunas FORA do cubo (dentro dele a silhueta continua)
        gap_cols = flange_cols[(flange_cols < hxl - 4) | (flange_cols > hxr + 4)]
        e_sh = vertical_edges(gap_cols, y_shoulder, -down, y_mid_f,
                              max_dev=max(10, min(0.35 * flange_len, 0.5 * hub_len)))
        e_hub = vertical_edges(hub_cols, y_h_far, -down, y_mid_h,
                               max_dev=max(15, 0.6 * hub_len))     # fim do cubo
        # extremidade da peça do lado do cubo (pode haver outros degraus)
        k_end = 0 if f.hub_on_top else rows.size - 1
        k_in = min(max(k_end + (3 if f.hub_on_top else -3), 0), rows.size - 1)
        el, er = left[k_in], right[k_in]
        e_end = vertical_edges(np.arange(np.ceil(el + 0.1 * (er - el)), np.floor(er - 0.1 * (er - el)) + 1),
                               rows[k_end], -down, rows[k_in] + 3 * down, max_dev=30)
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
        # um chanfro/arredondamento na face livre gera poucas linhas estreitas
        # "do outro lado": só conta como 2º cubo se for um trecho significativo
        two_hubs = one_sided > 0.25 and min(n_above, n_below) > 0.15 * (fb - fa + 1)
        # ---- VERIFICAÇÃO DE QUALIDADE: numa peça torneada as bordas são retas
        # e a largura de cada degrau é constante. Silhueta irregular = imagem
        # ruim (sombra, reflexo, peça confundida com o fundo) -> RECUSA a
        # medida em vez de devolver um número errado com "confiança".
        max_cv = float(self.params.get("side_max_width_variation", 0.03))
        if cv_f > max_cv or cv_h > max_cv:
            f.message = ("Silhueta irregular — verifique iluminação/fundo (use 'Ver máscara'). "
                         f"Variação de largura: flange {cv_f * 100:.1f}%, cubo {cv_h * 100:.1f}% "
                         f"(máx {max_cv * 100:.0f}%)")
            return f
        if two_hubs:
            f.message = ("Silhueta não tem a forma esperada (degraus dos dois lados do diâmetro "
                         "maior) — verifique a máscara com 'Ver máscara'")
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
