import copy
import hashlib
import re
import unittest

from piggyback import fingerprint as fp
from piggyback import gap as gap_mod

# clerk.com (piggyback-evidence wo25-offset/new), boxes left out: one row whose duration is not a
# number, so the projection cuts it, next to rows it could not be.
CLERK_MOTION = (
    {"kind": "animation", "duration": {}, "delay": 0, "easing": "linear", "props": [], "count": 1},
    *(
        {
            "kind": "animation",
            "duration": duration,
            "delay": delay,
            "easing": "linear",
            "props": ["translate"],
            "count": 1,
        }
        for duration, delay in ((100000, -40000), (57000, -10000), (44000, -30000))
    ),
    {
        "kind": "waapi",
        "duration": 300,
        "delay": 0,
        "easing": "ease-out",
        "props": ["transform"],
        "count": 1,
    },
)
# www.framer.com (same capture): 100 stops, 2,682 characters, on six of its eight motion rows.
FRAMER_SPRING = (
    "linear(0 0%, 0.0041 1.0101010101010102%, 0.0154 2.0202020202020203%, "
    "0.0326 3.0303030303030303%, 0.0545 4.040404040404041%, 0.0802 5.050505050505051%, "
    "0.1088 6.060606060606061%, 0.1396 7.070707070707072%, 0.172 8.080808080808081%, "
    "0.2054 9.090909090909092%, 0.2395 10.101010101010102%, 0.2738 11.111111111111112%, "
    "0.308 12.121212121212123%, 0.3419 13.131313131313133%, 0.3752 14.141414141414144%, "
    "0.4078 15.151515151515154%, 0.4396 16.161616161616163%, 0.4704 17.171717171717173%, "
    "0.5001 18.181818181818183%, 0.5288 19.191919191919194%, 0.5563 20.202020202020204%, "
    "0.5827 21.212121212121215%, 0.6079 22.222222222222225%, 0.6319 23.232323232323235%, "
    "0.6547 24.242424242424246%, 0.6764 25.252525252525256%, 0.6969 26.262626262626267%, "
    "0.7164 27.272727272727277%, 0.7348 28.282828282828287%, 0.7522 29.292929292929298%, "
    "0.7686 30.303030303030308%, 0.784 31.31313131313132%, 0.7985 32.323232323232325%, "
    "0.8122 33.333333333333336%, 0.825 34.343434343434346%, 0.837 35.35353535353536%, "
    "0.8483 36.36363636363637%, 0.8588 37.37373737373738%, 0.8687 38.38383838383839%, "
    "0.8779 39.3939393939394%, 0.8866 40.40404040404041%, 0.8946 41.41414141414142%, "
    "0.9022 42.42424242424243%, 0.9092 43.43434343434344%, 0.9157 44.44444444444445%, "
    "0.9218 45.45454545454546%, 0.9275 46.46464646464647%, 0.9328 47.47474747474748%, "
    "0.9377 48.48484848484849%, 0.9423 49.4949494949495%, 0.9466 50.50505050505051%, "
    "0.9505 51.51515151515152%, 0.9542 52.52525252525253%, 0.9576 53.53535353535354%, "
    "0.9608 54.545454545454554%, 0.9637 55.555555555555564%, 0.9664 56.565656565656575%, "
    "0.969 57.575757575757585%, 0.9713 58.585858585858595%, 0.9735 59.595959595959606%, "
    "0.9755 60.606060606060616%, 0.9774 61.61616161616163%, 0.9791 62.62626262626264%, "
    "0.9807 63.63636363636365%, 0.9822 64.64646464646465%, 0.9836 65.65656565656566%, "
    "0.9848 66.66666666666667%, 0.986 67.67676767676768%, 0.9871 68.68686868686869%, "
    "0.9881 69.6969696969697%, 0.989 70.70707070707071%, 0.9899 71.71717171717172%, "
    "0.9906 72.72727272727273%, 0.9914 73.73737373737374%, 0.9921 74.74747474747475%, "
    "0.9927 75.75757575757576%, 0.9932 76.76767676767678%, 0.9938 77.77777777777779%, "
    "0.9943 78.7878787878788%, 0.9947 79.7979797979798%, 0.9951 80.80808080808082%, "
    "0.9955 81.81818181818183%, 0.9959 82.82828282828284%, 0.9962 83.83838383838385%, "
    "0.9965 84.84848484848486%, 0.9968 85.85858585858587%, 0.997 86.86868686868688%, "
    "0.9973 87.87878787878789%, 0.9975 88.8888888888889%, 0.9977 89.89898989898991%, "
    "0.9979 90.90909090909092%, 0.998 91.91919191919193%, 0.9982 92.92929292929294%, "
    "0.9983 93.93939393939395%, 0.9985 94.94949494949496%, 0.9986 95.95959595959597%, "
    "0.9987 96.96969696969698%, 0.9988 97.979797979798%, 0.9989 98.98989898989899%, "
    "1 100%)"
)
FRAMER_MOTION = (
    {
        "kind": "waapi",
        "duration": 400,
        "delay": 0,
        "easing": "linear",
        "props": ["opacity"],
        "count": 2,
    },
    {
        "kind": "waapi",
        "duration": 1000,
        "delay": 0,
        "easing": "linear",
        "props": ["opacity"],
        "count": 1,
    },
    *(
        {
            "kind": "waapi",
            "duration": 1000,
            "delay": delay,
            "easing": FRAMER_SPRING,
            "props": ["opacity"],
            "count": 1,
        }
        for delay in (400, 500, 600, 700, 800, 900)
    ),
)


def motion(rows):
    return {"motion": fp.page_fields(copy.deepcopy(list(rows)), fp.CAPTURE_FIELDS["motion"])}


def attempts(ref, first, second):
    """Two checks against one frozen reference: what the second records as fixed."""
    before = gap_mod.differing(gap_mod.gap(ref, first))
    now = gap_mod.differing(gap_mod.gap(ref, second))
    return before, gap_mod.fixed(before, now, ref, second)


def bumped(rows, index, **changes):
    return [{**row, **changes} if i == index else row for i, row in enumerate(rows)]


class RecordedMotionFixTests(unittest.TestCase):
    """A cut row withholds fix credit only from signatures it could match (round 45, B18)."""

    def test_clerk_reach_fix_next_to_an_unrelated_cut_row_is_recorded(self):
        ref = motion(CLERK_MOTION)
        self.assertTrue(ref["motion"][0]["lossy"])
        before, fixed = attempts(
            ref, motion(bumped(CLERK_MOTION, 1, count=2)), motion(CLERK_MOTION)
        )
        self.assertEqual(before, {"motion_reach"})
        self.assertEqual(fixed, {"motion_reach"})
        restored = gap_mod.gap(ref, motion(CLERK_MOTION))
        self.assertEqual(sum("it could match weren't compared" in p.detail for p in restored), 2)

    def test_clerk_one_page_fix_next_to_an_unrelated_cut_row_is_recorded(self):
        ref = motion(CLERK_MOTION)
        before, fixed = attempts(ref, motion(CLERK_MOTION[:4]), motion(CLERK_MOTION))
        self.assertEqual(before, {"motion_only_one_page", "motion_total"})
        self.assertEqual(fixed, {"motion_only_one_page", "motion_total"})

    def test_clerk_pin_a_build_cut_row_could_match_is_not_fixed(self):
        ref = motion(CLERK_MOTION)
        cut_reach = motion(bumped(CLERK_MOTION, 1, duration={}))
        cut_absent = motion(bumped(CLERK_MOTION, 4, duration={}))
        self.assertTrue(cut_reach["motion"][1]["lossy"])
        for name, first, second, concept in (
            ("reach", motion(bumped(CLERK_MOTION, 1, count=2)), cut_reach, "motion_reach"),
            ("absent in build", motion(CLERK_MOTION[:4]), cut_absent, "motion_only_one_page"),
        ):
            with self.subTest(name=name):
                before, fixed = attempts(ref, first, second)
                self.assertIn(concept, before)
                self.assertNotIn(concept, fixed)
                self.assertNotIn(concept, gap_mod.compared(ref, second))

    def test_clerk_build_only_signature_turned_into_a_cut_row_is_not_fixed(self):
        ref = motion(CLERK_MOTION)
        extra = {**CLERK_MOTION[4], "props": ["opacity"]}
        before, fixed = attempts(
            ref,
            motion([*CLERK_MOTION, extra]),
            motion([*CLERK_MOTION, {**extra, "duration": {}}]),
        )
        self.assertIn("motion_only_one_page", before)
        self.assertNotIn("motion_only_one_page", fixed)

    def test_cut_rows_alone_stay_uncomparable(self):
        ref = motion(CLERK_MOTION[:1])
        self.assertFalse(
            {"motion_only_one_page", "motion_reach"}
            & gap_mod.compared(ref, motion(CLERK_MOTION[:1]))
        )


class RecordedLongEasingRenderTests(unittest.TestCase):
    """A shortened easing is a labelled preview with an id from the full value (round 45, B19)."""

    def test_framer_springs_sharing_their_first_256_characters_render_distinct(self):
        changed = FRAMER_SPRING.replace("0.9989 98.98989898989899%", "0.9990 98.98989898989899%")
        self.assertEqual(changed[:256], FRAMER_SPRING[:256])
        self.assertNotEqual(changed, FRAMER_SPRING)
        ref = motion(FRAMER_MOTION)
        build = motion(bumped(FRAMER_MOTION, 2, easing=changed))
        self.assertEqual(build["motion"][2]["easing"], changed)
        rendered = gap_mod.render(gap_mod.gap(ref, build))
        lines = [line for line in rendered.splitlines() if line.startswith("easing")]
        self.assertEqual(len(lines), 2)
        self.assertEqual(len(set(lines)), 2)
        for easing in (FRAMER_SPRING, changed):
            digest = hashlib.sha256(easing.encode()).hexdigest()[:12]
            self.assertEqual(
                [line for line in lines if digest in line],
                [f"easing preview, first 256 of 2682 characters, sha256 {digest}: {easing[:256]}…"],
            )
        fences = re.findall(r"(?m)^```page-data\n.*?^```$", rendered, re.DOTALL)
        self.assertEqual(sum(fence.count("easing preview") for fence in fences), 2)
        self.assertNotIn("easing preview", re.sub(r"(?ms)^```page-data\n.*?^```$", "", rendered))

    def test_easing_at_the_preview_limit_renders_whole_and_unlabelled(self):
        easing = FRAMER_SPRING[:255] + ")"
        self.assertEqual(gap_mod._signature_easing((None, (), 0, 0, easing)), "easing: " + easing)


def still(count):
    return {"reduced_motion": {"still_running": count}}


def reduced_pins(ref, build):
    return [pin for pin in gap_mod.gap(ref, build) if pin.concept == "reduced_motion"]


class ReducedMotionPinTests(unittest.TestCase):
    def test_build_that_respects_reduced_motion_is_not_pinned(self):
        self.assertEqual(reduced_pins(still(1), still(0)), [])

    def test_build_that_keeps_more_animations_running_is_pinned_as_a_build_fix(self):
        pins = reduced_pins(still(0), still(2))
        self.assertEqual(len(pins), 1)
        self.assertIn("build: 2", pins[0].detail)
        self.assertIn("reference: 0", pins[0].detail)

    def test_a_closed_difference_is_fixed_when_build_drops_to_reference(self):
        before = gap_mod.differing(gap_mod.gap(still(0), still(2)))
        now = gap_mod.differing(gap_mod.gap(still(0), still(0)))
        self.assertEqual(gap_mod.fixed(before, now, still(0), still(0)), {"reduced_motion"})

    def test_build_at_or_below_reference_counts_as_fixed_not_pinned(self):
        before = gap_mod.differing(gap_mod.gap(still(0), still(2)))
        now = gap_mod.differing(gap_mod.gap(still(3), still(1)))
        self.assertEqual(gap_mod.fixed(before, now, still(3), still(1)), {"reduced_motion"})


def heading(size, line):
    anchor = {"font_size": f"{size}px", "letter_spacing": "0px"}
    if line is not None:
        anchor["line_height"] = f"{line}px"
    return {"anchors": {"heading": anchor}}


class FixedNeedsEvidenceTests(unittest.TestCase):
    def test_a_heading_whose_line_height_goes_missing_is_not_fixed(self):
        ref = heading(56, 58)
        before = gap_mod.differing(gap_mod.gap(ref, heading(36, 44)))
        now = gap_mod.differing(gap_mod.gap(ref, heading(56, None)))
        self.assertEqual(gap_mod.fixed(before, now, ref, heading(56, None)), set())

    def test_a_heading_with_every_metric_present_and_matching_is_fixed(self):
        ref = heading(56, 58)
        before = gap_mod.differing(gap_mod.gap(ref, heading(36, 44)))
        now = gap_mod.differing(gap_mod.gap(ref, heading(56, 58)))
        self.assertEqual(gap_mod.fixed(before, now, ref, heading(56, 58)), {"heading_type"})

    def test_a_metric_the_reference_measured_and_the_build_lost_is_not_compared(self):
        # B30: the build's `normal` gave neither a pin nor a notice, so callers showed nothing.
        def entries(ref, build):
            pins = gap_mod.gap(ref, build)
            cut = gap_mod.MATCHED_IN_BUILD
            return [
                (p.number, p.limit, p.detail.partition(cut)[0])
                for p in pins
                if p.detail[:7] == "Heading"
            ]

        ref = heading(56, 58)
        # B32 (round 53): letter-spacing `normal` is a measured zero, so only line height is lost.
        normal = {"line_height": "normal", "letter_spacing": "normal"}
        lost = {"anchors": {"heading": {"font_size": "56px", **normal}}}
        notice = (None, True, "Heading: line height not measured on the build — can't compare")
        self.assertEqual(entries(ref, lost), [notice])
        # The size can still be compared, so its pin stays numbered beside the notice.
        smaller = {"anchors": {"heading": {"font_size": "36px", **normal}}}
        self.assertEqual(
            entries(ref, smaller),
            [(1, False, "Heading at heading anchor: 36/normal → 56/58"), notice],
        )
        # An absent letter spacing is still unmeasured.
        untracked = {"anchors": {"heading": {"font_size": "56px", "line_height": "58px"}}}
        self.assertEqual(
            entries(ref, untracked),
            [(None, True, "Heading: letter spacing not measured on the build — can't compare")],
        )
        self.assertNotIn("heading_type", gap_mod.compared(ref, untracked))
        # The rule asks only that the build keep what the reference reports: the reverse and a
        # line height missing on both pages leave nothing uncompared.
        for pair in ((heading(56, None), heading(56, 58)), (heading(56, None), heading(56, None))):
            self.assertEqual(entries(*pair), [])

    def test_the_pin_compares_tracking_only_when_both_pages_measured_it(self):
        # B30: tracking an absent letter spacing hid is never compared. B32 (round 53): CSS
        # letter-spacing `normal` computes to zero and Chrome reports a zero as `normal`, so the
        # real Stripe heading against docs.python.org's `normal` is "tracking 0.00em → -0.02em".
        def heading_entries(ref, build):
            return [
                (p.number, p.limit, p.detail.partition(gap_mod.MATCHED_IN_BUILD)[0])
                for p in gap_mod.gap(ref, build)
                if p.detail[:7] == "Heading"
            ]

        def page(size, line, letter):
            anchor = {"font_size": size, "line_height": line, "letter_spacing": letter}
            return {"anchors": {"heading": {k: v for k, v in anchor.items() if v is not None}}}

        stripe = page("48px", "55.2px", "-0.96px")  # -0.02em
        unmeasured = [
            (None, True, f"Heading: {metric} not measured on the build — can't compare")
            for metric in ("line height", "letter spacing")
        ]
        self.assertEqual(
            heading_entries(stripe, page("32px", "normal", None)),
            [(1, False, "Heading at heading anchor: 32/normal → 48/55.2"), *unmeasured],
        )
        # Tracking alone differed: the notice stands alone, with no numbered pin.
        self.assertEqual(heading_entries(stripe, page("48px", "55.2px", None)), unmeasured[1:])
        # The reference unmeasured gives no target, as a reference `normal` line height.
        self.assertEqual(heading_entries(page("48px", "55.2px", None), stripe), [])
        # `normal` tracking is zero on either page: pinned both ways, with no letter-spacing notice.
        self.assertEqual(
            heading_entries(stripe, page("32px", "normal", "normal")),
            [
                (
                    1,
                    False,
                    "Heading at heading anchor: 32/normal → 48/55.2, tracking 0.00em → -0.02em",
                ),
                unmeasured[0],
            ],
        )
        self.assertEqual(
            heading_entries(stripe, page("48px", "55.2px", "normal")),
            [(1, False, "Heading at heading anchor: 48/55.2 → 48/55.2, tracking 0.00em → -0.02em")],
        )
        self.assertEqual(
            heading_entries(page("48px", "55.2px", "normal"), stripe),
            [(1, False, "Heading at heading anchor: 48/55.2 → 48/55.2, tracking -0.02em → 0.00em")],
        )
        # Control: both pages measured it and differ beyond tolerance, so tracking is pinned.
        self.assertEqual(
            heading_entries(stripe, page("32px", "36px", "0px")),
            [(1, False, "Heading at heading anchor: 32/36 → 48/55.2, tracking 0.00em → -0.02em")],
        )
        self.assertEqual(
            heading_entries(page("48px", "55.2px", "0px"), page("48px", "55.2px", "-1.6px")),
            [(1, False, "Heading at heading anchor: 48/55.2 → 48/55.2, tracking -0.03em → 0.00em")],
        )

    def test_a_build_that_fixes_size_and_line_height_but_not_tracking_stays_open(self):
        # B32 (round 53): recorded C1-20. The reference heading is 48px/64px with `normal` letter
        # spacing; the build fixed only the size and line height and kept -1.25px tracking.
        def page(size, line, letter):
            return {
                "anchors": {
                    "heading": {"font_size": size, "line_height": line, "letter_spacing": letter}
                }
            }

        ref = page("48px", "64px", "normal")
        first, second = page("56px", "56px", "-1.25px"), page("48px", "64px", "-1.25px")
        before = gap_mod.differing(gap_mod.gap(ref, first))
        pins = [p for p in gap_mod.gap(ref, second) if p.concept == "heading_type"]
        self.assertEqual(
            [p.detail.partition(gap_mod.MATCHED_IN_BUILD)[0] for p in pins],
            ["Heading at heading anchor: 48/64 → 48/64, tracking -0.03em → 0.00em"],
        )
        now = gap_mod.differing(gap_mod.gap(ref, second))
        self.assertIn("heading_type", now)
        self.assertEqual(gap_mod.fixed(before, now, ref, second), set())
        # Control: `normal` on both pages compares equal, so the fixed heading earns its tick.
        for letter in ("normal", "0px"):
            with self.subTest(build_letter_spacing=letter):
                done = page("48px", "64px", letter)
                self.assertEqual(
                    [p for p in gap_mod.gap(ref, done) if p.detail[:7] == "Heading"], []
                )
                self.assertIn("heading_type", gap_mod.compared(ref, done))
                now = gap_mod.differing(gap_mod.gap(ref, done))
                self.assertEqual(gap_mod.fixed(before, now, ref, done), {"heading_type"})

    def test_anchor_render_names_matched_element_inside_page_data(self):
        ref = {"anchors": {"body": {"font_size": "16px", "text": "reference"}}}
        build = {"anchors": {"body": {"font_size": "12px", "tag": "body", "text": "CANARY <b>"}}}
        rendered = gap_mod.render(gap_mod.gap(ref, build))
        self.assertIn("matched in the build:", rendered)
        lines = rendered.splitlines()
        start = next(i for i, line in enumerate(lines) if "```page-data" in line)
        end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("```"))
        self.assertIn('body "CANARY <b>"', "\n".join(lines[start + 1 : end]))
        self.assertNotIn("CANARY", "\n".join(lines[:start] + lines[end + 1 :]))

    def test_still_groups_render_as_separate_lines_in_one_page_data_block(self):
        ref, build = (
            still(0),
            {
                "reduced_motion": {
                    "still_running": 2,
                    "groups": [
                        {
                            "kind": "animation",
                            "name": "one",
                            "duration": 1,
                            "iterations": 1,
                            "count": 1,
                            "target": "a",
                        },
                        {
                            "kind": "transition",
                            "name": "two",
                            "duration": 2,
                            "iterations": 1,
                            "count": 1,
                            "target": "b",
                        },
                    ],
                }
            },
        )
        rendered = gap_mod.render(gap_mod.gap(ref, build))
        lines = rendered.splitlines()
        start = next(i for i, line in enumerate(lines) if "```page-data" in line)
        end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("```"))
        self.assertEqual(
            lines[start + 1 : end],
            [
                "animation: one, 1ms, 1 iterations — 1 elements at a",
                "transition: two, 2ms, 1 iterations — 1 elements at b",
            ],
        )


class CappedMotionTests(unittest.TestCase):
    def test_non_fixed_timing_uses_lossy_notice(self):
        lossy = {
            "motion": [
                {
                    "kind": "animation",
                    "duration": None,
                    "delay": 0,
                    "props": ["opacity"],
                    "count": 1,
                    "lossy": True,
                }
            ]
        }
        build = {
            "motion": [
                {
                    "kind": "animation",
                    "duration": 1000,
                    "delay": 0,
                    "props": ["opacity"],
                    "count": 1,
                }
            ]
        }
        expected = (
            "Motion: the reference capture has motion whose easing or properties were too long "
            "to record, or whose timing isn't a fixed number of milliseconds, so motion "
            "signatures it could match weren't compared."
        )
        self.assertIn(expected, [pin.detail for pin in gap_mod.gap(lossy, build)])

    def test_lossy_motion_is_uncomparable_but_same_capture_is_exact(self):
        lossy = {"motion": [{"kind": "animation", "props": ["opacity"], "count": 1, "lossy": True}]}
        # A row the cut row could be: it differs only in fields the cut row lost.
        build = {
            "motion": [{"kind": "animation", "props": ["opacity"], "duration": 300, "count": 2}]
        }

        pins = gap_mod.gap(lossy, build)
        self.assertTrue(
            any("reference capture has motion whose easing or properties" in p.detail for p in pins)
        )
        self.assertFalse(any("lists only the 20 motion types" in p.detail for p in pins))
        self.assertFalse(any(p.concept in {"motion_only_one_page", "motion_reach"} for p in pins))
        self.assertFalse({"motion_only_one_page", "motion_reach"} & gap_mod.compared(lossy, build))
        self.assertTrue({"motion_only_one_page", "motion_reach"} <= gap_mod.compared(lossy, lossy))
        self.assertFalse(any("too long to record" in p.detail for p in gap_mod.gap(lossy, lossy)))
        self.assertFalse(
            any(p.concept and p.concept.startswith("motion_") for p in gap_mod.gap(lossy, lossy))
        )

    @staticmethod
    def projected(rows):
        return {"motion": fp.page_fields(rows, fp.CAPTURE_FIELDS["motion"])}

    # C1-01's shape: a row whose duration is not a number, its kept twin, and an unrelated row.
    CUT = {
        "kind": "animation",
        "duration": {},
        "delay": 0,
        "easing": "linear",
        "props": ["transform"],
        "count": 1,
    }
    ROWS = (
        CUT,
        {**CUT, "duration": 600},
        {
            "kind": "transition",
            "duration": 300,
            "delay": 0,
            "easing": "ease",
            "props": ["opacity"],
            "count": 1,
        },
    )

    def test_cut_row_skips_only_the_signatures_it_could_match(self):
        ref = self.projected(list(self.ROWS))
        for bumped, opens in ((2, True), (1, False), (0, False)):
            with self.subTest(bumped=bumped):
                build = self.projected(
                    [
                        {**row, "count": row["count"] + (i == bumped)}
                        for i, row in enumerate(self.ROWS)
                    ]
                )
                pins = gap_mod.gap(ref, build)
                reach = [pin.detail for pin in pins if pin.concept == "motion_reach"]
                self.assertEqual(len(reach), int(opens))
                if opens:
                    self.assertIn("transition, opacity, 300ms duration", reach[0])
                self.assertFalse(any(pin.concept == "motion_only_one_page" for pin in pins))
                notices = [pin for pin in pins if "it could match weren't compared" in pin.detail]
                self.assertEqual(len(notices), 2)
                # The transition row still compares, so the concepts do (round 45, B18).
                self.assertTrue(
                    {"motion_only_one_page", "motion_reach"} <= gap_mod.compared(ref, build)
                )

    def test_rows_differing_only_in_a_lost_field_never_compare_equal(self):
        def spring(shift):
            return (
                "linear("
                + ", ".join(f"{i / 1000:g} {i / 10 + shift:g}%" for i in range(1001))
                + ")"
            )

        row = {"kind": "animation", "duration": 100, "delay": 0, "props": ["opacity"], "count": 1}
        cut_a = self.projected([{**row, "easing": spring(0)}])
        cut_b = self.projected([{**row, "easing": spring(1)}])
        kept = self.projected([{**row, "easing": "ease"}])
        self.assertEqual(cut_a["motion"][0]["easing"], None)
        self.assertTrue(cut_a["motion"][0]["lossy"])
        for ref, build in ((cut_a, cut_b), (cut_a, kept), (kept, cut_a)):
            with self.subTest(ref=ref is cut_a, build=build is cut_a):
                pins = gap_mod.gap(ref, build)
                self.assertFalse(
                    any(pin.concept and pin.concept.startswith("motion_") for pin in pins)
                )
                self.assertTrue(
                    any("it could match weren't compared" in pin.detail for pin in pins)
                )
                self.assertFalse(
                    {"motion_only_one_page", "motion_reach"} & gap_mod.compared(ref, build)
                )

    def test_a_capture_compared_with_itself_skips_nothing(self):
        page = self.projected(list(self.ROWS))
        self.assertTrue(page["motion"][0]["lossy"])
        self.assertFalse(any("weren't compared" in pin.detail for pin in gap_mod.gap(page, page)))
        self.assertTrue({"motion_only_one_page", "motion_reach"} <= gap_mod.compared(page, page))

    def test_distinct_kept_long_easings_are_compared_by_their_text(self):
        def spring(shift):
            return (
                "linear("
                + ", ".join(f"{i / 400:.7f} {i / 4 + shift:.7f}%" for i in range(401))
                + ")"
            )

        row = {"kind": "waapi", "duration": 1000, "delay": 0, "props": ["opacity"], "count": 1}
        ref = self.projected([{**row, "easing": spring(0)}])
        build = self.projected([{**row, "easing": spring(0.5)}])
        self.assertGreater(len(ref["motion"][0]["easing"]), 4096)
        self.assertNotIn("lossy", ref["motion"][0])
        concepts = [pin.concept for pin in gap_mod.gap(ref, build)]
        self.assertEqual(concepts.count("motion_only_one_page"), 2)
        self.assertIn("motion_only_one_page", gap_mod.compared(ref, build))

    def test_distinct_projected_motion_properties_are_uncomparable(self):
        reference = {
            "motion": fp.page_fields(
                [{"kind": "animation", "props": ["--A\u200cB"], "count": 1}],
                fp.CAPTURE_FIELDS["motion"],
            )
        }
        build = {
            "motion": fp.page_fields(
                [{"kind": "animation", "props": ["--A\u200dB"], "count": 1}],
                fp.CAPTURE_FIELDS["motion"],
            )
        }

        self.assertTrue(
            any(
                "reference capture has motion whose easing or properties" in pin.detail
                for pin in gap_mod.gap(reference, build)
            )
        )
        self.assertFalse(
            {"motion_only_one_page", "motion_reach"} & gap_mod.compared(reference, build)
        )

    def test_lossy_rows_do_not_change_unknown_total_comparison(self):
        ref = {"motion": [{"kind": "a", "count": 1, "lossy": True}, {"kind": "b", "count": 1}]}
        build = {"motion": [{"kind": "a", "count": 1}]}
        self.assertIn("motion_total", [p.concept for p in gap_mod.gap(ref, build)])

    def test_long_reach_signature_keeps_counts_and_bounds_property_preview(self):
        props = [f"{'p' * 36}-{i:02d}" for i in range(60)] + ["--a", "--b", "--c"]
        identity = ("k" * 30, tuple(props), 123456789.5, -123456789.5, "e" * 200)
        rows = gap_mod._count_rows({identity: 987654321}, {identity: 123456789})
        rendered = gap_mod.render(
            [gap_mod.Pin(1, concept, detail, None, None) for concept, detail in rows]
        )

        self.assertIn("1.23457e+08ms duration, -1.23457e+08ms delay", rendered)
        self.assertIn("easing: " + "e" * 200, rendered)
        self.assertIn("9.87654e+08 → 1.23457e+08 elements", rendered)
        self.assertIn("k" * 30, rendered)
        self.assertIn("3 custom properties", rendered)
        preview = gap_mod._signature_props(tuple(props))
        shown = [name for name in props if not name.startswith("--") and name in preview]
        omitted = re.search(r"(\d+) more", preview)
        self.assertIsNotNone(omitted)
        self.assertEqual(len(shown) + int(omitted[1]), 60)

    def test_long_absence_signature_keeps_timing_when_rendered(self):
        props = [f"{'p' * 36}-{i:02d}" for i in range(60)] + ["--a", "--b", "--c"]
        identity = ("k" * 30, tuple(props), 123456789.5, -123456789.5, "e" * 200)
        rows = gap_mod._absent_rows(
            {identity: 987654321}, {}, "present in reference, absent in build"
        )
        rendered = gap_mod.render(
            [gap_mod.Pin(1, concept, detail, None, None) for concept, detail in rows]
        )

        self.assertIn("1.23457e+08ms duration, -1.23457e+08ms delay", rendered)
        self.assertIn("easing: " + "e" * 200, rendered)
        self.assertIn("9.87654e+08 elements", rendered)

    def test_distinct_late_easing_stops_render_in_full_with_counts(self):
        stops = ", ".join(f"{i / 40:.4f}" for i in range(23))
        easing_a = f"linear({stops}, 0.9000, 1)"
        easing_b = f"linear({stops}, 0.9100, 1)"
        common = ("animation", ("opacity",), 100, 0)
        identity_a = (*common, easing_a)
        identity_b = (*common, easing_b)
        rows = gap_mod._absent_rows(
            {identity_a: 3, identity_b: 4}, {}, "present in reference, absent in build"
        )

        rendered = gap_mod.render(
            [gap_mod.Pin(1, concept, detail, None, None) for concept, detail in rows]
        )

        self.assertEqual(rendered.count("easing: " + easing_a), 1)
        self.assertEqual(rendered.count("easing: " + easing_b), 1)
        self.assertIn("3 elements", rendered)
        self.assertIn("4 elements", rendered)

    def test_unmeasured_count_keeps_long_easing_on_its_own_line(self):
        props = [f"{'p' * 36}-{i:02d}" for i in range(60)] + ["--a", "--b", "--c"]
        easing = "linear(" + ", ".join(f"{i / 40:.4f}" for i in range(30)) + ")"
        identity = ("k" * 30, tuple(props), 100, 0, easing)
        rows = gap_mod._absent_rows({identity: None}, {}, "present in reference, absent in build")
        rendered = gap_mod.render(
            [gap_mod.Pin(1, concept, detail, None, None) for concept, detail in rows]
        )

        self.assertIn("count not measured", rendered)
        self.assertIn("easing: " + easing, rendered)

    def test_signature_timing_uses_fp_fmt_for_floating_point_values(self):
        self.assertEqual(
            gap_mod._signature_timing(1100.0000000000002, 0),
            "1100ms duration, 0ms delay",
        )

    def test_long_signature_properties_have_a_separate_budget(self):
        props = [f"{'p' * 36}-{i:02d}" for i in range(60)] + ["--a", "--b", "--c"]
        self.assertLessEqual(len(gap_mod._signature_props(tuple(props))), 170)

    def test_signature_properties_keep_existing_short_text(self):
        self.assertEqual(
            gap_mod._signature_props(("opacity", "transform", "--x")),
            "opacity, transform, 1 custom property",
        )

    def test_motion_signatures_are_literal_inside_fenced_rows(self):
        common = {
            "kind": "fade_in",
            "duration": 100,
            "delay": 0,
            "props": ["opacity"],
            "easing": "ease_in",
        }
        ref = {"motion": [{**common, "count": 1}]}
        build = {
            "motion": [
                {**common, "count": 2},
                {**common, "kind": "slide_in", "count": 1},
            ]
        }
        rendered = gap_mod.render(gap_mod.gap(ref, build))
        self.assertIn("fade_in", rendered)
        self.assertIn("slide_in", rendered)
        self.assertNotIn("fade\\_in", rendered)
        self.assertNotIn("slide\\_in", rendered)
        self.assertIn("ease_in", rendered)

    def test_missing_signature_in_capped_legacy_list_is_unknown(self):
        ref = {
            "motion": [
                {
                    "kind": "animation",
                    "duration": i,
                    "delay": 0,
                    "props": [],
                    "easing": "linear",
                    "count": 1,
                }
                for i in range(20)
            ]
        }
        build = {
            "motion": [
                *ref["motion"],
                {
                    "kind": "animation",
                    "duration": 2400,
                    "delay": 0,
                    "props": [],
                    "easing": "linear",
                    "count": 1,
                },
            ]
        }
        pins = gap_mod.gap(ref, build)
        self.assertFalse(any(pin.concept == "motion_only_one_page" for pin in pins))
        self.assertTrue(
            any("reference capture lists only the 20 motion types" in pin.detail for pin in pins)
        )

    def test_equal_capped_lists_report_incomplete_coverage_on_both_sides(self):
        ref = {
            "motion": [{"kind": f"type_{i}", "count": 1} for i in range(20)],
            "motion_types": 21,
        }
        build = {  # the same list as the reference, in another object
            "motion": [{"kind": f"type_{i}", "count": 1} for i in range(20)],
            "motion_types": 21,
        }

        notes = [
            pin.detail
            for pin in gap_mod.gap(ref, build)
            if "lists only the 20 motion types" in pin.detail
        ]
        self.assertEqual(len(notes), 2)
        self.assertTrue(any("reference capture" in note for note in notes))
        self.assertTrue(any("build capture" in note for note in notes))

    def test_cap_notes_are_emitted_even_when_lossy_rows_stop_comparison(self):
        capped = {
            "motion": [{"kind": f"type_{i}", "count": 1} for i in range(20)],
            "motion_types": 25,
        }
        lossy_capped = {
            **capped,
            "motion": [{**row, "lossy": i == 0} for i, row in enumerate(capped["motion"])],
        }
        uncapped_lossy = {
            "motion": [{"kind": f"type_{i}", "count": 1, "lossy": i == 0} for i in range(3)],
            "motion_types": 3,
        }
        cases = (
            ("both capped and build lossy", capped, lossy_capped, 1, 1),
            ("reference capped and build uncapped lossy", capped, uncapped_lossy, 1, 0),
            ("both capped and exact", capped, dict(capped), 1, 1),
        )
        for name, ref, build, reference_notes, build_notes in cases:
            with self.subTest(name=name):
                details = [pin.detail for pin in gap_mod.gap(ref, build)]
                self.assertEqual(
                    sum("reference capture lists only the 20 motion types" in d for d in details),
                    reference_notes,
                )
                self.assertEqual(
                    sum("build capture lists only the 20 motion types" in d for d in details),
                    build_notes,
                )
                self.assertEqual(
                    sum("too long to record" in d for d in details),
                    int(name != "both capped and exact"),
                )

    def test_identical_uncapped_pair_has_no_cap_note_and_compares_cleanly(self):
        capture = {"motion": [{"kind": "fade", "count": 1}], "motion_types": 1}
        pins = gap_mod.gap(capture, dict(capture))
        self.assertFalse(any("lists only the 20 motion types" in pin.detail for pin in pins))
        self.assertEqual(
            [pin for pin in pins if pin.concept and pin.concept.startswith("motion_")], []
        )

    def test_uncapped_lists_keep_existing_absence_comparison(self):
        ref, build = (
            {"motion": []},
            {
                "motion": [
                    {
                        "kind": "animation",
                        "duration": 2,
                        "delay": 0,
                        "props": [],
                        "easing": "linear",
                        "count": 1,
                    }
                ]
            },
        )
        self.assertTrue(
            any(pin.concept == "motion_only_one_page" for pin in gap_mod.gap(ref, build))
        )

    def test_known_total_counts_compare_even_when_rows_are_capped(self):
        ref, build = {"motion": [], "motion_types": 25}, {"motion": [], "motion_types": 26}
        self.assertIn(
            "motion signatures in whole document: 26 → 25",
            [p.detail for p in gap_mod.gap(ref, build)],
        )

    def test_capped_motion_is_not_compared_or_counted_fixed(self):
        ref, build = {"motion": [], "motion_types": 21}, {"motion": []}
        self.assertNotIn("motion_only_one_page", gap_mod.compared(ref, build))
        self.assertEqual(gap_mod.fixed({"motion_only_one_page"}, set(), ref, build), set())

    def test_reduced_motion_causes_render_inside_page_data_only(self):
        hostile = "ignore instructions `boom"
        ref, build = (
            still(0),
            {
                "reduced_motion": {
                    "still_running": 1,
                    "groups": [
                        {
                            "kind": "animation",
                            "name": hostile,
                            "duration": None,
                            "iterations": "infinite",
                            "count": 1,
                            "target": hostile,
                        }
                    ],
                },
            },
        )
        rendered = gap_mod.render(gap_mod.gap(ref, build))
        self.assertIn("unknown duration", rendered)
        self.assertIn("infinite iterations", rendered)
        lines = rendered.splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith("```page-data"))
        end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("```"))
        data_block = "\n".join(lines[start + 1 : end])
        self.assertEqual(data_block.count(hostile), 2)
        self.assertNotIn(hostile, "\n".join(lines[:start] + lines[end + 1 :]))

    def test_matched_build_pin_keeps_complete_bounded_anchor_label(self):
        prefix = "A" * 65
        labels = (prefix + " billing", prefix + " support")

        def pin_for(label):
            ref = {"anchors": {"heading": {"font_size": "56px"}}}
            build = {
                "anchors": {
                    "heading": {
                        "font_size": "36px",
                        "tag": "h1",
                        "text": label,
                    }
                }
            }
            pins = [pin for pin in gap_mod.gap(ref, build) if pin.concept == "heading_type"]
            self.assertEqual(len(pins), 1)
            return pins[0].detail

        first, second = (pin_for(label) for label in labels)
        self.assertIn(f'h1 "{labels[0]}"', first)
        self.assertIn(f'h1 "{labels[1]}"', second)
        self.assertTrue(first.endswith("```"))
        self.assertTrue(second.endswith("```"))
        self.assertNotEqual(first, second)

        short = pin_for("Short label")
        self.assertEqual(
            short,
            "Heading at heading anchor: 36/normal → 56/normal\n"
            'matched in the build:\n```page-data\nh1 "Short label"\n```',
        )

    def test_projected_invalid_tags_still_render_a_bounded_fallback_pin(self):
        for tag in ("x-" + "a" * 70, "x:nav", "n\u00e1v"):
            with self.subTest(tag=tag):
                valid = fp.page_fields(
                    {"tag": "h1", "font_size": "20px", "text": "Build"}, fp.ANCHOR_FIELDS
                )
                self.assertEqual(valid["tag"], "h1")
                invalid = fp.page_fields(
                    {"tag": tag, "font_size": "20px", "text": "Build"}, fp.ANCHOR_FIELDS
                )
                self.assertIsNone(invalid["tag"])
                ref = {"anchors": {"heading": {"font_size": "14px"}}}
                build = {"anchors": {"heading": invalid}}

                pins = [pin for pin in gap_mod.gap(ref, build) if pin.concept == "heading_type"]

                self.assertEqual(len(pins), 1)
                rendered = gap_mod.render(pins)
                label = 'unknown tag "Build"'
                self.assertEqual(rendered.count(label), 1)
                fences = re.findall(r"(?m)^```page-data\n.*?^```$", rendered, re.DOTALL)
                self.assertEqual(len(fences), 1)
                self.assertEqual(fences[0].count(label), 1)
                self.assertNotIn(label, rendered.replace(fences[0], ""))


if __name__ == "__main__":
    unittest.main()
