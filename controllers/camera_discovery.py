"""
Descoberta de câmeras (acesso a hardware -> camada Controller).

O OpenCV só enxerga as câmeras por ÍNDICE (0, 1, 2...), e o índice pode mudar
quando a câmera é trocada de porta USB. Aqui obtemos também o NOME de cada
dispositivo para poder escolher a câmera certa (ex.: "Logitech HD Webcam C270").

- Windows: nomes via DirectShow (biblioteca ``pygrabber``). A ordem da lista
  do DirectShow é a mesma dos índices do OpenCV com ``cv2.CAP_DSHOW``.
- Linux: nomes em /sys/class/video4linux/videoN/name (índice = N).
- Sem a biblioteca ou em outro sistema: nomes genéricos "Câmera N".
"""
import glob
import os
import re
import sys
from typing import List, Optional, Tuple

import cv2

IS_WINDOWS = sys.platform.startswith("win")


def list_device_names() -> List[str]:
    """Nomes dos dispositivos de vídeo, na ordem dos índices do OpenCV."""
    if IS_WINDOWS:
        try:
            from pygrabber.dshow_graph import FilterGraph
            return [str(n) for n in FilterGraph().get_input_devices()]
        except Exception as exc:  # pygrabber ausente ou erro de COM
            print(f"[CAMERA] Não foi possível ler os nomes das câmeras: {exc}")
            return []
    names = {}
    for path in glob.glob("/sys/class/video4linux/video*/name"):
        m = re.search(r"video(\d+)", path)
        try:
            with open(path, encoding="utf-8") as f:
                names[int(m.group(1))] = f.read().strip()
        except OSError:
            pass
    if not names:
        return []
    return [names.get(i, "") for i in range(max(names) + 1)]


def names_available() -> bool:
    return bool(list_device_names())


def find_index_by_name(name_part: str) -> Tuple[Optional[int], str]:
    """
    Procura a câmera cujo nome CONTÉM ``name_part`` (sem diferenciar
    maiúsculas). Retorna (índice, nome completo) ou (None, "").
    """
    part = name_part.strip().lower()
    if not part:
        return None, ""
    for idx, name in enumerate(list_device_names()):
        if part in name.lower():
            return idx, name
    return None, ""


def default_backend() -> Optional[int]:
    return cv2.CAP_DSHOW if IS_WINDOWS else None


def scan_cameras(max_index: int = 6) -> List[dict]:
    """
    Testa os índices 0..max_index-1 e retorna uma lista de dicionários:
    {index, name, ok, width, height}. Inclui também dispositivos com nome
    que não abriram (ex.: em uso por outro programa).
    """
    names = list_device_names()
    total = max(max_index, len(names))
    backend = default_backend()
    found = []
    for idx in range(total):
        cap = cv2.VideoCapture(idx, backend) if backend is not None else cv2.VideoCapture(idx)
        ok, w, h = False, 0, 0
        if cap.isOpened():
            ret, frame = cap.read()
            if ret and frame is not None:
                ok, (h, w) = True, frame.shape[:2]
        cap.release()
        name = names[idx] if idx < len(names) and names[idx] else f"Câmera {idx}"
        if ok or idx < len(names):
            found.append({"index": idx, "name": name, "ok": ok, "width": w, "height": h})
    return found


def resolve_camera_config(cam_cfg: dict) -> Tuple[dict, str, bool]:
    """
    Decide qual índice abrir a partir da configuração.

    Retorna (cfg_resolvida, mensagem_para_o_log, nome_encontrado).
    - Fonte = arquivo -> usa o arquivo (modo teste).
    - Fonte = índice e "Nome da câmera" preenchido -> procura pelo nome; se
      achar, usa o índice dele (ignora o índice configurado).
    """
    cfg = dict(cam_cfg)
    src = str(cfg.get("source", "0")).strip()
    name = str(cfg.get("device_name", "")).strip()
    if not src.isdigit() or not name:
        return cfg, "", True

    idx, full = find_index_by_name(name)
    if idx is not None:
        cfg["source"] = str(idx)
        cfg["device_label"] = full
        if IS_WINDOWS and cfg.get("backend", "auto") == "auto":
            cfg["backend"] = "dshow"   # ordem dos nomes = ordem do DirectShow
        msg = f"Câmera '{full}' encontrada no índice {idx}"
        if str(idx) != src:
            msg += f" (configurado: {src})"
        return cfg, msg, True

    names = list_device_names()
    if not names:
        # Não há como verificar o nome: usa o índice configurado como reserva
        reason = ("nomes indisponíveis — instale 'pygrabber' (pip install pygrabber)"
                  if IS_WINDOWS else "nomes indisponíveis")
        return cfg, (f"ATENÇÃO: não foi possível verificar o nome '{name}' ({reason}). "
                     f"Usando o índice {src}."), False

    # Os nomes são conhecidos e a câmera NÃO está entre eles: NÃO abre outra
    # câmera no lugar (evita inspecionar com a webcam do notebook).
    cfg["missing_device"] = name
    return cfg, (f"ERRO: câmera '{name}' NÃO encontrada. Conectadas: {', '.join(names)}. "
                 f"Conecte a câmera ou ajuste o nome em Configurações > Câmera."), False
