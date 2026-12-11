"""
Testes unitários da camada MODEL (não precisam de câmera, CLP nem tela).

    python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest

import cv2
import numpy as np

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
        from models.image_io import imread  # cv2.imread falha com acentos no caminho
        mask = cv2.cvtColor(imread(os.path.join(ROOT, "tests", "dados", "silhueta_peca_laboratorio.png")),
                            cv2.COLOR_BGR2GRAY)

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
        # após a fresa só os furos são inspecionados
        self.assertEqual([c.key for c in r.characteristics],
                         ["diametro_furo_central", "quantidade_furos", "diametro_furos"])
        self.assertEqual(self.value(r, "quantidade_furos"), 6)
        self.assertAlmostEqual(self.value(r, "diametro_furo_central"), 12.0, delta=0.05)
        self.assertAlmostEqual(self.value(r, "diametro_furos"), 5.0, delta=0.05)

    def test_rejections(self):
        expected = {
            "torno_nok_cubo": "largura_cubo",
            # espessura/altura do cubo errada também muda a ALTURA TOTAL
            "torno_nok_espessura": ["altura_flange", "altura_total"],
            "torno_nok_altura_cubo": ["altura_cubo", "altura_total"],
            "torno_nok_desalinhado": "desalinhamento_cubo",
            "fresa_nok_furo": "diametro_furos",
            "fresa_nok_faltando_furo": "quantidade_furos",
            "fresa_nok_furo_central": "diametro_furo_central",
        }
        for name, key in expected.items():
            with self.subTest(name=name):
                r = self.run_case(name)
                self.assertFalse(r.approved)
                failed = [c.key for c in r.characteristics if c.enabled and not c.ok]
                self.assertEqual(failed, key if isinstance(key, list) else [key])

    def test_fresa_only_holes(self):
        """Excentricidade e passo angular não reprovam mais a peça da fresa."""
        for name in ("fresa_nok_excentrico", "fresa_nok_passo"):
            with self.subTest(name=name):
                self.assertTrue(self.run_case(name).approved)

    def test_measure_only_without_tolerance(self):
        """Tolerância desligada na etapa: só mede, resultado APROVADO."""
        ap = {"use_tolerance": {"torno": True, "fresa": False}}
        f = self.ins.analyze(imread(self.imgs["fresa_nok_furo"]), "superior")
        r = self.mm.evaluate(f, "fresa", self.cfg.section("tolerances")["fresa"], ap)
        self.assertTrue(r.approved, r.message)
        self.assertFalse(r.use_tolerance)
        self.assertTrue(all(not c.judged for c in r.characteristics))
        self.assertEqual(r.failed_items(), [])
        # a outra etapa continua usando a tolerância
        f = self.ins.analyze(imread(self.imgs["torno_nok_cubo"]), "lateral")
        self.assertFalse(self.mm.evaluate(f, "torno", self.cfg.section("tolerances")["torno"], ap).approved)
        # peça não detectada continua REPROVADA
        f = self.ins.analyze(np.full((720, 1280, 3), 35, np.uint8), "superior")
        self.assertFalse(self.mm.evaluate(f, "fresa", self.cfg.section("tolerances")["fresa"], ap).approved)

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
        # tolerâncias antigas da fresa (hexágono etc.) são removidas
        with open(path, "w") as f:
            json.dump({"tolerances": {"fresa": {"hexagono_entre_faces": {"enabled": True, "nominal": 26,
                                                                         "tol_inf": 0, "tol_sup": 0}}}}, f)
        c = ConfigModel(path)
        self.assertEqual(sorted(c.data["tolerances"]["fresa"]),
                         ["diametro_furo_central", "diametro_furos", "quantidade_furos"])
        self.assertEqual(c.data["approval"]["use_tolerance"], {"torno": True, "fresa": True})


class TestAutoPlanify(unittest.TestCase):
    """
    Câmera INCLINADA: a flange (círculo) aparece achatada numa direção. A
    planificação automática tem que desfazer isso e medir como na imagem reta.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.imgs = generate(cls.tmp, ppm=PPM)
        cls.cfg = ConfigModel(os.path.join(cls.tmp, "cfg.json"))
        cls.ins = FlangeInspector(cls.cfg.section("processing"))
        cls.img = imread(cls.imgs["fresa_ok"])
        cls.ref = cls.ins.analyze(cls.img, "superior")

    def squash(self, factor, angle_deg):
        """Encurta a imagem por ``factor`` na direção ``angle_deg`` (em volta da peça)."""
        o = self.ref.outer
        t = np.radians(angle_deg)
        d = np.array([np.cos(t), np.sin(t)])
        L = np.eye(2) + (factor - 1.0) * np.outer(d, d)
        c = np.array([o.cx, o.cy])
        A = np.hstack([L, (c - L @ c)[:, None]])
        return cv2.warpAffine(self.img, A, (self.img.shape[1], self.img.shape[0]),
                              flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def test_planifica_e_mede_como_reta(self):
        self.assertTrue(self.ref.found, self.ref.message)
        for factor, ang in ((0.93, 0.0), (0.95, 35.0), (0.96, 90.0), (0.94, 120.0)):
            with self.subTest(fator=factor, angulo=ang):
                f = self.ins.analyze(self.squash(factor, ang), "superior")
                self.assertTrue(f.found, f.message)
                self.assertIsNotNone(f.warp)
                self.assertAlmostEqual(f.tilt_ratio, factor, delta=0.004)
                self.assertAlmostEqual(f.outer.d, self.ref.outer.d, delta=0.6)
                self.assertAlmostEqual(f.bore.d, self.ref.bore.d, delta=0.6)
                self.assertEqual(len(f.holes), len(self.ref.holes))
                ref_h = np.median([h.d for h in self.ref.holes])
                self.assertAlmostEqual(np.median([h.d for h in f.holes]), ref_h, delta=0.6)
                self.assertAlmostEqual(f.pcd.d, self.ref.pcd.d, delta=0.8)

    def test_sem_planificar_a_medida_erra(self):
        """Garante que o teste mede algo: sem planificar, o furo central sai menor."""
        params = dict(self.cfg.section("processing"), auto_planify=False)
        f = FlangeInspector(params).analyze(self.squash(0.93, 0.0), "superior")
        self.assertTrue(f.found, f.message)
        self.assertLess(f.outer.d, self.ref.outer.d - 3.0)

    def test_imagem_reta_quase_nao_muda(self):
        self.assertGreater(self.ref.tilt_ratio, 0.998)

    def test_overlay_mostra_imagem_planificada(self):
        f = self.ins.analyze(self.squash(0.93, 0.0), "superior")
        out = FlangeInspector.draw_overlay(self.squash(0.93, 0.0), f, "fresa", PPM)
        self.assertEqual(out.shape, self.img.shape)

    def test_detecta_peca_ao_capturar_fundo(self):
        """'Capturar fundo' recusa (pergunta) se houver peça na imagem."""
        self.assertTrue(self.ins.part_present(self.img))
        vazio = np.zeros_like(self.img) + np.array([150, 110, 60], np.uint8)   # mesa azul vazia
        self.assertFalse(self.ins.part_present(vazio))

    def test_mediana_mantem_planificacao(self):
        frames = [self.ins.analyze(self.squash(0.95, 35.0), "superior") for _ in range(3)]
        m = FlangeInspector.median_features(frames)
        self.assertIsNotNone(m.warp)
        self.assertAlmostEqual(m.tilt_ratio, 0.95, delta=0.004)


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


class TestHistoryFolders(unittest.TestCase):
    """Imagens separadas em Aprovada/Reprovada x torno/fresa, nome numerado."""

    def test_folders_and_names(self):
        import re
        from datetime import datetime
        from models.history_model import HistoryModel
        from models.measurement_model import InspectionResult
        base = os.path.join(tempfile.mkdtemp(), "resultados")
        h = HistoryModel(base, True)
        h.create_result_folders()
        for top in ("Aprovada", "Reprovada"):
            for st in ("torno", "fresa"):
                self.assertTrue(os.path.isdir(os.path.join(base, top, f"{top} {st}")))
        img = np.full((40, 60, 3), 128, np.uint8)
        ts = datetime(2026, 12, 9, 17, 50, 4)
        p1 = h.record(InspectionResult("torno", True, True, "APROVADO", timestamp=ts), img)
        p2 = h.record(InspectionResult("torno", True, True, "APROVADO", timestamp=ts), img)
        p3 = h.record(InspectionResult("fresa", False, True, "REPROVADO", timestamp=ts), img)
        self.assertEqual(p1, os.path.join(base, "Aprovada", "Aprovada torno",
                                          "0001_aprovada_09-12-2026_17-50-04.png"))
        self.assertTrue(os.path.basename(p2).startswith("0002_aprovada_"))
        self.assertEqual(p3, os.path.join(base, "Reprovada", "Reprovada fresa",
                                          "0001_reprovada_09-12-2026_17-50-04.png"))
        for p in (p1, p2, p3):
            self.assertTrue(os.path.isfile(p))
        # data/hora escrita na imagem (canto superior direito); imagem original intacta
        saved = imread(p1)
        self.assertEqual(saved.shape, (40, 60, 3))
        self.assertGreater(int(saved[:20].max()), 200)      # texto branco
        self.assertLess(int(saved[:20].min()), 20)          # fundo preto
        self.assertTrue((img == 128).all())
        # a numeração continua depois de reiniciar o programa
        p4 = HistoryModel(base, True).record(
            InspectionResult("torno", True, True, "APROVADO", timestamp=ts), img)
        self.assertTrue(os.path.basename(p4).startswith("0003_"))


class TestRectifier(unittest.TestCase):
    """Planificação com tabuleiro xadrez: câmera inclinada + distorção da lente."""

    def test_recupera_inclinacao_e_mede_igual(self):
        import gerar_imagens_teste as g
        from models.rectifier import PlaneRectifier
        circles = [(60, 60, 30.0), (140, 110, 30.0), (230, 170, 30.0)]
        for tilt, k1 in ((0, 0.0), (25, -0.2)):
            with self.subTest(tilt=tilt, k1=k1):
                r, rep = PlaneRectifier.from_chessboard(
                    g.draw_chessboard_view(tilt_deg=tilt, k1=k1), 9, 6, 20.0)
                self.assertAlmostEqual(rep["tilt_deg"], tilt, delta=0.5)
                self.assertLess(rep["mean_err_mm"], 0.15)
                self.assertLess(rep["max_err_mm"], 0.35)
                img = r.apply(g.draw_chessboard_view(tilt_deg=tilt, k1=k1, board=False,
                                                     circles=circles))
                m = (cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) < 120).astype(np.uint8)
                cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
                axes = [cv2.fitEllipse(c)[1] for c in cs if cv2.contourArea(c) > 200]
                self.assertEqual(len(axes), 3)
                for a, b in axes:      # redondo e do mesmo tamanho em todo o campo
                    self.assertAlmostEqual(a / rep["ppm"], 30.0, delta=0.6)
                    self.assertAlmostEqual(b / rep["ppm"], 30.0, delta=0.6)
                    self.assertLess(abs(a - b) / rep["ppm"], 0.25)

    def test_sem_tabuleiro_e_persistencia(self):
        import gerar_imagens_teste as g
        from models.rectifier import PlaneRectifier, RectifyError
        with self.assertRaises(RectifyError):
            PlaneRectifier.from_chessboard(np.full((720, 1280, 3), 200, np.uint8), 9, 6, 20.0)
        img = g.draw_chessboard_view(tilt_deg=15)
        r, _ = PlaneRectifier.from_chessboard(img, 9, 6, 20.0)
        r2 = PlaneRectifier.from_dict(r.to_dict())
        self.assertTrue(np.array_equal(r.apply(img), r2.apply(img)))
        self.assertIsNone(PlaneRectifier.from_dict({}))
        small = np.zeros((100, 100, 3), np.uint8)
        self.assertIs(r.apply(small), small)     # tamanho diferente: não mexe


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
