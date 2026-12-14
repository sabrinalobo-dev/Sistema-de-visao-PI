"""
View: desenho esquemático da peça com a posição de cada tolerância.

Usado na aba Configurações > Tolerâncias. Cada cota recebe uma LETRA que
também aparece na linha correspondente da tabela de tolerâncias:

- torno (vista LATERAL): flange + cubo vistos de lado (2 retângulos);
- fresa (vista SUPERIOR): só os furos são inspecionados — furo central
  e os 6 furos de fixação.

Desenhado com QPainter (sem arquivos de imagem), escala com o widget.
"""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

# Letra de cada característica (mesma letra na tabela)
DIAGRAM_LETTERS = {
    "torno": {
        "largura_flange": "A",
        "altura_flange": "B",
        "largura_cubo": "C",
        "altura_cubo": "D",
        "altura_total": "E",
        "desalinhamento_cubo": "F",
    },
    "fresa": {
        "diametro_furo_central": "A",
        "diametro_furos": "B",
        "quantidade_furos": "C",
    },
}

PART_FILL = QColor("#4a5563")
PART_EDGE = QColor("#aab4c2")
DIM = QColor("#f0c040")        # cotas inspecionadas
REF = QColor("#5f6b7a")        # referência (não inspecionado)
TEXT = QColor("#e6e9ee")
MUTED = QColor("#8b95a3")
HOLE = QColor("#15181d")


class PartDiagram(QWidget):
    """Desenho da peça para a etapa ``stage`` ("torno" ou "fresa")."""

    def __init__(self, stage: str, parent=None):
        super().__init__(parent)
        self.stage = stage
        self.setMinimumSize(420, 300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _arrow_head(p: QPainter, tip: QPointF, direction: QPointF, size=7.0):
        n = math.hypot(direction.x(), direction.y()) or 1.0
        ux, uy = direction.x() / n, direction.y() / n
        left = QPointF(tip.x() - size * ux + size * 0.45 * uy, tip.y() - size * uy - size * 0.45 * ux)
        right = QPointF(tip.x() - size * ux - size * 0.45 * uy, tip.y() - size * uy + size * 0.45 * ux)
        p.setBrush(QBrush(DIM))
        p.drawPolygon(QPolygonF([tip, left, right]))
        p.setBrush(Qt.NoBrush)

    def _dim(self, p: QPainter, a: QPointF, b: QPointF):
        """Linha de cota com setas nas duas pontas."""
        p.setPen(QPen(DIM, 1.6))
        p.drawLine(a, b)
        self._arrow_head(p, b, b - a)
        self._arrow_head(p, a, a - b)

    @staticmethod
    def _ext(p: QPainter, a: QPointF, b: QPointF):
        """Linha de chamada (fina, tracejada)."""
        p.setPen(QPen(DIM, 1.0, Qt.DashLine))
        p.drawLine(a, b)

    @staticmethod
    def _tag(p: QPainter, c: QPointF, letter: str):
        """Letra dentro de um círculo amarelo."""
        r = 11
        p.setPen(QPen(DIM, 1.5))
        p.setBrush(QBrush(QColor("#2a2410")))
        p.drawEllipse(c, r, r)
        p.setBrush(Qt.NoBrush)
        f = QFont(p.font())
        f.setBold(True)
        f.setPointSize(10)
        p.setFont(f)
        p.setPen(DIM)
        p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, letter)

    @staticmethod
    def _caption(p: QPainter, rect: QRectF, text: str, color=MUTED, size=9):
        f = QFont(p.font())
        f.setBold(False)
        f.setPointSize(size)
        p.setFont(f)
        p.setPen(color)
        p.drawText(rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, text)

    # ------------------------------------------------------------ desenho
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#1a1e24"))
        p.setPen(QPen(QColor("#323a45"), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if self.stage == "torno":
            self._paint_torno(p)
        else:
            self._paint_fresa(p)
        p.end()

    def _paint_torno(self, p: QPainter):
        W, H = self.width(), self.height()
        self._caption(p, QRectF(10, 6, W - 20, 20), "Vista LATERAL da peça após o torno")
        # Proporções da peça (flange 60 x 8, cubo 30 x 10) desenhadas em escala livre
        cx = W * 0.44
        base = H - 92                      # base da flange
        fw, fh = min(W * 0.52, 330), 46    # flange
        hw, hh = fw * 0.5, 58              # cubo
        off = 6                            # desalinhamento exagerado para visualização
        flange = QRectF(cx - fw / 2, base - fh, fw, fh)
        hub = QRectF(cx - hw / 2 + off, base - fh - hh, hw, hh)
        p.setPen(QPen(PART_EDGE, 1.5))
        p.setBrush(QBrush(PART_FILL))
        p.drawRect(flange)
        p.drawRect(hub)
        p.setBrush(Qt.NoBrush)

        # A — largura flange (abaixo)
        y = base + 22
        self._ext(p, QPointF(flange.left(), base), QPointF(flange.left(), y + 4))
        self._ext(p, QPointF(flange.right(), base), QPointF(flange.right(), y + 4))
        self._dim(p, QPointF(flange.left(), y), QPointF(flange.right(), y))
        self._tag(p, QPointF(cx, y + 16), "A")

        # C — largura cubo (acima)
        y = hub.top() - 18
        self._ext(p, QPointF(hub.left(), hub.top()), QPointF(hub.left(), y - 4))
        self._ext(p, QPointF(hub.right(), hub.top()), QPointF(hub.right(), y - 4))
        self._dim(p, QPointF(hub.left(), y), QPointF(hub.right(), y))
        self._tag(p, QPointF(hub.left() - 16, y), "C")

        # B — altura flange / D — altura cubo / E — altura total (à direita)
        xb = flange.right() + 22
        self._ext(p, QPointF(flange.right(), flange.top()), QPointF(xb + 4, flange.top()))
        self._ext(p, QPointF(flange.right(), base), QPointF(xb + 4, base))
        self._dim(p, QPointF(xb, flange.top()), QPointF(xb, base))
        self._tag(p, QPointF(xb + 18, flange.center().y()), "B")

        xd = hub.right() + 22
        self._ext(p, QPointF(hub.right(), hub.top()), QPointF(xd + 4, hub.top()))
        self._dim(p, QPointF(xd, hub.top()), QPointF(xd, flange.top()))
        self._tag(p, QPointF(xd + 18, hub.center().y()), "D")

        xe = xb + 48
        self._ext(p, QPointF(xd + 4, hub.top()), QPointF(xe + 4, hub.top()))
        self._ext(p, QPointF(xb + 4, base), QPointF(xe + 4, base))
        self._dim(p, QPointF(xe, hub.top()), QPointF(xe, base))
        self._tag(p, QPointF(xe + 18, (hub.top() + base) / 2), "E")

        # F — desalinhamento: eixo da flange x eixo do cubo
        p.setPen(QPen(QColor("#7fb3ff"), 1.0, Qt.DashDotLine))
        p.drawLine(QPointF(cx, hub.top() - 6), QPointF(cx, base + 6))
        p.setPen(QPen(QColor("#ff9a7f"), 1.0, Qt.DashDotLine))
        p.drawLine(QPointF(hub.center().x(), hub.top() - 6), QPointF(hub.center().x(), base + 6))
        ym = hub.top() + 14
        self._dim(p, QPointF(cx - 14, ym), QPointF(cx, ym))
        self._dim(p, QPointF(hub.center().x() + 14, ym), QPointF(hub.center().x(), ym))
        self._tag(p, QPointF(cx - 30, ym), "F")

        self._caption(p, QRectF(10, H - 34, W - 20, 32),
                      "F = distância entre o eixo da flange (azul) e o eixo do cubo (laranja)")

    def _paint_fresa(self, p: QPainter):
        W, H = self.width(), self.height()
        self._caption(p, QRectF(10, 6, W - 20, 20),
                      "Vista SUPERIOR da peça após a fresa — só os furos são inspecionados")
        cx, cy = W * 0.40, H * 0.50
        R = min(H * 0.36, W * 0.30)       # Ø externo (referência)
        r_hub = R * 0.50                   # cubo (círculo)
        r_bore = R * 0.20                  # furo central
        r_pcd = R * 0.77                   # círculo dos furos
        r_hole = R * 0.09                  # furos de fixação
        c = QPointF(cx, cy)

        p.setPen(QPen(PART_EDGE, 1.5))
        p.setBrush(QBrush(PART_FILL))
        p.drawEllipse(c, R, R)
        p.setBrush(QBrush(QColor("#5a6575")))
        p.setPen(QPen(PART_EDGE, 1.2))
        p.drawEllipse(c, r_hub, r_hub)     # cubo: círculo (não inspecionado)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(REF, 1.0, Qt.DashLine))
        p.drawEllipse(c, r_pcd, r_pcd)

        # furo central
        p.setPen(QPen(DIM, 2.0))
        p.setBrush(QBrush(HOLE))
        p.drawEllipse(c, r_bore, r_bore)
        # 6 furos numerados
        f = QFont(p.font())
        f.setPointSize(8)
        f.setBold(True)
        holes = []
        for k in range(6):
            ang = math.radians(90 + 60 * k)
            hc = QPointF(cx + r_pcd * math.cos(ang), cy + r_pcd * math.sin(ang))
            holes.append(hc)
            p.setPen(QPen(DIM, 2.0))
            p.setBrush(QBrush(HOLE))
            p.drawEllipse(hc, r_hole, r_hole)
            p.setFont(f)
            p.setPen(TEXT)
            lp = QPointF(cx + (r_pcd + r_hole + 9) * math.cos(ang),
                         cy + (r_pcd + r_hole + 9) * math.sin(ang))
            p.drawText(QRectF(lp.x() - 8, lp.y() - 8, 16, 16), Qt.AlignCenter, str(k + 1))
        p.setBrush(Qt.NoBrush)

        # A — Ø furo central (cota no diâmetro)
        self._dim(p, QPointF(cx - r_bore, cy), QPointF(cx + r_bore, cy))
        self._ext(p, QPointF(cx + r_bore, cy), QPointF(cx + R + 30, cy - R * 0.05))
        self._tag(p, QPointF(cx + R + 44, cy - R * 0.05), "A")

        # B — Ø dos furos (cota num furo, à direita em cima)
        h = holes[4]   # furo superior direito
        self._dim(p, QPointF(h.x() - r_hole, h.y()), QPointF(h.x() + r_hole, h.y()))
        self._ext(p, QPointF(h.x() + r_hole, h.y()), QPointF(cx + R + 30, cy - R * 0.62))
        self._tag(p, QPointF(cx + R + 44, cy - R * 0.62), "B")

        # C — quantidade de furos
        self._ext(p, QPointF(holes[1].x() + r_hole, holes[1].y()), QPointF(cx + R + 30, cy + R * 0.55))
        self._tag(p, QPointF(cx + R + 44, cy + R * 0.55), "C")

        tx = cx + R + 62
        self._caption(p, QRectF(tx, cy - R * 0.62 - 9, W - tx - 6, 36), "Ø de cada um dos 6 furos", TEXT)
        self._caption(p, QRectF(tx, cy - R * 0.05 - 9, W - tx - 6, 36), "Ø furo central", TEXT)
        self._caption(p, QRectF(tx, cy + R * 0.55 - 9, W - tx - 6, 36), "Quantidade de furos (6)", TEXT)
        self._caption(p, QRectF(10, H - 34, W - 20, 32),
                      "Contorno externo e cubo (cinza) = só referência, não são inspecionados")
