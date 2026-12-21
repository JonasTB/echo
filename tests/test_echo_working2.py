"""CP 018: Entusiasmado + Curioso 2.0, variante Moderada (aprovada): deslocamento composto <= 4 px, barra de atividade."""
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import echo_mascots as em  # noqa: E402

needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente")
FPS = 15
LEAD, SAT = em.mascot_size(em.LEAD_MASCOT_H), em.mascot_size(em.SAT_MASCOT_H)
GEOMETRY = {128: (14.5, 13.5, (40, 31, 44, 6)), 106: (17.0, 16.5, (33, 20, 36, 5))}     # prévia v3 aprovada
BODY_ONLY = SimpleNamespace(olhos_em=lambda t: ("redondos", "redondos"), extras=())


def working(shape, size, phase=1.0, now=0.0):
    m = em.Mascot(shape, em._color(shape, 0), size, phase)
    m.set_working(True, now)
    return m


@needs_oa
class Calibration(unittest.TestCase):
    def test_orbit_sizes_use_the_approved_moderate_values(self):
        for h, (ux, uy, _) in GEOMETRY.items():
            self.assertEqual(em.work_amplitude(h), (ux, uy))
        self.assertEqual((LEAD[1], SAT[1]), (128, 106))

    def test_other_sizes_keep_the_same_real_pixels(self):
        for h in (60, 90, 150):
            ux, uy = em.work_amplitude(h)
            ref = em._reference(h)
            self.assertAlmostEqual(ux * h, GEOMETRY[ref][0] * ref)
            self.assertAlmostEqual(uy * h, GEOMETRY[ref][1] * ref)

    def test_params_follow_the_approved_formulas_with_the_agents_own_phase(self):
        for shape, size in (("orbita", LEAD), ("fantasma", SAT)):
            phase = em.phase_of("agent-00000000-0000-4000-8000-000000000002")
            m = working(shape, size, phase)
            ux, uy, _ = GEOMETRY[size[1]]
            for k in range(0, 150, 7):
                now = k / FPS
                t = now + phase                                     # relógio individual, nunca global
                base = em._library().parametros("trabalhando", t)
                got, _ = m.anim.parametros_atuais(now)
                self.assertAlmostEqual(got["dx"], base["dx"] + ux * math.sin(2 * math.pi * t / 3.6))
                self.assertAlmostEqual(got["dy"], base["dy"] + uy * math.sin(2 * math.pi * t / 2.4))
                self.assertAlmostEqual(got["rot"], 1.8 * math.sin(2 * math.pi * t / 5.2))
                for key in ("olhaX", "olhaY", "pisca", "sy", "sx", "kL", "kW"):
                    self.assertEqual(got[key], base[key], key)       # olhos, olhares, piscadas e amasso intactos

    # as seis identidades aprovadas (forma, tamanho): o pico REAL da prévia é <= 4,0 px; as demais formas, <= 4,5 px
    # (meio pixel da medição pelo centro da caixa, quando a inclinação desloca a silhueta de formas assimétricas)
    TEAM = (("orbita", LEAD), ("ombro-cloud", SAT), ("fantasma", SAT), ("nova", SAT), ("maestro", SAT))

    def test_composed_displacement_in_real_pixels_for_the_team_and_all_12_shapes(self):
        """Pico REAL (centro do corpo renderizado, sem extras) em 40 s do movimento composto, 12 formas x 2 tamanhos."""
        for shape in em.shape_ids():
            for size in (LEAD, SAT):
                m = working(shape, size)
                forma, estilo, col = m.anim.forma, m.anim.estilo, m.color
                neutral = em.oa.desenhar(forma, dict(em.oa.NEUTRO), BODY_ONLY, 0.0, col, 1.0, estilo).getbbox()
                cx, cy = (neutral[0] + neutral[2]) / 2, (neutral[1] + neutral[3]) / 2
                ux, uy, _ = GEOMETRY[size[1]]
                peak = [0.0, 0.0]

                def measure(params, t=0.0):
                    bb = em.oa.desenhar(forma, params, BODY_ONLY, t, col, 1.0, estilo).getbbox()
                    peak[0] = max(peak[0], abs((bb[0] + bb[2]) / 2 - cx))
                    peak[1] = max(peak[1], abs((bb[1] + bb[3]) / 2 - cy))

                for k in range(0, 40 * FPS, 3):
                    measure(m.anim.parametros_atuais(k / FPS)[0], k / FPS)
                self.assertLessEqual(max(peak), 4.0 if (shape, size) in self.TEAM else 4.5, (shape, size, peak))

    def test_no_clipping_with_bar_gear_and_worst_case_motion_for_all_12_shapes(self):
        for shape in em.shape_ids():
            for size in (LEAD, SAT):
                m = working(shape, size)
                ux, uy, _ = GEOMETRY[size[1]]
                worst = []
                for sx in (-1, 0, 1):
                    for sy in (-1, 0, 1):
                        for q in (0.0, -4.0):
                            for rot in (-1, 1):
                                p = dict(em.oa.NEUTRO, kL=1.12, kW=1.02, olhaY=2.0, dx=sx * ux, dy=q + sy * uy, rot=rot * 1.8,
                                         sy=1.0 - (0.025 if q == 0.0 else 0.0))
                                im = em.oa.desenhar(m.anim.forma, p, em._library().get("trabalhando"), 0.5, m.color, 1.0, m.anim.estilo)
                                em.draw_activity_bar(im, 0.5 + 0.0)
                                worst.append(im)
                frames = worst + [m.layer(k / FPS) for k in range(0, 40 * FPS, 5)]
                for im in frames:
                    l, t, r, b = im.getbbox()
                    self.assertGreaterEqual(min(l, t, size[0] - r, size[1] - b), 3, (shape, size))   # folga mínima de 3 px


@needs_oa
class ActivityBar(unittest.TestCase):
    def test_cycle_is_2_4_s_indeterminate_fills_fades_and_restarts_softly(self):
        self.assertEqual(em.BAR_CYCLE, 2.4)
        for k in range(0, 240, 7):
            t = k / 100
            for a, b in zip(em.bar_state(t), em.bar_state(t + 2.4)):
                self.assertAlmostEqual(a, b)
        fills = [em.bar_state(k / 100 * 2.4)[0] for k in range(0, 76)]
        self.assertEqual(fills, sorted(fills))                      # enche sem recuar
        self.assertEqual(em.bar_state(0.0), (0.0, 1.0))
        self.assertEqual(em.bar_state(2.4 * 0.76), (1.0, 1.0))
        fades = [em.bar_state(2.4 * (0.76 + 0.18 * k / 20))[1] for k in range(21)]
        self.assertEqual(fades, sorted(fades, reverse=True))        # esmaece cheia, sem corte
        self.assertEqual(em.bar_state(2.4 * 0.94), (0.0, 0.0))      # descanso curto antes de reiniciar
        self.assertEqual(em.bar_state(2.4 * 0.99), (0.0, 0.0))

    def test_position_and_proportion_match_the_approved_preview(self):
        for size in (LEAD, SAT):
            bar = GEOMETRY[size[1]][2]
            self.assertEqual(tuple(round(v) for v in bar), em._BAR[size[1]])
            m = working("orbita", size, phase=0.0)
            with mock.patch.object(em, "draw_activity_bar") as draw:
                m.layer(1.0)
            draw.assert_called_once()
            im = m.anim.camada(0.0).copy()
            em.draw_activity_bar(im, 0.76 * 2.4)                    # cheia
            x, y, w, h = bar
            self.assertGreater(im.getpixel((x + w // 2, y + h // 2))[3], 200)
            # nada fora da pílula com o tamanho aprovado: acima, abaixo e à esquerda ficam como a camada sem a barra
            ref = m.anim.camada(0.0)
            for px in ((x - 3, y + h // 2), (x + w // 2, y + h + 3)):
                self.assertEqual(im.getpixel(px), ref.getpixel(px))

    def test_bar_exists_only_in_confirmed_working_together_with_the_gear(self):
        m = working("orbita", LEAD, phase=0.0)
        calls = []
        with mock.patch.object(em, "draw_activity_bar", side_effect=lambda *a, **k: calls.append(a)):
            m.layer(2.0)
            self.assertEqual(len(calls), 1)
            m.set_working(True, 3.0, waiting=True)                  # esperando você vence WORKING
            m.layer(3.2)
            m.set_working(False, 4.0)                               # UNKNOWN
            m.layer(4.2)
            m.set_working(False, 5.0, dozing=True)                  # cochilo
            m.layer(5.2)
            self.assertEqual(len(calls), 1)
        # e a engrenagem (extra da animação) também só existe em WORKING
        self.assertEqual([e[0] for e in em._library().get("trabalhando").extras], ["engrenagem"])
        self.assertNotIn("engrenagem", [e[0] for e in em._library().get("ocioso").extras])
        self.assertNotIn("engrenagem", [e[0] for e in em._library().get("esperando").extras])

    def test_each_agent_runs_on_its_own_phase_not_a_global_clock(self):
        ids = ["agent-00000000-0000-4000-8000-000000000001", "agent-00000000-0000-4000-8000-000000000002",
               "agent-00000000-0000-4000-8000-000000000003", "agent-00000000-0000-4000-8000-000000000004",
               "agent-00000000-0000-4000-8000-000000000005", "agent-00000000-0000-4000-8000-000000000006"]
        phases = [em.phase_of(i) for i in ids]
        self.assertEqual(len(set(phases)), 6)
        states = {em.bar_state((7.3 + p) % 2.4) for p in phases}
        self.assertGreater(len(states), 3)                          # nunca em uníssono
        # entrada tardia ou reentrada: a barra segue na fase própria (a mesma de quem entrou em t = 0)
        a, b = working("orbita", LEAD, phase=1.7, now=0.0), working("orbita", LEAD, phase=1.7, now=0.0)
        b.set_working(False, 10.0)
        b.set_working(True, 20.0)
        with mock.patch.object(em, "draw_activity_bar") as draw:
            a.layer(1.0)
            b.layer(21.0)
        self.assertEqual(draw.call_args_list[0].args[1], draw.call_args_list[1].args[1])

    def test_bar_never_shows_a_percentage_or_text(self):
        # a barra é só pílula: o desenho não usa texto
        import inspect
        self.assertNotIn("text(", inspect.getsource(em.draw_activity_bar))


if __name__ == "__main__":
    unittest.main()
