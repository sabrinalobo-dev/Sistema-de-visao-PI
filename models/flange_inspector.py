"""
Model de visão computacional: análise geométrica da flange.

Python puro + OpenCV/NumPy, sem nenhuma dependência de Qt. Isso permite
testar o algoritmo isoladamente (ver ``tests/test_inspector.py``).

Todas as medidas retornadas aqui estão em **PIXELS**. A conversão para mm e a
comparação com as tolerâncias são feitas pelo ``MeasurementModel``.

Estratégia
----------
1. **Silhueta** (limiarização Otsu ou fixa): separa a peça do fundo.
   - O maior contorno externo é a borda da flange  -> Ø externo.
   - Os contornos internos (buracos na silhueta) são:
       * o furo central (o que está perto do centro)  -> Ø furo central
       * os furos de fixação (no anel externo)         -> Ø, PCD, passo angular
2. **Caliper radial** para o cubo / hexágono:
   o cubo fica DENTRO da silhueta (mesma cor), então não aparece no binário.
   A imagem é "desenrolada" em coordenadas polares (``cv2.warpPolar``):
   cada linha corresponde a um ângulo (1°) e cada coluna a um raio. Em cada
   linha procuramos o ponto de maior gradiente entre o furo central e os
   furos de fixação -> pontos da borda do cubo com precisão sub-pixel.
   - Ajuste de círculo  -> Ø do cubo (peça torneada)
   - Ajuste de hexágono regular -> medida entre faces (peça fresada)
"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import cv2
import numpy as np

from models.side_inspector import SideFeatures, SideInspector, draw_not_calibrated


# ---------------------------------------------------------------------------
# Estruturas de dados
# ---------------------------------------------------------------------------
@dataclass
class Circle:
    cx: float
    cy: float
    r: float

    @property
    def d(self) -> float:
        return 2.0 * self.r


@dataclass
class FlangeFeatures:
    """Resultado bruto (em pixels) da análise SUPERIOR de UM quadro."""
    found: bool = False
    message: str = ""
    view: str = "superior"
    outer: Optional[Circle] = None
    bore: Optional[Circle] = None
    holes: List[Circle] = field(default_factory=list)
    pcd: Optional[Circle] = None
    pitch_error_deg: Optional[float] = None
    hub_points: Optional[np.ndarray] = None    # Nx2 (x, y) da borda do cubo
    hub_circle: Optional[Circle] = None
    hex_across_flats: Optional[float] = None
    hex_rotation_deg: Optional[float] = None
    hub_roundness: Optional[float] = None      # desvio padrão relativo do raio
    hub_center: Optional[Tuple[float, float]] = None   # centro usado no ajuste do hexágono
    # Planificação automática: transformação afim 2x3 (imagem da câmera ->
    # imagem planificada) que transforma a elipse do contorno externo em
    # círculo. Todas as medidas acima estão na imagem PLANIFICADA.
    warp: Optional[np.ndarray] = None
    tilt_ratio: Optional[float] = None         # eixo menor / eixo maior antes de planificar

    @property
    def concentricity_px(self) -> Optional[float]:
        """Concentricidade (Ø da zona = 2 x excentricidade) furo x externo."""
        if self.outer is None or self.bore is None:
            return None
        e = np.hypot(self.bore.cx - self.outer.cx, self.bore.cy - self.outer.cy)
        return 2.0 * float(e)

    def to_px_dict(self) -> dict:
        """Dicionário padronizado (pixels) usado pelo MeasurementModel."""
        holes_d = [h.d for h in self.holes]
        return {
            "diametro_externo": self.outer.d if self.outer else None,
            "diametro_furo_central": self.bore.d if self.bore else None,
            "diametro_cubo": self.hub_circle.d if self.hub_circle else None,
            "concentricidade": self.concentricity_px,
            "hexagono_entre_faces": self.hex_across_flats,
            "quantidade_furos": len(self.holes) if self.found else None,
            "furos_d": holes_d,
            "diametro_primitivo": self.pcd.d if self.pcd else None,
            "erro_passo_angular": self.pitch_error_deg,
        }


# ---------------------------------------------------------------------------
# Funções geométricas auxiliares
# ---------------------------------------------------------------------------
def fit_circle(points: np.ndarray) -> Optional[Circle]:
    """
    Ajuste de círculo por mínimos quadrados (método algébrico de Kåsa).
    Resolve  x² + y² + D x + E y + F = 0  para todos os pontos.
    Com centenas de pontos de contorno, a precisão fica abaixo de 1 pixel.
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if len(pts) < 5:
        return None
    x, y = pts[:, 0], pts[:, 1]
    a = np.column_stack([x, y, np.ones_like(x)])
    b = -(x ** 2 + y ** 2)
    try:
        (d, e, f), *_ = np.linalg.lstsq(a, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy = -d / 2.0, -e / 2.0
    r2 = cx ** 2 + cy ** 2 - f
    if r2 <= 0:
        return None
    return Circle(float(cx), float(cy), float(np.sqrt(r2)))


def fit_circle_robust(points: np.ndarray, iterations: int = 2, k: float = 2.5) -> Optional[Circle]:
    """Ajuste de círculo com remoção de pontos espúrios (outliers)."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    circ = fit_circle(pts)
    for _ in range(iterations):
        if circ is None:
            return None
        res = np.hypot(pts[:, 0] - circ.cx, pts[:, 1] - circ.cy) - circ.r
        sigma = np.std(res)
        if sigma < 1e-6:
            break
        keep = np.abs(res) < k * sigma
        if keep.sum() < 10:
            break
        pts = pts[keep]
        circ = fit_circle(pts)
    return circ


def refine_circle_edge(gray: np.ndarray, circ: Circle, half_window: float = 4.0,
                       step: float = 0.25, min_gradient: float = 8.0) -> Optional[Circle]:
    """
    Refinamento SUB-PIXEL de um círculo detectado no binário.

    O contorno do ``findContours`` fica sobre os pixels da silhueta e sua
    posição depende do limiar escolhido (e do contraste local). Aqui, para
    cada ângulo, amostramos a imagem em tons de cinza ao longo da normal à
    borda (r ± half_window) e localizamos o PICO DO GRADIENTE com
    interpolação parabólica: o pico fica no meio da transição claro/escuro,
    independentemente do limiar. Depois o círculo é reajustado nesses pontos.
    """
    n_rays = int(np.clip(2 * np.pi * circ.r / 2.0, 36, 720))   # ~1 raio a cada 2 px
    theta = np.linspace(0, 2 * np.pi, n_rays, endpoint=False)
    offs = np.arange(-half_window, half_window + 1e-9, step)
    rr = circ.r + offs[None, :]
    if circ.r - half_window <= 1:
        return None
    map_x = (circ.cx + rr * np.cos(theta)[:, None]).astype(np.float32)
    map_y = (circ.cy + rr * np.sin(theta)[:, None]).astype(np.float32)
    prof = cv2.remap(gray.astype(np.float32), map_x, map_y, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE)
    grad = np.abs(np.diff(prof, axis=1)) / step
    i = np.argmax(grad, axis=1)
    peak = grad[np.arange(n_rays), i]
    ok = (peak >= min_gradient) & (i > 0) & (i < grad.shape[1] - 1)
    if ok.sum() < max(12, n_rays // 3):
        return None
    rows, i = np.nonzero(ok)[0], i[ok]
    y0, y1, y2 = grad[rows, i - 1], grad[rows, i], grad[rows, i + 1]
    den = y0 - 2 * y1 + y2
    sub = np.where(np.abs(den) > 1e-9, 0.5 * (y0 - y2) / den, 0.0)
    r_edge = circ.r + offs[0] + (i + 0.5 + sub) * step
    t = theta[rows]
    pts = np.column_stack([circ.cx + r_edge * np.cos(t), circ.cy + r_edge * np.sin(t)])
    return fit_circle_robust(pts)


def fit_regular_hexagon(theta_deg: np.ndarray, r: np.ndarray) -> Tuple[float, float, float]:
    """
    Ajusta um hexágono regular centrado na origem ao perfil polar r(θ).

    Para um hexágono de apótema ``a`` e rotação ``φ``:
        r(θ) = a / cos(δ),   δ = ((θ - φ) mod 60°) - 30°
    Logo  a = r·cos(δ)  deve ser constante. Procuramos o φ que minimiza a
    dispersão de  r·cos(δ)  e tomamos a mediana como apótema.

    Retorna (entre_faces = 2a, rotação φ em graus, resíduo relativo).
    """
    best = (np.inf, 0.0, 0.0)
    for phi in np.arange(0.0, 60.0, 0.25):
        delta = np.deg2rad(((theta_deg - phi) % 60.0) - 30.0)
        a_est = r * np.cos(delta)
        score = np.std(a_est)
        if score < best[0]:
            best = (score, phi, float(np.median(a_est)))
    score, phi, apothem = best
    return 2.0 * apothem, float(phi), float(score / max(apothem, 1e-6))


# ---------------------------------------------------------------------------
# Inspetor
# ---------------------------------------------------------------------------
class FlangeInspector:
    """Executa a análise de um quadro e desenha a sobreposição gráfica."""

    def __init__(self, params: dict):
        self.params = dict(params)
        self.side = SideInspector(self.params, self._binarize)

    def update_params(self, params: dict) -> None:
        self.params = dict(params)
        self.side = SideInspector(self.params, self._binarize)

    # ------------------------------------------------------------- análise
    def _binarize(self, gray: np.ndarray) -> np.ndarray:
        p = self.params
        if p.get("threshold_mode", "otsu") == "fixo":
            _, mask = cv2.threshold(gray, int(p.get("threshold_value", 120)), 255, cv2.THRESH_BINARY)
        else:
            _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        polarity = p.get("polarity", "auto")
        if polarity == "peca_escura":
            mask = cv2.bitwise_not(mask)
        elif polarity == "auto":
            # A peça não toca a borda da imagem: se a moldura é majoritariamente
            # branca, o fundo é claro e a peça é escura -> inverte.
            border = np.concatenate([mask[0, :], mask[-1, :], mask[:, 0], mask[:, -1]])
            if np.mean(border) > 127:
                mask = cv2.bitwise_not(mask)

        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        return mask

    # ---- modelo do fundo -------------------------------------------------
    _basis_cache = {}

    @classmethod
    def _poly_basis(cls, H, W):
        key = (H, W)
        if key not in cls._basis_cache:
            yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
            xn, yn = xx / W - 0.5, yy / H - 0.5
            cls._basis_cache = {key: np.stack([np.ones_like(xn), xn, yn, xn * xn, yn * yn, xn * yn], -1)}
        return cls._basis_cache[key]

    @staticmethod
    def _ring(H, W, b=8):
        ring = np.zeros((H, W), bool)
        ring[:b] = ring[-b:] = True
        ring[:, :b] = ring[:, -b:] = True
        return ring

    def _segment(self, frame_bgr: np.ndarray, gray: np.ndarray, background=None):
        """
        Separa a peça do fundo. Retorna (máscara peça=255, imagem de contraste).

        Modo "fundo" (padrão) — compara cada pixel com a cor que o FUNDO teria
        naquele ponto:
          * com IMAGEM DE FUNDO capturada (botão "Capturar fundo", sem peça):
            compara pixel a pixel com o fundo vazio — resolve gradiente de luz,
            manchas e textura;
          * sem ela: o fundo é modelado como um GRADIENTE suave (polinômio de
            2º grau) ajustado às cores da moldura da imagem.
        É peça o que tem TOM DE COR diferente do fundo, ou é bem MAIS CLARO, ou
        muito diferente na cor. O que é só MAIS ESCURO com o MESMO TOM é
        SOMBRA e não conta como peça.

        Modos "otsu" / "fixo": limiar no tom de cinza (ideal com luz de fundo).
        """
        p = self.params
        if p.get("threshold_mode", "fundo") != "fundo" or frame_bgr.ndim != 3:
            return self._binarize(gray), gray

        k = int(p.get("blur_kernel", 5))
        k = k + 1 if k % 2 == 0 else k
        col = (cv2.GaussianBlur(frame_bgr, (k, k), 0) if k > 1 else frame_bgr).astype(np.float32)
        H, W = col.shape[:2]
        ring = self._ring(H, W)

        if background is not None and background.shape == frame_bgr.shape:
            bg = (cv2.GaussianBlur(background, (k, k), 0) if k > 1 else background).astype(np.float32)
        else:
            # gradiente suave: ajustado e avaliado em resolução 8x menor e
            # ampliado (mesmo resultado, muito mais rápido)
            hs, ws = max(8, H // 8), max(8, W // 8)
            small = cv2.resize(col, (ws, hs), interpolation=cv2.INTER_AREA)
            A = self._poly_basis(hs, ws)
            rs = self._ring(hs, ws, 1)
            Ar = A[rs]
            bgs = np.empty_like(small)
            for ch in range(3):
                coef, *_ = np.linalg.lstsq(Ar, small[..., ch][rs], rcond=None)
                bgs[..., ch] = A @ coef
            bg = cv2.resize(bgs, (W, H), interpolation=cv2.INTER_LINEAR)
        bg = np.maximum(bg, 1.0)

        L = col.sum(axis=2) + 1.0
        Lb = bg.sum(axis=2) + 1.0
        d = col - bg
        dist = np.sqrt(np.einsum("ijk,ijk->ij", d, d))                  # diferença de cor
        dch = col / L[..., None] - bg / Lb[..., None]
        dc = np.sqrt(np.einsum("ijk,ijk->ij", dch, dch))                # tom
        dc[L < float(p.get("chroma_min_luma", 90))] = 0.0          # tom não confiável no quase-preto
        dc = cv2.GaussianBlur(dc, (9, 9), 0)
        ratio = L / Lb                                               # brilho relativo

        def noise(a):
            r = a[ring]
            m = float(np.median(r))
            return m, float(np.median(np.abs(r - m))) * 1.4826 + 1e-4

        md, sd = noise(dist)
        mc, sc = noise(dc)
        mr, sr = noise(ratio)
        t_dist = max(float(p.get("background_min_diff", 25)), md + 6.0 * sd)
        t_dc = mc + 10.0 * sc
        tone = dc > t_dc
        # "mais claro" precisa também de diferença de cor mínima: sobre fundo
        # ESCURO, o clarão de uma peça metálica superexposta deixa o fundo em
        # volta ~5-8% mais claro (diferença ~10 níveis) e não pode virar peça.
        brighter = (ratio > mr + 6.0 * sr) & (dist > 0.6 * t_dist)
        # Supressão de sombra: com LUZ DE FUNDO (fundo muito claro) a peça é uma
        # silhueta escura de mesmo tom — idêntica a uma "sombra" — e não há
        # sombra a suprimir. Com luz de frente (fundo médio/escuro), suprime.
        mode = str(p.get("shadow_suppression", "auto"))
        if mode == "auto":
            backlit = float(np.median(Lb[ring])) > 3 * 170.0
            suppress = not backlit
        else:
            suppress = mode == "sim"
        shadow = ((ratio < 1.0) & ~tone) if suppress else np.zeros_like(tone)
        part = tone | brighter | ((dist > t_dist) & ~shadow)
        mask = part.astype(np.uint8) * 255

        k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        k9 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k5)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k9)

        # contraste p/ refinamento sub-pixel: a sombra é tratada como fundo
        contrast = dist.copy()
        contrast[shadow & (dist <= t_dist * 3)] = 0.0
        # A borda da SILHUETA é onde a peça deixa de parecer fundo. Reflexos
        # dentro da peça metálica (faixa cinza -> brilho saturado) criariam um
        # degrau de contraste maior que a própria borda e puxariam o
        # refinamento sub-pixel para dentro. Limita o contraste ao nível
        # TÍPICO da própria peça (percentil 25 dos pixels internos): uma peça
        # de tom uniforme não é afetada; só o brilho acima disso é cortado.
        inner = cv2.erode(mask, k5) > 0
        if np.count_nonzero(inner) > 50:
            cap = max(float(np.percentile(dist[inner], 25)), t_dist * 3)
            contrast = np.minimum(contrast, cap)
        scale = 255.0 / max(float(np.percentile(contrast[::4, ::4], 99.5)), 1.0)
        return mask, (contrast * scale).astype(np.float32)

    @staticmethod
    def pick_part(contours, shape, min_area, candidates=None):
        """
        Escolhe o MAIOR contorno que NÃO toca a borda da imagem (sujeira ou
        regiões claras no canto da cena são ignoradas).
        Retorna (índice, mensagem); índice = -1 se nenhum servir.
        """
        H, W = shape[:2]
        best, best_area, touching = -1, 0.0, False
        idxs = candidates if candidates is not None else range(len(contours))
        for i in idxs:
            area = cv2.contourArea(contours[i])
            if area < min_area:
                continue
            x, y, w, h = cv2.boundingRect(contours[i])
            if x <= 1 or y <= 1 or x + w >= W - 2 or y + h >= H - 2:
                touching = True
                continue
            if area > best_area:
                best, best_area = i, area
        if best >= 0:
            return best, "OK"
        if touching:
            return -1, "Peça fora do campo de visão (tocando a borda)"
        return -1, "Peça ausente ou muito pequena"

    def _prepare(self, frame_bgr: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        k = int(self.params.get("blur_kernel", 5))
        k = k + 1 if k % 2 == 0 else k
        return cv2.GaussianBlur(gray, (k, k), 0) if k > 1 else gray

    def part_present(self, frame_bgr: np.ndarray) -> bool:
        """
        Há uma peça na imagem? (sem usar fundo capturado: modelo de gradiente
        da moldura). Usado para impedir que o "fundo vazio" seja capturado
        COM a peça — senão, ao retirar a peça, o lugar dela vira uma peça
        fantasma (o fundo vazio fica "diferente" do fundo gravado).
        """
        if frame_bgr is None or frame_bgr.size == 0:
            return False
        mask, _ = self._segment(frame_bgr, self._prepare(frame_bgr), None)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        min_area = 0.5 * float(self.params.get("min_part_area_px", 20000))
        idx, _ = self.pick_part(contours, mask.shape, min_area)
        return idx >= 0

    def analyze(self, frame_bgr: np.ndarray, view: str = "superior", background=None):
        """
        Analisa um quadro. ``view`` = "superior" (topo, etapa fresa) ou
        "lateral" (2 retângulos, etapa torno).
        """
        if frame_bgr is None or frame_bgr.size == 0:
            return (SideFeatures if view == "lateral" else FlangeFeatures)(message="Quadro vazio")
        blurred = self._prepare(frame_bgr)
        mask, contrast = self._segment(frame_bgr, blurred, background)
        if view == "lateral":
            return self.side.analyze(mask, contrast)
        return self._analyze_top(blurred, mask, contrast)

    # ---- planificação automática ---------------------------------------
    @staticmethod
    def planify_affine(outer_cnt: np.ndarray) -> Tuple[Optional[np.ndarray], Optional[float]]:
        """
        A borda externa da flange é um CÍRCULO. Com a câmera inclinada ele
        aparece como ELIPSE (o lado inclinado encurta). Ajusta a elipse ao
        contorno e devolve a transformação afim que ESTICA a imagem na
        direção do eixo menor até a elipse virar círculo (mantém o centro e
        o eixo maior) -> imagem planificada, mesma escala em X e Y.
        Retorna (matriz 2x3, eixo menor / eixo maior) ou (None, None).
        """
        pts = outer_cnt.reshape(-1, 2)
        if len(pts) < 20:
            return None, None
        (cx, cy), (a, b), ang = cv2.fitEllipse(pts.astype(np.float32))
        major, minor = max(a, b), min(a, b)
        if major <= 0 or minor / major < 0.80:
            return None, None          # não é um círculo inclinado: não mexe
        theta = np.radians(ang if a < b else ang + 90.0)   # direção do eixo MENOR
        d = np.array([np.cos(theta), np.sin(theta)])
        L = np.eye(2) + (major / minor - 1.0) * np.outer(d, d)
        c = np.array([cx, cy])
        return np.hstack([L, (c - L @ c)[:, None]]), float(minor / major)

    @staticmethod
    def warp_image(img: np.ndarray, A: np.ndarray, nearest: bool = False) -> np.ndarray:
        return cv2.warpAffine(img, A, (img.shape[1], img.shape[0]),
                              flags=cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_REPLICATE)

    def _analyze_top(self, blurred: np.ndarray, mask: np.ndarray,
                     contrast: np.ndarray, planified: bool = False) -> FlangeFeatures:
        p = self.params
        feats = FlangeFeatures()
        gray = blurred
        contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        if not contours or hierarchy is None:
            feats.message = "Nenhuma peça detectada"
            return feats
        hierarchy = hierarchy[0]

        # ---- 1. Contorno externo: maior contorno sem pai que NÃO toca a borda
        top_level = [i for i in range(len(contours)) if hierarchy[i][3] == -1]
        outer_idx, msg = self.pick_part(contours, gray.shape,
                                        float(p.get("min_part_area_px", 20000)), top_level)
        if outer_idx < 0:
            feats.message = msg
            return feats
        outer_cnt = contours[outer_idx]

        # ---- 1b. Planifica a imagem (elipse -> círculo) e mede de novo nela
        if not planified and p.get("auto_planify", True):
            A, ratio = self.planify_affine(outer_cnt)
            if A is not None:
                f = self._analyze_top(self.warp_image(blurred, A),
                                      self.warp_image(mask, A, nearest=True),
                                      self.warp_image(contrast, A), planified=True)
                f.warp, f.tilt_ratio = A, ratio
                return f

        outer = fit_circle_robust(outer_cnt.reshape(-1, 2))
        if outer is None:
            feats.message = "Falha no ajuste do contorno externo"
            return feats
        # Refinamento sub-pixel pelo gradiente (independe do limiar)
        outer = refine_circle_edge(contrast, outer) or outer
        feats.outer = outer

        # ---- 2. Contornos internos: furo central e furos de fixação
        min_hole_area = float(p.get("min_hole_area_px", 40))
        min_circ = float(p.get("min_hole_circularity", 0.65))
        candidates = []
        child = hierarchy[outer_idx][2]
        while child != -1:
            c = contours[child]
            area = cv2.contourArea(c)
            perim = cv2.arcLength(c, True)
            if area >= min_hole_area and perim > 0 and len(c) >= 5:
                circularity = 4.0 * np.pi * area / (perim * perim)
                circ = fit_circle_robust(c.reshape(-1, 2))
                if circ is not None and circ.r > 0.6 * outer.r:
                    # "furo" quase do tamanho da peça = vão entre um anel de
                    # sombra (bolsão do suporte) e a face da peça, não um furo
                    circ = None
                if circ is not None:
                    circ = refine_circle_edge(contrast, circ) or circ
                    dist = np.hypot(circ.cx - outer.cx, circ.cy - outer.cy)
                    candidates.append((circ, dist, circularity, area))
            child = hierarchy[child][0]  # próximo irmão

        # Furos ESCUROS: com luz de frente, um furo estreito e profundo não
        # mostra o fundo — a câmera vê a parede do furo na sombra, que a
        # diferença de fundo classifica como peça. Procura, dentro do disco,
        # regiões bem mais escuras que o metal ao redor.
        candidates += self._dark_holes(gray, mask, outer, candidates, min_hole_area)

        bore_cands = [c for c in candidates if c[1] < 0.25 * outer.r]
        if bore_cands:
            feats.bore = max(bore_cands, key=lambda c: c[3])[0]

        feats.holes = [
            c[0] for c in candidates
            if 0.30 * outer.r < c[1] < 0.98 * outer.r and c[2] >= min_circ
        ]

        # ---- 2b. Furos PEQUENOS: o contorno pega só o miolo escuro (o borrão
        # da lente esconde a borda). Mede pela LUZ QUE FALTA na região do furo,
        # usando o interior do furo central como "escuro total".
        self._small_hole_diameters(gray, feats)

        # ---- 3. PCD e passo angular dos furos
        if len(feats.holes) >= 3:
            centers = np.array([[h.cx, h.cy] for h in feats.holes])
            feats.pcd = fit_circle(centers)
            ref = feats.pcd if feats.pcd is not None else outer
            ang = np.sort(np.degrees(np.arctan2(centers[:, 1] - ref.cy, centers[:, 0] - ref.cx)) % 360.0)
            diffs = np.diff(np.concatenate([ang, [ang[0] + 360.0]]))
            ideal = 360.0 / len(ang)
            feats.pitch_error_deg = float(np.max(np.abs(diffs - ideal)))

        # ---- 4. Caliper radial para o cubo / hexágono
        self._measure_hub(blurred, feats)

        feats.found = True
        feats.message = "OK"
        return feats

    @staticmethod
    def _small_hole_diameters(gray: np.ndarray, feats, max_px: float = 15.0) -> None:
        """Ø efetivo dos furos menores que ``max_px``: área equivalente pela
        luz que falta (integral do escurecimento), robusta ao borrão."""
        o, b = feats.outer, feats.bore
        small = [i for i, h in enumerate(feats.holes) if h.d < max_px]
        if o is None or b is None or b.r < 4 or not small:
            return
        g = gray.astype(np.float32)
        H, W = g.shape[:2]
        yy, xx = np.mgrid[:H, :W]
        r2o = (xx - o.cx) ** 2 + (yy - o.cy) ** 2
        ring = (r2o < (0.9 * o.r) ** 2) & ((xx - b.cx) ** 2 + (yy - b.cy) ** 2 > (1.5 * b.r) ** 2)
        inside = (xx - b.cx) ** 2 + (yy - b.cy) ** 2 < (0.6 * b.r) ** 2
        if ring.sum() < 50 or inside.sum() < 10:
            return
        metal, dark = float(np.median(g[ring])), float(np.median(g[inside]))
        if metal - dark < 30:
            return                      # contraste insuficiente: mantém o ajuste
        for i in small:
            h = feats.holes[i]
            R = max(h.r, 3.0) + 4.0
            win = (xx - h.cx) ** 2 + (yy - h.cy) ** 2 < R ** 2
            area = float(np.clip((metal - g[win]) / (metal - dark), 0.0, 1.0).sum())
            feats.holes[i] = Circle(h.cx, h.cy, float(np.sqrt(area / np.pi)))

    @staticmethod
    def _dark_holes(gray: np.ndarray, mask: np.ndarray, outer: Circle,
                    existing: list, min_area: float) -> list:
        """Furos vistos como regiões escuras dentro do disco da peça."""
        H, W = gray.shape[:2]
        disk = np.zeros((H, W), np.uint8)
        cv2.circle(disk, (int(round(outer.cx)), int(round(outer.cy))),
                   int(outer.r * 0.97), 255, -1)
        metal = gray[(disk > 0) & (mask > 0)]
        if metal.size < 50:
            return []
        # Furos pequenos (ex.: Ø2,5 mm a ~3 px/mm = 7-8 px) ficam com o centro
        # só ~60% mais escuro que o metal (borrão da lente): limiar em 60% e
        # sem abertura morfológica, que apagaria o furo inteiro. O ruído é
        # descartado pela área mínima e pela circularidade.
        thr = 0.6 * float(np.median(metal))
        dark = ((gray < thr) & (disk > 0) & (mask > 0)).astype(np.uint8) * 255
        contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        found = []
        for c in contours:
            area = cv2.contourArea(c)
            perim = cv2.arcLength(c, True)
            if area < min_area or perim <= 0 or len(c) < 5:
                continue
            circ = fit_circle_robust(c.reshape(-1, 2))
            if circ is None:
                continue
            # furo = mancha CHEIA e bem menor que a peça. Um anel/crescente de
            # sombra (bolsão do suporte) dá um círculo grande e quase vazio.
            if circ.r > 0.6 * outer.r or area < 0.5 * np.pi * circ.r ** 2:
                continue
            if any(np.hypot(circ.cx - e[0].cx, circ.cy - e[0].cy) < max(circ.r, e[0].r)
                   for e in existing):
                continue   # já encontrado pela diferença de fundo
            circ = refine_circle_edge(gray, circ, half_window=min(4.0, 0.6 * circ.r)) or circ
            dist = np.hypot(circ.cx - outer.cx, circ.cy - outer.cy)
            found.append((circ, dist, 4.0 * np.pi * area / (perim * perim), area))
        return found

    def _caliper(self, gray: np.ndarray, feats: FlangeFeatures, cx: float, cy: float):
        """
        Caliper radial a partir do centro (cx, cy): para cada grau, procura a
        borda de maior gradiente entre o furo central e os furos de fixação.
        Retorna (theta_graus, raio_px) ou None.
        """
        outer = feats.outer
        r_max_img = outer.r + np.hypot(cx - outer.cx, cy - outer.cy)
        # Faixa de busca: fora do furo central (que pode estar excêntrico) ...
        if feats.bore is not None:
            r_lo = feats.bore.r * 1.20 + np.hypot(feats.bore.cx - cx, feats.bore.cy - cy)
        else:
            r_lo = 0.15 * outer.r
        # ... e antes dos furos de fixação
        if feats.holes:
            r_hi = 0.95 * min(np.hypot(h.cx - cx, h.cy - cy) - h.r for h in feats.holes)
        else:
            r_hi = 0.85 * outer.r
        if r_hi <= r_lo + 3:
            return None

        n_r = int(np.ceil(r_max_img))       # 1 coluna por pixel de raio
        n_theta = 360                       # 1 linha por grau
        polar = cv2.warpPolar(
            gray.astype(np.float32), (n_r, n_theta), (cx, cy),
            r_max_img, cv2.WARP_POLAR_LINEAR + cv2.INTER_LINEAR,
        )
        scale = r_max_img / n_r            # pixels de raio por coluna
        c_lo, c_hi = int(r_lo / scale), int(r_hi / scale)
        grad = np.abs(np.diff(polar, axis=1))      # gradiente radial
        sub = grad[:, c_lo:c_hi]
        if sub.shape[1] < 3:
            return None

        idx = np.argmax(sub, axis=1)
        peak = sub[np.arange(n_theta), idx]
        valid = peak >= float(self.params.get("caliper_min_gradient", 12.0))
        valid &= (idx > 0) & (idx < sub.shape[1] - 1)
        if valid.sum() < 60:   # precisa de pelo menos 60° de borda visível
            return None

        rows = np.arange(n_theta)[valid]
        i = idx[valid]
        # Interpolação parabólica para precisão sub-pixel
        y0, y1, y2 = sub[rows, i - 1], sub[rows, i], sub[rows, i + 1]
        denom = (y0 - 2 * y1 + y2)
        offset = np.where(np.abs(denom) > 1e-6, 0.5 * (y0 - y2) / denom, 0.0)
        # +0.5: o gradiente diff fica entre as colunas i e i+1
        radius = (c_lo + i + offset + 0.5) * scale
        theta = rows * (360.0 / n_theta)

        # Remove outliers de raio (ex.: reflexos)
        med = np.median(radius)
        mad = np.median(np.abs(radius - med)) + 1e-6
        keep = np.abs(radius - med) < 6 * mad + 2.0
        if keep.sum() < 60:
            return None
        return theta[keep], radius[keep]

    def _measure_hub(self, gray: np.ndarray, feats: FlangeFeatures) -> None:
        """
        Mede o cubo (círculo) / hexágono em DUAS passadas:
          1. caliper centrado no contorno EXTERNO -> pontos da borda;
          2. o círculo ajustado a esses pontos dá o centro real do cubo, e o
             caliper é refeito a partir dele.
        Assim um furo central excêntrico não distorce a medida do hexágono.
        """
        cx, cy = feats.outer.cx, feats.outer.cy
        res = None
        for _ in range(2):
            res = self._caliper(gray, feats, cx, cy)
            if res is None:
                return
            theta, radius = res
            t = np.deg2rad(theta)
            pts = np.column_stack([cx + radius * np.cos(t), cy + radius * np.sin(t)])
            circ = fit_circle_robust(pts)
            if circ is None:
                return
            moved = np.hypot(circ.cx - cx, circ.cy - cy)
            final_center = (cx, cy)
            cx, cy = circ.cx, circ.cy
            if moved < 0.2:
                break
        # resultado da última passada (relativo a final_center)
        theta, radius = res
        fcx, fcy = final_center
        t = np.deg2rad(theta)
        feats.hub_points = np.column_stack([fcx + radius * np.cos(t), fcy + radius * np.sin(t)])
        feats.hub_circle = fit_circle_robust(feats.hub_points)
        feats.hub_center = (fcx, fcy)
        feats.hub_roundness = float(np.std(radius) / max(np.mean(radius), 1e-6))

        across, phi, _ = fit_regular_hexagon(theta, radius)
        feats.hex_across_flats = across
        feats.hex_rotation_deg = phi

    # --------------------------------------------------------- combinação
    @staticmethod
    def median_features(list_feats: List[FlangeFeatures]) -> FlangeFeatures:
        """
        Combina as análises de N quadros tomando a MEDIANA de cada medida.
        Reduz o ruído do sensor da webcam e elimina quadros ruins.
        """
        if list_feats and isinstance(list_feats[0], SideFeatures):
            return SideInspector.median(list_feats)
        good = [f for f in list_feats if f.found]
        if not good:
            return list_feats[-1] if list_feats else FlangeFeatures(message="Sem quadros")
        if len(good) == 1:
            return good[0]

        def med_circle(circles):
            circles = [c for c in circles if c is not None]
            if not circles:
                return None
            arr = np.array([[c.cx, c.cy, c.r] for c in circles])
            m = np.median(arr, axis=0)
            return Circle(*map(float, m))

        def med(vals):
            vals = [v for v in vals if v is not None]
            return float(np.median(vals)) if vals else None

        # Base: o quadro mais recente que tem a quantidade de furos mais frequente
        counts = [len(f.holes) for f in good]
        mode_count = max(set(counts), key=counts.count)
        base = [f for f in good if len(f.holes) == mode_count][-1]

        out = FlangeFeatures(found=True, message="OK")
        out.outer = med_circle([f.outer for f in good])
        out.bore = med_circle([f.bore for f in good])
        out.pcd = med_circle([f.pcd for f in good if len(f.holes) == mode_count])
        out.pitch_error_deg = med([f.pitch_error_deg for f in good if len(f.holes) == mode_count])
        out.hub_circle = med_circle([f.hub_circle for f in good])
        out.hex_across_flats = med([f.hex_across_flats for f in good])
        out.hex_rotation_deg = base.hex_rotation_deg
        out.hub_roundness = med([f.hub_roundness for f in good])
        out.hub_points = base.hub_points
        out.hub_center = base.hub_center
        warps = [f.warp for f in good if f.warp is not None]
        if warps:
            out.warp = np.median(np.stack(warps), axis=0)
            out.tilt_ratio = med([f.tilt_ratio for f in good])

        # Furos: associa cada furo da base ao furo mais próximo nos outros quadros
        holes = []
        for h in base.holes:
            matches = []
            for f in good:
                if not f.holes:
                    continue
                dists = [np.hypot(h.cx - o.cx, h.cy - o.cy) for o in f.holes]
                j = int(np.argmin(dists))
                if dists[j] < max(h.r, 3.0):
                    matches.append(f.holes[j])
            holes.append(med_circle(matches) or h)
        out.holes = holes
        return out

    # ------------------------------------------------------------- desenho
    @staticmethod
    def draw_overlay(frame_bgr: np.ndarray, feats, stage: str = "",
                     ppm: float = 0.0, char_results: Optional[list] = None) -> np.ndarray:
        """
        Desenha as medições sobre uma cópia do quadro (vista lateral ou
        superior). As cotas são SEMPRE em mm; sem calibração aparecem como
        "--- mm" e uma faixa de aviso é desenhada no topo.
        """
        if getattr(feats, "view", "") == "lateral":
            img = SideInspector.draw(frame_bgr, feats, ppm, char_results)
        else:
            warp = getattr(feats, "warp", None)
            if warp is not None:
                # mostra a imagem PLANIFICADA, onde as medidas foram feitas
                frame_bgr = FlangeInspector.warp_image(frame_bgr, warp)
            img = FlangeInspector._draw_top(frame_bgr, feats, stage, ppm, char_results)
            if feats.tilt_ratio is not None:
                tilt = np.degrees(np.arccos(min(1.0, feats.tilt_ratio)))
                cv2.putText(img, f"Imagem planificada (inclinacao {tilt:.1f} graus compensada)",
                            (12, img.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                            (0, 220, 255), 2, cv2.LINE_AA)
        if ppm <= 0:
            img = draw_not_calibrated(img)
        return img

    @staticmethod
    def _draw_top(frame_bgr: np.ndarray, feats: FlangeFeatures, stage: str = "",
                  ppm: float = 0.0, char_results: Optional[list] = None) -> np.ndarray:
        """
        Desenha a sobreposição gráfica sobre uma cópia do quadro.
        ``char_results`` (opcional) é a lista de CharacteristicResult; quando
        fornecida, as cores indicam OK (verde) / NOK (vermelho).
        """
        img = frame_bgr.copy()
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)

        GREEN, RED, YELLOW, CYAN, MAG = (0, 200, 0), (0, 0, 255), (0, 220, 255), (255, 200, 0), (255, 0, 255)
        status = {}
        if char_results:
            status = {c.key: c.ok for c in char_results if c.enabled}

        def col(key, default=CYAN):
            if key in status:
                return GREEN if status[key] else RED
            return default

        def fmt(px):
            # Sem calibração não existe medida em mm: nunca mostra pixels
            return f"{px / ppm:.2f} mm" if ppm > 0 else "--- mm"

        S = 16  # fator de sub-pixel para desenho suave (shift=4)

        def circle(c: Circle, color, thick=2):
            cv2.circle(img, (int(round(c.cx * S)), int(round(c.cy * S))), int(round(c.r * S)),
                       color, thick, cv2.LINE_AA, shift=4)

        if not feats.found:
            cv2.putText(img, feats.message or "Peca nao detectada", (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, RED, 2, cv2.LINE_AA)
            return img

        o = feats.outer
        if stage == "fresa":
            # Após a fresa só os FUROS são inspecionados: o contorno externo é
            # apenas referência (fino, sem cota) e o cubo não é desenhado.
            circle(o, CYAN, 1)
        else:
            circle(o, col("diametro_externo"), 2)
            cv2.putText(img, f"D ext {fmt(o.d)}", (int(o.cx - o.r), int(o.cy - o.r) - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, col("diametro_externo"), 2, cv2.LINE_AA)
        cv2.drawMarker(img, (int(o.cx), int(o.cy)), YELLOW, cv2.MARKER_CROSS, 20, 1, cv2.LINE_AA)

        if feats.bore is not None:
            b = feats.bore
            circle(b, col("diametro_furo_central"), 2)
            if stage != "fresa":      # na fresa as medidas vão no quadro do canto
                cv2.putText(img, f"D furo {fmt(b.d)}", (int(b.cx + b.r) + 5, int(b.cy) + 5),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, col("diametro_furo_central"), 2, cv2.LINE_AA)

        if stage != "fresa":
            if feats.hub_points is not None:
                for x, y in feats.hub_points[::3]:
                    cv2.circle(img, (int(x), int(y)), 1, MAG, -1)
            if feats.hub_circle is not None:
                hcirc = feats.hub_circle
                circle(hcirc, col("diametro_cubo"), 2)
                cv2.putText(img, f"D cubo {fmt(hcirc.d)}",
                            (int(hcirc.cx - hcirc.r), int(hcirc.cy + hcirc.r) + 18),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, col("diametro_cubo"), 2, cv2.LINE_AA)
            if feats.pcd is not None:
                circle(feats.pcd, col("diametro_primitivo", YELLOW), 1)
        hole_tol = None
        if char_results and ppm > 0:
            hole_tol = next((c for c in char_results if c.key == "diametro_furos" and c.enabled), None)
        for n, h in enumerate(feats.holes, start=1):
            if hole_tol is not None:   # cor individual de cada furo
                hcol = GREEN if hole_tol.lower <= h.d / ppm <= hole_tol.upper else RED
            else:
                hcol = col("diametro_furos")
            circle(h, hcol, 2)
            cv2.putText(img, str(n), (int(h.cx + h.r) + 3, int(h.cy - h.r)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, YELLOW, 1, cv2.LINE_AA)
        if stage == "fresa":
            # Quadro de medidas no canto superior esquerdo (como na vista lateral)
            if feats.holes and ppm > 0:
                ds = [h.d / ppm for h in feats.holes]
                furos = f"{min(ds):.2f} a {max(ds):.2f} mm" if len(ds) > 1 else f"{ds[0]:.2f} mm"
            else:
                furos = "---"
            items = [("diametro_furo_central", "D furo central",
                      fmt(feats.bore.d) if feats.bore is not None else "---"),
                     ("quantidade_furos", "Furos", str(len(feats.holes))),
                     ("diametro_furos", "D furos", furos)]
            scale = max(0.55, min(0.9, img.shape[1] / 1600))
            texts = [f"{name}: {val}" for _, name, val in items]
            tw = max(cv2.getTextSize(t, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)[0][0] for t in texts)
            th = cv2.getTextSize("Ag", cv2.FONT_HERSHEY_SIMPLEX, scale, 2)[0][1]
            pad, lh = 10, th + 12
            top = 48 if ppm <= 0 else 10
            box = img.copy()
            cv2.rectangle(box, (8, top), (8 + tw + 2 * pad, top + pad + lh * len(items)), (20, 20, 20), -1)
            img[:] = cv2.addWeighted(box, 0.75, img, 0.25, 0)
            for i, (key, name, val) in enumerate(items):
                cv2.putText(img, f"{name}: {val}", (8 + pad, top + pad + lh * (i + 1) - 6),
                            cv2.FONT_HERSHEY_SIMPLEX, scale, col(key), 2, cv2.LINE_AA)
        return img
