"""
Gera um TABULEIRO XADREZ em PNG, em tamanho real, para imprimir e usar em
Calibração → "2. Planificação com tabuleiro xadrez".

O PNG leva a resolução (DPI) gravada: imprimindo em 100% ("tamanho real",
SEM "ajustar à página"), cada casa sai com o tamanho exato em mm. Confira com
uma régua na barra de 100 mm impressa no rodapé e, na Calibração, informe o
tamanho da casa MEDIDO com paquímetro.

    python tools/gerar_tabuleiro.py                      # A4, 10 x 7 casas de 25 mm
    python tools/gerar_tabuleiro.py --casa-mm 35 --casas-h 7 --casas-v 5
    python tools/gerar_tabuleiro.py --papel A3 --casa-mm 35
"""
import argparse
import os
import struct
import sys
import zlib

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from models.image_io import imwrite  # noqa: E402  (aceita caminhos com acentos)

PAPERS = {"A4": (297.0, 210.0), "A3": (420.0, 297.0)}   # paisagem (mm)


def _png_with_dpi(path: str, dpi: int) -> None:
    """Grava o bloco pHYs (pixels por metro) no PNG -> tamanho real ao imprimir."""
    with open(path, "rb") as f:
        data = f.read()
    ppm = int(round(dpi / 0.0254))
    body = struct.pack(">IIB", ppm, ppm, 1)
    chunk = struct.pack(">I", len(body)) + b"pHYs" + body
    chunk += struct.pack(">I", zlib.crc32(b"pHYs" + body) & 0xFFFFFFFF)
    i = data.index(b"IHDR") - 4
    ihdr_end = i + 8 + struct.unpack(">I", data[i:i + 4])[0] + 4   # tamanho+tipo+dados+crc
    data = data[:ihdr_end] + chunk + data[ihdr_end:]
    with open(path, "wb") as f:
        f.write(data)


def _draw_texts(img: np.ndarray, items) -> np.ndarray:
    """Textos com acentos (Pillow, se instalado); senão, sem acentos (OpenCV)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        pil = Image.fromarray(img)
        draw = ImageDraw.Draw(pil)
        for (x, y), text, size in items:
            try:
                font = ImageFont.truetype("arial.ttf", size)
            except OSError:
                font = ImageFont.load_default()
            draw.text((x, y), text, fill=0, font=font)
        return np.array(pil)
    except ImportError:
        import unicodedata
        for (x, y), text, size in items:
            plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
            cv2.putText(img, plain, (x, y + size), cv2.FONT_HERSHEY_SIMPLEX, size / 30.0, 0, 2,
                        cv2.LINE_AA)
        return img


def make_board(cols: int = 10, rows: int = 7, square_mm: float = 25.0, paper: str = "A4",
               dpi: int = 300) -> np.ndarray:
    pw_mm, ph_mm = PAPERS[paper]
    px = dpi / 25.4                                   # pixels por mm
    W, H = int(round(pw_mm * px)), int(round(ph_mm * px))
    bw, bh = cols * square_mm, rows * square_mm
    if bw > pw_mm - 20 or bh > ph_mm - 30:
        raise ValueError(f"Tabuleiro de {bw:.0f} x {bh:.0f} mm não cabe no papel {paper} "
                         f"({pw_mm:.0f} x {ph_mm:.0f} mm) com margens. Use casas menores ou papel maior.")
    img = np.full((H, W), 255, np.uint8)
    x0, y0 = (pw_mm - bw) / 2, (ph_mm - bh) / 2       # tabuleiro centralizado (mm)
    for i in range(rows):
        for j in range(cols):
            if (i + j) % 2 == 0:
                a = (int(round((x0 + j * square_mm) * px)), int(round((y0 + i * square_mm) * px)))
                b = (int(round((x0 + (j + 1) * square_mm) * px)) - 1,
                     int(round((y0 + (i + 1) * square_mm) * px)) - 1)
                cv2.rectangle(img, a, b, 0, -1)

    # barra de 100 mm para conferir a impressão
    yb = int(round((y0 + bh + 6) * px))
    xb0, xb1 = int(round(x0 * px)), int(round((x0 + 100) * px))
    cv2.line(img, (xb0, yb), (xb1, yb), 0, 3)
    for k in range(11):
        xk = int(round((x0 + 10 * k) * px))
        cv2.line(img, (xk, yb - (25 if k % 5 == 0 else 12)), (xk, yb), 0, 3)

    fs = int(3.2 * px)                                # ~3,2 mm de altura de letra
    texts = [
        ((int(x0 * px), int((y0 - 9) * px)),
         f"Tabuleiro de calibração — {cols} x {rows} casas de {square_mm:g} mm  "
         f"(cantos internos: {cols - 1} x {rows - 1})", fs),
        ((int(x0 * px), int((y0 - 5) * px)),
         "Imprima em 100% / TAMANHO REAL (sem 'ajustar à página'). Cole numa placa PLANA e rígida, sem dobras.",
         int(fs * 0.8)),
        ((xb1 + int(4 * px), yb - int(4 * px)),
         f"100 mm — confira com régua. Na Calibração informe: {cols} x {rows} casas, "
         f"casa = {square_mm:g} mm (ou o valor medido).", int(fs * 0.8)),
    ]
    return _draw_texts(img, texts)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--casas-h", type=int, default=10, help="casas na horizontal (padrão 10)")
    ap.add_argument("--casas-v", type=int, default=7, help="casas na vertical (padrão 7)")
    ap.add_argument("--casa-mm", type=float, default=25.0, help="lado da casa em mm (padrão 25)")
    ap.add_argument("--papel", choices=sorted(PAPERS), default="A4")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--saida", default=None, help="arquivo PNG de saída")
    a = ap.parse_args()
    out = a.saida or os.path.join(
        ROOT, "docs", f"tabuleiro_{a.papel}_{a.casas_h}x{a.casas_v}_casa{a.casa_mm:g}mm.png")
    img = make_board(a.casas_h, a.casas_v, a.casa_mm, a.papel, a.dpi)
    if not imwrite(out, img):
        raise SystemExit(f"Não foi possível gravar {out}")
    _png_with_dpi(out, a.dpi)
    print(f"Tabuleiro salvo em: {out}")


if __name__ == "__main__":
    main()
