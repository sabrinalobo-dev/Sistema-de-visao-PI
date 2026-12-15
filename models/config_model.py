"""
Model de configuração do sistema.

Responsável por carregar/salvar o arquivo ``config/config.json``.
Não depende de nenhuma biblioteca de interface (Qt) — apenas Python puro.

Se o arquivo não existir, ele é criado com os valores padrão definidos em
``DEFAULT_CONFIG``. Se existir mas estiver faltando alguma chave (por exemplo,
após uma atualização do software), as chaves ausentes são completadas com os
valores padrão, sem apagar o que o usuário já configurou.
"""
import copy
import json
import os
import sys

# ---------------------------------------------------------------------------
# Características medidas em cada etapa
# ---------------------------------------------------------------------------
# chave -> (rótulo exibido na IHM, unidade)
CHARACTERISTICS = {
    # --- vista LATERAL (após o torno): silhueta = 2 retângulos
    "largura_flange":        ("Largura flange (Ø ext.)", "mm"),
    "altura_flange":         ("Altura (espessura) flange", "mm"),
    "largura_cubo":          ("Largura cubo (Ø cubo)", "mm"),
    "altura_cubo":           ("Altura cubo", "mm"),
    "altura_total":          ("Altura total", "mm"),
    "desalinhamento_cubo":   ("Desalinhamento do cubo", "mm"),
    # --- vista SUPERIOR (após a fresadora)
    "diametro_externo":      ("Ø Externo", "mm"),
    "diametro_furo_central": ("Ø Furo central", "mm"),
    "diametro_cubo":         ("Ø Cubo", "mm"),
    "concentricidade":       ("Concentricidade", "mm"),
    "quantidade_furos":      ("Quantidade de furos", "un"),
    "diametro_furos":        ("Ø Furos (pior caso)", "mm"),
}

# Ordem fixa usada para escrever as medições nos holding registers do Modbus
# (registradores base+10 em diante) e nas colunas do CSV de histórico.
# Hexágono, PCD e erro de passo angular foram retirados (não são mais inspecionados).
REGISTER_ORDER = list(CHARACTERISTICS.keys())

# Medidas de cada etapa, NA ORDEM DOS BITS do holding register da etapa
STAGE_KEYS = {
    "torno": ["largura_flange", "altura_flange", "largura_cubo", "altura_cubo",
              "altura_total", "desalinhamento_cubo"],
    "fresa": ["diametro_furo_central", "quantidade_furos", "diametro_furos"],
}

# ---------------------------------------------------------------------------
# Informações enviadas ao CLP em HOLDING REGISTERS (PC -> CLP).
# Cada uma tem o SEU endereço, escolhido em Configurações > Holding registers.
# chave -> (descrição, valores, endereço padrão)
#
# Para CADA medida há 2 registradores (última inspeção da etapa):
#   val_<medida>: VALOR medido — mm x 100 (123,45 mm -> 12345); contagem
#                 (quantidade de furos) como número inteiro (6).
#   res_<medida>: SITUAÇÃO — 0 não inspecionada (desativada ou tolerância
#                 desligada), 1 aprovada, 2 reprovada.
# ---------------------------------------------------------------------------
DATA_ITEMS = {
    "estado":         ("Estado do fluxo", "1 aguard. torno · 2 insp. torno · 3 result. torno · "
                       "4 aguard. fresa · 5 insp. fresa · 6 result. fresa · 99 falha", 0),
    "resultado":      ("Resultado da última inspeção", "0 nenhum · 1 aprovado · 2 reprovado", 1),
    "etapa":          ("Etapa", "0 nenhuma · 1 torno · 2 fresa", 2),
    "cont_torno_ok":  ("Contador: aprovadas no torno", "nº de peças", 3),
    "cont_torno_nok": ("Contador: reprovadas no torno", "nº de peças", 4),
    "cont_fresa_ok":  ("Contador: aprovadas na fresa", "nº de peças", 5),
    "cont_fresa_nok": ("Contador: reprovadas na fresa", "nº de peças", 6),
}
MEASURE_KEYS = STAGE_KEYS["torno"] + STAGE_KEYS["fresa"]
for _i, _k in enumerate(MEASURE_KEYS):
    _stage = "Torno" if _k in STAGE_KEYS["torno"] else "Fresa"
    _label, _unit = CHARACTERISTICS[_k]
    DATA_ITEMS["val_" + _k] = (f"{_stage}: {_label} — valor",
                               "valor inteiro" if _unit == "un" else f"{_unit} × 100", 10 + _i)
for _i, _k in enumerate(MEASURE_KEYS):
    _stage = "Torno" if _k in STAGE_KEYS["torno"] else "Fresa"
    DATA_ITEMS["res_" + _k] = (f"{_stage}: {CHARACTERISTICS[_k][0]} — situação",
                               "0 não inspecionada · 1 aprovada · 2 reprovada", 20 + _i)
DATA_REGISTERS = max(off for _, _, off in DATA_ITEMS.values()) + 1   # bloco padrão: 0..28


def default_register_map(base: int = 0) -> dict:
    """Endereços padrão: em sequência a partir de ``base``."""
    return {k: {"address": int(base) + off, "enabled": True}
            for k, (_, _, off) in DATA_ITEMS.items()}

STAGES = {
    "torno": "Após Torno",
    "fresa": "Após Fresadora",
}

# Vista usada em cada etapa: "lateral" (2 retângulos) ou "superior" (topo)
STAGE_VIEW = {
    "torno": "lateral",
    "fresa": "superior",
}


# Características avaliadas após a fresa: apenas os furos
FRESA_KEYS = tuple(STAGE_KEYS["fresa"])


def _tol(enabled, nominal, tol_inf, tol_sup):
    """Cria o dicionário de tolerância de uma característica."""
    return {"enabled": enabled, "nominal": nominal, "tol_inf": tol_inf, "tol_sup": tol_sup}


CONFIG_VERSION = 3

DEFAULT_CONFIG = {
    "config_version": CONFIG_VERSION,
    "camera": {
        # Índice da câmera (0, 1, 2...) OU caminho de um arquivo de imagem/vídeo
        # (útil para testar sem a câmera).
        "source": "0",
        # Parte do NOME da câmera a procurar (ex.: "C270"). Se encontrada, tem
        # prioridade sobre o índice — assim o sistema não pega a webcam do
        # notebook mesmo que a numeração mude. Deixe vazio para usar só o índice.
        "device_name": "C270",
        # Câmera da etapa FRESA (vista superior). Vazio = usa a mesma câmera.
        # Preencha se houver uma segunda câmera (ex.: outro índice ou nome).
        "fresa_source": "",
        "fresa_device_name": "",
        # auto | dshow (Windows) | msmf (Windows) | v4l2 (Linux)
        "backend": "auto",
        "width": 1280,
        "height": 720,
        "auto_exposure": True,
        "exposure": -6,       # Só é usado se auto_exposure = False (DirectShow: -13 a -1)
        "brightness": 128,
        "contrast": 32,
        "gain": 0,
    },
    "processing": {
        "blur_kernel": 5,                 # Filtro Gaussiano (ímpar)
        # fundo: peça = tudo que difere da COR DO FUNDO (mais claro ou mais escuro)
        # otsu / fixo: limiar no cinza (bom com luz de fundo/backlight)
        "threshold_mode": "fundo",
        "background_min_diff": 25,        # modo fundo: diferença mínima de cor p/ ser peça
        # auto: suprime sombras se o fundo NÃO for muito claro (luz de frente);
        # com luz de fundo (backlight) fica desligado. sim | nao para forçar.
        "shadow_suppression": "auto",
        "chroma_min_luma": 90,            # abaixo disso (quase preto) o tom de cor não é usado
        # Imagens do FUNDO VAZIO (botão "Capturar fundo" na Calibração), por etapa.
        # Caminho relativo à pasta do projeto; vazio = modelo de gradiente.
        "background_files": {"torno": "", "fresa": ""},
        "threshold_value": 120,           # usado no modo "fixo"
        "polarity": "auto",               # auto | peca_clara | peca_escura
        "min_part_area_px": 20000,        # área mínima da silhueta da peça
        "min_hole_area_px": 40,           # área mínima para considerar um furo
        "min_hole_circularity": 0.65,     # 1.0 = círculo perfeito
        # Vista superior: planifica a imagem automaticamente antes de medir —
        # a borda externa (círculo) vista inclinada é uma elipse; a imagem é
        # esticada até ela virar círculo. Corrige a inclinação da câmera.
        "auto_planify": True,
        "frames_per_inspection": 15,      # mediana de N quadros por inspeção
        # Estabilização dos números do VÍDEO AO VIVO
        "live_window": 15,                # mediana móvel dos últimos N quadros
        "live_deadband_mm": 0.02,         # o número só muda se variar mais que isso
        "caliper_min_gradient": 12.0,     # gradiente mínimo para aceitar a borda do cubo
        # Vista lateral: recusa a medida se a largura de um degrau variar mais que
        # isso (silhueta irregular = sombra/reflexo/peça confundida com o fundo)
        "side_max_width_variation": 0.03,
        "live_overlay": True,             # desenha as medições no vídeo ao vivo
        "inspection_timeout_s": 10.0,
    },
    # Escala separada por etapa: a vista lateral e a superior ficam a
    # distâncias diferentes da câmera.
    # Por etapa também:
    #  - chessboard: tabuleiro xadrez usado na PLANIFICAÇÃO (nº de CASAS e
    #    tamanho da casa em mm);
    #  - rectify: planificação calculada (distorção da lente + perspectiva);
    #    vazio = sem planificação por tabuleiro;
    #  - check: último ERRO DE MEDIÇÃO da peça-padrão (medido x real).
    "calibration": {
        "torno": {"pixels_per_mm": 0.0, "reference_mm": 60.0, "date": "",
                  "chessboard": {"cols": 10, "rows": 7, "square_mm": 25.0},
                  "rectify": {}, "check": {}, "correction": {}},
        "fresa": {"pixels_per_mm": 0.0, "reference_mm": 60.0, "date": "",
                  "chessboard": {"cols": 10, "rows": 7, "square_mm": 25.0},
                  "rectify": {}, "check": {}, "correction": {}},
    },
    "modbus": {
        # simulacao | servidor (PC é escravo) | cliente (PC é mestre)
        "mode": "simulacao",
        "host": "0.0.0.0",      # servidor: interface de escuta / cliente: IP do CLP
        "port": 502,
        "unit_id": 1,
        "poll_ms": 100,
        "timeout_s": 1.0,
        # Troca de operação/status por 2 HOLDING REGISTERS (endereços base 0)
        "command_register": 100,  # CLP -> PC: 1 peça do torno, 2 peça da fresa, 3 peça removida
        "status_register": 101,   # PC -> CLP: 1 aguardando, 2 ocupado, 3 aprovado, 4 reprovado, 5 falha
        # Após ler um comando != 0, o PC zera o registrador de comando
        # (confirmação de recebimento). O CLP só precisa escrever o código.
        "auto_clear_inputs": True,
        "write_registers": True,
        "registers_base": 0,      # (antigo) base do bloco; usado só para migrar o mapa abaixo
        # Endereço de CADA informação enviada ao CLP (Configurações > Holding registers).
        # enabled=False -> a informação não é escrita.
        "register_map": default_register_map(0),
    },
    # Critério de aprovação por SEMELHANÇA com o valor nominal:
    # semelhança = 100% - |medido - nominal| / nominal * 100. Aprovado se
    # semelhança >= min_similarity_pct (ex.: 80% -> faixa nominal ±20%).
    # Vale para medidas com nominal > 0 (mm). Medidas de nominal zero
    # (desalinhamento, concentricidade, erro de passo) e a quantidade de furos
    # continuam usando a tolerância absoluta. use_percent=False -> só mm.
    "approval": {
        "use_percent": True,
        "min_similarity_pct": 80.0,
        # Usar as tolerâncias para APROVAR/REPROVAR a peça em cada etapa.
        # False -> a peça só é medida (resultado sempre APROVADO se for detectada).
        "use_tolerance": {"torno": True, "fresa": True},
    },
    "tolerances": {
        "torno": {   # vista lateral
            "largura_flange":        _tol(True, 60.0, -0.20, 0.20),
            "altura_flange":         _tol(True, 8.0, -0.15, 0.15),
            "largura_cubo":          _tol(True, 30.0, -0.20, 0.20),
            "altura_cubo":           _tol(True, 10.0, -0.15, 0.15),
            "altura_total":          _tol(True, 18.0, -0.20, 0.20),
            "desalinhamento_cubo":   _tol(True, 0.0, 0.0, 0.30),
        },
        "fresa": {   # vista superior: após a fresa só os FUROS são inspecionados
            "diametro_furo_central": _tol(True, 12.0, -0.10, 0.15),
            "quantidade_furos":      _tol(True, 6, 0, 0),
            "diametro_furos":        _tol(True, 5.0, -0.10, 0.15),
        },
    },
    "system": {
        "password": "1234",
        "save_images": True,
        "output_dir": "resultados",
        # Se a peça for REPROVADA após o torno, o robô normalmente a descarta.
        # True  -> após a remoção volta a aguardar uma nova peça do torno.
        # False -> segue o fluxo e aguarda a peça da fresadora mesmo assim.
        "restart_after_torno_reject": True,
    },
}


def _migrate(loaded: dict) -> dict:
    """Converte configurações de versões anteriores para o formato atual."""
    cal = loaded.get("calibration")
    if isinstance(cal, dict) and "pixels_per_mm" in cal:
        # Formato antigo: uma escala única, medida com a vista SUPERIOR.
        loaded["calibration"] = {
            "torno": {"pixels_per_mm": 0.0, "reference_mm": 60.0, "date": ""},
            "fresa": {"pixels_per_mm": float(cal.get("pixels_per_mm", 0.0)),
                      "reference_mm": float(cal.get("reference_diameter_mm", 60.0)),
                      "date": cal.get("date", "")},
        }
    if int(loaded.get("config_version", 1)) < 3:
        # v3: segmentação por diferença do fundo passa a ser o padrão
        proc = loaded.setdefault("processing", {})
        if proc.get("threshold_mode", "otsu") == "otsu":
            proc["threshold_mode"] = "fundo"
        loaded["config_version"] = CONFIG_VERSION
    mb = loaded.get("modbus")
    if isinstance(mb, dict):
        # Mapas de coils antigos: a troca agora é por holding registers
        mb.pop("inputs", None)
        mb.pop("outputs", None)
        # Bloco de dados contínuo (registers_base) -> endereço por informação
        if not isinstance(mb.get("register_map"), dict):
            mb["register_map"] = default_register_map(int(mb.get("registers_base", 0)))
        else:
            for k in list(mb["register_map"]):
                if k not in DATA_ITEMS:          # informação que deixou de existir
                    mb["register_map"].pop(k)
    tol = loaded.get("tolerances", {})
    if "torno" in tol and "largura_flange" not in tol["torno"]:
        # Etapa torno antiga (vista superior) -> passa a ser vista lateral
        tol.pop("torno")
    if isinstance(tol.get("fresa"), dict):
        # Após a fresa só os furos são inspecionados: remove as demais medidas
        for key in list(tol["fresa"]):
            if key not in FRESA_KEYS:
                tol["fresa"].pop(key)
    return loaded


def _deep_merge(defaults: dict, loaded: dict) -> dict:
    """Mescla recursivamente: mantém valores carregados e completa os ausentes."""
    result = copy.deepcopy(defaults)
    for key, value in loaded.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _extract_bundled(base_dir: str) -> None:
    """Executável de arquivo único: na primeira execução, copia a configuração
    (calibração, tolerâncias, fundos) e os documentos embutidos no .exe para
    pastas ao lado dele. Pastas que já existem não são tocadas."""
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle:
        return
    import shutil
    for name in ("config", "docs"):
        src = os.path.join(bundle, name)
        dst = os.path.join(base_dir, name)
        if os.path.isdir(src) and not os.path.exists(dst):
            try:
                shutil.copytree(src, dst)
            except OSError as exc:
                print(f"[CONFIG] Não foi possível copiar {name}/: {exc}")


class ConfigModel:
    """Acesso centralizado à configuração (leitura/gravação em JSON)."""

    def __init__(self, path: str = None):
        if getattr(sys, "frozen", False):
            # Executável (PyInstaller): config/ e resultados/ ficam ao lado do .exe
            base_dir = os.path.dirname(os.path.abspath(sys.executable))
            _extract_bundled(base_dir)
        else:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.base_dir = base_dir
        self.path = path or os.path.join(base_dir, "config", "config.json")
        self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    # ------------------------------------------------------------------ I/O
    def load(self) -> None:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self.data = _deep_merge(DEFAULT_CONFIG, _migrate(loaded))
            except (OSError, json.JSONDecodeError) as exc:
                print(f"[CONFIG] Erro ao ler {self.path}: {exc}. Usando padrão.")
                self.data = copy.deepcopy(DEFAULT_CONFIG)
        self.save()  # garante que o arquivo exista e esteja completo

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=4, ensure_ascii=False)

    def replace(self, new_data: dict) -> None:
        """Substitui toda a configuração (usado pelo diálogo de configurações)."""
        self.data = _deep_merge(DEFAULT_CONFIG, new_data)
        self.save()

    # ------------------------------------------------------------ atalhos
    def section(self, name: str) -> dict:
        return self.data[name]

    def output_dir(self) -> str:
        out = self.data["system"]["output_dir"]
        if not os.path.isabs(out):
            out = os.path.join(self.base_dir, out)
        return out
