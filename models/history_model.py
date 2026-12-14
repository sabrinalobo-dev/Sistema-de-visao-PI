"""
Model de histórico/rastreabilidade.

Grava cada inspeção em um CSV diário (``resultados/inspecoes_AAAAMMDD.csv``)
e, opcionalmente, a imagem com a sobreposição das medições, separada por
resultado e etapa:

    resultados/
        Aprovada/
            Aprovada torno/   0001_aprovada_09-12-2026_17-50-04.png
            Aprovada fresa/
        Reprovada/
            Reprovada torno/  0001_reprovada_09-12-2026_17-52-10.png
            Reprovada fresa/

Nome: ``<número>_<aprovada|reprovada>_<data DD-MM-AAAA>_<hora HH-MM-SS>.png``.
A data e a hora da captura também ficam ESCRITAS na própria imagem.
O número é sequencial dentro de cada pasta (continua de onde parou, mesmo
depois de reiniciar o programa).
"""
import csv
import os
import re
from datetime import datetime
from typing import Optional

import numpy as np

from models.image_io import imwrite, stamp_datetime

from models.config_model import REGISTER_ORDER
from models.measurement_model import InspectionResult


STAGE_FOLDER = {"torno": "torno", "fresa": "fresa"}
_NUM_RE = re.compile(r"^(\d+)_")


class HistoryModel:
    def __init__(self, output_dir: str, save_images: bool = True):
        self.output_dir = output_dir
        self.save_images = save_images
        self.last_error = ""

    def configure(self, output_dir: str, save_images: bool) -> None:
        self.output_dir = output_dir
        self.save_images = save_images

    # ------------------------------------------------------------ pastas
    def result_folder(self, stage: str, approved: bool) -> str:
        """Pasta da imagem: Aprovada/Aprovada torno, Reprovada/Reprovada fresa..."""
        top = "Aprovada" if approved else "Reprovada"
        return os.path.join(self.output_dir, top, f"{top} {STAGE_FOLDER.get(stage, stage)}")

    def create_result_folders(self) -> None:
        """Cria as 4 pastas de imagens (se ainda não existirem)."""
        for approved in (True, False):
            for stage in STAGE_FOLDER:
                os.makedirs(self.result_folder(stage, approved), exist_ok=True)

    @staticmethod
    def _next_number(folder: str) -> int:
        """Próximo número da sequência na pasta (maior número existente + 1)."""
        nums = [int(m.group(1)) for f in os.listdir(folder) if (m := _NUM_RE.match(f))]
        return max(nums, default=0) + 1

    def save_result_image(self, image_bgr: np.ndarray, stage: str, approved: bool,
                          ts: Optional[datetime] = None) -> str:
        """Grava a imagem da inspeção na pasta do resultado/etapa e retorna o caminho."""
        if image_bgr is None or getattr(image_bgr, "size", 0) == 0:
            raise OSError("imagem vazia")
        ts = ts or datetime.now()
        folder = self.result_folder(stage, approved)
        os.makedirs(folder, exist_ok=True)
        status = "aprovada" if approved else "reprovada"
        n = self._next_number(folder)
        while True:
            path = os.path.join(folder, f"{n:04d}_{status}_{ts:%d-%m-%Y_%H-%M-%S}.png")
            if not os.path.exists(path):
                break
            n += 1
        if not imwrite(path, stamp_datetime(image_bgr, ts)):
            raise OSError(f"não foi possível gravar {path}")
        return path

    def _csv_path(self, ts: datetime) -> str:
        return os.path.join(self.output_dir, f"inspecoes_{ts:%Y%m%d}.csv")

    def save_image(self, image_bgr: np.ndarray, prefix: str = "captura",
                   ts: Optional[datetime] = None, ext: str = ".jpg",
                   stamp: bool = False) -> str:
        """
        Grava a imagem e retorna o caminho. Levanta OSError se o arquivo não
        puder ser criado (antes, a falha era silenciosa).
        """
        if image_bgr is None or getattr(image_bgr, "size", 0) == 0:
            raise OSError("imagem vazia")
        ts = ts or datetime.now()
        if stamp:
            image_bgr = stamp_datetime(image_bgr, ts)
        folder = os.path.join(self.output_dir, "imagens", f"{ts:%Y%m%d}")
        os.makedirs(folder, exist_ok=True)
        # nome com data e hora legíveis: original_09-12-2026_17-50-04.png
        name = f"{prefix}_{ts:%d-%m-%Y_%H-%M-%S}"
        path = os.path.join(folder, name + ext)
        n = 2
        while os.path.exists(path):          # duas capturas no mesmo segundo
            path = os.path.join(folder, f"{name}_{n}{ext}")
            n += 1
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
            try:
                img_path = self.save_result_image(overlay_bgr, result.stage, result.approved, ts)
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
