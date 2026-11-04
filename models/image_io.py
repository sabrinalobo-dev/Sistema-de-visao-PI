"""
Leitura/gravação de imagens compatível com caminhos com ACENTOS.

No Windows, ``cv2.imwrite`` e ``cv2.imread`` NÃO aceitam caminhos com
caracteres não-ASCII (ex.: "...\\01 - Graduação\\..."): o imwrite devolve
False SEM gerar erro e o imread devolve None. Aqui a imagem é codificada/
decodificada em memória pelo OpenCV e o arquivo é lido/gravado pelo Python,
que aceita qualquer caminho.
"""
import os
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
