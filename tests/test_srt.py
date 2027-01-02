import unittest

from subforge.srt import (
    Cue,
    clean_cues,
    clean_text,
    format_timestamp,
    parse_srt,
    parse_timestamp,
    parse_vtt,
    scale_cues,
    shift_cues,
    split_cues,
    validate_cues,
    write_ass,
    write_srt,
    write_txt,
    write_vtt,
)


SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,500
Hello <i>world</i>.

2
00:00:03,250 --> 00:00:05,000
Second line
"""


class SubtitleTests(unittest.TestCase):
    def test_parse_and_write_srt(self):
        cues = parse_srt(SAMPLE_SRT)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].start, 1.0)
        self.assertEqual(cues[0].end, 3.5)
        out = write_srt(cues)
        self.assertIn("00:00:01,000 --> 00:00:03,500", out)

    def test_parse_vtt_without_blank_line_after_header(self):
        # A cue directly after the WEBVTT header (no blank line) used to
        # be discarded along with the header; only the header line is
        # dropped now.
        cues = parse_vtt("WEBVTT\n00:00:01,000 --> 00:00:03,000\nHello world\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Hello world")
        self.assertEqual(cues[0].start, 1.0)
        # With a second cue after a blank line, splitting the header
        # off at that first blank line used to discard the whole
        # first cue (and any header metadata before it changed
        # nothing); a timing line ends the header just as a blank
        # line does, so both cues survive.
        cues = parse_vtt(
            "WEBVTT\nKind: captions\n"
            "00:00:01.000 --> 00:00:02.000\nFirst\n\n"
            "00:00:03.000 --> 00:00:04.000\nSecond\n"
        )
        self.assertEqual([cue.text for cue in cues], ["First", "Second"])
        self.assertEqual(cues[0].start, 1.0)

    def test_vtt_round_trip(self):
        cues = parse_srt(SAMPLE_SRT)
        vtt = write_vtt(cues)
        self.assertTrue(vtt.startswith("WEBVTT"))
        parsed = parse_vtt(vtt)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[1].text, "Second line")

    def test_write_vtt_escapes_literal_angle_brackets(self):
        # WebVTT payloads are markup: a bare "<" starts a tag, so
        # dialogue like "5 < 10 > 3" written verbatim was read back
        # by real WebVTT readers (ffmpeg) as "5  3", and "Tom <3
        # Jerry & friends" lost everything from the "<" on. Stray
        # &, < and > (the last also covers a literal "-->") are now
        # escaped as entities, while real tags and entities already
        # in the text pass through without double-escaping.
        cues = [
            Cue(start=1.0, end=2.0, text="score 5 < 10 > 3"),
            Cue(start=3.0, end=4.0, text="Tom <3 Jerry & friends --> home"),
            Cue(start=5.0, end=6.0, text="Hello <i>world</i> &amp; &lt;tag&gt;"),
        ]
        vtt = write_vtt(cues)
        self.assertIn("score 5 &lt; 10 &gt; 3", vtt)
        self.assertIn("Tom &lt;3 Jerry &amp; friends --&gt; home", vtt)
        self.assertIn("Hello <i>world</i> &amp; &lt;tag&gt;", vtt)
        self.assertEqual(
            [clean_text(cue.text) for cue in parse_vtt(vtt)],
            [
                "score 5 < 10 > 3",
                "Tom <3 Jerry & friends --> home",
                "Hello world & <tag>",
            ],
        )

    def test_write_srt_translates_vtt_only_markup(self):
        # WebVTT-only markup has no meaning in SRT: a converted
        # YouTube-style cue used to carry its karaoke timestamp tag
        # and "<c.highlight>" class tag into the .srt file, where
        # players showed them as literal dialogue. Those tags (and
        # <lang>/<ruby>/<rt>) are dropped keeping the dialogue, a
        # voice tag becomes a "Speaker: " prefix so the speaker is
        # not lost, and markup both formats share ("<i>") plus
        # literal tag-like text ("<3", "<12:30>", "{laughs}") and
        # an ASS position override SRT players honour all survive.
        # Writing the same cues back to WebVTT keeps the VTT markup.
        cues = parse_vtt(
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:03.000\n"
            "<v Alice>Hello <00:00:02.000><i>world</i></v>\n\n"
            "00:00:04.000 --> 00:00:05.000\n"
            "<c.highlight>again</c> <lang en>hi</lang> <3 {laughs} "
            "meet at <12:30>\n\n"
            "00:00:06.000 --> 00:00:07.000\n"
            "<v.loud Bob>Bob: already prefixed</v>\n"
        )
        srt = write_srt(cues)
        self.assertIn("Alice: Hello <i>world</i>", srt)
        self.assertIn("again hi <3 {laughs} meet at <12:30>", srt)
        self.assertIn("Bob: already prefixed", srt)
        self.assertNotIn("<v", srt)
        self.assertNotIn("<00:00:02.000>", srt)
        self.assertNotIn("<c.highlight>", srt)
        self.assertNotIn("<lang", srt)
        self.assertIn(r"{\an8}Top", write_srt([Cue(0, 1, r"{\an8}Top")]))
        vtt = write_vtt(cues)
        self.assertIn("<v Alice>Hello <00:00:02.000>", vtt)
        self.assertIn("<c.highlight>again</c>", vtt)

    def test_write_vtt_drops_ass_overrides(self):
        # The mirror case: an ASS override block ("{\an8}") is not
        # WebVTT markup, so writing it out verbatim showed it as
        # literal dialogue in WebVTT players. It is dropped, while a
        # literal brace phrase ("{laughs}") and real WebVTT tags
        # stay.
        vtt = write_vtt([Cue(0, 1, r"{\an8}Top {laughs} <i>ital</i>")])
        self.assertIn("Top {laughs} <i>ital</i>", vtt)
        self.assertNotIn(r"{\an8}", vtt)
        # An override alone on a line must not leave a blank line in
        # the payload: a blank line ends the cue block, so reading
        # the file back used to lose everything after it.
        vtt = write_vtt([Cue(0, 1, "line one\n{\\an8}\nline two")])
        self.assertEqual(parse_vtt(vtt)[0].text, "line one\nline two")

    def test_writers_turn_block_tags_into_line_breaks(self):
        # Neither SRT nor WebVTT has HTML block markup, so an
        # HTML-ish export's "<p>para one</p><p>para two</p>" used to
        # be written out verbatim by both writers and readers dropped
        # the tags and glued the paragraphs together ("para onepara
        # two"). Block tags become the real line breaks they meant,
        # like clean_text already treats them; shared inline markup
        # ("<i>"), WebVTT voice tags and escaped block tags
        # ("&lt;p&gt;") are untouched, and a voice tag opening a
        # paragraph still lands its "Speaker: " prefix on the
        # dialogue's line in SRT.
        cues = [
            Cue(0, 2, "<p>para one</p><p>para two</p>"),
            Cue(2, 4, "line one<br>line <i>two</i>"),
            Cue(4, 6, "<v Alice><p>Hello</p><p>world</p></v>"),
            Cue(6, 8, "a &lt;p&gt; b"),
        ]
        srt = write_srt(cues)
        self.assertIn("para one\npara two", srt)
        self.assertIn("line one\nline <i>two</i>", srt)
        self.assertIn("Alice: Hello\nworld", srt)
        self.assertIn("a &lt;p&gt; b", srt)
        self.assertNotIn("<p>", srt)
        self.assertNotIn("<br>", srt)
        vtt = write_vtt(cues)
        self.assertIn("para one\npara two", vtt)
        self.assertIn("line one\nline <i>two</i>", vtt)
        self.assertIn("<v Alice>", vtt)
        self.assertIn("Hello\nworld", vtt)
        self.assertIn("a &lt;p&gt; b", vtt)
        self.assertNotIn("<p>", vtt)
        self.assertNotIn("<br>", vtt)
        # Both outputs read back with every line intact.
        self.assertEqual(
            [cue.text for cue in parse_srt(srt)],
            [
                "para one\npara two",
                "line one\nline <i>two</i>",
                "Alice: Hello\nworld",
                "a &lt;p&gt; b",
            ],
        )
        self.assertEqual(
            [clean_text(cue.text) for cue in parse_vtt(vtt)],
            [
                "para one\npara two",
                "line one\nline two",
                "Alice: Hello\nworld",
                "a <p> b",
            ],
        )

    def test_write_srt_decodes_entities(self):
        # Entities are WebVTT/HTML markup: "&amp;" in a WebVTT cue
        # means "&", but SRT has no entity mechanism, so a converted
        # cue used to show "Tom &amp; Jerry" as literal dialogue in
        # SRT players (ffmpeg converts the WebVTT cue to "Tom &
        # Jerry" but keeps an SRT "&amp;" as-is). Entities now
        # decode to the characters they meant, while an escaped tag
        # ("&lt;p&gt;", also spelled with numeric entities) stays
        # escaped — the decoded "<p>" is real markup SRT readers
        # drop — an entity spelling out an ASS override does not
        # become one, and an unknown entity stays literal text.
        cues = parse_vtt(
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:03.000\n"
            "Tom &amp; Jerry &lt;3 &quot;hi&quot; 5 &lt; 10 &gt; 3\n\n"
            "00:00:04.000 --> 00:00:05.000\n"
            "a &lt;p&gt; b &lt;&#105;&gt;c &#123;\\an8}Top &foo;\n"
        )
        srt = write_srt(cues)
        self.assertIn('Tom & Jerry <3 "hi" 5 < 10 > 3', srt)
        self.assertIn(r"a &lt;p&gt; b &lt;i&gt;c &#123;\an8}Top &foo;", srt)
        # The decoded dialogue reads back as the same visible text,
        # and writing it to WebVTT again re-escapes what needs it.
        self.assertEqual(
            [clean_text(cue.text) for cue in parse_srt(srt)],
            [clean_text(cue.text) for cue in cues],
        )
        self.assertIn("Tom &amp; Jerry &lt;3", write_vtt(parse_srt(srt)))

    def test_shift_drops_finished_cues(self):
        cues = parse_srt(SAMPLE_SRT)
        shifted = shift_cues(cues, -2.0)
        self.assertEqual(len(shifted), 2)
        self.assertEqual(shifted[0].start, 0.0)
        self.assertEqual(shifted[0].end, 1.5)

    def test_clean_removes_tags_and_repairs_overlap(self):
        cues = clean_cues(parse_srt(SAMPLE_SRT))
        self.assertEqual(cues[0].text, "Hello world.")
        self.assertGreaterEqual(cues[1].start, cues[0].end)

    def test_clean_keeps_literal_text_that_looks_like_a_tag(self):
        # clean_text used to delete anything in braces or angle brackets,
        # so "{laughs}" and the middle of "5 < 10 > 3" silently vanished.
        # Only real tags go now: an HTML tag (letter after "<") and an
        # ASS override (backslash after "{"); literal braces, "<3" and
        # comparisons are dialogue text and must survive.
        self.assertEqual(
            clean_text("He said {laughs} loudly"), "He said {laughs} loudly"
        )
        self.assertEqual(
            clean_text("score 5 < 10 > 3 and <i>real tag</i>"),
            "score 5 < 10 > 3 and real tag",
        )
        self.assertEqual(clean_text("Tom <3 Jerry"), "Tom <3 Jerry")
        self.assertEqual(clean_text(r"{\an8}Hello world"), "Hello world")
        self.assertEqual(
            clean_text(r"{\pos(10,20)}Hi {there}"), "Hi {there}"
        )
        self.assertEqual(
            clean_text('<font color="red">Red</font> text'), "Red text"
        )

    def test_clean_decodes_html_entities(self):
        # Subtitle exports often write entities where the dialogue
        # really means the character ("&amp;" for "&"); clean used to
        # leave them verbatim in the text. Named, numeric and
        # non-breaking-space entities all decode, and an escaped tag
        # ("&lt;i&gt;") stays literal text rather than being stripped
        # as markup, because decoding runs after tag removal.
        self.assertEqual(clean_text("Tom &amp; Jerry"), "Tom & Jerry")
        self.assertEqual(clean_text("5 &lt; 10 &gt; 3"), "5 < 10 > 3")
        self.assertEqual(clean_text("caf&#233;"), "café")
        self.assertEqual(clean_text("a&nbsp;&nbsp;b"), "a b")
        self.assertEqual(clean_text("&lt;i&gt;not a tag&lt;/i&gt;"), "<i>not a tag</i>")
        self.assertEqual(clean_text("&quot;Hi&quot;"), '"Hi"')

    def test_clean_strips_vtt_timestamp_tags(self):
        # WebVTT cue text can carry timestamp tags ("<00:00:02.000>")
        # for karaoke highlighting. They start with a digit, so the
        # HTML-tag pattern (letter after "<") missed them and they
        # survived cleaning as literal text in the output. Both the
        # HH:MM:SS.mmm and short MM:SS.mmm forms go, while literal
        # angle-bracket text that is not a timestamp tag survives.
        self.assertEqual(
            clean_text("Hello <00:00:02.000>world <00:00:03.500>again"),
            "Hello world again",
        )
        self.assertEqual(clean_text("short <00:02.000>form"), "short form")
        self.assertEqual(clean_text("meet at <12:30> ok"), "meet at <12:30> ok")
        self.assertEqual(clean_text("Tom <3 Jerry"), "Tom <3 Jerry")

    def test_clean_turns_br_into_line_break(self):
        # "<br>" is a line break in HTML-ish caption exports; deleting
        # it like other tags joined the surrounding words ("line
        # one<br>line two" became "line oneline two"). It becomes a
        # real line break instead, in all its spellings, while an
        # escaped "&lt;br&gt;" stays literal text.
        self.assertEqual(clean_text("line one<br>line two"), "line one\nline two")
        self.assertEqual(clean_text("line one<br/>line two"), "line one\nline two")
        self.assertEqual(clean_text("line one<BR />line two"), "line one\nline two")
        self.assertEqual(clean_text("a&lt;br&gt;b"), "a<br>b")

    def test_clean_turns_block_tags_into_line_breaks(self):
        # Block-level tags in HTML-ish exports separate lines just
        # like "<br>": deleting them glued the lines together
        # ("<p>line one</p><p>line two</p>" became "line oneline
        # two"). They become line breaks instead; inline tags and
        # escaped block tags are unaffected.
        self.assertEqual(
            clean_text("<p>line one</p><p>line two</p>"), "line one\nline two"
        )
        self.assertEqual(
            clean_text("line one<div>line two</div>"), "line one\nline two"
        )
        self.assertEqual(
            clean_text("<ul><li>one</li><li>two</li></ul>"), "one\ntwo"
        )
        self.assertEqual(clean_text("<P CLASS=\"x\">Hi</P>there"), "Hi\nthere")
        self.assertEqual(clean_text("a <i>styled</i> word"), "a styled word")
        self.assertEqual(clean_text("a&lt;p&gt;b"), "a<p>b")

    def test_clean_keeps_voice_speaker_as_prefix(self):
        # A WebVTT voice tag names the speaker, but clean_text used
        # to strip it like any inline tag — and clean_text is what
        # the TXT/ASS writers export and split pieces are cut from,
        # so who spoke was lost in every export except SRT, which
        # already turned the tag into a "Speaker: " prefix. The
        # prefix now comes from clean_text itself; dialogue already
        # carrying it is not prefixed twice, and a voice tag
        # wrapping no dialogue adds nothing (the SRT writer used to
        # manufacture a lone "Alice:" cue out of "<v Alice></v>",
        # and a prefix here would turn an empty cue non-empty).
        cue = Cue(start=1.0, end=3.0, text="<v Alice>Hello there</v>")
        self.assertEqual(clean_text(cue.text), "Alice: Hello there")
        self.assertEqual(clean_cues([cue])[0].text, "Alice: Hello there")
        self.assertEqual(write_txt([cue]), "Alice: Hello there\n")
        self.assertIn(",,Alice: Hello there", write_ass([cue]))
        self.assertEqual(
            clean_text("<v Alice><i>Alice:</i> Hi</v>"), "Alice: Hi"
        )
        self.assertEqual(clean_text("<v Alice></v>"), "")
        self.assertEqual(clean_text("Hi <v Bob></v> there"), "Hi there")
        self.assertNotIn("Alice:", write_srt([Cue(1.0, 2.0, "<v Alice></v>")]))
        self.assertEqual(
            [(i["level"], i["kind"]) for i in validate_cues([Cue(0.0, 2.0, "<v Alice></v>")])],
            [("error", "empty")],
        )

    def test_clean_rejects_non_finite_cue_timings(self):
        # A cue built directly with a NaN/inf timing used to poison
        # the sort and overlap repair: every NaN comparison is False,
        # so the good 0-1s cue after a NaN one was silently moved to
        # 2.0-2.4s, and the result only crashed later in
        # format_timestamp. clean must reject such a cue up front,
        # like the other core functions reject non-finite numbers.
        good = Cue(start=0.0, end=1.0, text="ok")
        for bad in (
            Cue(start=float("nan"), end=2.0, text="hi"),
            Cue(start=0.0, end=float("inf"), text="hi"),
            Cue(start=float("-inf"), end=1.0, text="hi"),
        ):
            with self.assertRaises(ValueError):
                clean_cues([bad, good])
        # The good cue on its own is untouched by the rejection path.
        self.assertEqual(clean_cues([good])[0].start, 0.0)

    def test_scale_cues_for_fps_conversion(self):
        cues = parse_srt(SAMPLE_SRT)
        scaled = scale_cues(cues, 2.0)
        self.assertEqual(scaled[0].start, 2.0)
        self.assertEqual(scaled[0].end, 7.0)
        identity = scale_cues(cues, 25 / 25)
        self.assertEqual(identity[1].start, cues[1].start)

    def test_split_long_cue_keeps_timing_span(self):
        long_text = " ".join(["word"] * 30)  # 149 chars
        cue = Cue(start=10.0, end=16.0, text=long_text)
        pieces = split_cues([cue], max_chars=30, max_duration=0)
        self.assertGreaterEqual(len(pieces), 4)
        self.assertEqual(pieces[0].start, 10.0)
        self.assertEqual(pieces[-1].end, 16.0)
        for prev, cur in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(prev.end, cur.start, places=6)
        for piece in pieces:
            self.assertLessEqual(len(piece.text), 34)  # max_chars + one word

    def test_split_never_exceeds_max_chars(self):
        # The leftover tail of a split used to survive when it was
        # longer than max_chars but shorter than twice max_chars (the
        # old tail loop only split chunks over 2x the ceiling): 17
        # words at max_chars=42 came out as 39 + 44 chars, and a
        # duration-driven split left a 49-char tail. No piece may now
        # exceed max_chars, and the pieces must still tile the span
        # and preserve the text.
        cases = [
            (Cue(start=0.0, end=30.0, text=" ".join(["word"] * 17)), 42, 0),
            (
                Cue(
                    start=0.0,
                    end=30.0,
                    text=" ".join(
                        ["word"] * 16
                        + ["这是一个长句子没有空格这是一个长句子没有空格"]
                        + ["word"] * 20
                    ),
                ),
                42,
                5.0,
            ),
        ]
        for cue, max_chars, max_duration in cases:
            pieces = split_cues(
                [cue], max_chars=max_chars, max_duration=max_duration
            )
            self.assertGreaterEqual(len(pieces), 2)
            for piece in pieces:
                self.assertLessEqual(len(piece.text), max_chars)
            self.assertEqual(pieces[0].start, cue.start)
            self.assertEqual(pieces[-1].end, cue.end)
            for prev, cur in zip(pieces, pieces[1:]):
                self.assertAlmostEqual(prev.end, cur.start, places=6)
            self.assertEqual(
                "".join(p.text for p in pieces).replace(" ", ""),
                cue.text.replace(" ", ""),
            )

    def test_split_measures_visible_text_not_markup(self):
        # split used to measure and cut the raw markup: a 40-char line
        # wrapped in a <font> tag measured 65 raw chars, so it was
        # split even though validate (which measures the visible
        # dialogue) passes it, and the raw cut sliced through the tag
        # and the first word ("<font color=\"red\">wo" + "rd ..."),
        # leaving pieces with half a tag pair. Length is now the
        # visible text, like validate/info, and pieces are cut from
        # it; a cue that needs no split keeps its markup untouched.
        font_line = '<font color="red">' + "x" * 40 + "</font>"
        cue = Cue(start=0.0, end=3.0, text=font_line)
        self.assertEqual(split_cues([cue], max_chars=42, max_duration=0), [cue])
        entity_line = Cue(
            start=0.0, end=3.0, text="Tom &amp; Jerry &amp; friends &amp; family time"
        )
        self.assertEqual(
            split_cues([entity_line], max_chars=42, max_duration=0), [entity_line]
        )
        tagged = Cue(
            start=0.0,
            end=10.0,
            text='<font color="red">word word word word word word word word</font>',
        )
        pieces = split_cues([tagged], max_chars=20, max_duration=0)
        self.assertGreaterEqual(len(pieces), 2)
        for piece in pieces:
            self.assertLessEqual(len(piece.text), 20)
            self.assertNotIn("<font", piece.text)
            self.assertNotIn("</font>", piece.text)
        self.assertEqual(
            " ".join(p.text for p in pieces), clean_text(tagged.text)
        )
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 10.0)
        for prev, cur in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(prev.end, cur.start, places=6)
        # A cue holding only markup has no dialogue to split, however
        # long it stays on screen; it passes through for validate /
        # clean to report, like a non-positive-duration cue.
        markup_only = Cue(start=0.0, end=20.0, text="<i></i>")
        self.assertEqual(
            split_cues([markup_only], max_chars=42, max_duration=5.0),
            [markup_only],
        )

    def test_split_cjk_text_without_spaces(self):
        cue = Cue(start=0.0, end=6.0, text="这是一个没有空格的长句子用来测试中文断句功能是否正常工作")
        pieces = split_cues([cue], max_chars=10, max_duration=0)
        self.assertGreaterEqual(len(pieces), 3)
        self.assertEqual("".join(p.text for p in pieces), cue.text)

    def test_validate_reports_overlap_and_errors(self):
        issues = validate_cues(parse_srt(SAMPLE_SRT))
        kinds = {i["kind"] for i in issues}
        self.assertIn("overlap", kinds)  # cue 2 starts at 3.25, cue 1 ends at 3.5
        bad = validate_cues([Cue(start=1.0, end=1.0, text="x"), Cue(start=2.0, end=3.0, text="  ")])
        levels = {(i["cue"], i["level"]) for i in bad}
        self.assertIn((1, "error"), levels)
        self.assertIn((2, "error"), levels)

    def test_validate_rejects_nonsense_limits(self):
        # A zero/negative line or reading-speed limit would flag every
        # cue (e.g. max_cps=-5 reported a 3.7 chars/s cue as too fast),
        # and a non-positive max_duration every cue as too long; like
        # clean_cues and scale_cues, validate_cues must fail up front
        # instead of reporting garbage issues.
        cue = [Cue(start=0.0, end=3.0, text="Hello world")]
        for kwargs in (
            {"max_chars_per_line": 0},
            {"max_chars_per_line": -1},
            {"max_cps": 0},
            {"max_cps": -5.0},
            {"min_duration": -0.1},
            {"max_duration": 0},
            # Each limit is fine on its own, but together no duration
            # can satisfy both: a 4s cue was reported as too_short
            # and too_long at the same time.
            {"min_duration": 5.0, "max_duration": 3.0},
        ):
            with self.assertRaises(ValueError):
                validate_cues(cue, **kwargs)
        # Equal limits are satisfiable (exactly that duration passes),
        # so only min > max is rejected.
        self.assertEqual(
            validate_cues(cue, min_duration=3.0, max_duration=3.0), []
        )

    def test_core_functions_reject_non_finite_numbers(self):
        # The CLI already rejects nan/inf options up front, but the
        # library functions did not: scale/shift with NaN produced NaN
        # timings that only crashed later in format_timestamp with a
        # raw error (inf with an OverflowError), while a NaN limit
        # silently disabled the rule it was meant to set — a 20s cue
        # was not split, a 100 chars/s cue was not flagged, and a
        # zero-duration cue got a NaN end from clean. Fail up front.
        cue = [Cue(start=1.0, end=3.0, text="Hello world")]
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                scale_cues(cue, bad)
            with self.assertRaises(ValueError):
                shift_cues(cue, bad)
            with self.assertRaises(ValueError):
                split_cues(cue, max_chars=0, max_duration=bad)
            with self.assertRaises(ValueError):
                clean_cues(cue, min_duration=bad)
            with self.assertRaises(ValueError):
                validate_cues(cue, max_cps=bad)
            with self.assertRaises(ValueError):
                validate_cues(cue, min_duration=bad)
            with self.assertRaises(ValueError):
                validate_cues(cue, max_duration=bad)

    def test_validate_flags_non_finite_timings(self):
        # A cue with a NaN/inf timing used to slip through as
        # misleading warnings: a NaN start reported "too_short" with a
        # 0.00s duration, an inf end "too_long" with an inf duration.
        # The real problem is the timing itself — it is not a usable
        # number and the cue cannot be written out — so validate must
        # report it as an error, not a timing warning.
        for bad in (float("nan"), float("inf"), float("-inf")):
            issues = validate_cues([Cue(start=bad, end=3.0, text="Hello")])
            self.assertEqual(
                [(i["level"], i["kind"]) for i in issues],
                [("error", "non_finite_timing")],
            )
            issues = validate_cues([Cue(start=0.0, end=bad, text="Hello")])
            self.assertEqual(
                [(i["level"], i["kind"]) for i in issues],
                [("error", "non_finite_timing")],
            )
        # A finite cue is unaffected.
        self.assertEqual(validate_cues([Cue(start=0.0, end=3.0, text="Hello")]), [])

    def test_validate_no_false_overlap_for_unsorted_disjoint_cues(self):
        # Disjoint cues out of chronological order must not be reported
        # as overlapping (the old max-end-so-far check did exactly that),
        # while a genuinely overlapping pair is still caught in either order.
        disjoint = validate_cues(
            [Cue(start=10.0, end=12.0, text="later"), Cue(start=0.0, end=2.0, text="earlier")]
        )
        self.assertNotIn("overlap", {i["kind"] for i in disjoint})
        reversed_overlap = validate_cues(
            [Cue(start=6.0, end=9.0, text="b"), Cue(start=5.0, end=8.0, text="a")]
        )
        self.assertIn("overlap", {i["kind"] for i in reversed_overlap})

    def test_validate_flags_out_of_order_cues(self):
        # Cues are expected in chronological order, but a file running
        # 10s, 0s used to validate clean as long as nothing overlapped,
        # even though clean would silently reorder it. Each cue that
        # starts before the previous usable cue is a warning.
        issues = validate_cues(
            [Cue(start=10.0, end=12.0, text="later"), Cue(start=0.0, end=2.0, text="earlier")]
        )
        self.assertEqual(
            [(i["cue"], i["level"], i["kind"]) for i in issues],
            [(2, "warning", "out_of_order")],
        )
        # Only the descent is flagged: once the order recovers, later
        # cues in step with their predecessor pass again, while a
        # steadily descending file flags every step down.
        recovered = validate_cues(
            [
                Cue(start=10.0, end=12.0, text="later"),
                Cue(start=0.0, end=2.0, text="earlier"),
                Cue(start=3.0, end=4.0, text="next"),
            ]
        )
        self.assertEqual(
            [i["cue"] for i in recovered if i["kind"] == "out_of_order"], [2]
        )
        descending = validate_cues(
            [
                Cue(start=10.0, end=12.0, text="a"),
                Cue(start=8.0, end=9.0, text="b"),
                Cue(start=5.0, end=6.0, text="c"),
            ]
        )
        self.assertEqual(
            [i["cue"] for i in descending if i["kind"] == "out_of_order"], [2, 3]
        )
        # Sorted cues pass, and equal starts are not out of order
        # (simultaneous cues are legitimate; overlap covers them).
        self.assertEqual(
            validate_cues(
                [Cue(start=0.0, end=2.0, text="a"), Cue(start=2.0, end=4.0, text="b")]
            ),
            [],
        )
        simultaneous = validate_cues(
            [Cue(start=0.0, end=2.0, text="a"), Cue(start=0.0, end=2.0, text="b")]
        )
        self.assertNotIn("out_of_order", {i["kind"] for i in simultaneous})
        # A cue with a broken timing carries its own error and does
        # not become the baseline: the cue after it is still compared
        # with the last usable cue. An empty cue with a sound interval
        # does count, like it does for overlaps.
        broken_between = validate_cues(
            [
                Cue(start=10.0, end=12.0, text="later"),
                Cue(start=float("nan"), end=3.0, text="broken"),
                Cue(start=0.0, end=2.0, text="earlier"),
            ]
        )
        self.assertIn(
            (3, "out_of_order"), {(i["cue"], i["kind"]) for i in broken_between}
        )
        empty_late = validate_cues(
            [Cue(start=10.0, end=12.0, text="later"), Cue(start=0.0, end=2.0, text="")]
        )
        self.assertEqual(
            {(i["cue"], i["kind"]) for i in empty_late},
            {(2, "empty"), (2, "out_of_order")},
        )

    def test_validate_empty_cue_does_not_hide_timing_errors(self):
        # An empty cue used to stop validation at its "empty" error,
        # so a blank cue that also had a broken timing reported only
        # the missing text — the timing error appeared only after
        # fixing the text and re-running. Both errors are independent,
        # so both are reported in one pass.
        cases = (
            (Cue(start=-5.0, end=-1.0, text="  "), "negative_timing"),
            (Cue(start=2.0, end=2.0, text=""), "non_positive_duration"),
            (Cue(start=float("nan"), end=3.0, text="<i></i>"), "non_finite_timing"),
            (Cue(start=1e306, end=2e306, text=""), "unwritable_timing"),
        )
        for cue, timing_kind in cases:
            kinds = [i["kind"] for i in validate_cues([cue])]
            self.assertEqual(kinds, ["empty", timing_kind])
        # An empty cue with a sound timing still reports only "empty":
        # the dialogue-based warnings stay off for text that is not there.
        issues = validate_cues([Cue(start=0.0, end=0.1, text="  ")])
        self.assertEqual(
            [(i["level"], i["kind"]) for i in issues], [("error", "empty")]
        )

    def test_validate_overlap_counts_empty_cues_with_sound_timings(self):
        # Overlap tracking used to skip empty cues entirely, so a
        # blank cue spanning 0-5s hid its collision with the dialogue
        # cue at 1-2s. An empty cue with a usable interval now takes
        # part in overlap checks like any other cue.
        issues = validate_cues(
            [Cue(start=0.0, end=5.0, text="  "), Cue(start=1.0, end=2.0, text="Hi")]
        )
        self.assertIn((2, "overlap"), {(i["cue"], i["kind"]) for i in issues})
        # And an empty cue overlapping an earlier dialogue cue is
        # flagged itself, next to its "empty" error.
        issues = validate_cues(
            [Cue(start=0.0, end=5.0, text="Hi"), Cue(start=1.0, end=2.0, text="")]
        )
        self.assertEqual(
            {(i["cue"], i["kind"]) for i in issues},
            {(2, "empty"), (2, "overlap")},
        )

    def test_validate_overlap_matches_pairwise_check_on_shuffled_cues(self):
        # Overlap tracking used to rescan every earlier cue for each
        # cue (O(n^2), slowest on a clean file: ~4.6s at 10,000 cues).
        # It now queries a Fenwick tree over start times for the
        # latest end among earlier cues. The reported overlaps must
        # stay exactly the pairwise ones — only earlier cues count,
        # touching cues pass, empty cues with a sound interval count,
        # broken timings do not — so compare against the pairwise
        # definition on seeded shuffled inputs, specials included.
        import math
        import random

        def pairwise_overlaps(cues):
            previous = []
            flagged = set()
            for pos, cue in enumerate(cues, start=1):
                if not (math.isfinite(cue.start) and math.isfinite(cue.end)):
                    continue
                if cue.start < 0 or cue.end <= cue.start:
                    continue
                if any(
                    cue.start < prev.end - 1e-9 and prev.start < cue.end - 1e-9
                    for prev in previous
                ):
                    flagged.add(pos)
                previous.append(cue)
            return flagged

        rng = random.Random(20261222)
        specials = [0.0, 1.0, 2.0, -1.0, float("nan"), float("inf")]
        for _ in range(80):
            cues = []
            for _ in range(120):
                if rng.random() < 0.1:
                    start, end = rng.choice(specials), rng.choice(specials)
                else:
                    start = rng.randrange(0, 40) / 2
                    end = start + rng.choice([-1.0, 0.0, 0.5, 1.0, 2.5])
                cues.append(Cue(start, end, rng.choice(["hi", "  "])))
            flagged = {
                i["cue"] for i in validate_cues(cues) if i["kind"] == "overlap"
            }
            self.assertEqual(flagged, pairwise_overlaps(cues))
        # A large clean file reports nothing, and one overlapping cue
        # appended at the end is still caught.
        cues = [Cue(i * 3.0, i * 3.0 + 2.0, "hello world") for i in range(5000)]
        self.assertEqual(validate_cues(cues), [])
        cues.append(Cue(10.0, 11.0, "late overlap"))
        flagged = {i["cue"] for i in validate_cues(cues) if i["kind"] == "overlap"}
        self.assertEqual(flagged, {5001})

    def test_split_by_duration_with_short_text(self):
        # Duration-driven split must work even when the text is shorter
        # than max_chars (previously it silently produced a single chunk).
        cue = Cue(start=0.0, end=11.0, text=" ".join(["word"] * 6))  # 30 chars
        pieces = split_cues([cue], max_chars=42, max_duration=5.0)
        self.assertGreaterEqual(len(pieces), 2)
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 11.0)
        for prev, cur in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(prev.end, cur.start, places=6)
        self.assertEqual(
            " ".join(p.text for p in pieces), " ".join(cue.text.split())
        )

    def test_split_by_duration_exact_multiple_not_over_split(self):
        # A cue lasting exactly a multiple of max_duration (10s with a
        # 5s limit) needs exactly 2 pieces, not 3: the old floor+1 count
        # split it into 3 pieces of ~3.33s each. A 15s cue needs 3.
        # (Piece durations are proportional to chunk text length, so
        # only the count and the tiling are asserted here.)
        for duration, expected in ((10.0, 2), (15.0, 3)):
            cue = Cue(start=0.0, end=duration, text="word word word word")
            pieces = split_cues([cue], max_chars=0, max_duration=5.0)
            self.assertEqual(len(pieces), expected)
            self.assertEqual(pieces[0].start, 0.0)
            self.assertEqual(pieces[-1].end, duration)
            for prev, cur in zip(pieces, pieces[1:]):
                self.assertAlmostEqual(prev.end, cur.start, places=6)

    def test_split_by_duration_with_max_chars_disabled(self):
        cue = Cue(start=0.0, end=11.0, text="这是一个没有空格的长句子用来测试中文断句功能是否正常工作")
        pieces = split_cues([cue], max_chars=0, max_duration=5.0)
        self.assertGreaterEqual(len(pieces), 2)
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 11.0)
        self.assertEqual("".join(p.text for p in pieces), cue.text)

    def test_split_cjk_by_duration_with_default_max_chars(self):
        # A duration-driven split of CJK text silently did nothing
        # under the default max_chars: the hard-cut fallback cut at
        # the 42-char ceiling instead of the even-split size, so a
        # 28-char cue lasting 11s came out as one 11s piece, and a
        # 48-char cue lasting 30s as a 26s piece plus a tail. (The
        # CJK duration test above disables max_chars, which made the
        # ceiling equal the target and hid this.) CJK characters are
        # word-sized units, so the fallback now cuts at the
        # even-split size for CJK text — while a one-word Latin cue
        # is still never sliced into letters for the duration rule.
        cases = [
            (
                Cue(
                    start=0.0,
                    end=11.0,
                    text="这是一个没有空格的长句子用来测试中文断句功能是否正常工作",
                ),
                3,
            ),
            (
                Cue(
                    start=0.0,
                    end=30.0,
                    text="这是一个没有空格的长句子用来测试中文断句功能是否正常工作这是一个没有空格的长句子用来测试中文断句",
                ),
                6,
            ),
        ]
        for cue, expected in cases:
            pieces = split_cues([cue], max_chars=42, max_duration=5.0)
            self.assertEqual(len(pieces), expected)
            self.assertEqual(pieces[0].start, cue.start)
            self.assertEqual(pieces[-1].end, cue.end)
            for prev, cur in zip(pieces, pieces[1:]):
                self.assertAlmostEqual(prev.end, cur.start, places=6)
            for piece in pieces:
                self.assertLessEqual(len(piece.text), 42)
                self.assertLessEqual(piece.duration, 5.0 + 1e-9)
            self.assertEqual("".join(p.text for p in pieces), cue.text)
        word = Cue(start=0.0, end=15.0, text="Hello")
        self.assertEqual(
            split_cues([word], max_chars=42, max_duration=5.0), [word]
        )

    def test_split_halfwidth_kana_and_cjk_extension_text(self):
        # Halfwidth katakana and CJK extension-plane ideographs
        # (above U+20000) are word-sized units written without
        # spaces, like the fullwidth ranges, but the CJK test missed
        # them: a duration-driven split of such text cut at the
        # 42-char ceiling and silently produced a single over-long
        # piece. They now split at the even-split size, under both
        # the duration rule and the character rule.
        cases = [
            Cue(start=0.0, end=11.0, text="ﾃｽﾄ" * 10),  # halfwidth katakana
            Cue(start=0.0, end=11.0, text="\U00020bb7" * 28),  # ext-B ideograph
        ]
        for cue in cases:
            pieces = split_cues([cue], max_chars=42, max_duration=5.0)
            self.assertEqual(len(pieces), 3)
            self.assertEqual(pieces[0].start, cue.start)
            self.assertEqual(pieces[-1].end, cue.end)
            for prev, cur in zip(pieces, pieces[1:]):
                self.assertAlmostEqual(prev.end, cur.start, places=6)
            for piece in pieces:
                self.assertLessEqual(piece.duration, 5.0 + 1e-9)
            self.assertEqual("".join(p.text for p in pieces), cue.text)
            by_chars = split_cues([cue], max_chars=10, max_duration=0)
            self.assertGreaterEqual(len(by_chars), 3)
            self.assertEqual("".join(p.text for p in by_chars), cue.text)

    def test_split_duration_cap_with_dominant_word(self):
        # Piece timings are proportional to chunk length, so the
        # piece count alone does not bound each piece: a 20s cue
        # holding one 40-char word plus three short words split
        # into a 42-char chunk and a 3-char tail, and the long
        # chunk's proportional share was 18.67s — split at a 5s cap
        # emitted an 18.67s piece. Chunks are now refined at word
        # boundaries until the cap is reachable and the timings
        # reallocated under it, so every piece satisfies the cap
        # whenever the word boundaries allow enough pieces.
        cue = Cue(start=0.0, end=20.0, text="a" * 40 + " b c d")
        pieces = split_cues([cue], max_chars=42, max_duration=5.0)
        self.assertGreaterEqual(len(pieces), 4)
        for piece in pieces:
            self.assertLessEqual(piece.duration, 5.0 + 1e-9)
            self.assertLessEqual(len(piece.text), 42)
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 20.0)
        for prev, cur in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(prev.end, cur.start, places=6)
        self.assertEqual(
            " ".join(p.text for p in pieces), " ".join(cue.text.split())
        )

    def test_split_duration_cap_reallocates_tail(self):
        # The same cap violation through the tail: a 30s cue split
        # into five even pieces plus a longer tail gave the tail a
        # 6s proportional share at a 5s cap. The capped allocation
        # now clamps it and redistributes the freed time. The tail
        # here is one long word (30 chars against five 4-char words,
        # an 18s proportional share): the cap is met by clamping and
        # redistribution alone, since a duration-driven split must
        # not slice the word into letters (see
        # test_split_duration_only_never_slices_a_word).
        cue = Cue(start=0.0, end=30.0, text="aaaa bbbb cccc dddd eeee " + "f" * 30)
        pieces = split_cues([cue], max_chars=0, max_duration=5.0)
        self.assertGreaterEqual(len(pieces), 6)
        for piece in pieces:
            self.assertLessEqual(piece.duration, 5.0 + 1e-9)
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 30.0)
        for prev, cur in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(prev.end, cur.start, places=6)
        self.assertEqual(
            "".join(p.text for p in pieces).replace(" ", ""),
            cue.text.replace(" ", ""),
        )

    def test_split_duration_only_never_slices_a_word(self):
        # With the character rule disabled (max_chars=0), the split
        # is driven by duration alone, and split_cues promises a
        # word is never sliced into letters for the duration rule.
        # The chunker's hard-cut fallback used the target size as
        # its ceiling in this mode, so a 20s cue holding one
        # 100-char word came out as four 25-char letter fragments.
        # A one-word cue now stays whole (its piece may exceed the
        # cap, as documented), and a dominant word keeps its shape
        # while the short words around it still split off.
        cue = Cue(start=0.0, end=20.0, text="x" * 100)
        pieces = split_cues([cue], max_chars=0, max_duration=5.0)
        self.assertEqual(len(pieces), 1)
        self.assertEqual(pieces[0].text, "x" * 100)

        cue = Cue(start=0.0, end=20.0, text="x" * 100 + " short words here now")
        pieces = split_cues([cue], max_chars=0, max_duration=5.0)
        self.assertGreaterEqual(len(pieces), 2)
        self.assertEqual(pieces[0].text, "x" * 100)
        self.assertEqual(
            " ".join(p.text for p in pieces), " ".join(cue.text.split())
        )
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 20.0)
        for prev, cur in zip(pieces, pieces[1:]):
            self.assertAlmostEqual(prev.end, cur.start, places=6)

    def test_split_duration_cap_infeasible_still_tiles(self):
        # When even one piece per word cannot meet the cap (a
        # 40-char word plus one short word over 20s at a 5s cap),
        # split must not slice the word into letters for the
        # duration rule: the pieces still tile the span and keep
        # the text, and the long piece gets less than its plain
        # proportional share instead of nearly the whole span.
        cue = Cue(start=0.0, end=20.0, text="a" * 40 + " b")
        pieces = split_cues([cue], max_chars=42, max_duration=5.0)
        self.assertEqual(len(pieces), 2)
        self.assertEqual(pieces[0].text, "a" * 40)
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 20.0)
        self.assertAlmostEqual(pieces[0].end, pieces[1].start, places=6)
        self.assertLess(pieces[0].duration, 20.0 * 40 / 41)

    def test_split_prefers_sentence_boundaries(self):
        # Split used to cut at the word boundary (or, for CJK, the
        # character position) nearest the even-split size, so pieces
        # routinely landed mid-sentence: "第一句话已经说完 /
        # 了。第二句话接着 / ..." and "This is the first sentence /
        # here. Then ...". A sentence end near the target size now
        # wins, in CJK and Latin text alike, while the caps and the
        # tiling still hold.
        cjk = Cue(
            start=0.0,
            end=12.0,
            text="第一句话已经说完了。第二句话接着说下去内容很长很长。",
        )
        pieces = split_cues([cjk], max_chars=12, max_duration=0)
        self.assertEqual(pieces[0].text, "第一句话已经说完了。")
        for piece in pieces:
            self.assertLessEqual(len(piece.text), 12)
        self.assertEqual("".join(p.text for p in pieces), cjk.text)
        self.assertEqual(pieces[0].start, 0.0)
        self.assertEqual(pieces[-1].end, 12.0)
        latin = Cue(
            start=0.0,
            end=20.0,
            text="This is the first sentence here. Then a second sentence "
            "follows with more words to say.",
        )
        pieces = split_cues([latin], max_chars=42, max_duration=0)
        self.assertEqual(pieces[0].text, "This is the first sentence here.")
        for piece in pieces:
            self.assertLessEqual(len(piece.text), 42)
        self.assertEqual(
            " ".join(p.text for p in pieces), " ".join(latin.text.split())
        )
        # Under the duration rule the sentence cut still wins when it
        # is near the target, and the capped allocation keeps every
        # piece at the cap despite the uneven lengths.
        timed = Cue(
            start=0.0,
            end=20.0,
            text="大家好欢迎来到我的频道。今天我们来聊一聊字幕工具的事情。",
        )
        pieces = split_cues([timed], max_chars=42, max_duration=5.0)
        self.assertEqual(pieces[0].text, "大家好欢迎来到我的频道。")
        for piece in pieces:
            self.assertLessEqual(piece.duration, 5.0 + 1e-9)
        self.assertEqual("".join(p.text for p in pieces), timed.text)
        # A Latin dot only counts at a real sentence end: the decimal
        # in "3.5" is never cut after its dot.
        decimal = Cue(
            start=0.0,
            end=12.0,
            text="The value is 3.5 exactly and more words follow here "
            "to make this split.",
        )
        pieces = split_cues([decimal], max_chars=30, max_duration=0)
        self.assertIn("3.5", pieces[0].text)
        for piece in pieces:
            self.assertFalse(piece.text.endswith("3."))
        # Consecutive enders stay with the sentence they close.
        excited = Cue(
            start=0.0,
            end=12.0,
            text="真的吗？！太好了我们继续说下去吧后面的内容还有很多很多。",
        )
        pieces = split_cues([excited], max_chars=12, max_duration=0)
        self.assertEqual(pieces[0].text, "真的吗？！")

    def test_parse_timestamp_rejects_absurd_hour_counts(self):
        # A timestamp with hundreds of digits of hours overflowed the
        # int-to-float conversion and crashed the whole parse with a
        # raw OverflowError; like any other invalid timestamp it must
        # fail with ValueError so the parsers skip just that cue.
        absurd = "9" * 310 + ":00:00,000"
        with self.assertRaises(ValueError):
            parse_timestamp(absurd)
        text = (
            "1\n" + absurd + " --> " + absurd + "\nBad cue\n\n"
            "2\n00:00:06,000 --> 00:00:08,000\nGood cue\n"
        )
        cues = parse_srt(text)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Good cue")

    def test_shift_and_scale_reject_overflowing_values(self):
        # A finite offset / factor can still overflow the timings (a
        # 3.5 s cue shifted by 1e308 s, or scaled by 1e308): the inf
        # timings only crashed later in format_timestamp with a raw
        # OverflowError traceback. Fail up front instead, like the
        # other non-finite checks — while ordinary large values still
        # work.
        cue = [Cue(start=1.0, end=3.5, text="Hello world")]
        with self.assertRaises(ValueError):
            shift_cues(cue, 1e308)
        with self.assertRaises(ValueError):
            scale_cues(cue, 1e308)
        shifted = shift_cues(cue, 1e6)
        self.assertEqual(shifted[0].start, 1000001.0)
        scaled = scale_cues(cue, 2.0)
        self.assertEqual(scaled[0].end, 7.0)

    def test_parse_timestamp_rejects_unwritable_hour_counts(self):
        # 10**303 hours is finite (3.6e306 s), so it slipped past the
        # OverflowError guard for absurd hour counts, but
        # format_timestamp converts seconds to integer milliseconds
        # and overflows on it: the cue parsed fine and only crashed
        # at write time, as a raw traceback through the CLI. Like any
        # other out-of-range timestamp it must fail with ValueError
        # so the parsers skip just that cue — while a merely large
        # timestamp still parses and round-trips.
        huge = str(10**303) + ":00:01,000"
        with self.assertRaises(ValueError):
            parse_timestamp(huge)
        text = (
            "1\n" + huge + " --> " + huge + "\nBad cue\n\n"
            "2\n00:00:06,000 --> 00:00:08,000\nGood cue\n"
        )
        cues = parse_srt(text)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Good cue")
        self.assertIn("00:00:06,000 --> 00:00:08,000", write_srt(cues))
        self.assertEqual(parse_timestamp("100000:00:00,000"), 360000000.0)
        self.assertEqual(format_timestamp(360000000.0), "100000:00:00,000")

    def test_core_functions_reject_unwritable_cue_timings(self):
        # A cue built directly with a finite timing above ~1.8e305 s
        # cannot be written as a timestamp (the milliseconds
        # conversion overflows), so every transform must reject it
        # up front instead of passing it through to crash at write
        # time. A NaN timing must be named as non-finite, not
        # misreported as an overflow.
        huge = [Cue(start=1e306, end=2e306, text="Hello world")]
        with self.assertRaisesRegex(ValueError, "too large"):
            shift_cues(huge, 0.0)
        with self.assertRaisesRegex(ValueError, "too large"):
            scale_cues(huge, 1.0)
        with self.assertRaisesRegex(ValueError, "too large"):
            split_cues(huge)
        with self.assertRaisesRegex(ValueError, "too large"):
            clean_cues(huge)
        nan_cue = [Cue(start=float("nan"), end=2.0, text="Hello world")]
        with self.assertRaisesRegex(ValueError, "finite"):
            shift_cues(nan_cue, 1.0)
        with self.assertRaisesRegex(ValueError, "finite"):
            split_cues(nan_cue)
        # A huge min_duration can push a repaired end past the
        # writable range even when the cue itself was fine.
        with self.assertRaisesRegex(ValueError, "min_duration"):
            clean_cues([Cue(start=0.0, end=0.0, text="hi")], min_duration=1e308)
        repaired = clean_cues([Cue(start=0.0, end=0.0, text="hi")], min_duration=3600.0)
        self.assertEqual(repaired[0].end, 3600.0)

    def test_validate_flags_negative_timings(self):
        # A cue entirely before 0 has a positive duration (-5s to
        # -1s is 4s), so it passed every check and only surfaced at
        # write time as a manufactured zero-length cue. SRT/VTT
        # cannot represent a negative time: report it as its own
        # error, like the non-finite and unwritable cases.
        for cue in (
            Cue(start=-5.0, end=-1.0, text="Hello"),
            Cue(start=-2.0, end=3.0, text="Hello"),
        ):
            issues = validate_cues([cue])
            self.assertEqual(
                [(i["level"], i["kind"]) for i in issues],
                [("error", "negative_timing")],
            )

    def test_clean_repairs_negative_timings(self):
        # clean passed a negative timing through untouched, so its
        # own output was a manufactured zero-length cue at write
        # time that validate then flagged as negative_timing — clean
        # producing a broken cue is the opposite of its job. A cue
        # entirely before 0 is dropped and one straddling 0 is
        # clamped to start at 0, like shift_cues already does; the
        # cleaned output must validate clean of timing errors.
        cleaned = clean_cues(
            [
                Cue(start=-5.0, end=-1.0, text="Before zero"),
                Cue(start=-2.0, end=3.0, text="Straddling"),
                Cue(start=4.0, end=6.0, text="Normal"),
            ]
        )
        self.assertEqual(
            [(c.start, c.end, c.text) for c in cleaned],
            [(0.0, 3.0, "Straddling"), (4.0, 6.0, "Normal")],
        )
        self.assertNotIn(
            "negative_timing", {i["kind"] for i in validate_cues(cleaned)}
        )
        self.assertIn("00:00:00,000 --> 00:00:03,000", write_srt(cleaned))

    def test_scale_and_split_reject_negative_timings(self):
        # A negative timing cannot be written out (the formatter
        # clamps it to a manufactured zero-length cue): scaling kept
        # it negative and splitting manufactured negative pieces,
        # so both transforms passed a broken cue through to crash
        # or clamp at write time. Reject it up front, like the
        # non-finite case — while shift, the transform that
        # legitimately moves cues across 0, still accepts and
        # repairs such a cue.
        neg = [Cue(start=-5.0, end=-1.0, text="Hello world")]
        straddle = [Cue(start=-2.0, end=3.0, text="Hello world")]
        for cues in (neg, straddle):
            with self.assertRaisesRegex(ValueError, "negative"):
                scale_cues(cues, 2.0)
            with self.assertRaisesRegex(ValueError, "negative"):
                split_cues(cues, max_chars=0, max_duration=5.0)
        shifted = shift_cues(neg, 10.0)
        self.assertEqual((shifted[0].start, shifted[0].end), (5.0, 9.0))

    def test_validate_flags_unwritable_timings(self):
        # Finite but above ~1.8e305 s: the cue still cannot be
        # written out, so validate reports it as an error of its own
        # instead of a too_long warning with a 300-digit duration.
        issues = validate_cues([Cue(start=1e306, end=2e306, text="Hello")])
        self.assertEqual(
            [(i["level"], i["kind"]) for i in issues],
            [("error", "unwritable_timing")],
        )

    def test_parse_timestamp_rejects_out_of_range_fields(self):
        self.assertEqual(parse_timestamp("00:59:59,999"), 3599.999)
        for bad in ("00:60:00,000", "00:75:00,000", "00:00:60,000", "00:00:90,500"):
            with self.assertRaises(ValueError):
                parse_timestamp(bad)

    def test_parse_timestamp_accepts_three_digit_hours(self):
        # format_timestamp already writes 100+ hours for very long videos,
        # but the parser only accepted 1-2 digit hours, so such a cue was
        # silently dropped on re-parse instead of round-tripping.
        self.assertEqual(parse_timestamp("100:00:00,000"), 360000.0)
        cues = parse_srt("1\n100:00:00,000 --> 100:00:02,500\nLong stream\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].start, 360000.0)
        self.assertEqual(cues[0].end, 360002.5)
        self.assertEqual(
            parse_srt(write_srt(cues))[0].start, cues[0].start
        )

    def test_parse_timestamp_accepts_total_minutes_without_hours(self):
        # A naive exporter formats a long video's timestamps as total
        # minutes with no hours field ("75:30.000", "100:00.000");
        # the exact-two-digit minutes pattern and the unconditional
        # minutes < 60 check dropped every such cue instead of
        # parsing it, even though the reading is unambiguous. With
        # an hours field present, minutes >= 60 stays invalid.
        self.assertEqual(parse_timestamp("75:30.000"), 4530.0)
        self.assertEqual(parse_timestamp("100:00.000"), 6000.0)
        self.assertEqual(parse_timestamp("59:59.999"), 3599.999)
        for bad in ("1:75:00.000", "00:100:00,000"):
            with self.assertRaises(ValueError):
                parse_timestamp(bad)
        vtt = parse_vtt(
            "WEBVTT\n\n"
            "75:30.000 --> 75:32.500\nLate cue\n\n"
            "100:00.000 --> 100:02.000\nLater cue\n"
        )
        self.assertEqual(len(vtt), 2)
        self.assertEqual((vtt[0].start, vtt[0].end), (4530.0, 4532.5))
        self.assertEqual((vtt[1].start, vtt[1].end), (6000.0, 6002.0))
        # Writing normalizes to the hours form, which re-parses to
        # the same timings.
        reparsed = parse_vtt(write_vtt(vtt))
        self.assertEqual(
            [(c.start, c.end) for c in reparsed],
            [(4530.0, 4532.5), (6000.0, 6002.0)],
        )

    def test_parse_timestamp_accepts_fractionless_and_unpadded_timestamps(self):
        # An exporter built on str(timedelta) writes whole-second
        # timestamps with no millisecond fraction ("0:01:05"), and a
        # naive f-string exporter writes unpadded fields ("1:2:3,4");
        # requiring a fraction and two-digit fields dropped every
        # such cue instead of parsing it, even though both readings
        # are unambiguous. Out-of-range values stay invalid.
        self.assertEqual(parse_timestamp("00:00:01"), 1.0)
        self.assertEqual(parse_timestamp("0:01:05"), 65.0)
        self.assertEqual(parse_timestamp("01:05"), 65.0)
        self.assertEqual(parse_timestamp("1:2:3,4"), 3723.4)
        self.assertEqual(parse_timestamp("75:30"), 4530.0)
        for bad in ("00:00:60", "00:60:00", "1:2:60,0"):
            with self.assertRaises(ValueError):
                parse_timestamp(bad)
        cues = parse_srt("1\n0:01:05 --> 0:01:08\nHello timedelta\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual((cues[0].start, cues[0].end), (65.0, 68.0))
        vtt = parse_vtt("WEBVTT\n\n00:00:01 --> 00:00:03\nHello whole seconds\n")
        self.assertEqual(len(vtt), 1)
        self.assertEqual((vtt[0].start, vtt[0].end), (1.0, 3.0))
        # Writing normalizes to the padded fraction form, which
        # re-parses to the same timings.
        self.assertIn("00:01:05,000 --> 00:01:08,000", write_srt(cues))
        reparsed = parse_srt(write_srt(cues))
        self.assertEqual(
            [(c.start, c.end) for c in reparsed], [(65.0, 68.0)]
        )
        # An unpadded karaoke timestamp tag is markup, not text;
        # a fractionless "<12:30>" stays literal (covered above).
        self.assertEqual(clean_text("sing <1:2:3,4>along"), "sing along")

    def test_parse_timestamp_accepts_short_millisecond_fractions(self):
        # Some exporters write 1-2 digit fractions (",5" = 500 ms);
        # such cues used to be silently dropped instead of parsed.
        self.assertEqual(parse_timestamp("00:00:01,5"), 1.5)
        self.assertEqual(parse_timestamp("00:00:01,25"), 1.25)
        self.assertEqual(parse_timestamp("00:00:01.250"), 1.25)
        cues = parse_srt("1\n00:00:01,00 --> 00:00:03,5\nHello\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].start, 1.0)
        self.assertEqual(cues[0].end, 3.5)
        vtt = parse_vtt("WEBVTT\n\n00:00:01.00 --> 00:00:03.5\nHello\n")
        self.assertEqual(len(vtt), 1)
        self.assertEqual(vtt[0].end, 3.5)

    def test_parse_timestamp_accepts_long_millisecond_fractions(self):
        # Some exporters write microsecond precision (4+ digit fractions);
        # such cues used to be silently dropped instead of parsed.
        self.assertEqual(parse_timestamp("00:00:01,1234"), 1.123)
        self.assertEqual(parse_timestamp("00:00:01.123456"), 1.123)
        self.assertEqual(parse_timestamp("00:00:01.123500"), 1.124)
        cues = parse_srt("1\n00:00:01,123456 --> 00:00:03,500000\nHello\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].start, 1.123)
        self.assertEqual(cues[0].end, 3.5)
        vtt = parse_vtt("WEBVTT\n\n00:00:01.123456 --> 00:00:02.500000\nHello\n")
        self.assertEqual(len(vtt), 1)
        self.assertEqual(vtt[0].start, 1.123)
        self.assertEqual(vtt[0].end, 2.5)

    def test_parse_srt_skips_cue_with_out_of_range_timestamp(self):
        text = (
            "1\n00:75:00,000 --> 00:00:05,000\nBad cue\n\n"
            "2\n00:00:06,000 --> 00:00:08,000\nGood cue\n"
        )
        cues = parse_srt(text)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Good cue")

    def test_parse_accepts_timing_arrow_without_spaces(self):
        # Some exporters write the timing arrow with no spaces around
        # it ("00:00:01,000-->00:00:03,500"); the timing regex used to
        # require whitespace on both sides, so every cue in such a
        # file was silently dropped instead of parsed. One-sided
        # spacing fails the same way, in SRT and in WebVTT alike.
        cases = [
            (
                "1\n00:00:01,000-->00:00:03,500\nHello no spaces\n",
                parse_srt,
            ),
            (
                "1\n00:00:01,000 -->00:00:03,500\nHello one side\n",
                parse_srt,
            ),
            (
                "1\n00:00:01,000--> 00:00:03,500\nHello other side\n",
                parse_srt,
            ),
            (
                "WEBVTT\n\n00:00:01.000-->00:00:03.500\nHello VTT\n",
                parse_vtt,
            ),
        ]
        for text, parser in cases:
            cues = parser(text)
            self.assertEqual(len(cues), 1)
            self.assertEqual(cues[0].start, 1.0)
            self.assertEqual(cues[0].end, 3.5)

    def test_parse_vtt_accepts_short_mm_ss_timestamps(self):
        # WebVTT allows MM:SS.mmm for cues under one hour; such cues used
        # to be silently dropped because the timing regex required hours.
        cues = parse_vtt("WEBVTT\n\n00:01.000 --> 00:03.500\nHello short\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].start, 1.0)
        self.assertEqual(cues[0].end, 3.5)
        self.assertEqual(cues[0].text, "Hello short")
        self.assertEqual(parse_timestamp("01:02.500"), 62.5)
        # Short-form cues still round-trip through the (HH:MM:SS) writer.
        reparsed = parse_vtt(write_vtt(cues))
        self.assertEqual(reparsed[0].start, 1.0)
        self.assertEqual(reparsed[0].end, 3.5)

    def test_parse_vtt_keeps_cue_with_note_prefixed_identifier(self):
        # Only "NOTE" + space/tab is a WebVTT comment block; a cue
        # identifier that merely starts with NOTE must still parse,
        # while a real NOTE block is still skipped.
        cues = parse_vtt("WEBVTT\n\nNOTEBOOK\n00:00:01.000 --> 00:00:03.000\nHello\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Hello")
        commented = parse_vtt(
            "WEBVTT\n\nNOTE this is a comment\n\n00:00:01.000 --> 00:00:03.000\nHi\n"
        )
        self.assertEqual(len(commented), 1)
        self.assertEqual(commented[0].text, "Hi")

    def test_parse_srt_recovers_cues_missing_blank_separator(self):
        # A file missing the blank line between cues used to merge
        # them: the second cue's index and timing lines became literal
        # dialogue of the first cue ("2\n00:00:04,000 --> ..." shown
        # on screen) and its timing was lost. Every timing line now
        # starts a new cue, with the digit line before it read as
        # that cue's index; multi-line dialogue and a trailing
        # digit-only dialogue line survive, and a later cue with a
        # bad timestamp is skipped without taking the good one down.
        cues = parse_srt(
            "1\n00:00:01,000 --> 00:00:03,000\nFirst line\nstill first\n"
            "2\n00:00:04,000 --> 00:00:06,000\nSecond\n"
        )
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].text, "First line\nstill first")
        self.assertEqual(cues[0].index, 1)
        self.assertEqual((cues[1].start, cues[1].end), (4.0, 6.0))
        self.assertEqual(cues[1].text, "Second")
        self.assertEqual(cues[1].index, 2)
        no_index = parse_srt(
            "00:00:01,000 --> 00:00:03,000\nFirst\n"
            "00:00:04,000 --> 00:00:06,000\nSecond\n"
        )
        self.assertEqual([c.text for c in no_index], ["First", "Second"])
        digit_dialogue = parse_srt("1\n00:00:01,000 --> 00:00:03,000\n42\n")
        self.assertEqual(digit_dialogue[0].text, "42")
        bad_second = parse_srt(
            "1\n00:00:01,000 --> 00:00:03,000\nFirst\n"
            "2\n00:75:00,000 --> 00:00:06,000\nBad\n"
        )
        self.assertEqual(len(bad_second), 1)
        self.assertEqual(bad_second[0].text, "First")

    def test_parse_srt_tolerates_non_decimal_digit_lines(self):
        # Index lines were detected with str.isdigit, which also
        # accepts characters int() rejects (superscript digits such
        # as "²"): such a line — as an index, or as dialogue right
        # before the next cue in a file missing the blank-line
        # separator — crashed the whole parse with a raw ValueError.
        # An index line with thousands of digits crashed it too
        # (int()'s 4300-digit conversion limit). Neither may take the
        # parse down: a superscript line is dialogue, a huge digit
        # line is an index with an unusable value, and ordinary
        # non-ASCII decimal digits still parse as an index.
        cues = parse_srt("²\n00:00:01,000 --> 00:00:02,000\nHello\n")
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Hello")
        self.assertIsNone(cues[0].index)
        dialogue = parse_srt(
            "1\n00:00:01,000 --> 00:00:02,000\n²\n"
            "00:00:03,000 --> 00:00:04,000\nWorld\n"
        )
        self.assertEqual([c.text for c in dialogue], ["²", "World"])
        huge = parse_srt(
            "1\n00:00:01,000 --> 00:00:02,000\nFirst\n"
            + "9" * 5000
            + "\n00:00:03,000 --> 00:00:04,000\nSecond\n"
        )
        self.assertEqual([c.text for c in huge], ["First", "Second"])
        self.assertIsNone(huge[1].index)
        arabic = parse_srt("١٢٣\n00:00:01,000 --> 00:00:02,000\nHello\n")
        self.assertEqual(arabic[0].index, 123)

    def test_parse_timestamp_rejects_digit_limit_hour_counts(self):
        # An hour field beyond int()'s 4300-digit conversion limit
        # raised that limit's own ValueError instead of the usual
        # "Invalid timestamp" one; the parsers skipped the cue either
        # way, but direct callers got a message about a Python
        # implementation detail. Report it like any other invalid
        # timestamp.
        absurd = "9" * 5000 + ":00:00,000"
        with self.assertRaises(ValueError) as caught:
            parse_timestamp(absurd)
        self.assertIn("Invalid timestamp", str(caught.exception))
        cues = parse_srt(
            "1\n" + absurd + " --> " + absurd + "\nBad cue\n\n"
            "2\n00:00:06,000 --> 00:00:08,000\nGood cue\n"
        )
        self.assertEqual([c.text for c in cues], ["Good cue"])

    def test_parse_vtt_recovers_cues_missing_blank_separator(self):
        # Same missing-separator merge as SRT: the second cue's
        # timing line became dialogue text of the first cue. WebVTT
        # payloads may not contain "-->", so a timing-shaped line is
        # always a cue start.
        cues = parse_vtt(
            "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nFirst\n"
            "00:00:04.000 --> 00:00:06.000\nSecond\n"
        )
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].text, "First")
        self.assertEqual((cues[1].start, cues[1].end), (4.0, 6.0))
        self.assertEqual(cues[1].text, "Second")

    def test_parse_vtt_note_without_blank_line_keeps_following_cue(self):
        # A NOTE comment ends at the blank line after it, but a file
        # missing that blank line puts the next cue in the same block,
        # and skipping the block wholesale lost the cue entirely
        # (STYLE/REGION blocks already recovered the same way). A
        # timing line now ends the comment, like it ends the header;
        # a NOTE block with no timing line is still just a comment,
        # and a properly separated NOTE is unchanged.
        cues = parse_vtt(
            "WEBVTT\n\nNOTE comment\n"
            "00:00:01.000 --> 00:00:03.000\nHello\n\n"
            "00:00:04.000 --> 00:00:06.000\nWorld\n"
        )
        self.assertEqual([c.text for c in cues], ["Hello", "World"])
        self.assertEqual((cues[0].start, cues[0].end), (1.0, 3.0))
        multiline = parse_vtt(
            "WEBVTT\n\nNOTE\ncomment line\ncue-1\n"
            "00:00:01.000 --> 00:00:03.000\nHello\n"
        )
        self.assertEqual([c.text for c in multiline], ["Hello"])
        comment_only = parse_vtt(
            "WEBVTT\n\nNOTE just a comment\nmore comment\n\n"
            "00:00:01.000 --> 00:00:03.000\nHello\n"
        )
        self.assertEqual([c.text for c in comment_only], ["Hello"])

    def test_parse_tolerates_utf8_bom(self):
        # A UTF-8 BOM is not whitespace, so str.strip() left it glued
        # to the first line when a file was read as plain utf-8 (the
        # CLI decodes utf-8-sig, library callers often do not): an
        # index-less first cue's timing line no longer matched and
        # the whole cue vanished, an indexed first cue lost its
        # index, and a BOM before WEBVTT hid the header.
        cues = parse_srt("\ufeff00:00:01,000 --> 00:00:02,000\nHello\n")
        self.assertEqual([(c.start, c.end, c.text) for c in cues], [(1.0, 2.0, "Hello")])
        cues = parse_srt("\ufeff1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        self.assertEqual(cues[0].index, 1)
        cues = parse_vtt(
            "\ufeffWEBVTT\nKind: captions\n\n00:00:01.000 --> 00:00:02.000\nHello\n"
        )
        self.assertEqual([c.text for c in cues], ["Hello"])
        cues = parse_vtt("\ufeff00:00:01.000 --> 00:00:02.000\nHello\n")
        self.assertEqual([c.text for c in cues], ["Hello"])

    def test_parse_tolerates_utf8_bom_mid_file(self):
        # Concatenating two subtitle files (merging CD1/CD2 parts)
        # puts the second part's BOM mid-file when that part was
        # saved with one: its first cue vanished like a leading-BOM
        # first cue did, or, with no blank line before it, its BOM
        # index/timing line became literal dialogue of the previous
        # cue. A BOM starting any line is dropped; one inside a
        # dialogue line is left alone.
        cues = parse_srt(
            "00:00:01,000 --> 00:00:02,000\nFirst part\n\n"
            "\ufeff00:00:05,000 --> 00:00:06,000\nSecond part\n"
        )
        self.assertEqual(
            [(c.start, c.text) for c in cues],
            [(1.0, "First part"), (5.0, "Second part")],
        )
        cues = parse_srt(
            "1\n00:00:01,000 --> 00:00:02,000\nFirst part\n\n"
            "\ufeff1\n00:00:05,000 --> 00:00:06,000\nSecond part\n"
        )
        self.assertEqual([c.index for c in cues], [1, 1])
        cues = parse_srt(
            "1\n00:00:01,000 --> 00:00:02,000\nFirst part\n"
            "\ufeff1\n00:00:05,000 --> 00:00:06,000\nSecond part\n"
        )
        self.assertEqual(
            [(c.start, c.index, c.text) for c in cues],
            [(1.0, 1, "First part"), (5.0, 1, "Second part")],
        )
        cues = parse_srt(
            "00:00:01,000 --> 00:00:02,000\nFirst part\n"
            "\ufeff00:00:05,000 --> 00:00:06,000\nSecond part\n"
        )
        self.assertEqual([c.text for c in cues], ["First part", "Second part"])
        cues = parse_vtt(
            "WEBVTT\n\ufeff00:00:01.000 --> 00:00:02.000\nHello\n\n"
            "00:00:03.000 --> 00:00:04.000\nWorld\n"
        )
        self.assertEqual([c.text for c in cues], ["Hello", "World"])
        cues = parse_srt("00:00:01,000 --> 00:00:02,000\nHel\ufefflo\n")
        self.assertEqual(cues[0].text, "Hel\ufefflo")

    def test_write_drops_blank_lines_inside_cue_text(self):
        # A blank line inside cue text used to terminate the cue block
        # on re-parse, silently dropping everything after it ("line2"
        # vanished from both the SRT and the VTT round-trip).
        cue = Cue(start=1.0, end=2.0, text="line1\n\n   \nline2")
        for writer, parser in ((write_srt, parse_srt), (write_vtt, parse_vtt)):
            reparsed = parser(writer([cue]))
            self.assertEqual(len(reparsed), 1)
            self.assertEqual(reparsed[0].text, "line1\nline2")

    def test_split_rejects_max_duration_too_small_to_count_pieces(self):
        # A max_duration so tiny that the piece count overflows a float
        # (10s / 1e-308) used to crash math.ceil with a raw
        # OverflowError; like the other bad limits, split must fail
        # with a usable message instead.
        cue = Cue(start=0.0, end=10.0, text="word word word word")
        with self.assertRaises(ValueError):
            split_cues([cue], max_chars=0, max_duration=1e-308)

    def test_split_leaves_non_positive_duration_cue_untouched(self):
        # Splitting a cue with no usable time span used to manufacture
        # pieces with zero or backwards timings (e.g. 5.0 -> 4.40 ->
        # 3.80 -> 3.0 for an end < start cue); such cues are validate /
        # clean territory, not split's, so they now pass through as-is.
        long_text = " ".join(["word"] * 20)
        for start, end in ((5.0, 5.0), (5.0, 3.0)):
            cue = Cue(start=start, end=end, text=long_text)
            pieces = split_cues([cue], max_chars=42, max_duration=0)
            self.assertEqual(pieces, [cue])

    def test_split_rejects_negative_limits(self):
        # A negative limit used to silently disable its rule (a long
        # cue came out unsplit, exactly like max_chars=0 / max_duration=0),
        # so a typo such as --max-chars -42 vanished without a word.
        # 0 already means "disabled", so a negative value can only be a
        # mistake — the same nonsense-limit class the CLI, validate_cues
        # and clean_cues already reject up front. Zero stays allowed.
        cue = [Cue(start=0.0, end=10.0, text=" ".join(["word"] * 20))]
        for kwargs in (
            {"max_chars": -1, "max_duration": 0},
            {"max_chars": -42, "max_duration": 5.0},
            {"max_chars": 42, "max_duration": -5.0},
            {"max_chars": 0, "max_duration": -1.0},
        ):
            with self.assertRaises(ValueError):
                split_cues(cue, **kwargs)
        self.assertEqual(len(split_cues(cue, max_chars=0, max_duration=0)), 1)

    def test_clean_rejects_negative_min_duration(self):
        # A negative minimum used to manufacture an invalid cue: a
        # zero-duration cue came out with end before start, which
        # validate then flagged as an error — clean creating broken
        # cues is the opposite of its job. Zero is still allowed (it
        # just means "don't enforce a minimum duration").
        with self.assertRaises(ValueError):
            clean_cues([Cue(start=5.0, end=5.0, text="Hi")], min_duration=-1)
        untouched = clean_cues(
            [Cue(start=5.0, end=5.0, text="Hi")], min_duration=0
        )
        self.assertEqual(untouched[0].end, 5.0)

    def test_write_txt(self):
        # The only writer without a test: multi-line cue text joins
        # with spaces, empty cues are skipped, and an empty list
        # writes an empty file (no stray newline).
        out = write_txt(
            [
                Cue(start=1.0, end=2.0, text="Hello\nworld"),
                Cue(start=3.0, end=4.0, text="  "),
                Cue(start=5.0, end=6.0, text="Bye"),
            ]
        )
        self.assertEqual(out, "Hello world\nBye\n")
        self.assertEqual(write_txt([]), "")

    def test_write_txt_strips_markup_and_entities(self):
        # Plain text must carry the visible dialogue only: tags and
        # entities used to leak verbatim ("Hello <i>world</i> &amp;
        # friends" in the .txt output). A cue left with no visible
        # text is skipped, like clean drops it; literal text that
        # merely looks tag-like survives (clean_text's rule).
        out = write_txt(
            [
                Cue(start=1.0, end=2.0, text="Hello <i>world</i> &amp; friends"),
                Cue(start=3.0, end=4.0, text=r"{\an8}line one<br>line two"),
                Cue(start=5.0, end=6.0, text="<i></i>"),
                Cue(start=7.0, end=8.0, text="score 5 < 10 > 3"),
            ]
        )
        self.assertEqual(
            out, "Hello world & friends\nline one line two\nscore 5 < 10 > 3\n"
        )

    def test_validate_measures_visible_text_not_markup(self):
        # Reading speed and line length used to count raw markup:
        # "<i>Hi</i>" measured 9 chars and a 1s cue was flagged at
        # 9 chars/s, and a 40-char line wrapped in a font tag was
        # flagged as 58 chars. Viewers read the visible dialogue, so
        # the checks measure that — while genuinely fast or long
        # visible text is still flagged, and a cue holding only
        # markup counts as empty, like clean dropping it.
        self.assertEqual(
            validate_cues([Cue(start=0.0, end=1.0, text="<i>Hi</i>")], max_cps=5.0),
            [],
        )
        font_line = '<font color="red">' + "x" * 40 + "</font>"
        self.assertEqual(validate_cues([Cue(start=0.0, end=3.0, text=font_line)]), [])
        fast = validate_cues([Cue(start=0.0, end=1.0, text="x" * 30)])
        self.assertIn("fast_cps", {i["kind"] for i in fast})
        long_line = validate_cues([Cue(start=0.0, end=3.0, text="x" * 50)])
        self.assertIn("long_line", {i["kind"] for i in long_line})
        for markup_only in ("<i></i>", r"{\an8}", "&nbsp;"):
            issues = validate_cues([Cue(start=0.0, end=2.0, text=markup_only)])
            self.assertEqual(
                [(i["level"], i["kind"]) for i in issues], [("error", "empty")]
            )

    def test_format_timestamp_rejects_non_finite_seconds(self):
        # The core functions reject non-finite numbers up front, but a
        # Cue can still carry one (built directly, or produced by
        # arithmetic): NaN crashed the writers with a raw "cannot
        # convert float NaN to integer", inf with an OverflowError, and
        # -inf was silently clamped to 00:00:00,000. The formatters must
        # fail with a usable message instead, so every writer does too.
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                format_timestamp(bad)
            with self.assertRaises(ValueError):
                write_srt([Cue(start=bad, end=1.0, text="Hi")])
            with self.assertRaises(ValueError):
                write_vtt([Cue(start=1.0, end=bad, text="Hi")])
            with self.assertRaises(ValueError):
                write_ass([Cue(start=bad, end=1.0, text="Hi")])
        self.assertEqual(format_timestamp(1.5), "00:00:01,500")
        self.assertEqual(format_timestamp(-1.0), "00:00:00,000")

    def test_write_ass(self):
        out = write_ass(parse_srt(SAMPLE_SRT))
        self.assertIn("[Events]", out)
        self.assertIn("Dialogue: 0,0:00:01.00,0:00:03.50,Default", out)
        self.assertIn("Hello world.", out)  # tags stripped by clean_text

    def test_write_ass_escapes_braces_and_backslashes(self):
        # ASS gives {...} and \N / \n / \h special meaning, so dialogue
        # containing them was silently reinterpreted when burned:
        # "{laughs}" vanished from the picture and "C:\New" split into
        # two lines (both verified by rendering the export with ffmpeg's
        # subtitles filter). Braces are backslash-escaped, and a
        # zero-width space breaks a backslash away from N/n/h so the
        # pair no longer forms a control code; ordinary backslashes and
        # real line breaks are untouched.
        out = write_ass(
            [
                Cue(start=1.0, end=2.0, text="He said {laughs} loudly"),
                Cue(start=3.0, end=4.0, text=r"Path C:\New folder"),
                Cue(start=5.0, end=6.0, text=r"a\h b"),
                Cue(start=7.0, end=8.0, text="line1\nline2"),
                Cue(start=9.0, end=10.0, text=r"C:\Users\Bob"),
            ]
        )
        self.assertIn(r"He said \{laughs\} loudly", out)
        self.assertIn("Path C:\\\u200bNew folder", out)
        self.assertIn("a\\\u200bh b", out)
        self.assertIn(r"line1\Nline2", out)
        self.assertIn(r"C:\Users\Bob", out)


if __name__ == "__main__":
    unittest.main()
