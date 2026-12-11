"""
Gera o EXECUTÁVEL do Sistema de Visão (Windows) com o PyInstaller.

    python -m pip install pyinstaller
    python tools/gerar_executavel.py

Resultado: dist/SistemaVisao/
    SistemaVisao.exe      <- dê dois cliques para abrir
    _internal/            <- bibliotecas (Python, Qt, OpenCV...) — não mexa
    config/               <- config.json, calibração e fundos (copiados do projeto)
    docs/                 <- tabuleiros para imprimir e mapa do Modbus
    resultados/           <- criada ao rodar (CSV e imagens das inspeções)

Para levar a outro computador, copie a pasta dist/SistemaVisao INTEIRA
(não precisa instalar Python). O formato "pasta" (onedir) abre bem mais
rápido que um .exe único, que teria de se descompactar a cada abertura.
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "SistemaVisao"


def main():
    dist = os.path.join(ROOT, "dist")
    work = os.path.join(tempfile.gettempdir(), "sistema_visao_build")   # fora do OneDrive
    cmd = [
        sys.executable, "-m", "PyInstaller", os.path.join(ROOT, "main.py"),
        "--name", NAME, "--onedir", "--windowed", "--noconfirm", "--clean",
        "--distpath", dist, "--workpath", work, "--specpath", work,
        "--paths", ROOT,
        # importada só quando a câmera é procurada (nomes das câmeras no Windows)
        "--hidden-import", "pygrabber.dshow_graph",
        # bibliotecas que o programa não usa (deixam o executável menor)
        "--exclude-module", "tkinter", "--exclude-module", "matplotlib",
        "--exclude-module", "PIL", "--exclude-module", "IPython",
    ]
    print("Executando PyInstaller... (alguns minutos)")
    subprocess.run(cmd, check=True, cwd=ROOT)

    out = os.path.join(dist, NAME)
    # configuração atual (calibração, tolerâncias, fundos capturados)
    cfg_src = os.path.join(ROOT, "config")
    cfg_dst = os.path.join(out, "config")
    if os.path.isdir(cfg_dst):
        shutil.rmtree(cfg_dst)
    shutil.copytree(cfg_src, cfg_dst)
    # documentos úteis na célula
    docs_dst = os.path.join(out, "docs")
    os.makedirs(docs_dst, exist_ok=True)
    for f in os.listdir(os.path.join(ROOT, "docs")):
        if f.startswith(("tabuleiro_", "mapa_holding_registers")):
            shutil.copy2(os.path.join(ROOT, "docs", f), docs_dst)
    for f in ("README.md",):
        if os.path.exists(os.path.join(ROOT, f)):
            shutil.copy2(os.path.join(ROOT, f), out)
    print(f"\nPronto: {os.path.join(out, NAME + '.exe')}")


if __name__ == "__main__":
    main()
