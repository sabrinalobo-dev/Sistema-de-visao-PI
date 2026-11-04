"""
Model de metrologia.

- Guarda a calibração (pixels por milímetro).
- Converte as medidas brutas (pixels) do FlangeInspector para mm.
- Compara cada característica com a tolerância da etapa (torno / fresa)
  e decide APROVADO / REPROVADO.

Python puro (sem Qt).
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from models.config_model import CHARACTERISTICS
from models.flange_inspector import FlangeFeatures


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
    features: Optional[FlangeFeatures] = None

    def failed_items(self) -> List[str]:
        return [c.label for c in self.characteristics if c.enabled and not c.ok]


class MeasurementModel:
    def __init__(self, pixels_per_mm: float = 0.0, reference_size_mm: float = 60.0):
        self.pixels_per_mm: float = float(pixels_per_mm)
        self.reference_size_mm: float = float(reference_size_mm)

    # ------------------------------------------------------------ calibração
    def set_calibration(self, pixels_per_mm: float) -> None:
        self.pixels_per_mm = float(pixels_per_mm) if pixels_per_mm > 0 else 0.0

    def is_calibrated(self) -> bool:
        return self.pixels_per_mm > 0.0

    def compute_ppm(self, measured_px: float, real_mm: float) -> float:
        """Escala = diâmetro medido (px) / diâmetro real da referência (mm)."""
        if real_mm <= 0 or measured_px <= 0:
            return 0.0
        return measured_px / real_mm

    def px_to_mm(self, px: Optional[float]) -> Optional[float]:
        if px is None or not self.is_calibrated():
            return None
        return float(px) / self.pixels_per_mm

    # ------------------------------------------------------------ avaliação
    def to_mm_dict(self, feats: FlangeFeatures) -> dict:
        """Converte as medidas da peça para unidades de engenharia."""
        px = feats.to_px_dict()
        holes_mm = [self.px_to_mm(d) for d in px["furos_d"]]
        return {
            "diametro_externo": self.px_to_mm(px["diametro_externo"]),
            "diametro_furo_central": self.px_to_mm(px["diametro_furo_central"]),
            "diametro_cubo": self.px_to_mm(px["diametro_cubo"]),
            "concentricidade": self.px_to_mm(px["concentricidade"]),
            "hexagono_entre_faces": self.px_to_mm(px["hexagono_entre_faces"]),
            "quantidade_furos": px["quantidade_furos"],
            "furos_mm": [h for h in holes_mm if h is not None],
            "diametro_primitivo": self.px_to_mm(px["diametro_primitivo"]),
            "erro_passo_angular": px["erro_passo_angular"],   # já em graus
        }

    def evaluate(self, feats: FlangeFeatures, stage: str, tolerances: dict) -> InspectionResult:
        """
        Gera o resultado completo de uma inspeção.

        ``tolerances`` é o dicionário da etapa, por exemplo
        ``config["tolerances"]["torno"]``.
        """
        if not self.is_calibrated():
            return InspectionResult(stage, False, feats.found,
                                    "Sistema NÃO calibrado", [], features=feats)
        if not feats.found:
            return InspectionResult(stage, False, False,
                                    feats.message or "Peça não detectada", [], features=feats)

        values = self.to_mm_dict(feats)
        results: List[CharacteristicResult] = []

        for key, tol in tolerances.items():
            label, unit = CHARACTERISTICS.get(key, (key, ""))
            enabled = bool(tol.get("enabled", True))
            nominal = float(tol.get("nominal", 0.0))
            lower = nominal + float(tol.get("tol_inf", 0.0))
            upper = nominal + float(tol.get("tol_sup", 0.0))

            if key == "diametro_furos":
                # Cada furo precisa estar na tolerância; mostra o pior caso
                holes = values["furos_mm"]
                if holes:
                    value = max(holes, key=lambda d: abs(d - nominal))
                    ok = all(lower <= d <= upper for d in holes)
                else:
                    value, ok = None, False
            else:
                value = values.get(key)
                ok = value is not None and (lower - 1e-9) <= value <= (upper + 1e-9)

            results.append(CharacteristicResult(key, label, unit, enabled,
                                                nominal, lower, upper, value, ok))

        approved = all(c.ok for c in results if c.enabled)
        msg = "APROVADO" if approved else "REPROVADO: " + ", ".join(
            c.label for c in results if c.enabled and not c.ok)
        return InspectionResult(stage, approved, True, msg, results, features=feats)
