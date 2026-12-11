"""
Model de PLANIFICAÇÃO da imagem com um TABULEIRO XADREZ.

A câmera nunca fica perfeitamente perpendicular ao plano de medição e a lente
da webcam curva as retas (distorção radial, "barril"). Sem correção, 1 mm vale
um número de pixels diferente em cada ponto e em cada direção da imagem: um
círculo vira elipse e a medida depende de onde a peça está.

Com UMA foto de um tabuleiro xadrez de casas conhecidas, colocado no plano de
medição, este módulo calcula:

  1. a distorção radial da lente (k1, k2);
  2. a homografia do plano (perspectiva);
  3. um mapa de remapeamento: imagem da câmera -> imagem PLANIFICADA, em que o
     plano é visto "de frente", com a mesma escala em X e Y e em todo o campo.

A imagem planificada tem o mesmo tamanho e enquadramento da original (só é
"desentortada"), então a peça continua no mesmo lugar da tela. A escala
(px/mm) da imagem planificada sai do próprio tabuleiro.

O relatório traz o ERRO DE MEDIÇÃO da planificação: depois de planificar, a
posição de cada canto do tabuleiro é comparada com a posição ideal (grade
perfeita); o erro médio e o máximo são dados em mm.

Python puro + OpenCV (sem Qt).
"""
from typing import Optional, Tuple

import cv2
import numpy as np


class RectifyError(Exception):
    """Tabuleiro não encontrado ou ajuste sem qualidade."""


def find_chessboard(gray: np.ndarray, cols: int, rows: int) -> Optional[np.ndarray]:
    """Cantos INTERNOS do tabuleiro (cols x rows), sub-pixel. None se não achar."""
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    pattern = (int(cols), int(rows))
    if hasattr(cv2, "findChessboardCornersSB"):
        flags = cv2.CALIB_CB_NORMALIZE_IMAGE | cv2.CALIB_CB_EXHAUSTIVE | cv2.CALIB_CB_ACCURACY
        ok, corners = cv2.findChessboardCornersSB(gray, pattern, flags=flags)
        if ok and corners is not None:
            return corners.reshape(-1, 2).astype(np.float64)
    ok, corners = cv2.findChessboardCorners(
        gray, pattern, cv2.CALIB_CB_ADAPTIVE_THRESH | cv2.CALIB_CB_NORMALIZE_IMAGE)
    if not ok or corners is None:
        return None
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.01)
    corners = cv2.cornerSubPix(gray, corners.astype(np.float32), (7, 7), (-1, -1), crit)
    return corners.reshape(-1, 2).astype(np.float64)


class PlaneRectifier:
    """Planifica quadros de uma câmera fixa (um objeto por etapa)."""

    def __init__(self, size: Tuple[int, int], K: np.ndarray, dist: np.ndarray,
                 H: np.ndarray, ppm: float, report: Optional[dict] = None):
        self.size = (int(size[0]), int(size[1]))          # (largura, altura)
        self.K = np.asarray(K, np.float64).reshape(3, 3)
        self.dist = np.asarray(dist, np.float64).ravel()   # k1, k2, p1, p2, k3
        self.H = np.asarray(H, np.float64).reshape(3, 3)   # sem distorção -> planificada
        self.ppm = float(ppm)                              # px/mm da imagem planificada
        self.report = dict(report or {})
        self._maps = None

    # ------------------------------------------------------------ persistência
    def to_dict(self) -> dict:
        return {"size": list(self.size), "K": self.K.ravel().tolist(),
                "dist": self.dist.tolist(), "H": self.H.ravel().tolist(),
                "ppm": self.ppm, "report": self.report}

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> Optional["PlaneRectifier"]:
        if not d or "H" not in d:
            return None
        try:
            return cls(d["size"], d["K"], d["dist"], d["H"], d["ppm"], d.get("report"))
        except (KeyError, ValueError, TypeError):
            return None

    def matches(self, frame: np.ndarray) -> bool:
        return frame is not None and (frame.shape[1], frame.shape[0]) == self.size

    # ------------------------------------------------------------ aplicação
    def _build_maps(self):
        W, H = self.size
        u, v = np.meshgrid(np.arange(W, dtype=np.float64), np.arange(H, dtype=np.float64))
        pts = np.stack([u.ravel(), v.ravel(), np.ones(u.size)])
        und = np.linalg.inv(self.H) @ pts                   # planificada -> sem distorção
        und = und[:2] / und[2]
        fx, fy, cx, cy = self.K[0, 0], self.K[1, 1], self.K[0, 2], self.K[1, 2]
        x, y = (und[0] - cx) / fx, (und[1] - cy) / fy       # coordenadas normalizadas
        k1, k2 = self.dist[0], self.dist[1]
        k3 = self.dist[4] if self.dist.size > 4 else 0.0
        r2 = x * x + y * y
        radial = 1 + k1 * r2 + k2 * r2 * r2 + k3 * r2 ** 3
        mx = (x * radial * fx + cx).reshape(H, W).astype(np.float32)
        my = (y * radial * fy + cy).reshape(H, W).astype(np.float32)
        self._maps = cv2.convertMaps(mx, my, cv2.CV_16SC2)

    def apply(self, frame: np.ndarray, nearest: bool = False) -> np.ndarray:
        """Imagem planificada (mesmo tamanho). Se o tamanho não bater, devolve o original."""
        if not self.matches(frame):
            return frame
        if self._maps is None:
            self._build_maps()
        return cv2.remap(frame, self._maps[0], self._maps[1],
                         cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE)

    def to_output(self, pts_raw: np.ndarray) -> np.ndarray:
        """Pontos da imagem ORIGINAL -> coordenadas da imagem planificada."""
        pts = np.asarray(pts_raw, np.float64).reshape(-1, 1, 2)
        und = cv2.undistortPoints(pts, self.K, self.dist, P=self.K).reshape(-1, 2)
        h = np.hstack([und, np.ones((len(und), 1))]) @ self.H.T
        return h[:, :2] / h[:, 2:3]

    # ------------------------------------------------------------ cálculo
    @classmethod
    def from_chessboard(cls, frame: np.ndarray, cols: int, rows: int,
                        square_mm: float) -> Tuple["PlaneRectifier", dict]:
        """
        Calcula a planificação a partir de UMA foto do tabuleiro colocado no
        plano de medição. ``cols`` x ``rows`` = cantos INTERNOS (casas - 1).
        Retorna (rectifier, relatório). Lança RectifyError se falhar.
        """
        if frame is None:
            raise RectifyError("A câmera não está enviando imagens.")
        if cols < 3 or rows < 3 or square_mm <= 0:
            raise RectifyError("Informe os cantos internos (mín. 3 x 3) e o tamanho da casa.")
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        Hh, Ww = gray.shape[:2]
        corners = find_chessboard(gray, cols, rows)
        if corners is None:
            raise RectifyError(
                f"Tabuleiro de {cols} x {rows} cantos internos NÃO encontrado.\n"
                "Confira: cantos internos = número de casas - 1 em cada direção; o tabuleiro "
                "inteiro visível, plano, bem iluminado e sem reflexo.")

        # grade ideal do tabuleiro (mm), mesma ordem dos cantos
        gx, gy = np.meshgrid(np.arange(cols), np.arange(rows))
        board = np.column_stack([gx.ravel(), gy.ravel()]).astype(np.float64) * square_mm
        obj3 = np.hstack([board, np.zeros((len(board), 1))]).astype(np.float32)

        # ---- 1. distorção radial (1 foto: centro e foco fixos, só k1/k2)
        f0 = 0.9 * max(Ww, Hh)          # webcam ~ 60° de campo
        K0 = np.array([[f0, 0, Ww / 2.0], [0, f0, Hh / 2.0], [0, 0, 1]], np.float64)
        base = (cv2.CALIB_USE_INTRINSIC_GUESS | cv2.CALIB_FIX_PRINCIPAL_POINT |
                cv2.CALIB_FIX_ASPECT_RATIO | cv2.CALIB_ZERO_TANGENT_DIST |
                cv2.CALIB_FIX_K3 | cv2.CALIB_FIX_FOCAL_LENGTH)
        best = (None, K0.copy(), np.zeros(5))
        for flags in (base | cv2.CALIB_FIX_K2, base):
            try:
                rms, K, dist, _, _ = cv2.calibrateCamera(
                    [obj3], [corners.astype(np.float32).reshape(-1, 1, 2)], (Ww, Hh),
                    K0.copy(), np.zeros(5), flags=flags)
            except cv2.error:
                continue
            dist = dist.ravel()
            plausible = np.all(np.isfinite(dist)) and abs(dist[0]) < 1.0 and abs(dist[1]) < 0.5
            # k2 só é aceito se melhorar MUITO o ajuste (1 foto: evita sobreajuste)
            if plausible and (best[0] is None or rms < 0.8 * best[0]):
                best = (rms, K, dist)
        rms, K, dist = best
        if rms is None:
            rms = float("nan")

        # ---- 2. homografia do plano (cantos sem distorção -> grade ideal)
        und = cv2.undistortPoints(corners.reshape(-1, 1, 2), K, dist, P=K).reshape(-1, 2)
        # escala da saída: tamanho médio da casa na imagem (mantém a resolução)
        d_h = np.linalg.norm(np.diff(und.reshape(rows, cols, 2), axis=1), axis=2).mean()
        d_v = np.linalg.norm(np.diff(und.reshape(rows, cols, 2), axis=0), axis=2).mean()
        s = float((d_h + d_v) / 2.0 / square_mm)            # px/mm da imagem planificada
        if not np.isfinite(s) or s <= 0:
            raise RectifyError("Falha ao calcular a escala do tabuleiro.")
        # posiciona a grade ideal na mesma posição/rotação em que o tabuleiro
        # aparece (só desentorta; não gira nem desloca a imagem)
        ideal = board * s
        A, _ = cv2.estimateAffinePartial2D(ideal.astype(np.float32), und.astype(np.float32),
                                           method=cv2.LMEDS)
        if A is None:
            raise RectifyError("Falha ao calcular a perspectiva do tabuleiro.")
        sc = np.hypot(A[0, 0], A[1, 0])
        R = A[:, :2] / max(sc, 1e-9)                         # só rotação + translação
        ideal = ideal @ R.T + A[:, 2]
        Hm, _ = cv2.findHomography(und, ideal, method=0)
        if Hm is None:
            raise RectifyError("Falha ao calcular a perspectiva do tabuleiro.")

        rect = cls((Ww, Hh), K, dist, Hm, s)
        # ---- 3. ERRO DE MEDIÇÃO: cantos planificados x grade ideal (em mm)
        out = rect.to_output(corners)
        err_mm = np.linalg.norm(out - ideal, axis=1) / s
        # erro de DISTÂNCIA: tamanho de cada casa medido na imagem planificada
        grid = out.reshape(rows, cols, 2)
        sq = np.concatenate([np.linalg.norm(np.diff(grid, axis=1), axis=2).ravel(),
                             np.linalg.norm(np.diff(grid, axis=0), axis=2).ravel()]) / s
        report = {
            "pattern": [int(cols), int(rows)],
            "square_mm": float(square_mm),
            "ppm": round(s, 5),
            "rms_px": round(float(rms), 4) if np.isfinite(rms) else None,
            "mean_err_mm": round(float(err_mm.mean()), 4),
            "max_err_mm": round(float(err_mm.max()), 4),
            "square_err_mm": round(float(np.abs(sq - square_mm).max()), 4),
            "k1": round(float(dist[0]), 5),
            "k2": round(float(dist[1]), 5),
            "tilt_deg": round(cls._tilt_deg(K, cv2.findHomography(board, und, 0)[0]), 2),
        }
        rect.report = report
        return rect, report

    @staticmethod
    def _tilt_deg(K: np.ndarray, H_board: Optional[np.ndarray]) -> float:
        """Inclinação da câmera em relação à normal do plano (graus)."""
        if H_board is None:
            return float("nan")
        M = np.linalg.inv(K) @ H_board
        r1, r2 = M[:, 0], M[:, 1]
        r1, r2 = r1 / np.linalg.norm(r1), r2 / np.linalg.norm(r2)
        n = np.cross(r1, r2)
        n /= np.linalg.norm(n)
        return float(np.degrees(np.arccos(min(1.0, abs(n[2])))))
