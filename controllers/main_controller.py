"""
Controller principal: liga Models <-> Views <-> threads de hardware.

Fluxo de dados
--------------
  CLP ──Modbus──> ModbusController.inputs_changed ──> InspectionFlowModel.process_inputs
                                                        │ (borda de subida)
                                                        v
                                        on_request_inspection("torno"/"fresa")
                                                        │
  CameraThread.request_analysis(N quadros) <────────────┘
        │ (mediana de N análises do FlangeInspector)
        v
  analysis_ready ──> MeasurementModel.evaluate (mm + tolerâncias)
                     HistoryModel.record (CSV + imagem)
                     MainView (resultado, tabela, imagem)
                     InspectionFlowModel.inspection_finished(aprovado?)
                                                        │
                     on_state_changed ──> ModbusController.set_status ──> CLP
"""
import copy
import os
from datetime import datetime

import numpy as np

from PySide6.QtCore import QTimer

from controllers.camera_discovery import resolve_camera_config, scan_cameras
from controllers.camera_thread import CameraThread, bgr_to_qimage
from controllers.modbus_controller import ModbusController
from models.config_model import CHARACTERISTICS, STAGE_KEYS, STAGE_VIEW, STAGES, ConfigModel
from models.flange_inspector import FlangeInspector
from models.rectifier import PlaneRectifier, RectifyError
from models.history_model import HistoryModel
from models.image_io import imread, imwrite
from models.inspection_flow_model import INPUT_TEXT, STATE_TEXT, FlowState, InspectionFlowModel
from models.measurement_model import InspectionResult, MeasurementModel
from views.calibration_dialog import CalibrationDialog
from views.main_view import MainView
from views.settings_dialog import SettingsDialog

INSPECTING = (FlowState.INSPECIONANDO_TORNO, FlowState.INSPECIONANDO_FRESA)

# Característica usada como referência de calibração em cada vista
REF_CHARACTERISTIC = {"lateral": "largura_flange", "superior": "diametro_externo"}


class MainController:
    def __init__(self, config: ConfigModel, measurement: MeasurementModel,
                 flow: InspectionFlowModel, history: HistoryModel, view: MainView):
        self.config = config
        self.measurement = measurement
        self.flow = flow
        self.history = history
        self.view = view

        self.camera = None
        self.modbus = None
        self._calib_dialog = None
        self._last_result: InspectionResult = None
        self._last_by_stage = {}            # etapa -> último resultado (Modbus)
        self._busy_tags = set()             # pedidos de análise em andamento
        self._camera_name_ok = True
        self._camera_key = None             # (fonte, nome) da câmera aberta

        # Timeout de inspeção (câmera travada, peça não chega etc.)
        self._timeout = QTimer()
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._on_inspection_timeout)

        # LED de heartbeat na IHM (o heartbeat real é gerado na thread Modbus)
        self._hb = False
        self._hb_timer = QTimer()
        self._hb_timer.timeout.connect(self._blink_heartbeat)
        self._hb_timer.start(500)

        # ---- View -> Controller
        v = self.view
        v.settings_clicked.connect(self.open_settings)
        v.calibration_clicked.connect(self.open_calibration)
        v.manual_inspection_clicked.connect(self.manual_inspection)
        v.reset_clicked.connect(self.reset_fault)
        v.save_image_clicked.connect(self.save_snapshot)
        v.simulate_signal.connect(self._on_simulate)
        v.live_stage_changed.connect(self._ensure_camera)
        v.mask_view_toggled.connect(self._on_mask_view)

        # ---- Model (flow) -> Controller
        self.flow.on_state_changed.append(self._on_flow_state)
        self.flow.on_request_inspection.append(self._on_flow_request_inspection)
        self.flow.on_log.append(self.view.append_log)
        self.flow.on_warning.append(lambda msg: self.view.show_status(msg, "warn"))
        self.flow.on_reset.append(self._on_flow_reset)

        # ---- Inicialização
        self.view.set_calibration_status(self.measurement.ppm)
        self._start_camera()
        self._start_modbus()
        self._on_flow_state(self.flow.state)
        self.view.append_log("Sistema iniciado.")
        missing = [text for st, text in STAGES.items() if not self.measurement.is_calibrated(st)]
        for text in missing:
            self.view.append_log(f"ATENÇÃO: etapa '{text}' não calibrada — use o botão 'Calibração'.")
        if missing:
            # aviso único, depois que a janela aparecer
            QTimer.singleShot(600, lambda: self.view.show_message(
                "Calibração necessária",
                "Para as medidas aparecerem em mm, calibre a(s) etapa(s):\n\n  • "
                + "\n  • ".join(missing)
                + "\n\nClique em 'Calibração', posicione uma peça-padrão, confira a medida "
                  "sugerida e clique em 'Medir referência' e depois em 'Aplicar nesta etapa'."))

    # ============================================================ threads
    # ---- câmera por etapa -------------------------------------------------
    def _camera_cfg_for(self, stage: str) -> dict:
        """Configuração da câmera da etapa. A fresa pode ter câmera própria."""
        cfg = dict(self.config.section("camera"))
        if stage == "fresa":
            fsrc = str(cfg.get("fresa_source", "")).strip()
            fname = str(cfg.get("fresa_device_name", "")).strip()
            if fsrc or fname:
                cfg["source"] = fsrc or cfg["source"]
                cfg["device_name"] = fname
        return cfg

    def _key_for(self, stage: str):
        c = self._camera_cfg_for(stage)
        return (str(c.get("source")), str(c.get("device_name", "")))

    def _ensure_camera(self, stage: str) -> None:
        """Garante que a câmera aberta é a da etapa (troca se for diferente)."""
        if not stage:
            return
        if self.camera is not None and self._camera_key == self._key_for(stage):
            self.camera.set_live_stage(stage)
            return
        if self.camera is not None:
            self.view.append_log(f"Trocando para a câmera da etapa '{STAGES[stage]}'...")
            self.camera.stop()
            self.camera = None
            self._busy_tags.clear()
        self._start_camera(stage)

    # ---- fundo de referência (por etapa) ------------------------------------
    def _bg_path(self, stage: str, rel: str = None) -> str:
        rel = rel or self.config.section("processing")["background_files"].get(stage, "")
        if not rel:
            return ""
        return rel if os.path.isabs(rel) else os.path.join(self.config.base_dir, rel)

    def _load_backgrounds(self) -> dict:
        out = {}
        for st in STAGES:
            path = self._bg_path(st)
            if path and os.path.isfile(path):
                img = imread(path)
                if img is not None:
                    out[st] = img
        return out

    # ---- planificação com tabuleiro xadrez ---------------------------------
    def _load_rectifiers(self) -> dict:
        cal = self.config.section("calibration")
        return {st: PlaneRectifier.from_dict(cal[st].get("rectify")) for st in STAGES}

    def _rectify_info(self):
        cal = self.config.section("calibration")
        info = {st: (cal[st].get("rectify") or {}).get("report") for st in STAGES}
        boards = {st: cal[st].get("chessboard", {}) for st in STAGES}
        return info, boards

    def _refresh_calib_dialog(self):
        if self._calib_dialog is not None:
            self._calib_dialog.set_rectify_info(*self._rectify_info())
            cal = self.config.section("calibration")
            self._calib_dialog.set_checks({st: cal[st].get("check", {}) for st in STAGES})

    def compute_rectification(self, stage: str, cols_sq: int, rows_sq: int, square_mm: float):
        """Calcula a planificação da etapa com o tabuleiro que está na imagem."""
        self._ensure_camera(stage)
        frame = self.camera.last_frame() if self.camera is not None else None
        cal = self.config.section("calibration")[stage]
        cal["chessboard"] = {"cols": int(cols_sq), "rows": int(rows_sq), "square_mm": float(square_mm)}
        try:
            # cantos INTERNOS = casas - 1
            rect, rep = PlaneRectifier.from_chessboard(frame, cols_sq - 1, rows_sq - 1, square_mm)
        except RectifyError as exc:
            self.config.save()
            self.view.append_log(f"Planificação '{STAGES[stage]}' falhou: {exc}")
            if self._calib_dialog is not None:
                self._calib_dialog.show_rectify_error(str(exc))
            return
        rep["date"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cal["rectify"] = rect.to_dict()
        cal["check"] = {}          # a geometria mudou: o erro antigo não vale mais
        self.config.save()
        if self.camera is not None:
            self.camera.set_rectifiers(self._load_rectifiers())
        self.view.append_log(
            f"Planificação '{STAGES[stage]}' calculada: escala do tabuleiro {rep['ppm']:.4f} px/mm, "
            f"inclinação {rep['tilt_deg']:.1f}°, erro médio {rep['mean_err_mm']:.3f} mm "
            f"(máx {rep['max_err_mm']:.3f} mm). Refaça a escala desta etapa.")
        self._refresh_calib_dialog()

    def clear_rectification(self, stage: str):
        cal = self.config.section("calibration")[stage]
        cal["rectify"] = {}
        cal["check"] = {}
        self.config.save()
        if self.camera is not None:
            self.camera.set_rectifiers(self._load_rectifiers())
        self.view.append_log(f"Planificação '{STAGES[stage]}' removida. Refaça a escala desta etapa.")
        self._refresh_calib_dialog()

    def _background_status(self) -> dict:
        status = {}
        for st in STAGES:
            path = self._bg_path(st)
            if path and os.path.isfile(path):
                img = imread(path)
                status[st] = (f"capturado ({img.shape[1]}x{img.shape[0]}) — {os.path.basename(path)}"
                              if img is not None else "arquivo inválido")
            else:
                status[st] = ""
        return status

    def capture_background(self, stage: str):
        """Guarda o quadro atual (SEM a peça) como fundo de referência da etapa."""
        self._ensure_camera(stage)
        frame = self.camera.last_frame() if self.camera is not None else None
        if frame is None:
            self.view.show_message("Capturar fundo", "A câmera não está enviando imagens.", True)
            return
        if self.camera.inspector.part_present(frame) and not self.view.ask_yes_no(
                "Capturar fundo",
                "Parece que há uma PEÇA na imagem.\n\n"
                "O fundo precisa ser capturado com a mesa VAZIA. Se a peça ficar no fundo, "
                "ela some da máscara enquanto estiver lá e, quando for retirada, o lugar dela "
                "vira uma peça fantasma.\n\n"
                "Retire a peça e clique em 'Capturar fundo' de novo.\n\n"
                "Capturar mesmo assim?", self._calib_dialog):
            self.view.append_log(f"Captura do fundo '{STAGES[stage]}' cancelada: peça na imagem.")
            return
        rel = os.path.join("config", f"fundo_{stage}.png")
        if not imwrite(self._bg_path(stage, rel), frame, 100):
            self.view.show_message("Capturar fundo", "Não foi possível gravar a imagem do fundo.", True)
            return
        self.config.section("processing")["background_files"][stage] = rel
        self.config.save()
        self.camera.set_backgrounds(self._load_backgrounds())
        self.view.append_log(f"Fundo de referência capturado para '{STAGES[stage]}' ({rel}).")
        if self._calib_dialog is not None:
            self._calib_dialog.set_background_status(self._background_status())

    def clear_background(self, stage: str):
        path = self._bg_path(stage)
        self.config.section("processing")["background_files"][stage] = ""
        self.config.save()
        if path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass
        if self.camera is not None:
            self.camera.set_backgrounds(self._load_backgrounds())
        self.view.append_log(f"Fundo de referência removido de '{STAGES[stage]}'.")
        if self._calib_dialog is not None:
            self._calib_dialog.set_background_status(self._background_status())

    def _on_mask_view(self, on: bool):
        self._show_mask = on
        if self.camera is not None:
            self.camera.set_show_mask(on)
        self.view.show_live_tab()

    def _start_camera(self, stage: str = None):
        stage = stage or self.flow.current_stage or "torno"
        cam_cfg, msg, name_ok = resolve_camera_config(self._camera_cfg_for(stage))
        if msg:
            self.view.append_log(msg)
        self._camera_name_ok = name_ok
        self._camera_key = self._key_for(stage)
        self.camera = CameraThread(cam_cfg, self.config.section("processing"))
        self.camera.set_ppm(self.measurement.ppm)
        self.camera.set_corrections({st: self.config.section("calibration")[st].get("correction", {})
                                     for st in self.config.section("calibration")})
        self.camera.set_backgrounds(self._load_backgrounds())
        self.camera.set_rectifiers(self._load_rectifiers())
        self.camera.set_live_stage(stage)
        self.camera.set_show_mask(getattr(self, "_show_mask", False))
        self.camera.frame_ready.connect(self.view.display_frame)
        self.camera.analysis_ready.connect(self._on_analysis_ready)
        self.camera.status_changed.connect(self._on_camera_status)
        self.camera.start()

    def _start_modbus(self):
        cfg = self.config.section("modbus")
        self.modbus = ModbusController(cfg)
        self.modbus.inputs_changed.connect(self._on_modbus_inputs)
        self.modbus.connection_changed.connect(self.view.set_modbus_status)
        self.modbus.log.connect(self.view.append_log)
        self.view.set_simulation_visible(cfg.get("mode") == "simulacao")
        self.modbus.start()
        self._push_outputs()

    def _stop_threads(self):
        for t in (self.camera, self.modbus):
            if t is not None:
                t.stop()
        self.camera = self.modbus = None
        self._busy_tags.clear()

    def cleanup(self):
        self._timeout.stop()
        self._hb_timer.stop()
        self._stop_threads()

    # ============================================================ Modbus
    def _on_modbus_inputs(self, inputs: dict):
        self.view.set_inputs(inputs)
        self.flow.process_inputs(inputs)

    def _on_simulate(self, name: str):
        if self.modbus is not None:
            self.view.append_log(f"[SIMULAÇÃO] pulso em '{name}'")
            self.modbus.simulate_pulse(name)

    def _push_outputs(self):
        outs = self.flow.outputs()
        self.view.set_outputs({**outs, "heartbeat": self._hb})
        if self.modbus is not None:
            self.modbus.set_status(self.flow.status_code())
            self.modbus.set_data(self._build_registers())

    def _build_registers(self) -> dict:
        """Valores das informações enviadas ao CLP; o endereço de cada uma vem
        de Configurações > Holding registers (modbus.register_map)."""
        res = self.flow.last_result
        c = self.flow.count
        return {
            "estado": self.flow.state.value,
            "resultado": 0 if res is None else (1 if res else 2),
            "etapa": {"torno": 1, "fresa": 2}.get(self.flow.current_stage, 0),
            "cont_torno_ok": c["torno_ok"], "cont_torno_nok": c["torno_nok"],
            "cont_fresa_ok": c["fresa_ok"], "cont_fresa_nok": c["fresa_nok"],
            **self._measure_registers(),
        }

    def _measure_registers(self) -> dict:
        """
        Para cada medida, da ÚLTIMA inspeção da sua etapa:
          val_<medida>: valor — mm x 100; contagem (un) como inteiro; sem medida -> 0
          res_<medida>: 0 não inspecionada (desativada ou tolerância desligada),
                        1 aprovada, 2 reprovada
        """
        out = {}
        for stage, keys in STAGE_KEYS.items():
            res = self._last_by_stage.get(stage)
            chars = {ch.key: ch for ch in res.characteristics} if res else {}
            for key in keys:
                ch = chars.get(key)
                v = None if ch is None else ch.value
                out["val_" + key] = 0 if v is None else int(round(v if ch.unit == "un" else v * 100))
                inspected = ch is not None and ch.enabled and ch.judged
                out["res_" + key] = 0 if not inspected else (1 if ch.ok else 2)
        return out

    def _blink_heartbeat(self):
        self._hb = not self._hb
        self.view.set_outputs({**self.flow.outputs(), "heartbeat": self._hb})

    # ============================================================ fluxo
    def _on_flow_state(self, state: FlowState):
        self.view.set_flow(STATE_TEXT[state], self.flow.current_step_index(),
                           fault=state == FlowState.FALHA)
        self.view.set_counters(self.flow.count)
        stage = self.flow.current_stage
        if stage:
            self.view.set_stage_selector(stage)
            self._ensure_camera(stage)
        expected = self.flow.expected_inputs()
        nxt = [INPUT_TEXT[n] for n in expected if n != "reset_falha"]
        if state in INSPECTING:
            hint = "Inspecionando... aguarde."
        elif state == FlowState.FALHA:
            hint = "Em falha: clique em 'Reset falha' (ou o CLP envia o comando 4)."
        else:
            hint = "Próximo sinal do robô: " + ", ".join(nxt)
        self.view.set_expected_signals(expected, hint)
        self.view.show_status(f"{STATE_TEXT[state]}  —  {hint}",
                              "error" if state == FlowState.FALHA else "info")
        if state in INSPECTING:
            self.view.set_result("inspecionando", "INSPECIONANDO", STAGES[stage])
            self.view.show_live_tab()
        elif state == FlowState.FALHA:
            self.view.set_result("falha", "FALHA", self.flow.fault_message)
        elif state == FlowState.AGUARDANDO_TORNO and self._last_result is None:
            self.view.set_result("aguardando", "AGUARDANDO", STATE_TEXT[state])
        self._push_outputs()

    def _on_flow_request_inspection(self, stage: str):
        if not self.measurement.is_calibrated(stage):
            # Erro de configuração não deve refugar uma peça boa -> FALHA
            self.flow.fault(f"Etapa '{STAGES[stage]}' NÃO calibrada — use o botão 'Calibração'")
            return
        self._ensure_camera(stage)
        n = int(self.config.section("processing").get("frames_per_inspection", 7))
        timeout_s = float(self.config.section("processing").get("inspection_timeout_s", 10))
        self._request(f"auto:{stage}", n, STAGE_VIEW[stage])
        self._timeout.start(int(timeout_s * 1000))

    def _on_inspection_timeout(self):
        if self.flow.state in INSPECTING:
            self._busy_tags.clear()
            self.flow.fault("Tempo de inspeção esgotado (câmera não respondeu)")

    def reset_fault(self):
        """Botão 'Reset falha' da IHM. O reset vindo do CLP (comando 4 no
        registrador de comando) chama flow.reset() direto; os dois caem em
        _on_flow_reset."""
        self.flow.reset()

    def _on_flow_reset(self):
        self._timeout.stop()
        self._busy_tags.discard("auto:torno")
        self._busy_tags.discard("auto:fresa")
        self._last_result = None
        self._last_by_stage = {}
        self.view.set_result("aguardando", "AGUARDANDO", "Sistema resetado")

    # ============================================================ visão
    def _request(self, tag: str, n_frames: int, view: str) -> bool:
        if self.camera is None:
            return False
        self._busy_tags.add(tag)
        self.camera.request_analysis(tag, n_frames, view)
        return True

    def _on_camera_status(self, ok: bool, msg: str):
        if ok and not self._camera_name_ok:   # aberta pelo índice, nome não verificado
            name = self.config.section("camera").get("device_name", "")
            msg = f"{msg} — '{name}' NÃO encontrada!"
            ok = False   # chip vermelho: provavelmente é a câmera errada
        self.view.set_camera_status(ok, msg)
        self.view.append_log(f"Câmera: {msg}")

    def _on_analysis_ready(self, tag: str, frame, feats):
        self._busy_tags.discard(tag)
        if tag.startswith("calib"):
            self._finish_calibration(feats)
            return
        origin, stage = tag.split(":", 1)
        if origin == "auto":
            self._timeout.stop()
            if self.flow.state not in INSPECTING:
                return   # chegou atrasado (ex.: depois de um reset)
            if feats.message.startswith("Sem câmera"):
                self.flow.fault(feats.message)
                return

        tol = self.config.section("tolerances")[stage]
        result = self.measurement.evaluate(feats, stage, tol, self.config.section("approval"))
        overlay = FlangeInspector.draw_overlay(frame, feats, stage, self.measurement.pixels_per_mm(stage),
                                               result.characteristics if result.use_tolerance else None)
        self._last_result = result
        self._last_by_stage[stage] = result

        try:
            self.history.record(result, overlay, origin="automatico" if origin == "auto" else "manual")
            if self.history.last_error:
                self.view.append_log(f"ERRO ao salvar imagem da inspeção: {self.history.last_error}")
        except OSError as exc:
            self.view.append_log(f"ERRO ao gravar histórico (CSV): {exc}")

        self._show_result(result, overlay, manual=(origin != "auto"))
        if origin == "auto":
            self.flow.inspection_finished(result.approved)
            self.view.set_counters(self.flow.count)
        self._push_outputs()

    def _show_result(self, result: InspectionResult, overlay, manual: bool):
        prefix = "[MANUAL] " if manual else ""
        title = "APROVADO" if result.approved else "REPROVADO"
        sub = f"{prefix}{STAGES[result.stage]} — {result.timestamp:%H:%M:%S}"
        if not result.approved:
            sub += "\n" + (", ".join(result.failed_items()) or result.message)
        elif not result.use_tolerance:
            sub += "\nSomente medição (tolerância desligada)"
        self.view.set_result("aprovado" if result.approved else "reprovado", title, sub)
        rows = [{
            "label": c.label, "unit": c.unit, "nominal": c.nominal, "lower": c.lower,
            "upper": c.upper, "value_text": c.value_text(), "ok": c.ok, "enabled": c.enabled,
            "similarity": c.similarity, "judged": c.judged,
        } for c in result.characteristics]
        self.view.show_measurements(f"{prefix}{STAGES[result.stage]} — {result.message}", rows)
        self.view.display_inspection_image(bgr_to_qimage(overlay))
        self.view.append_log(f"{prefix}Inspeção {STAGES[result.stage]}: {result.message}")

    def manual_inspection(self, stage: str):
        if self.flow.state in INSPECTING or self._busy_tags:
            self.view.show_status("Inspeção manual ignorada: já existe uma análise em andamento.", "warn")
            return
        if not self.measurement.is_calibrated(stage):
            self.view.show_message("Inspeção manual",
                                   f"A etapa '{STAGES[stage]}' ainda NÃO está calibrada.\n\n"
                                   "Clique em 'Calibração', posicione a peça-padrão e meça a "
                                   "referência (ou digite a escala px/mm) antes de inspecionar.", True)
            return
        n = int(self.config.section("processing").get("frames_per_inspection", 7))
        self.view.set_result("inspecionando", "INSPECIONANDO", f"[MANUAL] {STAGES[stage]}")
        self._ensure_camera(stage)
        self._request(f"manual:{stage}", n, STAGE_VIEW[stage])

    def save_snapshot(self):
        """Botão 'Salvar imagem': grava a imagem ORIGINAL (PNG, sem perda) e a
        imagem COM AS MEDIÇÕES (como aparece na tela)."""
        frame = self.camera.last_frame() if self.camera is not None else None
        if frame is None:
            self.view.show_message("Salvar imagem",
                                   "Não há imagem para salvar: a câmera não está enviando imagens.",
                                   True)
            return
        overlay = self.camera.last_overlay()
        ts = datetime.now()   # horário da captura (escrito na imagem com as medições)
        try:
            paths = [self.history.save_image(frame, "original", ts=ts, ext=".png")]
            if overlay is not None:
                paths.append(self.history.save_image(overlay, "medicoes", ts=ts, stamp=True))
        except OSError as exc:
            self.view.append_log(f"ERRO ao salvar imagem: {exc}")
            self.view.show_message("Salvar imagem", f"Não foi possível salvar a imagem:\n\n{exc}\n\n"
                                   "Verifique a 'Pasta de resultados' em Configurações > Sistema.", True)
            return
        for p in paths:
            self.view.append_log(f"Imagem salva: {p}")
        self.view.show_status(f"Imagem salva na pasta: {os.path.dirname(paths[0])}", "ok")
        self.view.show_message("Salvar imagem", "Imagem salva com sucesso:\n\n" + "\n".join(paths))

    # ============================================================ calibração
    def open_calibration(self):
        cal = self.config.section("calibration")
        tol = self.config.section("tolerances")
        refs, hints = {}, {}
        for st in STAGES:
            # Referência sugerida: a medida usada na última calibração; se a
            # etapa nunca foi calibrada, a MEDIDA NOMINAL da peça (tolerâncias).
            key = REF_CHARACTERISTIC[STAGE_VIEW[st]]
            nominal = float(tol.get(st, {}).get(key, {}).get("nominal", 0.0))
            if self.measurement.is_calibrated(st) or nominal <= 0:
                refs[st] = cal[st].get("reference_mm", 60.0)
                hints[st] = "valor usado na última calibração"
            else:
                refs[st] = nominal
                hints[st] = (f"valor NOMINAL de '{CHARACTERISTICS[key][0]}' — confira a peça-padrão "
                             f"com paquímetro/micrômetro e corrija se necessário")
        initial = self.flow.current_stage or "torno"
        if self.measurement.is_calibrated(initial):
            initial = next((st for st in STAGES if not self.measurement.is_calibrated(st)), initial)
        dlg = CalibrationDialog(self.measurement.ppm, refs, STAGES, STAGE_VIEW, initial, self.view,
                                hints=hints)
        dlg.stage_changed.connect(self._ensure_camera)          # mostra a câmera/vista da etapa
        dlg.capture_background_requested.connect(self.capture_background)
        dlg.clear_background_requested.connect(self.clear_background)
        dlg.set_background_status(self._background_status())
        dlg.rectify_requested.connect(self.compute_rectification)
        dlg.clear_rectify_requested.connect(self.clear_rectification)
        dlg.measure_requested.connect(self._start_calibration_measure)
        dlg.apply_requested.connect(self._apply_calibration)
        self._calib_dialog = dlg
        self._refresh_calib_dialog()
        dlg.exec()
        self._calib_dialog = None
        if self.flow.current_stage:
            self._ensure_camera(self.flow.current_stage)          # volta à etapa do fluxo

    def _start_calibration_measure(self, stage: str, ref_mm: float):
        n = max(10, int(self.config.section("processing").get("frames_per_inspection", 7)))
        self._calib_stage = stage
        self._ensure_camera(stage)
        if not self._request(f"calib:{stage}", n, STAGE_VIEW[stage]) and self._calib_dialog:
            self._calib_dialog.show_measurement(0, 0, "câmera indisponível")

    def _finish_calibration(self, feats):
        if self._calib_dialog is None:
            return
        if not feats.found:
            self._calib_dialog.show_measurement(0, 0, feats.message or "referência não encontrada")
            return
        # lateral: largura do retângulo maior | superior: Ø externo
        measured = feats.flange_w if getattr(feats, "view", "") == "lateral" else feats.outer.d
        ref_mm = self._calib_dialog.reference_mm()
        ppm = self.measurement.compute_ppm(measured, ref_mm)
        self._calib_dialog.show_measurement(measured, ppm)
        # ---- ERRO DE MEDIÇÃO: a referência medida com a escala ATUAL x real
        stage = self._calib_stage
        cur = self.measurement.pixels_per_mm(stage)
        samples = [v for v in getattr(feats, "calib_samples", []) if v is not None]
        scale = cur if cur > 0 else ppm
        check = {"ref_mm": round(ref_mm, 4), "n": len(samples),
                 "std_mm": round(float(np.std(samples)) / scale, 4) if len(samples) >= 2 and scale > 0 else None,
                 "measured_mm": None, "error_mm": None, "error_pct": None,
                 "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        if cur > 0:
            mm = measured / cur
            check.update(measured_mm=round(mm, 4), error_mm=round(mm - ref_mm, 4),
                         error_pct=round(100.0 * (mm - ref_mm) / ref_mm, 3))
            self.view.append_log(f"Erro de medição '{STAGES[stage]}': real {ref_mm:.3f} mm, medido "
                                 f"{mm:.3f} mm, erro {mm - ref_mm:+.3f} mm")
        self.config.section("calibration")[stage]["check"] = check
        self.config.save()
        self._calib_dialog.set_checks({st: self.config.section("calibration")[st].get("check", {})
                                       for st in STAGES})

    def _apply_calibration(self, stage: str, ppm: float):
        self.measurement.set_calibration(stage, ppm)
        cal = self.config.section("calibration")[stage]
        cal["pixels_per_mm"] = ppm
        if self._calib_dialog is not None:
            cal["reference_mm"] = self._calib_dialog.reference_mm()
        cal["date"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.config.save()
        if self.camera is not None:
            self.camera.set_ppm(self.measurement.ppm)
        self.view.set_calibration_status(self.measurement.ppm)
        self.view.append_log(f"Calibração '{STAGES[stage]}' aplicada: {ppm:.4f} px/mm")

    # ============================================================ configurações
    def open_settings(self):
        if self.flow.state in INSPECTING:
            self.view.show_message("Configurações", "Aguarde o fim da inspeção em andamento.", True)
            return
        password = str(self.config.section("system").get("password", ""))
        if password:
            typed = self.view.ask_password()
            if typed is None:
                return
            if typed != password:
                self.view.show_message("Configurações", "Senha incorreta.", True)
                return
        dlg = SettingsDialog(copy.deepcopy(self.config.data), CHARACTERISTICS, STAGES, self.view)
        dlg.scan_cameras_requested.connect(lambda: self._scan_cameras(dlg))
        dlg.driver_settings_requested.connect(
            lambda: self.camera.open_driver_settings() if self.camera else None)
        if dlg.exec():
            self._apply_settings(dlg.get_config())

    def _scan_cameras(self, dlg):
        """Lista as câmeras conectadas. A câmera em uso é liberada durante a
        busca (senão ela apareceria como 'não abriu') e reaberta em seguida."""
        if self.camera is not None:
            self.camera.stop()
            self.camera = None
        try:
            cams = scan_cameras()
        finally:
            self._start_camera()
        dlg.set_camera_list(cams)
        for c in cams:
            self.view.append_log(f"Câmera encontrada: [{c['index']}] {c['name']} "
                                 f"{'%dx%d' % (c['width'], c['height']) if c['ok'] else '(não abriu)'}")

    def _apply_settings(self, new_cfg: dict):
        # A calibração é gerida pelo diálogo próprio; preserva o valor atual
        new_cfg["calibration"] = self.config.section("calibration")
        self.config.replace(new_cfg)
        sysc = self.config.section("system")
        self.history.configure(self.config.output_dir(), bool(sysc["save_images"]))
        try:
            self.history.create_result_folders()
        except OSError as exc:
            self.view.append_log(f"ERRO ao criar as pastas de imagens: {exc}")
        self.flow.restart_after_torno_reject = bool(sysc["restart_after_torno_reject"])
        self.view.append_log("Configurações salvas. Reiniciando câmera e Modbus...")
        self._timeout.stop()
        self._stop_threads()
        self._start_camera()
        self._start_modbus()
