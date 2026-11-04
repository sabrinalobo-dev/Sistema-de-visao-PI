"""
Diagnóstico de câmeras: lista índice, NOME e resolução de cada câmera.

    python tools/diagnostico_camera.py

Use o nome (ou parte dele, ex.: "C270") em
Configurações > Câmera > "Nome da câmera".
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from controllers.camera_discovery import find_index_by_name, list_device_names, scan_cameras  # noqa: E402

print("=== DIAGNÓSTICO DE CÂMERAS ===\n")
names = list_device_names()
if names:
    print("Dispositivos de vídeo (nome do sistema):")
    for i, n in enumerate(names):
        print(f"  [{i}] {n}")
else:
    print("Nomes indisponíveis. No Windows instale:  pip install pygrabber")

print("\nTestando abertura com o OpenCV...")
for c in scan_cameras():
    status = f"OK {c['width']}x{c['height']}" if c["ok"] else "NÃO ABRIU (em uso?)"
    print(f"  [{c['index']}] {c['name']:40s} {status}")

idx, full = find_index_by_name("C270")
print("\nLogitech C270:", f"índice {idx} ({full})" if idx is not None else "NÃO encontrada")
print("\n=== FIM ===")
