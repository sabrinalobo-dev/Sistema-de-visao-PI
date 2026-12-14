"""
Gera o EXECUTÁVEL do Sistema de Visão (Windows) com o PyInstaller.

    python -m pip install pyinstaller
    python tools/gerar_executavel.py           # um único SistemaVisao.exe
    python tools/gerar_executavel.py --pasta   # pasta com .exe + _internal/

Padrão (arquivo único): dist/SistemaVisao.exe
    Basta copiar ESSE arquivo para outro computador (não precisa de Python).
    A configuração atual (calibração, tolerâncias, fundos) e os documentos
    (tabuleiros, mapa do Modbus) vão DENTRO do .exe. Na primeira execução
    ele cria, ao lado de si mesmo:
        config/      <- config.json, calibração e fundos (editável)
        docs/        <- tabuleiros para imprimir e mapa do Modbus
        resultados/  <- CSV e imagens das inspeções
    Coloque o .exe numa pasta própria (ex.: C:\\SistemaVisao), não solto na
    área de trabalho. Ele demora alguns segundos a mais para abrir, porque se
    descompacta a cada execução.

Com --pasta: dist/SistemaVisao/ (abre mais rápido; copie a pasta inteira).
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "SistemaVisao"


def _stage_docs(work: str) -> str:
    """Copia só os documentos úteis na célula para uma pasta temporária."""
    stage = os.path.join(work, "docs_stage")
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)
    for f in os.listdir(os.path.join(ROOT, "docs")):
        if f.startswith(("tabuleiro_", "mapa_holding_registers")):
            shutil.copy2(os.path.join(ROOT, "docs", f), stage)
    shutil.copy2(os.path.join(ROOT, "README.md"), stage)
    return stage


def main():
    onefile = "--pasta" not in sys.argv[1:]
    dist = os.path.join(ROOT, "dist")
    work = os.path.join(tempfile.gettempdir(), "sistema_visao_build")   # fora do OneDrive
    os.makedirs(work, exist_ok=True)
    cmd = [
        sys.executable, "-m", "PyInstaller", os.path.join(ROOT, "main.py"),
        "--name", NAME, "--onefile" if onefile else "--onedir",
        "--windowed", "--noconfirm", "--clean",
        "--distpath", dist, "--workpath", work, "--specpath", work,
        "--paths", ROOT,
        # importada só quando a câmera é procurada (nomes das câmeras no Windows)
        "--hidden-import", "pygrabber.dshow_graph",
        # bibliotecas que o programa não usa (deixam o executável menor)
        "--exclude-module", "tkinter", "--exclude-module", "matplotlib",
        "--exclude-module", "PIL", "--exclude-module", "IPython",
    ]
    if onefile:
        cmd += ["--add-data", f"{os.path.join(ROOT, 'config')}{os.pathsep}config",
                "--add-data", f"{_stage_docs(work)}{os.pathsep}docs"]
    print("Executando PyInstaller... (alguns minutos)")
    subprocess.run(cmd, check=True, cwd=ROOT)

    if onefile:
        exe = os.path.join(dist, NAME + ".exe")
        print(f"\nPronto: {exe}  ({os.path.getsize(exe) / 1e6:.0f} MB)")
        print("Copie só esse arquivo para o outro computador.")
        return

    out = os.path.join(dist, NAME)
    cfg_dst = os.path.join(out, "config")
    if os.path.isdir(cfg_dst):
        shutil.rmtree(cfg_dst)
    shutil.copytree(os.path.join(ROOT, "config"), cfg_dst)
    docs_dst = os.path.join(out, "docs")
    if os.path.isdir(docs_dst):
        shutil.rmtree(docs_dst)
    shutil.copytree(_stage_docs(work), docs_dst)
    print(f"\nPronto: {os.path.join(out, NAME + '.exe')}  (copie a pasta inteira)")


if __name__ == "__main__":
    main()
