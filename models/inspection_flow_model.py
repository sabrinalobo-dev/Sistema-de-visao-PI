"""
Model do fluxo de inspeção (máquina de estados).

Python puro, sem Qt: o controller chama os métodos e se inscreve nos
"callbacks" (padrão Observer) para atualizar a View e o Modbus.

Fluxo:

  AGUARDANDO_TORNO ──(inspecao_torno ↑)──> INSPECIONANDO_TORNO
        ^                                         │ resultado
        │                                         v
        │                               RESULTADO_TORNO  (aprovado/reprovado,
        │                                         │       aguardando remoção)
        │                         (peca_removida ↑)│
        │                                         v
        │                               AGUARDANDO_FRESA
        │                                         │ (inspecao_fresa ↑)
        │                                         v
        │                               INSPECIONANDO_FRESA
        │                                         │ resultado
        │                                         v
        └───────────(peca_removida ↑)──── RESULTADO_FRESA

  Qualquer estado ──(erro)──> FALHA ──(reset)──> AGUARDANDO_TORNO

Os sinais do CLP são tratados por BORDA DE SUBIDA (0 -> 1), assim o CLP
pode manter o sinal ligado o tempo que quiser sem disparar várias inspeções.
"""
from enum import Enum
from typing import Callable, Dict, List, Optional


class FlowState(Enum):
    AGUARDANDO_TORNO = 1
    INSPECIONANDO_TORNO = 2
    RESULTADO_TORNO = 3
    AGUARDANDO_FRESA = 4
    INSPECIONANDO_FRESA = 5
    RESULTADO_FRESA = 6
    FALHA = 99


STATE_TEXT = {
    FlowState.AGUARDANDO_TORNO: "Aguardando peça do torno",
    FlowState.INSPECIONANDO_TORNO: "Inspecionando (pós-torno)",
    FlowState.RESULTADO_TORNO: "Resultado enviado — aguardando remoção",
    FlowState.AGUARDANDO_FRESA: "Aguardando peça da fresadora",
    FlowState.INSPECIONANDO_FRESA: "Inspecionando (pós-fresa)",
    FlowState.RESULTADO_FRESA: "Resultado enviado — aguardando remoção",
    FlowState.FALHA: "FALHA — aguardando reset",
}

# Passos do fluxo exibidos na IHM (texto, estado em que o passo está "ativo")
FLOW_STEPS = [
    ("1. Recebe sinal de inspeção após o torno", FlowState.AGUARDANDO_TORNO),
    ("2. Realiza a inspeção", FlowState.INSPECIONANDO_TORNO),
    ("3. Envia aprovado / reprovado", FlowState.RESULTADO_TORNO),
    ("4. Recebe sinal: robô removeu a peça", FlowState.RESULTADO_TORNO),
    ("5. Recebe sinal: robô inseriu peça após fresadora", FlowState.AGUARDANDO_FRESA),
    ("6. Realiza a inspeção", FlowState.INSPECIONANDO_FRESA),
    ("7. Envia aprovado / reprovado", FlowState.RESULTADO_FRESA),
    ("8. Recebe sinal: robô removeu a peça", FlowState.RESULTADO_FRESA),
]

INPUT_NAMES = ["inspecao_torno", "peca_removida", "inspecao_fresa", "reset_falha"]

INPUT_TEXT = {
    "inspecao_torno": "Peça do torno",
    "peca_removida": "Peça removida",
    "inspecao_fresa": "Peça da fresa",
    "reset_falha": "Reset",
}
OUTPUT_NAMES = ["pronto", "ocupado", "aprovado", "reprovado", "concluida", "erro"]


class InspectionFlowModel:
    def __init__(self, restart_after_torno_reject: bool = True):
        self.state = FlowState.AGUARDANDO_TORNO
        self.last_result: Optional[bool] = None      # True=aprovado False=reprovado
        self.fault_message = ""
        self.restart_after_torno_reject = restart_after_torno_reject
        self._prev_inputs: Dict[str, bool] = {n: False for n in INPUT_NAMES}

        # Contadores de produção
        self.count = {"torno_ok": 0, "torno_nok": 0, "fresa_ok": 0, "fresa_nok": 0}

        # Callbacks (Observer)
        self.on_state_changed: List[Callable[[FlowState], None]] = []
        self.on_request_inspection: List[Callable[[str], None]] = []
        self.on_log: List[Callable[[str], None]] = []
        self.on_warning: List[Callable[[str], None]] = []   # sinal ignorado etc.
        self.on_reset: List[Callable[[], None]] = []

    # ------------------------------------------------------------ helpers
    def _emit(self, callbacks, *args):
        for cb in callbacks:
            cb(*args)

    def _log(self, msg: str):
        self._emit(self.on_log, msg)

    def _ignored(self, name: str) -> None:
        exp = ", ".join(INPUT_TEXT[n] for n in self.expected_inputs() if n != "reset_falha")
        msg = (f"Sinal '{INPUT_TEXT[name]}' ignorado: o sistema está em "
               f"'{STATE_TEXT[self.state]}'. Esperado: {exp or 'aguarde a inspeção'}.")
        self._log("AVISO: " + msg)
        self._emit(self.on_warning, msg)

    def expected_inputs(self) -> set:
        """Sinais do CLP aceitos no estado atual (o reset é sempre aceito)."""
        return {
            FlowState.AGUARDANDO_TORNO: {"inspecao_torno"},
            FlowState.RESULTADO_TORNO: {"peca_removida"},
            FlowState.AGUARDANDO_FRESA: {"inspecao_fresa"},
            FlowState.RESULTADO_FRESA: {"peca_removida"},
        }.get(self.state, set()) | {"reset_falha"}

    def _set_state(self, new_state: FlowState):
        if new_state != self.state:
            self.state = new_state
            self._log(f"Estado -> {STATE_TEXT[new_state]}")
            self._emit(self.on_state_changed, new_state)

    @property
    def current_stage(self) -> Optional[str]:
        if self.state in (FlowState.AGUARDANDO_TORNO, FlowState.INSPECIONANDO_TORNO,
                          FlowState.RESULTADO_TORNO):
            return "torno"
        if self.state in (FlowState.AGUARDANDO_FRESA, FlowState.INSPECIONANDO_FRESA,
                          FlowState.RESULTADO_FRESA):
            return "fresa"
        return None

    # ------------------------------------------------------------ entradas
    def process_inputs(self, inputs: Dict[str, bool]) -> None:
        """Chamado periodicamente com o estado atual das entradas do CLP."""
        rising = {n: bool(inputs.get(n, False)) and not self._prev_inputs.get(n, False)
                  for n in INPUT_NAMES}
        self._prev_inputs = {n: bool(inputs.get(n, False)) for n in INPUT_NAMES}

        if rising["reset_falha"]:
            self.reset()
            return

        for name in ("inspecao_torno", "inspecao_fresa", "peca_removida"):
            if rising[name]:
                self._handle_event(name)

    def _handle_event(self, name: str) -> None:
        s = self.state
        if name == "inspecao_torno":
            if s == FlowState.AGUARDANDO_TORNO:
                self.last_result = None
                self._set_state(FlowState.INSPECIONANDO_TORNO)
                self._emit(self.on_request_inspection, "torno")
            else:
                self._ignored(name)

        elif name == "inspecao_fresa":
            if s == FlowState.AGUARDANDO_FRESA:
                self.last_result = None
                self._set_state(FlowState.INSPECIONANDO_FRESA)
                self._emit(self.on_request_inspection, "fresa")
            else:
                self._ignored(name)

        elif name == "peca_removida":
            if s == FlowState.RESULTADO_TORNO:
                rejected = self.last_result is False
                self.last_result = None
                if rejected and self.restart_after_torno_reject:
                    self._log("Peça reprovada no torno removida -> aguardando nova peça do torno")
                    self._set_state(FlowState.AGUARDANDO_TORNO)
                else:
                    self._set_state(FlowState.AGUARDANDO_FRESA)
            elif s == FlowState.RESULTADO_FRESA:
                self.last_result = None
                self._log("Ciclo completo.")
                self._set_state(FlowState.AGUARDANDO_TORNO)
            else:
                self._ignored(name)

    # ------------------------------------------------------------ resultados
    def inspection_finished(self, approved: bool) -> None:
        """Chamado pelo controller quando a visão termina a inspeção."""
        if self.state == FlowState.INSPECIONANDO_TORNO:
            self.last_result = approved
            self.count["torno_ok" if approved else "torno_nok"] += 1
            self._log(f"Resultado torno: {'APROVADO' if approved else 'REPROVADO'}")
            self._set_state(FlowState.RESULTADO_TORNO)
        elif self.state == FlowState.INSPECIONANDO_FRESA:
            self.last_result = approved
            self.count["fresa_ok" if approved else "fresa_nok"] += 1
            self._log(f"Resultado fresa: {'APROVADO' if approved else 'REPROVADO'}")
            self._set_state(FlowState.RESULTADO_FRESA)
        # Fora desses estados o resultado é ignorado (ex.: inspeção manual)

    def fault(self, message: str) -> None:
        self.fault_message = message
        self.last_result = None
        self._log(f"FALHA: {message}")
        self._set_state(FlowState.FALHA)

    def reset(self) -> None:
        self.fault_message = ""
        self.last_result = None
        self._log("Reset do fluxo.")
        self.state = FlowState.AGUARDANDO_TORNO
        self._emit(self.on_reset)
        # sempre notifica, mesmo que já esteja em AGUARDANDO_TORNO
        self._emit(self.on_state_changed, self.state)

    def current_step_index(self) -> int:
        """Índice (0-7) do passo de FLOW_STEPS em andamento; -1 em falha.
        Os passos com índice menor já foram concluídos no ciclo atual."""
        return {
            FlowState.AGUARDANDO_TORNO: 0,
            FlowState.INSPECIONANDO_TORNO: 1,
            FlowState.RESULTADO_TORNO: 3,
            FlowState.AGUARDANDO_FRESA: 4,
            FlowState.INSPECIONANDO_FRESA: 5,
            FlowState.RESULTADO_FRESA: 7,
        }.get(self.state, -1)

    # ------------------------------------------------------------ saídas
    def outputs(self) -> Dict[str, bool]:
        """Estado das saídas digitais que vão para o CLP."""
        s = self.state
        in_result = s in (FlowState.RESULTADO_TORNO, FlowState.RESULTADO_FRESA)
        return {
            "pronto": s in (FlowState.AGUARDANDO_TORNO, FlowState.AGUARDANDO_FRESA),
            "ocupado": s in (FlowState.INSPECIONANDO_TORNO, FlowState.INSPECIONANDO_FRESA),
            "aprovado": in_result and self.last_result is True,
            "reprovado": in_result and self.last_result is False,
            "concluida": in_result,
            "erro": s == FlowState.FALHA,
        }
