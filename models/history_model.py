"""
Model de histórico/rastreabilidade.

Grava cada inspeção em um CSV diário (``resultados/inspecoes_AAAAMMDD.csv``)
e, opcionalmente, a imagem com a sobreposição das medições
(``resultados/imagens/AAAAMMDD/...jpg``).
"""
import csv
import os
from datetime import datetime
from typing import Optional

import numpy as np

from models.image_io import imwrite

from models.config_model import REGISTER_ORDER
from models.measurement_model import InspectionResult


class HistoryModel:
    def __init__(self, output_dir: str, save_images: bool = True):
        self.output_dir = output_dir
        self.save_images = save_images
        self.last_error = ""

    def configure(self, output_dir: str, save_images: bool) -> None:
        self.output_dir = output_dir
        self.save_images = save_images

    def _csv_path(self, ts: datetime) -> str:
        return os.path.join(self.output_dir, f"inspecoes_{ts:%Y%m%d}.csv")

    def save_image(self, image_bgr: np.ndarray, prefix: str = "captura",
                   ts: Optional[datetime] = None, ext: str = ".jpg") -> str:
        """
        Grava a imagem e retorna o caminho. Levanta OSError se o arquivo não
        puder ser criado (antes, a falha era silenciosa).
        """
        if image_bgr is None or getattr(image_bgr, "size", 0) == 0:
            raise OSError("imagem vazia")
        ts = ts or datetime.now()
        folder = os.path.join(self.output_dir, "imagens", f"{ts:%Y%m%d}")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{ts:%H%M%S_%f}"[:-3] + f"_{prefix}{ext}")
        if not imwrite(path, image_bgr):
            raise OSError(f"não foi possível gravar {path}")
        return path

    def record(self, result: InspectionResult, overlay_bgr: Optional[np.ndarray] = None,
               origin: str = "automatico") -> Optional[str]:
        """Adiciona uma linha ao CSV e salva a imagem. Retorna o caminho da imagem."""
        os.makedirs(self.output_dir, exist_ok=True)
        ts = result.timestamp
        img_path = ""
        self.last_error = ""
        if self.save_images and overlay_bgr is not None:
            status = "OK" if result.approved else "NOK"
            try:
                img_path = self.save_image(overlay_bgr, f"{result.stage}_{status}", ts)
            except OSError as exc:     # a imagem falhou, mas o CSV é gravado mesmo assim
                self.last_error = str(exc)
                img_path = "ERRO ao salvar imagem"

        values = {c.key: c.value for c in result.characteristics}
        header = ["data_hora", "origem", "etapa", "resultado", "mensagem", *REGISTER_ORDER, "imagem"]
        path = self._csv_path(ts)
        if os.path.exists(path):
            # arquivo do dia criado por uma versão anterior (colunas diferentes)?
            with open(path, encoding="utf-8") as f:
                if f.readline().strip() != ";".join(header):
                    path = path.replace(".csv", "_v2.csv")
        new_file = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            if new_file:
                w.writerow(header)
            w.writerow([
                ts.strftime("%Y-%m-%d %H:%M:%S"), origin, result.stage,
                "APROVADO" if result.approved else "REPROVADO", result.message,
                *[("" if values.get(k) is None else f"{values[k]:.4f}") for k in REGISTER_ORDER],
                img_path,
            ])
        return img_path
