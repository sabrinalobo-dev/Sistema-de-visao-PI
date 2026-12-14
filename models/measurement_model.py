"""
Model de metrologia.

- Guarda a calibração (pixels por milímetro) SEPARADA POR ETAPA:
  a vista lateral (torno) e a superior (fresa) ficam a distâncias diferentes
  da câmera, então cada uma tem a sua escala.
- Converte as medidas brutas (pixels) dos inspetores para mm.
- Compara cada característica com a tolerância da etapa e decide
  APROVADO / REPROVADO.

Python puro (sem Qt).
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from models.config_model import CHARACTERISTICS, STAGES

PX_KEYS_ANGLE = {"erro_passo_angular"}      # já em graus
PX_KEYS_COUNT = {"quantidade_furos"}        # contagem (sem unidade)


@dataclass
class CharacteristicResult:
    key: str
    label: str
    unit: str
    enabled: bool
    nominal: float
    lower: float
    upper: float
    value: Optional[float]
    ok: bool
    similarity: Optional[float] = None     # % (só no modo percentual)
    mode: str = "mm"                       # "mm" (tolerância absoluta) | "%" (semelhança)
    judged: bool = True                    # False: tolerância não usada para aprovar/reprovar

    def value_text(self) -> str:
        if self.value is None:
            return "---"
        if self.unit == "un":
            return f"{self.value:.0f}"
        return f"{self.value:.3f}" if self.unit == "mm" else f"{self.value:.2f}"


@dataclass
class InspectionResult:
    stage: str
    approved: bool
    part_found: bool
    message: str
    characteristics: List[CharacteristicResult] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.now)
    features: object = None
    use_tolerance: bool = True             # False: peça só medida, sem aprovar/reprovar

    def failed_items(self) -> List[str]:
        return [c.label for c in self.characteristics if c.enabled and c.judged and not c.ok]


class MeasurementModel:
    def __init__(self, ppm_by_stage: Optional[Dict[str, float]] = None):
        self.ppm: Dict[str, float] = {s: 0.0 for s in STAGES}
        for s, v in (ppm_by_stage or {}).items():
            self.set_calibration(s, v)

    # ------------------------------------------------------------ calibração
    def set_calibration(self, stage: str, pixels_per_mm: float) -> None:
        self.ppm[stage] = float(pixels_per_mm) if pixels_per_mm and pixels_per_mm > 0 else 0.0

    def pixels_per_mm(self, stage: str) -> float:
        return self.ppm.get(stage, 0.0)

    def is_calibrated(self, stage: Optional[str] = None) -> bool:
        if stage is None:
            return all(v > 0 for v in self.ppm.values())
        return self.ppm.get(stage, 0.0) > 0.0

    @staticmethod
    def compute_ppm(measured_px: float, real_mm: float) -> float:
        """Escala = dimensão medida (px) / dimensão real da referência (mm)."""
        if real_mm <= 0 or measured_px <= 0:
            return 0.0
        return measured_px / real_mm

    def px_to_mm(self, px: Optional[float], stage: str) -> Optional[float]:
        ppm = self.ppm.get(stage, 0.0)
        if px is None or ppm <= 0:
            return None
        return float(px) / ppm

    # ------------------------------------------------------------ avaliação
    def to_mm_dict(self, feats, stage: str) -> dict:
        """Converte as medidas (pixels) para unidades de engenharia."""
        px = feats.to_px_dict()
        out = {}
        for key, val in px.items():
            if key == "furos_d":
                out["furos_mm"] = [d for d in (self.px_to_mm(v, stage) for v in val) if d is not None]
            elif key in PX_KEYS_ANGLE or key in PX_KEYS_COUNT:
                out[key] = val
            else:
                out[key] = self.px_to_mm(val, stage)
        return out

    @staticmethod
    def similarity(value: Optional[float], nominal: float) -> Optional[float]:
        """Semelhança (%) entre o medido e o nominal: 100% = idêntico."""
        if value is None or nominal <= 0:
            return None
        return max(0.0, 100.0 * (1.0 - abs(value - nominal) / nominal))

    def evaluate(self, feats, stage: str, tolerances: dict,
                 approval: Optional[dict] = None) -> InspectionResult:
        """
        Gera o resultado completo de uma inspeção. ``tolerances`` é o
        dicionário da etapa, por exemplo ``config["tolerances"]["torno"]``.
        ``approval`` (opcional) = ``config["approval"]``: com use_percent, as
        medidas de nominal > 0 são aprovadas por SEMELHANÇA mínima (%).
        Com ``use_tolerance[stage]`` = False a peça é apenas MEDIDA: o
        resultado é APROVADO sempre que a peça for detectada e medida.
        """
        approval = approval or {}
        use_tol = bool((approval.get("use_tolerance") or {}).get(stage, True))
        use_pct = bool(approval.get("use_percent", False))
        min_sim = float(approval.get("min_similarity_pct", 80.0))
        if not self.is_calibrated(stage):
            return InspectionResult(stage, False, feats.found,
                                    f"Etapa '{STAGES.get(stage, stage)}' NÃO calibrada", [],
                                    features=feats)
        if not feats.found:
            return InspectionResult(stage, False, False,
                                    feats.message or "Peça não detectada", [], features=feats)

        values = self.to_mm_dict(feats, stage)
        results: List[CharacteristicResult] = []

        for key, tol in tolerances.items():
            label, unit = CHARACTERISTICS.get(key, (key, ""))
            enabled = bool(tol.get("enabled", True))
            nominal = float(tol.get("nominal", 0.0))
            pct = use_pct and nominal > 0 and unit == "mm"
            if pct:
                # faixa pela semelhança mínima: nominal x (1 ± (100 - min)/100)
                band = (100.0 - min_sim) / 100.0
                lower, upper = nominal * (1.0 - band), nominal * (1.0 + band)
            else:
                lower = nominal + float(tol.get("tol_inf", 0.0))
                upper = nominal + float(tol.get("tol_sup", 0.0))

            if key == "diametro_furos":
                # Cada furo precisa estar na tolerância; mostra o pior caso
                holes = values.get("furos_mm", [])
                if holes:
                    value = max(holes, key=lambda d: abs(d - nominal))
                    ok = all(lower - 1e-9 <= d <= upper + 1e-9 for d in holes)
                else:
                    value, ok = None, False
            else:
                value = values.get(key)
                ok = value is not None and (lower - 1e-9) <= value <= (upper + 1e-9)

            sim = self.similarity(value, nominal) if pct else None
            results.append(CharacteristicResult(key, label, unit, enabled, nominal, lower, upper,
                                                value, ok, sim, "%" if pct else "mm", use_tol))

        if not use_tol:
            return InspectionResult(stage, True, True, "APROVADO (somente medição, sem tolerância)",
                                    results, features=feats, use_tolerance=False)
        approved = all(c.ok for c in results if c.enabled)
        msg = "APROVADO" if approved else "REPROVADO: " + ", ".join(
            c.label for c in results if c.enabled and not c.ok)
        return InspectionResult(stage, approved, True, msg, results, features=feats)
