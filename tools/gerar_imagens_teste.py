"""
Gera imagens sintéticas da flange (vista de topo) para testar o sistema
SEM câmera. As dimensões são dadas em mm e convertidas com uma escala
conhecida (px/mm), então dá para verificar se o sistema mede corretamente.

Uso:
    python tools/gerar_imagens_teste.py            # gera em imagens_teste/
    python tools/gerar_imagens_teste.py --ppm 9.5  # outra escala

Depois, em Configurações > Câmera, coloque como fonte o caminho de uma
dessas imagens (ex.: imagens_teste/fresa_ok.png).
Para calibrar use, com referência = 60 mm (ou o valor de --ref):
  - etapa Torno (vista lateral):    imagens_teste/referencia_lateral.png
  - etapa Fresa (vista superior):   imagens_teste/referencia_superior.png
"""
import argparse
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from models.image_io import imwrite  # noqa: E402  (aceita caminhos com acentos)

SS = 8  # super-amostragem para bordas com anti-aliasing realista


def _draw_flange(ppm, outer_d, bore_d, hub_d=None, hex_af=None, hex_rot=0.0,
                 holes_d=None, pcd=None, n_holes=6, hole_shift=None,
                 bore_offset=(0.0, 0.0), size=(1280, 720), noise=3.0, seed=0):
    W, H = size
    big = np.full((H * SS, W * SS), 35, np.uint8)        # fundo escuro fosco
    cx, cy = W * SS / 2 + 13.3, H * SS / 2 - 7.7          # centro fora da grade de pixels
    k = ppm * SS

    def circ(x, y, d, val):
        cv2.circle(big, (int(round(x)), int(round(y))), int(round(d / 2 * k)), int(val), -1, cv2.LINE_8)

    circ(cx, cy, outer_d, 165)                            # face da flange
    if hex_af is not None:                                # cubo hexagonal (fresado)
        rc = hex_af / 2 / np.cos(np.deg2rad(30)) * k
        pts = [[cx + rc * np.cos(np.deg2rad(hex_rot + 60 * i)),
                cy + rc * np.sin(np.deg2rad(hex_rot + 60 * i))] for i in range(6)]
        cv2.fillPoly(big, [np.array(pts, np.int32)], 215)
    elif hub_d is not None:                               # cubo cilíndrico (torneado)
        circ(cx, cy, hub_d, 215)
    if holes_d is not None and pcd is not None:
        for i in range(n_holes):
            ang = np.deg2rad(90 + 360.0 / n_holes * i + (hole_shift[i] if hole_shift else 0))
            d = holes_d[i] if isinstance(holes_d, (list, tuple)) else holes_d
            circ(cx + pcd / 2 * k * np.cos(ang), cy + pcd / 2 * k * np.sin(ang), d, 35)
    circ(cx + bore_offset[0] * k, cy + bore_offset[1] * k, bore_d, 35)

    img = cv2.resize(big, (W, H), interpolation=cv2.INTER_AREA)
    img = cv2.GaussianBlur(img, (3, 3), 0.8)               # desfoque da lente
    rng = np.random.default_rng(seed)
    img = np.clip(img.astype(np.float32) + rng.normal(0, noise, img.shape), 0, 255).astype(np.uint8)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def _draw_side(ppm, flange_w=60.0, flange_h=8.0, hub_w=30.0, hub_h=10.0, hub_offset=0.0,
               angle_deg=0.0, hub_on_top=True, size=(1280, 720), noise=3.0, seed=1,
               extra_step=None):
    """
    Vista LATERAL com luz de fundo (backlight): fundo claro, silhueta escura
    formada por 2 retângulos (flange + cubo).
    """
    W, H = size
    big = np.full((H * SS, W * SS), 225, np.uint8)
    k = ppm * SS
    cx, cy = W * SS / 2 + 11.3, H * SS / 2 + 5.9
    total = flange_h + hub_h
    sign = 1 if hub_on_top else -1
    # y do ombro, com a peça centralizada verticalmente
    y_base = cy + sign * total / 2 * k          # face livre da flange
    y_sh = y_base - sign * flange_h * k          # ombro
    y_top = y_sh - sign * hub_h * k              # topo do cubo
    rects = [
        (cx - flange_w / 2 * k, cx + flange_w / 2 * k, y_base, y_sh),
        (cx + hub_offset * k - hub_w / 2 * k, cx + hub_offset * k + hub_w / 2 * k, y_sh, y_top),
    ]
    if extra_step is not None:        # 3º degrau (largura, altura) após o cubo
        ew, eh = extra_step
        rects.append((cx - ew / 2 * k, cx + ew / 2 * k, y_top, y_top - sign * eh * k))
    rot = cv2.getRotationMatrix2D((cx, cy), angle_deg, 1.0)
    for x0, x1, ya, yb in rects:
        pts = np.array([[x0, ya], [x1, ya], [x1, yb], [x0, yb]], np.float64)
        pts = (rot[:, :2] @ pts.T).T + rot[:, 2]
        cv2.fillPoly(big, [np.round(pts).astype(np.int32)], 25)
    img = cv2.resize(big, (W, H), interpolation=cv2.INTER_AREA)
    img = cv2.GaussianBlur(img, (3, 3), 0.8)
    rng = np.random.default_rng(seed)
    img = np.clip(img.astype(np.float32) + rng.normal(0, noise, img.shape), 0, 255).astype(np.uint8)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def _draw_side_frontlight(with_part=True, with_shadow=True, ppm=6.0, seed=0, W=1280, H=720):
    """
    Vista lateral com LUZ DE FRENTE (como na bancada do laboratório):
    fundo claro em cima e escuro embaixo (transição escondida atrás da peça),
    peça de 3 degraus deitada com a metade de baixo escura e SOMBRA embaixo.
    Medidas: Ø30 x 40, Ø22 x 8, Ø16 x 14 mm (total 62 mm).
    Use com o fundo vazio (with_part=False, with_shadow=False) para testar o
    botão "Capturar fundo".
    """
    rng=np.random.default_rng(seed)
    yy=np.arange(H*SS)[:,None]/SS
    top=np.array([119,112,113],np.float32); bot=np.array([42,50,72],np.float32)
    t=np.clip((yy-380)/30.0,0,1)[...,None]          # "parede" clara / "mesa" escura (y=380..410)
    big = np.broadcast_to(top*(1-t)+bot*t,(H*SS,W*SS,3)).copy()
    k=ppm*SS; cx=640*SS; cy=360*SS
    steps=[(30,40),(22,8),(16,14)]                     # (diâmetro, comprimento) mm, eixo horizontal
    x=cx-31*k
    if with_shadow:   # sombra sob a peça (mesmo tom do fundo, mais escura)
        y0=int(cy+15*k); cv2.rectangle(big,(int(x),y0),(int(x+62*k),int(y0+5*k)),(0,0,0),-1)
        sh=big.copy(); 
    if with_part:
        for d,l in steps:
            x0,x1=int(x),int(x+l*k); y0,y1=int(cy-d/2*k),int(cy+d/2*k)
            for yi in range(y0,y1):
                u=(yi-y0)/(y1-y0)                       # 0 = topo, 1 = base
                if u<0.35: c=np.array([250,248,240])
                elif u<0.6: c=np.array([205,195,185])*(1-(u-0.35)/0.25)+np.array([150,160,160])*((u-0.35)/0.25)
                else: c=np.array([150,160,160])*(1-(u-0.6)/0.4)+np.array([92,118,122])*((u-0.6)/0.4)
                big[yi,x0:x1]=c
            x+=l*k
    if with_shadow:
        m=np.zeros(big.shape[:2],np.uint8); y0=int(cy+15*k); cv2.rectangle(m,(int(cx-31*k),y0),(int(cx+31*k),int(y0+5*k)),255,-1)
        if with_part:
            pm=np.zeros_like(m); xx=cx-31*k
            for d,l in steps: cv2.rectangle(pm,(int(xx),int(cy-d/2*k)),(int(xx+l*k),int(cy+d/2*k)),255,-1); xx+=l*k
            m[pm>0]=0
        bgv=np.broadcast_to(top*(1-t)+bot*t,(H*SS,W*SS,3))
        big[m>0]=bgv[m>0]*0.35
    img=cv2.resize(big,(W,H),interpolation=cv2.INTER_AREA)
    img=cv2.GaussianBlur(img,(3,3),0.8)+rng.normal(0,3,(H,W,3))
    return np.clip(img,0,255).astype(np.uint8)



def draw_chessboard_view(cols_sq=10, rows_sq=7, square_mm=20.0, tilt_deg=0.0, k1=0.0,
                         board=True, circles=(), W=1280, H=720, dist_mm=320.0):
    """
    Tabuleiro xadrez (``cols_sq`` x ``rows_sq`` CASAS) num plano visto por uma
    câmera pinhole INCLINADA de ``tilt_deg`` e com distorção radial ``k1``
    (como a lente da webcam). ``circles`` = [(x_mm, y_mm, d_mm), ...] no
    mesmo plano (coordenadas do canto do tabuleiro, com 40 mm de margem).
    ``board=False`` desenha só os círculos (mesma pose da câmera).
    """
    s0 = 4.0                                            # px/mm do plano
    pw_mm, ph_mm = cols_sq * square_mm + 80, rows_sq * square_mm + 80
    plane = np.full((int(ph_mm * s0), int(pw_mm * s0)), 200, np.uint8)
    if board:
        for i in range(rows_sq):
            for j in range(cols_sq):
                if (i + j) % 2 == 0:
                    x0, y0 = int((40 + j * square_mm) * s0), int((40 + i * square_mm) * s0)
                    plane[y0:y0 + int(square_mm * s0), x0:x0 + int(square_mm * s0)] = 30
    for x, y, d in circles:
        cv2.circle(plane, (int(x * s0), int(y * s0)), int(d / 2 * s0), 40, -1, cv2.LINE_AA)
    f = 0.9 * W
    a = np.deg2rad(tilt_deg)
    R = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    R = cv2.Rodrigues(np.array([0.0, 0.0, np.deg2rad(4.0)]))[0] @ R
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1]])
    t = np.array([0, 0, dist_mm]) - R @ np.array([pw_mm / 2, ph_mm / 2, 0])
    Hm = K @ np.column_stack([R[:, 0], R[:, 1], t]) @ np.diag([1 / s0, 1 / s0, 1])
    img = cv2.warpPerspective(plane, Hm, (W, H), borderValue=200, flags=cv2.INTER_AREA)
    if k1:
        cx, cy = W / 2, H / 2
        u, v = np.meshgrid(np.arange(W, dtype=np.float64), np.arange(H, dtype=np.float64))
        x, y = (u - cx) / f, (v - cy) / f
        xu, yu = x.copy(), y.copy()
        for _ in range(20):                             # inverte x_d = x_u (1 + k1 r²)
            r2 = xu * xu + yu * yu
            xu, yu = x / (1 + k1 * r2), y / (1 + k1 * r2)
        img = cv2.remap(img, (xu * f + cx).astype(np.float32), (yu * f + cy).astype(np.float32),
                        cv2.INTER_LINEAR, borderValue=200)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def generate(out_dir="imagens_teste", ppm=10.0, ref=60.0):
    os.makedirs(out_dir, exist_ok=True)
    nominal = dict(outer_d=60.0, bore_d=12.0)
    imgs = {
        # Referências para calibração: topo (Ø conhecido) e lateral (largura conhecida)
        "referencia_superior": _draw_flange(ppm, ref, 12.0, hub_d=30.0),
        "referencia_lateral": _draw_side(ppm, flange_w=ref),
        # Após o torno — VISTA LATERAL (2 retângulos)
        "torno_ok": _draw_side(ppm),
        "torno_ok_inclinada": _draw_side(ppm, angle_deg=2.0, seed=4),
        "torno_ok_invertida": _draw_side(ppm, hub_on_top=False, seed=5),
        "torno_nok_cubo": _draw_side(ppm, hub_w=31.0),
        "torno_nok_espessura": _draw_side(ppm, flange_h=8.6),
        "torno_nok_altura_cubo": _draw_side(ppm, hub_h=10.5),
        "torno_nok_desalinhado": _draw_side(ppm, hub_offset=0.6),
        # peça de 3 degraus deitada e girada (como a peça de teste do laboratório)
        "torno_3degraus_girada": _draw_side(ppm, flange_w=24.0, flange_h=30.0, hub_w=18.0,
                                            hub_h=10.0, extra_step=(12.0, 12.0), angle_deg=-58.0),
        # luz de frente: frame com a peça + fundo vazio (botão "Capturar fundo")
        "torno_luz_frente": _draw_side_frontlight(True, True, seed=1),
        "fundo_vazio_luz_frente": _draw_side_frontlight(False, False, seed=2),
        # Após a fresadora — VISTA SUPERIOR
        # (cubo CILÍNDRICO; após a fresa só os furos são inspecionados)
        "fresa_ok": _draw_flange(ppm, **nominal, hub_d=26.0, holes_d=5.0, pcd=46.0),
        "fresa_nok_excentrico": _draw_flange(ppm, **nominal, hub_d=26.0, holes_d=5.0, pcd=46.0,
                                             bore_offset=(0.4, 0.2)),
        "fresa_nok_furo": _draw_flange(ppm, **nominal, hub_d=26.0, holes_d=[5, 5, 5, 5.6, 5, 5], pcd=46.0),
        "fresa_nok_faltando_furo": _draw_flange(ppm, **nominal, hub_d=26.0, holes_d=5.0, pcd=46.0, n_holes=5),
        "fresa_nok_furo_central": _draw_flange(ppm, outer_d=60.0, bore_d=12.6, hub_d=26.0,
                                               holes_d=5.0, pcd=46.0),
        "fresa_nok_passo": _draw_flange(ppm, **nominal, hub_d=26.0, holes_d=5.0, pcd=46.0,
                                        hole_shift=[0, 0, 2.5, 0, 0, 0]),
    }
    for name, img in imgs.items():
        if not imwrite(os.path.join(out_dir, f"{name}.png"), img):
            raise OSError(f"não foi possível gravar {name}.png em {out_dir}")
    return {n: os.path.join(out_dir, f"{n}.png") for n in imgs}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Gera imagens sintéticas da flange")
    ap.add_argument("--out", default="imagens_teste")
    ap.add_argument("--ppm", type=float, default=10.0, help="escala px/mm (padrão 10)")
    ap.add_argument("--ref", type=float, default=60.0, help="Ø do disco de referência (mm)")
    a = ap.parse_args()
    for n, p in generate(a.out, a.ppm, a.ref).items():
        print(f"  {n:28s} -> {p}")
