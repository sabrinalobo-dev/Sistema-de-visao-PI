"""
Testes unitários da camada MODEL (não precisam de câmera, CLP nem tela).

    python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from gerar_imagens_teste import generate  # noqa: E402
from models.image_io import imread  # noqa: E402
from models import (STAGE_VIEW, ConfigModel, FlangeInspector, FlowState,  # noqa: E402
                    InspectionFlowModel, MeasurementModel)

PPM = 10.0


class TestInspector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.imgs = generate(cls.tmp, ppm=PPM)
        cls.cfg = ConfigModel(os.path.join(cls.tmp, "cfg.json"))
        cls.ins = FlangeInspector(cls.cfg.section("processing"))
        cls.mm = MeasurementModel({"torno": PPM, "fresa": PPM})

    def run_case(self, name):
        stage = name.split("_")[0]
        feats = self.ins.analyze(imread(self.imgs[name]), STAGE_VIEW[stage])
        return self.mm.evaluate(feats, stage, self.cfg.section("tolerances")[stage])

    def value(self, res, key):
        return next(c.value for c in res.characteristics if c.key == key)

    def test_torno_side_accuracy(self):
        for name in ("torno_ok", "torno_ok_inclinada", "torno_ok_invertida"):
            with self.subTest(name=name):
                r = self.run_case(name)
                self.assertTrue(r.approved, r.message)
                self.assertAlmostEqual(self.value(r, "largura_flange"), 60.0, delta=0.05)
                self.assertAlmostEqual(self.value(r, "altura_flange"), 8.0, delta=0.05)
                self.assertAlmostEqual(self.value(r, "largura_cubo"), 30.0, delta=0.05)
                self.assertAlmostEqual(self.value(r, "altura_cubo"), 10.0, delta=0.05)
                self.assertAlmostEqual(self.value(r, "altura_total"), 18.0, delta=0.05)
                self.assertLess(self.value(r, "desalinhamento_cubo"), 0.06)

    def test_side_any_orientation_and_three_steps(self):
        import gerar_imagens_teste as g
        for ang in (0, 32, 90, 147, -60):
            with self.subTest(angle=ang):
                f = self.ins.analyze(g._draw_side(PPM, angle_deg=ang, seed=5), "lateral")
                self.assertTrue(f.found, f.message)
                self.assertAlmostEqual(f.flange_w / PPM, 60.0, delta=0.05)
                self.assertAlmostEqual(f.hub_h / PPM, 10.0, delta=0.05)
        # peça de 3 degraus deitada e girada (como a peça de teste do laboratório)
        f = self.ins.analyze(self.imgs and imread(self.imgs["torno_3degraus_girada"]), "lateral")
        self.assertTrue(f.found, f.message)
        self.assertAlmostEqual(f.flange_w / PPM, 24.0, delta=0.05)
        self.assertAlmostEqual(f.hub_w / PPM, 18.0, delta=0.05)
        self.assertAlmostEqual(f.total_h / PPM, 52.0, delta=0.05)

    def test_background_capture_front_light(self):
        """Luz de frente + fundo não uniforme + sombra: só funciona com o fundo
        capturado — e aí mede corretamente (sombra ignorada)."""
        frame = imread(self.imgs["torno_luz_frente"])
        empty = imread(self.imgs["fundo_vazio_luz_frente"])
        self.assertFalse(self.ins.analyze(frame, "lateral").found)       # sem fundo: recusa
        f = self.ins.analyze(frame, "lateral", empty)
        self.assertTrue(f.found, f.message)
        ppm = 6.0
        self.assertAlmostEqual(f.flange_w / ppm, 30.0, delta=0.2)
        self.assertAlmostEqual(f.flange_h / ppm, 40.0, delta=0.2)
        self.assertAlmostEqual(f.hub_w / ppm, 22.0, delta=0.2)
        self.assertAlmostEqual(f.total_h / ppm, 62.0, delta=0.2)

    def test_real_lab_part_silhouette(self):
        """
        Silhueta REAL da peça de teste do laboratório (3 degraus, deitada,
        inclinada ~4°, ponta arredondada, degraus "chanfrados" pela
        perspectiva). Tem que ser medida, e de forma coerente em 2 escalas.
        """
        import numpy as np
        mask = cv2.imread(os.path.join(ROOT, "tests", "dados", "silhueta_peca_laboratorio.png"), 0)

        def frame(scale):
            m = cv2.resize(mask, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
            a = cv2.GaussianBlur(m, (5, 5), 1.2).astype(np.float32) / 255
            a = cv2.copyMakeBorder(a, 120, 120, 120, 120, cv2.BORDER_CONSTANT, value=0)
            bg = np.zeros(a.shape + (3,), np.float32) + (180, 140, 110)
            img = bg * (1 - a[..., None]) + np.float32([170, 175, 180]) * a[..., None]
            img += np.random.default_rng(0).normal(0, 3, img.shape)
            return np.clip(img, 0, 255).astype(np.uint8)

        f1 = self.ins.analyze(frame(1.0), "lateral")
        f2 = self.ins.analyze(frame(2.0), "lateral")
        self.assertTrue(f1.found, f1.message)
        self.assertTrue(f2.found, f2.message)
        for attr in ("flange_w", "flange_h", "hub_w", "total_h"):
            self.assertAlmostEqual(getattr(f2, attr) / getattr(f1, attr), 2.0, delta=0.04, msg=attr)

    def test_side_rejects_irregular_silhouette(self):
        """Silhueta que não é feita de retângulos (sombra/reflexo): RECUSA."""
        import numpy as np
        img = np.full((720, 1280, 3), 225, np.uint8)
        cv2.ellipse(img, (640, 360), (300, 90), 15, 0, 360, (25, 25, 25), -1)
        cv2.ellipse(img, (640, 250), (120, 60), 15, 0, 360, (25, 25, 25), -1)
        f = self.ins.analyze(img, "lateral")
        self.assertFalse(f.found)

    def test_fresa_ok_accuracy(self):
        r = self.run_case("fresa_ok")
        self.assertTrue(r.approved, r.message)
        self.assertAlmostEqual(self.value(r, "hexagono_entre_faces"), 26.0, delta=0.05)
        self.assertAlmostEqual(self.value(r, "diametro_primitivo"), 46.0, delta=0.05)
        self.assertEqual(self.value(r, "quantidade_furos"), 6)
        self.assertAlmostEqual(self.value(r, "diametro_externo"), 60.0, delta=0.05)
        self.assertAlmostEqual(self.value(r, "diametro_furo_central"), 12.0, delta=0.05)

    def test_rejections(self):
        expected = {
            "torno_nok_cubo": "largura_cubo",
            # espessura/altura do cubo errada também muda a ALTURA TOTAL
            "torno_nok_espessura": ["altura_flange", "altura_total"],
            "torno_nok_altura_cubo": ["altura_cubo", "altura_total"],
            "torno_nok_desalinhado": "desalinhamento_cubo",
            "fresa_nok_excentrico": "concentricidade",
            "fresa_nok_furo": "diametro_furos",
            "fresa_nok_faltando_furo": "quantidade_furos",
            "fresa_nok_hexagono": "hexagono_entre_faces",
            "fresa_nok_passo": "erro_passo_angular",
        }
        for name, key in expected.items():
            with self.subTest(name=name):
                r = self.run_case(name)
                self.assertFalse(r.approved)
                failed = [c.key for c in r.characteristics if c.enabled and not c.ok]
                self.assertEqual(failed, key if isinstance(key, list) else [key])

    def test_percent_similarity_approval(self):
        """Modo 'semelhança mínima 80%': nominal ±20% nas medidas de nominal > 0."""
        ap = {"use_percent": True, "min_similarity_pct": 80.0}
        tol = self.cfg.section("tolerances")["torno"]
        f = self.ins.analyze(imread(self.imgs["torno_nok_cubo"]), "lateral")     # cubo 31 (nominal 30)
        self.assertFalse(self.mm.evaluate(f, "torno", tol).approved)            # em mm: reprova
        r = self.mm.evaluate(f, "torno", tol, ap)                               # em %: aprova
        self.assertTrue(r.approved, r.message)
        cubo = next(c for c in r.characteristics if c.key == "largura_cubo")
        self.assertAlmostEqual(cubo.similarity, 96.7, delta=0.2)
        self.assertAlmostEqual(cubo.lower, 24.0, delta=1e-6)
        self.assertAlmostEqual(cubo.upper, 36.0, delta=1e-6)
        # nominal zero (desalinhamento) continua na tolerância em mm
        f = self.ins.analyze(imread(self.imgs["torno_nok_desalinhado"]), "lateral")
        r = self.mm.evaluate(f, "torno", tol, ap)
        self.assertFalse(r.approved)
        self.assertEqual([c.key for c in r.characteristics if c.enabled and not c.ok],
                         ["desalinhamento_cubo"])
        # medida 25% fora do nominal: reprova mesmo no modo percentual
        import gerar_imagens_teste as g
        f = self.ins.analyze(g._draw_side(PPM, hub_w=37.5, seed=8), "lateral")
        r = self.mm.evaluate(f, "torno", tol, ap)
        self.assertFalse(r.approved)

    def test_no_part(self):
        import numpy as np
        for view, stage in (("superior", "fresa"), ("lateral", "torno")):
            with self.subTest(view=view):
                feats = self.ins.analyze(np.full((720, 1280, 3), 35, np.uint8), view)
                self.assertFalse(feats.found)
                r = self.mm.evaluate(feats, stage, self.cfg.section("tolerances")[stage])
                self.assertFalse(r.approved)

    def test_not_calibrated_per_stage(self):
        feats = self.ins.analyze(imread(self.imgs["torno_ok"]), "lateral")
        mm = MeasurementModel({"fresa": PPM})          # só a fresa calibrada
        r = mm.evaluate(feats, "torno", self.cfg.section("tolerances")["torno"])
        self.assertFalse(r.approved)
        self.assertIn("NÃO calibrada", r.message)

    def test_calibration_both_views(self):
        top = self.ins.analyze(imread(self.imgs["referencia_superior"]), "superior")
        side = self.ins.analyze(imread(self.imgs["referencia_lateral"]), "lateral")
        self.assertAlmostEqual(self.mm.compute_ppm(top.outer.d, 60.0), PPM, delta=0.01)
        self.assertAlmostEqual(self.mm.compute_ppm(side.flange_w, 60.0), PPM, delta=0.01)

    def test_config_migration(self):
        import json
        path = os.path.join(self.tmp, "old.json")
        with open(path, "w") as f:
            json.dump({"calibration": {"pixels_per_mm": 9.5, "reference_diameter_mm": 50},
                       "tolerances": {"torno": {"diametro_externo": {"enabled": True, "nominal": 1,
                                                                    "tol_inf": 0, "tol_sup": 0}}}}, f)
        c = ConfigModel(path)
        self.assertEqual(c.data["calibration"]["fresa"]["pixels_per_mm"], 9.5)
        self.assertEqual(c.data["calibration"]["torno"]["pixels_per_mm"], 0.0)
        self.assertIn("largura_flange", c.data["tolerances"]["torno"])


class TestImageIO(unittest.TestCase):
    """Caminhos com acentos (ex.: '01 - Graduação') — no Windows o cv2.imwrite falha."""

    def test_accented_path(self):
        import numpy as np
        from models.image_io import imwrite
        from models.history_model import HistoryModel
        base = os.path.join(tempfile.mkdtemp(), "01 - Graduação", "09 - Fase 9", "resultados")
        img = np.full((40, 60, 3), 128, np.uint8)
        path = os.path.join(base, "teste_ação.png")
        self.assertTrue(imwrite(path, img))
        self.assertEqual(imread(path).shape, img.shape)
        saved = HistoryModel(base).save_image(img, "captura")
        self.assertTrue(os.path.isfile(saved))
        with self.assertRaises(OSError):
            HistoryModel(base).save_image(None, "vazia")


class TestStabilizer(unittest.TestCase):
    """Os números do vídeo ao vivo não podem 'dançar' com o ruído da webcam."""

    @classmethod
    def setUpClass(cls):
        import numpy as np
        import gerar_imagens_teste as g
        from models import LiveStabilizer
        cls.np, cls.g, cls.LS = np, g, LiveStabilizer
        cls.ins = FlangeInspector(ConfigModel(os.path.join(tempfile.mkdtemp(), "c.json"))
                                  .section("processing"))

    def noisy(self, seed, **kw):
        np = self.np
        img = self.g._draw_side(PPM, noise=6.0, seed=seed, **kw)
        r = np.random.default_rng(seed)
        m = np.float32([[1, 0, r.uniform(-0.3, 0.3)], [0, 1, r.uniform(-0.3, 0.3)]])
        img = cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), borderMode=cv2.BORDER_REPLICATE)
        return np.clip(img * r.uniform(0.85, 1.15), 0, 255).astype(np.uint8)

    def test_numbers_stay_fixed_and_follow_part_change(self):
        st = self.LS(FlangeInspector.median_features, 15, 0.02)
        shown = []
        for i in range(40):
            f = self.ins.analyze(self.noisy(i), "lateral")
            shown.append(round(st.update(f, PPM).hub_w / PPM, 2))
        self.assertEqual(len(set(shown[15:])), 1, f"valor mudou: {set(shown[15:])}")
        # um quadro ruim isolado NÃO muda a tela
        bad = self.ins.analyze(self.noisy(98, hub_w=30.5), "lateral")
        self.assertAlmostEqual(st.update(bad, PPM).hub_w / PPM, shown[-1], delta=0.011)
        # peça trocada (cubo 30,4 mm): a tela acompanha no 2º quadro
        for seed in (99, 100):
            f = self.ins.analyze(self.noisy(seed, hub_w=30.4), "lateral")
            out = st.update(f, PPM)
        self.assertAlmostEqual(out.hub_w / PPM, 30.4, delta=0.05)


class TestFlow(unittest.TestCase):
    def setUp(self):
        self.f = InspectionFlowModel(restart_after_torno_reject=True)
        self.requests = []
        self.f.on_request_inspection.append(self.requests.append)

    def pulse(self, name):
        self.f.process_inputs({name: True})
        self.f.process_inputs({name: False})

    def test_full_cycle(self):
        f = self.f
        self.assertTrue(f.outputs()["pronto"])
        self.pulse("inspecao_torno")
        self.assertEqual(f.state, FlowState.INSPECIONANDO_TORNO)
        self.assertEqual(self.requests, ["torno"])
        self.assertTrue(f.outputs()["ocupado"])
        f.inspection_finished(True)
        o = f.outputs()
        self.assertTrue(o["aprovado"] and o["concluida"] and not o["reprovado"])
        self.pulse("peca_removida")
        self.assertEqual(f.state, FlowState.AGUARDANDO_FRESA)
        self.assertFalse(f.outputs()["aprovado"])
        self.pulse("inspecao_fresa")
        self.assertEqual(self.requests, ["torno", "fresa"])
        f.inspection_finished(False)
        self.assertTrue(f.outputs()["reprovado"])
        self.pulse("peca_removida")
        self.assertEqual(f.state, FlowState.AGUARDANDO_TORNO)
        self.assertEqual(f.count, {"torno_ok": 1, "torno_nok": 0, "fresa_ok": 0, "fresa_nok": 1})

    def test_out_of_sequence_ignored(self):
        self.pulse("inspecao_fresa")
        self.pulse("peca_removida")
        self.assertEqual(self.f.state, FlowState.AGUARDANDO_TORNO)
        self.assertEqual(self.requests, [])

    def test_level_signal_triggers_once(self):
        for _ in range(5):
            self.f.process_inputs({"inspecao_torno": True})
        self.assertEqual(self.requests, ["torno"])

    def test_torno_reject_restart(self):
        self.pulse("inspecao_torno")
        self.f.inspection_finished(False)
        self.pulse("peca_removida")
        self.assertEqual(self.f.state, FlowState.AGUARDANDO_TORNO)

    def test_torno_reject_continue(self):
        self.f.restart_after_torno_reject = False
        self.pulse("inspecao_torno")
        self.f.inspection_finished(False)
        self.pulse("peca_removida")
        self.assertEqual(self.f.state, FlowState.AGUARDANDO_FRESA)

    def test_expected_inputs(self):
        f = self.f
        self.assertEqual(f.expected_inputs(), {"inspecao_torno", "reset_falha"})
        self.pulse("inspecao_torno")
        self.assertEqual(f.expected_inputs(), {"reset_falha"})
        f.inspection_finished(True)
        self.assertEqual(f.expected_inputs(), {"peca_removida", "reset_falha"})
        self.pulse("peca_removida")
        self.assertEqual(f.expected_inputs(), {"inspecao_fresa", "reset_falha"})

    def test_warning_and_reset_callbacks(self):
        warns, resets = [], []
        self.f.on_warning.append(warns.append)
        self.f.on_reset.append(lambda: resets.append(1))
        self.pulse("inspecao_fresa")
        self.assertEqual(len(warns), 1)
        self.assertIn("Esperado: Peça do torno", warns[0])
        self.pulse("reset_falha")
        self.assertEqual(resets, [1])

    def test_fault_and_reset(self):
        self.pulse("inspecao_torno")
        self.f.fault("teste")
        self.assertTrue(self.f.outputs()["erro"])
        self.pulse("inspecao_torno")
        self.assertEqual(self.f.state, FlowState.FALHA)
        self.pulse("reset_falha")
        self.assertEqual(self.f.state, FlowState.AGUARDANDO_TORNO)
        self.assertFalse(self.f.outputs()["erro"])

    def test_status_register(self):
        """Código do holding register de status: 1 aguard. 2 ocup. 3 aprov. 4 reprov. 5 falha."""
        f = self.f
        self.assertEqual(f.status_code(), 1)
        self.pulse("inspecao_torno")
        self.assertEqual(f.status_code(), 2)
        f.inspection_finished(True)
        self.assertEqual(f.status_code(), 3)
        self.pulse("peca_removida")
        self.assertEqual(f.status_code(), 1)            # aguardando fresa
        self.pulse("inspecao_fresa")
        f.inspection_finished(False)
        self.assertEqual(f.status_code(), 4)
        f.fault("teste")
        self.assertEqual(f.status_code(), 5)


class TestModbusConfigMigration(unittest.TestCase):
    def test_old_coil_maps_removed(self):
        import json
        path = os.path.join(tempfile.mkdtemp(), "cfg.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"modbus": {"mode": "servidor", "inputs": {"inspecao_torno": 0},
                                  "outputs": {"pronto": 10}}}, fh)
        m = ConfigModel(path).data["modbus"]
        self.assertNotIn("inputs", m)
        self.assertNotIn("outputs", m)
        self.assertEqual(m["mode"], "servidor")
        self.assertEqual((m["command_register"], m["status_register"]), (100, 101))


if __name__ == "__main__":
    unittest.main()
