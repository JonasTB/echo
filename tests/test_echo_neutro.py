"""CP 019: Neutro animado (variante Relaxado aprovada): UNKNOWN decorativo, <= 2 px reais, sem extras, só com fonte válida."""
import argparse
import hashlib
import io
import math
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import echo_mascots as em  # noqa: E402
import echo_stream as es  # noqa: E402

needs_oa = unittest.skipUnless(em.available(), "pacote mascotinhos ausente")
FPS = 15
LEAD, SAT = em.mascot_size(em.LEAD_MASCOT_H), em.mascot_size(em.SAT_MASCOT_H)
TEAM = ("agent-00000000-0000-4000-8000-000000000001", "agent-00000000-0000-4000-8000-000000000002",
        "agent-00000000-0000-4000-8000-000000000003", "agent-00000000-0000-4000-8000-000000000004",
        "agent-00000000-0000-4000-8000-000000000005", "agent-00000000-0000-4000-8000-000000000006")


def mascot(shape="ombro-cloud", size=SAT, phase=1.0):
    return em.Mascot(shape, em._color(shape, 0), size, phase)


def digest(img):
    return hashlib.sha256(img.tobytes()).hexdigest()


@needs_oa
class Calibration(unittest.TestCase):
    def test_constants_are_the_approved_relaxado_preview(self):
        self.assertEqual(em.NEUTRAL_AMP, {128: (6.0, 4.4), 106: (7.2, 5.4)})
        self.assertEqual((em.NEUTRAL_SY, em.NEUTRAL_SX, em.NEUTRAL_ROT_DEG), (0.022, 0.014, 0.85))
        self.assertEqual((em.NEUTRAL_T_BREATH, em.NEUTRAL_T_X, em.NEUTRAL_T_ROT), (4.8, 6.6, 8.0))
        self.assertEqual((em.NEUTRAL_LOOK_CYCLE, em.NEUTRAL_LOOK_AMP, em.NEUTRAL_BLINK_CYCLES, em.NEUTRAL_KL),
                         (13.4, 13.0, (5.4, 8.3), 1.02))
        self.assertEqual(es.DOZE_AFTER_S, 300.0)                                   # o cochilo segue em 300 s

    def test_other_sizes_keep_the_same_real_pixels(self):
        for h in (60, 90, 150):
            ux, uy = em.neutral_amplitude(h)
            ref = em._reference(h)
            self.assertAlmostEqual(ux * h, em.NEUTRAL_AMP[ref][0] * ref)
            self.assertAlmostEqual(uy * h, em.NEUTRAL_AMP[ref][1] * ref)

    def test_params_follow_the_preview_formulas(self):
        t = 5.1
        p = em.neutral_params(t, 106)
        sbr = math.sin(2 * math.pi * t / 4.8)
        self.assertAlmostEqual(p["dx"], 7.2 * math.sin(2 * math.pi * t / 6.6))
        self.assertAlmostEqual(p["dy"], -5.4 * sbr)
        self.assertAlmostEqual(p["sy"], 1.0 + 0.022 * sbr)
        self.assertAlmostEqual(p["sx"], 1.0 - 0.014 * sbr)
        self.assertAlmostEqual(p["rot"], 0.85 * math.sin(2 * math.pi * t / 8.0))
        self.assertEqual((p["kL"], p["kW"], p["olhaY"]), (1.02, 1.0, 1.0))
        self.assertEqual(em.neutral_params(4.0, 128)["olhaX"], -13.0)               # olhar à esquerda, segurando
        self.assertEqual(em.neutral_params(10.5, 128)["olhaX"], 13.0)               # à direita

    def test_glances_and_blinks_are_occasional_and_bounded(self):
        looks, blinks, left, right = 0, 0, False, False
        for k in range(0, 90 * FPS):
            p = em.neutral_params(k / FPS, 128)
            self.assertLessEqual(abs(p["olhaX"]), 13.0)
            self.assertIn(p["pisca"], (0.0, 1.0))
            looks += p["olhaX"] != 0.0
            blinks += p["pisca"] == 1.0
            left |= p["olhaX"] < 0
            right |= p["olhaX"] > 0
        self.assertTrue(left and right)
        self.assertLess(looks, 0.5 * 90 * FPS)                                       # ocasionais, não permanentes
        self.assertTrue(0 < blinks < 0.1 * 90 * FPS)

    def test_twelve_shapes_at_both_sizes_move_at_most_two_real_pixels_and_never_clip(self):
        eyes = em._NEUTRAL_ANIM_EYES
        for shape in em.shape_ids():
            forma = em.oa.forma_de(em._shapes()[shape])
            for w, h in (LEAD, SAT):
                estilo = em.oa.Estilo(enquadramento=em.oa.Enquadramento(w, h, round(h * 168 / 170), 1),
                                      fonte=em.oa.fonte_jetbrains_mono(1))
                col = em.dim(em._color(shape, 0))
                still = em.oa.desenhar(forma, dict(em.oa.NEUTRO), eyes, 0.0, col, 0.0, estilo).getbbox()
                cx, cy = (still[0] + still[2]) / 2.0, (still[1] + still[3]) / 2.0
                ux, uy = em.neutral_amplitude(h)
                worst_x = worst_y = 0.0
                for sdx in (-1.0, 0.0, 1.0):
                    for sbr in (-1.0, 0.0, 1.0):
                        for srot in (-1.0, 1.0):
                            p = dict(em.oa.NEUTRO)
                            p.update(kL=em.NEUTRAL_KL, kW=1.0, olhaY=1.0, dx=sdx * ux, dy=-sbr * uy,
                                     sy=1.0 + sbr * em.NEUTRAL_SY, sx=1.0 - sbr * em.NEUTRAL_SX, rot=srot * em.NEUTRAL_ROT_DEG)
                            bb = em.oa.desenhar(forma, p, eyes, 0.0, col, 0.0, estilo).getbbox()
                            self.assertGreaterEqual(min(bb[0], bb[1], w - bb[2], h - bb[3]), 1, (shape, w, h))
                            worst_x = max(worst_x, abs((bb[0] + bb[2]) / 2.0 - cx))
                            worst_y = max(worst_y, abs((bb[1] + bb[3]) / 2.0 - cy))
                self.assertLessEqual(worst_x, 2.0, (shape, w, h))
                self.assertLessEqual(worst_y, 2.0, (shape, w, h))


@needs_oa
class NeutralMascot(unittest.TestCase):
    def test_default_unknown_stays_the_static_still_pose(self):
        m = mascot()
        self.assertFalse(m.set_working(False, 0.0))
        self.assertIs(m.layer(99.0), m._still)
        self.assertFalse(m.neutral)

    def test_neutral_is_a_transition_once_and_moves_with_time(self):
        m = mascot()
        self.assertTrue(m.set_working(False, 0.0, neutral=True))
        self.assertFalse(m.set_working(False, 5.0, neutral=True))                    # mesmo estado: a fase continua
        a, b = m.layer(3.0), m.layer(3.4)
        self.assertEqual(a.size, SAT)
        self.assertNotEqual(digest(a), digest(b))
        self.assertNotEqual(digest(a), digest(m._still))

    def test_neutral_layer_is_exactly_the_body_with_no_extras(self):
        m = mascot()
        m.set_working(False, 0.0, neutral=True)
        for now in (2.0, 7.3, 31.1):
            a = m.anim
            want = em.oa.desenhar(a.forma, em.neutral_params(now + m.phase, SAT[1]), em._NEUTRAL_ANIM_EYES, now + m.phase,
                                  em.dim(m.color), alpha_extras=0.0, estilo=a.estilo)
            self.assertEqual(digest(m.layer(now)), digest(want))
        self.assertEqual(em._NEUTRAL_ANIM_EYES.extras, ())                           # sem engrenagem, barra, ?, Zzz ou festa

    def test_priorities_waiting_then_working_then_doze_beat_neutral(self):
        for kw, flag in (({"waiting": True}, "waiting"), ({"working": True}, "working"), ({"dozing": True}, "dozing")):
            m = mascot()
            args = dict(working=False)
            args.update(kw)
            m.set_working(args.pop("working"), 0.0, neutral=True, **args)
            self.assertFalse(m.neutral, flag)
            self.assertTrue(getattr(m, flag), flag)
        m = mascot()
        m.set_working(True, 0.0, waiting=True, dozing=True, neutral=True)
        self.assertEqual((m.working, m.dozing, m.waiting, m.neutral), (False, False, True, False))

    def test_doze_layer_is_the_approved_one_even_when_neutral_is_requested(self):
        a, b = mascot(), mascot()
        a.set_working(False, 10.0, dozing=True)
        b.set_working(False, 10.0, dozing=True, neutral=True)
        for now in (11.0, 12.5):
            self.assertEqual(digest(a.layer(now)), digest(b.layer(now)))

    def test_leaving_neutral_for_static_or_working_follows_the_existing_paths(self):
        m = mascot()
        m.set_working(False, 0.0, neutral=True)
        self.assertTrue(m.set_working(False, 5.0))                                   # encerramento / fonte inválida
        self.assertIs(m.layer(6.0), m._still)
        self.assertTrue(m.set_working(True, 7.0, neutral=True))
        self.assertTrue(m.working and not m.neutral)
        self.assertTrue(m.set_working(False, 9.0, neutral=True))
        self.assertTrue(m.neutral and not m.working)

    def test_entry_blend_is_smooth_for_035_s_then_the_steady_pose(self):
        m = mascot()
        m.set_working(True, 0.0)
        m.set_working(False, 10.0, neutral=True)
        steady = lambda now: em.oa.desenhar(m.anim.forma, em.neutral_params(now + m.phase, SAT[1]), em._NEUTRAL_ANIM_EYES,
                                            now + m.phase, em.dim(m.color), alpha_extras=0.0, estilo=m.anim.estilo)
        self.assertNotEqual(digest(m.layer(10.1)), digest(steady(10.1)))             # ainda misturando
        self.assertEqual(digest(m.layer(10.5)), digest(steady(10.5)))                # mistura concluída

    def test_identities_phases_and_blinks_are_independent(self):
        phases = [em.phase_of(i) for i in TEAM]
        self.assertEqual(len(set(phases)), 6)
        blink_sets = []
        for ph in phases:
            blink_sets.append(tuple(k for k in range(0, 60 * FPS) if em.neutral_params(k / FPS + ph, 106)["pisca"]))
        self.assertGreater(len(set(blink_sets)), 1)
        a, b = mascot(phase=1.0), mascot(phase=2.7)
        a.set_working(False, 0.0, neutral=True)
        b.set_working(False, 0.0, neutral=True)
        self.assertNotEqual(digest(a.layer(4.0)), digest(b.layer(4.0)))

    def test_all_identities_render_in_neutral_with_their_dimmed_colours(self):
        assigned = em.assign(list(TEAM), {})
        for i, (shape, color) in assigned.items():
            m = em.Mascot(shape, color, LEAD, em.phase_of(i))
            m.set_working(False, 0.0, neutral=True)
            im = m.layer(8.0)
            self.assertEqual(im.size, LEAD)
            self.assertIsNotNone(im.getbbox())


class FakeScreen:
    aberta = True

    def __init__(self):
        self.frames = []

    def enviar_imagem(self, img):
        self.frames.append(hashlib.sha256(img.tobytes()).hexdigest())


@needs_oa
class Session(unittest.TestCase):
    def run_session(self, script, ticks, fps=FPS):
        """`script[i]` = retrato publicado antes do tick i (o último vale até o fim). Devolve (tela, mascotes, flags por tick)."""
        now, stop, screen, seen = [0.0], threading.Event(), FakeScreen(), []
        mascots = []
        real = es.em.build

        def spy(*a, **k):
            result = real(*a, **k)
            mascots[:] = result[0]
            return result

        def put(self):
            self.slot.put(script[0][1])

        def pace(_):
            now[0] += 1.0 / fps
            tick = int(round(now[0] * fps))
            for at, snap in script:
                if at == tick:
                    acq[0].slot.put(snap)
            seen.append((len(screen.frames), tuple((m.working, m.dozing, m.waiting, m.neutral) for m in mascots)))
            if tick >= ticks:
                stop.set()

        acq = []
        original_init = es.Acquirer.__init__

        def init(self, *a, **k):
            original_init(self, *a, **k)
            acq.append(self)

        args = argparse.Namespace(fps=fps, interval=1.0, flip=False, metrics=False, capture=False)
        comp = ("canal", "m1", [("m1", "A"), ("m2", "B")], ["m1", "m2"], "g", "cid")
        with mock.patch.object(es.Acquirer, "run", put), mock.patch.object(es.Acquirer, "__init__", init), \
                mock.patch.object(es.em, "build", spy):
            es.session(args, io.StringIO(), screen, comp, stop, clock=lambda: now[0], pace=pace)
        return screen, mascots, seen

    def test_valid_source_without_activity_sends_animated_neutral_every_period(self):
        screen, _, seen = self.run_session([(0, es.Snapshot(frozenset()))], 45)
        self.assertGreaterEqual(len(screen.frames), 45)                              # um quadro por período, não só um
        self.assertGreater(len(set(screen.frames[:45])), 40)                         # e cada um muda (respiração, olhar)
        self.assertTrue(all(all(f[3] for f in flags) for _, flags in seen[1:]))

    def test_invalid_source_banner_stays_static_and_is_not_resent(self):
        banner = es.Snapshot(frozenset(), "FONTE INDISPONÍVEL: dados anteriores ocultados")
        screen, _, seen = self.run_session([(0, banner)], 45)
        self.assertEqual(len(screen.frames), 2)                                      # banner (1x) + encerramento; nada de reenvio
        self.assertTrue(all(not any(f[3] for f in flags) for _, flags in seen))

    def test_source_loss_returns_to_static_and_recovery_animates_again(self):
        banner = es.Snapshot(frozenset(), "FONTE INDISPONÍVEL: dados anteriores ocultados")
        screen, mascots, seen = self.run_session([(0, es.Snapshot(frozenset())), (30, banner), (60, es.Snapshot(frozenset()))], 90)
        sent_at = {tick: n for tick, (n, _) in enumerate(seen, start=1)}
        self.assertLessEqual(sent_at[58] - sent_at[33], 1)                           # banner: estático, no máximo 1 quadro novo
        self.assertGreaterEqual(sent_at[88] - sent_at[63], 24)                       # fonte voltou: anima de novo
        self.assertTrue(all(not m.neutral for m in mascots))                         # o encerramento volta à pose parada

    def test_activity_waiting_and_doze_interrupt_neutral_and_neutral_returns(self):
        quiet = es.Snapshot(frozenset())
        script = [(0, quiet), (15, es.Snapshot(frozenset({"m1"}))), (30, quiet), (45, es.Snapshot(frozenset(), waiting=frozenset({"m2"}))),
                  (60, es.Snapshot(frozenset(), doze=frozenset({"m1", "m2"}))), (75, es.Snapshot(frozenset({"m2"}), doze=frozenset({"m1"}))),
                  (90, quiet)]
        _, _, seen = self.run_session(script, 100)
        flags = {tick: f for tick, (_, f) in enumerate(seen, start=1)}
        self.assertEqual(flags[10], ((False, False, False, True),) * 2)              # neutro animado
        self.assertEqual(flags[20][0], (True, False, False, False))                  # atividade interrompe
        self.assertEqual(flags[20][1], (False, False, False, True))                  # o outro segue neutro
        self.assertEqual(flags[35], ((False, False, False, True),) * 2)              # terminou: volta ao neutro
        self.assertEqual(flags[50][1], (False, False, True, False))                  # espera humana vence
        self.assertEqual(flags[65], ((False, True, False, False),) * 2)              # cochilo aprovado, sem neutro
        self.assertEqual(flags[80], ((False, True, False, False), (True, False, False, False)))  # nova atividade interrompe o cochilo
        self.assertEqual(flags[95], ((False, False, False, True),) * 2)


if __name__ == "__main__":
    unittest.main()
