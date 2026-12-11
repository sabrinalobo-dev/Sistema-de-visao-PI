"""
Leitura/gravação de imagens compatível com caminhos com ACENTOS.

No Windows, ``cv2.imwrite`` e ``cv2.imread`` NÃO aceitam caminhos com
caracteres não-ASCII (ex.: "...\\01 - Graduação\\..."): o imwrite devolve
False SEM gerar erro e o imread devolve None. Aqui a imagem é codificada/
decodificada em memória pelo OpenCV e o arquivo é lido/gravado pelo Python,
que aceita qualquer caminho.
"""
import os
from datetime import datetime
from typing import Optional

import cv2
import numpy as np


def imwrite(path: str, image: np.ndarray, jpeg_quality: int = 95) -> bool:
    """Grava a imagem. Retorna True somente se o arquivo foi realmente criado."""
    ext = os.path.splitext(path)[1].lower() or ".jpg"
    params = [cv2.IMWRITE_JPEG_QUALITY, int(jpeg_quality)] if ext in (".jpg", ".jpeg") else []
    ok, buf = cv2.imencode(ext, image, params)
    if not ok:
        return False
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return os.path.isfile(path) and os.path.getsize(path) > 0


def imread(path: str) -> Optional[np.ndarray]:
    """Lê a imagem (BGR). Retorna None se não existir ou não for imagem."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def stamp_datetime(image: np.ndarray, ts: datetime) -> np.ndarray:
    """
    Devolve uma CÓPIA da imagem com a data e a hora da captura escritas no
    canto superior direito (texto branco sobre fundo preto, legível em
    qualquer imagem). A imagem original não é alterada.
    """
    img = image.copy()
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    text = f"{ts:%d/%m/%Y %H:%M:%S}"
    h, w = img.shape[:2]
    scale = max(0.5, min(1.2, w / 1100.0))
    thick = max(1, int(round(scale * 2)))
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), base = cv2.getTextSize(text, font, scale, thick)
    pad = int(6 * scale) + 2
    x1, y1 = max(0, w - tw - 2 * pad - 8), 8
    x2, y2 = min(w, x1 + tw + 2 * pad), min(h, y1 + th + base + 2 * pad)
    cv2.rectangle(img, (x1, y1), (x2, y2), (0, 0, 0), -1)
    cv2.putText(img, text, (x1 + pad, y1 + pad + th), font, scale, (255, 255, 255), thick, cv2.LINE_AA)
    return img
