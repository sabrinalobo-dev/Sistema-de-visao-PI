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
    "hexagono_entre_faces":  ("Hexágono (entre faces)", "mm"),
    "quantidade_furos":      ("Quantidade de furos", "un"),
    "diametro_furos":        ("Ø Furos (pior caso)", "mm"),
    "diametro_primitivo":    ("Ø Primitivo furos (PCD)", "mm"),
    "erro_passo_angular":    ("Erro passo angular", "°"),
}

# Ordem fixa usada para escrever as medições nos holding registers do Modbus
REGISTER_ORDER = list(CHARACTERISTICS.keys())

STAGES = {
    "torno": "Após Torno",
    "fresa": "Após Fresadora",
}

# Vista usada em cada etapa: "lateral" (2 retângulos) ou "superior" (topo)
STAGE_VIEW = {
    "torno": "lateral",
    "fresa": "superior",
}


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
    "calibration": {
        "torno": {"pixels_per_mm": 0.0, "reference_mm": 60.0, "date": ""},
        "fresa": {"pixels_per_mm": 0.0, "reference_mm": 60.0, "date": ""},
    },
    "modbus": {
        # simulacao | servidor (PC é escravo) | cliente (PC é mestre)
        "mode": "simulacao",
        "host": "0.0.0.0",      # servidor: interface de escuta / cliente: IP do CLP
        "port": 502,
        "unit_id": 1,
        "poll_ms": 100,
        "timeout_s": 1.0,
        # Endereços (base 0) das COILS
        "inputs": {               # CLP -> PC
            "inspecao_torno": 0,  # robô colocou a peça vinda do torno
            "peca_removida": 1,   # robô removeu a peça
            "inspecao_fresa": 2,  # robô colocou a peça vinda da fresadora
            "reset_falha": 3,
        },
        "outputs": {              # PC -> CLP
            "pronto": 10,
            "ocupado": 11,
            "aprovado": 12,
            "reprovado": 13,
            "concluida": 14,
            "erro": 15,
            "heartbeat": 16,
        },
        # Modo servidor: após ler uma coil de comando = 1, o PC a zera
        # (confirmação de recebimento). O CLP só precisa escrever 1.
        "auto_clear_inputs": True,
        "write_registers": True,
        "registers_base": 0,      # holding registers com estado + medições (x100)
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
        "fresa": {   # vista superior
            "diametro_externo":      _tol(True, 60.0, -0.20, 0.20),
            "diametro_furo_central": _tol(True, 12.0, -0.10, 0.15),
            "concentricidade":       _tol(True, 0.0, 0.0, 0.30),
            "hexagono_entre_faces":  _tol(True, 26.0, -0.20, 0.20),
            "quantidade_furos":      _tol(True, 6, 0, 0),
            "diametro_furos":        _tol(True, 5.0, -0.10, 0.15),
            "diametro_primitivo":    _tol(True, 46.0, -0.20, 0.20),
            "erro_passo_angular":    _tol(True, 0.0, 0.0, 1.0),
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
    tol = loaded.get("tolerances", {})
    if "torno" in tol and "largura_flange" not in tol["torno"]:
        # Etapa torno antiga (vista superior) -> passa a ser vista lateral
        tol.pop("torno")
    if "fresa" in tol and "concentricidade" not in tol["fresa"]:
        tol["fresa"]["concentricidade"] = _tol(True, 0.0, 0.0, 0.30)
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


class ConfigModel:
    """Acesso centralizado à configuração (leitura/gravação em JSON)."""

    def __init__(self, path: str = None):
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
