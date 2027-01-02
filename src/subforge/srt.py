"""Core subtitle parsing and writing helpers.

The core of SubForge intentionally uses only the Python standard library.
It understands SRT and WebVTT, can write SRT / WebVTT / plain text, shift
timings, and clean common caption problems such as HTML tags and overlaps.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
import html
import math
import re
from typing import Iterable, List


_TIME_RE = re.compile(
    r"(?:(?P<h>\d+):)?(?P<m>\d+):(?P<s>\d+)(?:[,.](?P<ms>\d+))?"
)
_TIMING_RE = re.compile(
    r"(?P<start>(?:\d+:)?\d+:\d+(?:[,.]\d+)?)\s*-->\s*"
    r"(?P<end>(?:\d+:)?\d+:\d+(?:[,.]\d+)?)(?:\s+.*)?$"
)
# The minutes field is "\d+", not exactly two digits: a naive
# exporter that formats a long video's timestamps as total minutes
# writes "75:30.000" (or "100:00.000") with no hours field, and the
# exact-two-digits pattern dropped every such cue instead of parsing
# it. The reading is unambiguous — with no hours field the minutes
# are the total minute count — and parse_timestamp still rejects a
# minutes field of 60+ when an hours field is present. The seconds
# field is "\d+" for the same reason: field width carries no
# meaning, so an unpadded "1:2:3,4" from a naive f-string exporter
# reads positionally like any other timestamp, and the value checks
# still reject seconds of 60+. The millisecond fraction is optional:
# an exporter built on str(timedelta) writes "0:01:05 --> 0:01:08"
# with no fraction at all, and requiring one dropped every cue in
# such a file even though the whole-second reading is unambiguous.
# The spaces around "-->" are optional: some exporters write
# "00:00:01,000-->00:00:03,500" with no spaces at all, and the old
# "\s+-->\s+" dropped every cue in such a file instead of parsing
# it. The timestamps on both sides still pin the match, so a
# dialogue line cannot be mistaken for a timing line.
_TAG_RE = re.compile(
    r"</?[A-Za-z][^>]*>|<(?:\d+:)?\d+:\d+[,.]\d+>|\{\\[^}]+\}"
)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:br|p|div|li|ul|ol|tr|table|blockquote|h[1-6]|hr|pre|section|article)\b[^>]*>",
    re.IGNORECASE,
)
_CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u309f\u30a0-\u30ff"
    r"\uff66-\uff9f\U00020000-\U0002fa1f\U00030000-\U000323af]"
)
# CJK ideographs and Japanese kana: scripts written without spaces
# between words, where each character is a word-sized unit and a
# character cut is a usable split boundary (see _split_text_chunks).
# Halfwidth katakana (\uff66-\uff9f, still common in Japanese
# subtitles) and the CJK extension planes above U+20000 count too:
# without them a duration-driven split of such text silently did
# nothing, the same failure the fullwidth ranges already avoid.
# Hangul is left out on purpose: Korean separates words with spaces,
# so it goes through the ordinary word-boundary path.
# Only strip things that are actually tags. The old pattern also ate
# literal text that merely looked tag-like: "{laughs}" vanished from
# "He said {laughs} loudly" (a real ASS override always starts with a
# backslash, e.g. {\an8}), and "5 < 10 > 3" lost its middle because any
# "<...>" counted as a tag. An HTML tag must start with a letter (after
# an optional "/"), so bare "<3" and comparisons survive too. The
# middle alternative is a WebVTT timestamp tag ("<00:00:02.000>", used
# for karaoke highlighting): it starts with a digit, so the HTML
# alternative missed it and the tag survived cleaning as literal text,
# but its full timestamp shape still cannot match a comparison. The
# fraction stays required here, unlike on timing lines: inline, a
# fractionless "<12:30>" is literal dialogue text ("meet at <12:30>"),
# not markup, and no "-->" pins the reading the way a timing line
# does. Unpadded fields with a fraction ("<1:2:3,4>") still count.


@dataclass
class Cue:
    """One subtitle cue."""

    start: float  # seconds
    end: float  # seconds
    text: str
    index: int | None = None

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def parse_timestamp(value: str) -> float:
    """Parse HH:MM:SS,mmm, HH:MM:SS.mmm, or MM:SS.mmm into seconds.

    The short MM:SS form is valid WebVTT (a cue under one hour need not
    carry an hours field); without it such cues were silently dropped.
    Without an hours field the minutes are the total minute count, so
    a total-minutes timestamp from a naive exporter ("75:30.000",
    "100:00.000") parses as 75 or 100 minutes instead of dropping the
    cue; with an hours field present, minutes must still be under 60.
    The millisecond fraction may also have 1-2 digits (",5" means 500 ms,
    ",25" means 250 ms), as some exporters write it that way; such cues
    used to be silently dropped too. Fractions longer than 3 digits
    (microsecond precision, e.g. ".123456" from some exporters) are
    rounded to the nearest millisecond instead of rejecting the cue.
    The fraction may be missing entirely ("0:01:05", as an exporter
    built on str(timedelta) writes it), and the minutes/seconds
    fields may be unpadded ("1:2:3,4"): field width carries no
    meaning, so both read unambiguously as whole-second or positional
    timestamps instead of dropping the cue. Writing normalizes every
    recovered cue back to the padded HH:MM:SS,mmm form.
    A timestamp too large to write back out (above ~1.8e305 s, where
    the seconds-to-milliseconds conversion overflows) is rejected, so
    a parsed cue can always be written again.
    """

    match = _TIME_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Invalid timestamp: {value!r}")
    try:
        hours = int(match.group("h")) if match.group("h") is not None else 0
        minutes = int(match.group("m"))
        seconds = int(match.group("s"))
        ms_text = match.group("ms")
        if ms_text is None:
            millis = 0
        elif len(ms_text) <= 3:
            millis = int(ms_text) * 10 ** (3 - len(ms_text))
        else:
            millis = round(int(ms_text) / 10 ** (len(ms_text) - 3))
    except ValueError:
        # An hour or fraction field with more than 4300 digits trips
        # int()'s string-conversion limit: report it like any other
        # invalid timestamp instead of leaking that message.
        raise ValueError(f"Invalid timestamp: {value!r}") from None
    if seconds >= 60 or (match.group("h") is not None and minutes >= 60):
        # Without this, "00:75:00,000" would silently parse as 4500s.
        # The minutes limit only applies with an hours field present:
        # "75:30.000" has no other reading than 75 minutes, and a
        # total-minutes exporter writes exactly that for cues past
        # the one-hour mark.
        raise ValueError(f"Invalid timestamp: {value!r}")
    try:
        total = hours * 3600 + minutes * 60 + seconds + millis / 1000
    except OverflowError:
        # An absurd hour count (hundreds of digits) overflows the
        # int-to-float conversion: fail like any other invalid
        # timestamp, so the parsers skip the cue instead of the whole
        # parse dying with a raw OverflowError traceback.
        raise ValueError(f"Invalid timestamp: {value!r}") from None
    if not _is_writable_timestamp(total):
        # A merely huge hour count (10**303 hours -> 3.6e306 s) stays
        # finite, so it slipped past the OverflowError guard above,
        # but format_timestamp converts seconds to integer
        # milliseconds and overflows on it: the cue parsed fine and
        # only crashed at write time, as a raw traceback through the
        # CLI. Reject it here, like any other out-of-range timestamp,
        # so the parsers skip just that cue.
        raise ValueError(f"Invalid timestamp: {value!r}")
    return total


def _is_writable_timestamp(value: float) -> bool:
    """True when value formats as a timestamp.

    format_timestamp converts seconds to integer milliseconds, so a
    timing above ~1.8e305 s overflows there even though it is still a
    finite float; such a timing is not a usable result.
    """

    try:
        return math.isfinite(value) and math.isfinite(value * 1000)
    except (OverflowError, TypeError):
        return False


def format_timestamp(seconds: float, *, vtt: bool = False) -> str:
    """Format seconds as HH:MM:SS,mmm (SRT) or HH:MM:SS.mmm (VTT)."""

    if not math.isfinite(seconds):
        # The core functions now reject non-finite numbers up front, but
        # a Cue can still carry one (built directly, or produced by
        # arithmetic on parsed timings): NaN crashed here with a raw
        # "cannot convert float NaN to integer", inf with an
        # OverflowError, and -inf was silently clamped to 0. Fail with
        # a usable message instead, like the other non-finite checks.
        raise ValueError("seconds must be a finite number")
    if seconds < 0:
        seconds = 0.0
    try:
        total_ms = int(round(seconds * 1000))
    except OverflowError:
        # A finite but absurd timing (above ~1.8e305 s) overflows the
        # seconds-to-milliseconds conversion the same way inf does.
        raise ValueError("seconds is too large to format as a timestamp") from None
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    sep = "." if vtt else ","
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


def _normalize_text(text: str) -> str:
    """Normalize line endings and drop UTF-8 BOMs at line starts.

    A BOM survives str.strip() (it is not whitespace), so text read
    as plain utf-8 instead of utf-8-sig — the CLI decodes with
    utf-8-sig, library callers often do not — kept the BOM glued to
    the first line: an index-less first cue's timing line no longer
    matched and the whole cue was dropped, an indexed first cue lost
    its index, and a BOM before WEBVTT hid the header. The same loss
    happened mid-file when two subtitle files were concatenated
    (merging CD1/CD2 parts is routine) and the second part had been
    saved with a BOM: its first cue vanished the same way, or, with
    no blank line before it, its BOM index/timing line became
    literal dialogue of the previous cue. A BOM names the encoding,
    never dialogue, so drop it wherever it starts a line; a BOM
    inside a line is left alone.
    """

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"(?m)^\ufeff+", "", text.strip()).strip()


def _parse_blocks(text: str) -> list[list[str]]:
    text = _normalize_text(text)
    if not text:
        return []
    return [block.splitlines() for block in re.split(r"\n\s*\n", text) if block.strip()]


def _cue_index(line: str) -> int | None:
    """Parse an SRT cue-index line, or return None if it is not one.

    ``str.isdigit`` is the wrong test for an index line: it also
    accepts characters int() rejects, such as superscript digits
    ("²"), so a file holding one crashed the whole parse with a raw
    ValueError. ``isdecimal`` matches exactly the digits int()
    accepts, non-ASCII decimal digits included. An index line with
    thousands of digits is still an index line, but int() refuses it
    (the 4300-digit conversion limit); its value is unusable, so
    report None instead of crashing — writers renumber cues anyway.
    """

    text = line.strip()
    if not text.isdecimal():
        return None
    try:
        return int(text)
    except ValueError:
        return None


def parse_srt(text: str) -> list[Cue]:
    """Parse SRT content into cues.

    A block normally holds one cue, but a file missing the blank line
    between cues puts several cues in one block. Every line matching
    the timing pattern therefore starts a new cue: the old
    one-cue-per-block parse turned the next cue's index and timing
    lines into literal dialogue of the previous cue (the timing line
    shown on screen) and lost its timing entirely. In a well-formed
    file each block still yields exactly one cue.
    """

    cues: list[Cue] = []
    for lines in _parse_blocks(text):
        timing_positions = [
            i for i, line in enumerate(lines) if _TIMING_RE.match(line.strip())
        ]
        for k, pos in enumerate(timing_positions):
            match = _TIMING_RE.match(lines[pos].strip())
            index = None
            if k == 0:
                if pos > 0:
                    index = _cue_index(lines[0])
            elif lines[pos - 1].strip().isdecimal():
                # The digit line right before a later timing line is
                # that cue's index, not dialogue of the previous cue.
                index = _cue_index(lines[pos - 1])
            if k + 1 < len(timing_positions):
                nxt = timing_positions[k + 1]
                text_end = nxt - 1 if lines[nxt - 1].strip().isdecimal() else nxt
            else:
                text_end = len(lines)
            try:
                start = parse_timestamp(match.group("start"))
                end = parse_timestamp(match.group("end"))
            except ValueError:
                # Skip a cue with an out-of-range timestamp, like any
                # other malformed timing line, instead of aborting
                # the whole parse.
                continue
            cues.append(
                Cue(
                    start=start,
                    end=end,
                    text="\n".join(lines[pos + 1 : text_end]).strip(),
                    index=index,
                )
            )
    return cues


def parse_vtt(text: str) -> list[Cue]:
    """Parse WebVTT content into cues.

    NOTE blocks and cue settings are ignored; cue identifiers are accepted
    but not preserved because SRT has no equivalent field. Like the SRT
    parser, a block holding several cues (blank-line separator missing)
    yields one cue per timing line instead of merging them into one.
    """

    # Normalize first (see _normalize_text): a BOM glued to the
    # header kept "WEBVTT" from matching, so header metadata lines
    # were only skipped by accident of the block scan, and a BOM
    # before the first cue hid its timing line from the header scan
    # below, discarding that cue with the header.
    text = _normalize_text(text)
    if text.startswith("WEBVTT"):
        # Drop the header line and any header metadata lines. The
        # metadata ends at the first blank line — but a file missing
        # that blank line puts the first cue right after the header,
        # and splitting at the first blank line in the file then
        # discarded that whole first cue along with the header (the
        # single-cue case survived only because there was no blank
        # line to split at). A timing line before any blank line
        # therefore ends the header too: everything from it on is
        # cues. Lines between the header and that timing line are
        # metadata or a cue identifier, neither of which is kept.
        rest = text.split("\n")[1:]
        for i, line in enumerate(rest):
            if not line.strip():
                rest = rest[i + 1 :]
                break
            if _TIMING_RE.match(line.strip()):
                rest = rest[i:]
                break
        else:
            rest = []
        text = "\n".join(rest)

    cues: list[Cue] = []
    for lines in _parse_blocks(text):
        # Only a block whose first line is "NOTE" (optionally followed by
        # a space/tab and comment text) is a WebVTT comment; a cue
        # identifier that merely starts with NOTE, e.g. "NOTEBOOK",
        # used to be dropped along with its cue.
        if lines and (lines[0] == "NOTE" or lines[0].startswith(("NOTE ", "NOTE\t"))):
            # A comment ends at the blank line after it — but a file
            # missing that blank line puts the next cue in the same
            # block, and skipping the block wholesale lost that cue
            # entirely (STYLE/REGION blocks already recovered, since
            # nothing skips them: the timing scan below finds the cue
            # in the same block). A timing line therefore ends the
            # comment too, like it ends the header above: everything
            # before it is comment (or a cue identifier, which is not
            # kept anyway), everything from it on is cues. A NOTE
            # block with no timing line is still just a comment.
            timing_at = next(
                (
                    i
                    for i, line in enumerate(lines)
                    if _TIMING_RE.match(line.strip())
                ),
                None,
            )
            if timing_at is None:
                continue
            lines = lines[timing_at:]
        # One cue per timing line, like parse_srt: a missing blank-line
        # separator used to merge the next cue into this one's text,
        # timing line included. WebVTT payloads may not contain "-->"
        # at all, so a line matching the full timing pattern is a cue
        # start, never dialogue. A later cue's identifier line stays
        # with the previous cue's text (it cannot be told apart from a
        # payload line, and keeping it never loses dialogue).
        timing_positions = [
            i for i, line in enumerate(lines) if _TIMING_RE.match(line.strip())
        ]
        for k, pos in enumerate(timing_positions):
            match = _TIMING_RE.match(lines[pos].strip())
            text_end = (
                timing_positions[k + 1]
                if k + 1 < len(timing_positions)
                else len(lines)
            )
            try:
                start = parse_timestamp(match.group("start"))
                end = parse_timestamp(match.group("end"))
            except ValueError:
                # Skip a cue with an out-of-range timestamp, like any
                # other malformed timing line, instead of aborting
                # the whole parse.
                continue
            cues.append(
                Cue(
                    start=start,
                    end=end,
                    text="\n".join(lines[pos + 1 : text_end]).strip(),
                )
            )
    return cues


def _writable_text(text: str) -> str:
    """Drop blank lines from cue text before writing it out.

    A blank (or whitespace-only) line inside cue text terminates the cue
    block in both SRT and WebVTT, so writing such a cue out and reading
    it back silently dropped everything after the blank line. Collapsing
    blank lines keeps the written file round-tripping losslessly.
    """

    return "\n".join(line for line in text.strip().splitlines() if line.strip())


_VTT_VOICE_RE = re.compile(
    r"<v(?:\.[^>\s]+)?(?:\s+([^>]*?))?\s*>(?:[^\S\n]*\n[^\S\n]*)*",
    re.IGNORECASE,
)
# The trailing group eats line breaks right after a voice tag (the
# ones _block_breaks just made from a "<p>" opening the speech, or a
# real newline in the source): the "Speaker: " prefix that replaces
# the tag belongs on the dialogue's line, not alone on its own.
_VTT_ONLY_TAG_RE = re.compile(
    r"<(?:\d+:)?\d+:\d+[,.]\d+>"
    r"|</?(?:c|lang|ruby|rt)(?:\.[^>\s]+)?(?:\s[^>]*)?>"
    r"|</v\s*>",
    re.IGNORECASE,
)
_VOICE_SEGMENT_END_RE = re.compile(
    r"</v\s*>|<v(?:\.[^>\s]+)?(?:\s[^>]*)?>", re.IGNORECASE
)


def _speaker_prefixes(text: str) -> str:
    """Turn WebVTT voice tags into "Speaker: " prefixes.

    Shared by the SRT writer and clean_text: SRT has no voice
    field, and clean_text is what the TXT/ASS writers export and
    split pieces are cut from, so a voice tag that simply
    disappeared there lost who spoke in every export except SRT,
    which already kept the speaker this way. A voice tag wrapping
    no dialogue ("<v Alice></v>") adds no prefix: the SRT writer
    used to manufacture a lone "Alice:" cue out of it, and in
    clean_text the prefix would have turned an empty cue into a
    non-empty one that validate and clean then keep. Dialogue
    already starting with the prefix is not prefixed twice, even
    when markup wraps the name ("<i>Alice:</i> ...").
    """

    def prefix(match: re.Match) -> str:
        speaker = " ".join(html.unescape(match.group(1) or "").split())
        if not speaker:
            return ""
        rest = match.string[match.end() :]
        end = _VOICE_SEGMENT_END_RE.search(rest)
        segment = rest[: end.start()] if end else rest
        if not html.unescape(_TAG_RE.sub("", segment)).strip():
            return ""
        following = html.unescape(_TAG_RE.sub("", rest)).lstrip()
        if following.startswith(f"{speaker}:"):
            return ""
        lead = (
            " "
            if match.start() > 0 and not match.string[match.start() - 1].isspace()
            else ""
        )
        return f"{lead}{speaker}: "

    return _VTT_VOICE_RE.sub(prefix, text)


def _block_breaks(text: str) -> str:
    """Turn HTML block tags ("<br>", "<p>", "<div>", ...) into breaks.

    Neither SRT nor WebVTT has block markup, so an HTML-ish export's
    "<p>para one</p><p>para two</p>" used to be written out verbatim
    by both writers and downstream readers dropped the tags and
    glued the paragraphs together ("para onepara two", verified
    with ffmpeg) — the same gluing clean_text already avoids by
    treating block tags as line breaks. A real newline is the break
    both payload formats do have. Spaces hugging a break are HTML
    whitespace, not dialogue, so they go with it; an escaped tag
    ("&lt;p&gt;") is literal text and is untouched. Callers run
    _writable_text afterwards to collapse the blank lines a pair of
    block tags can leave behind.
    """

    if not _BLOCK_TAG_RE.search(text):
        return text
    text = _BLOCK_TAG_RE.sub("\n", text)
    return re.sub(r"[^\S\n]+\n|\n[^\S\n]+", "\n", text)


_ENTITY_RE = re.compile(r"&(?:#\d+|#[xX][0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);")
_ENTITY_TAG_AHEAD_RE = re.compile(
    r"(?:/?[A-Za-z][^>]*>|!--(?:[^-]|-(?!->))*-->|![^>]*>|\?[^>]*\?>)"
)


def _decode_srt_entities(text: str) -> str:
    """Decode HTML entities in cue text for an SRT payload.

    Entities are WebVTT/HTML markup: "&amp;" in a WebVTT cue means
    "&", but SRT has no entity mechanism, so writing the entity out
    verbatim showed "Tom &amp; Jerry" as literal dialogue in SRT
    players (ffmpeg converts the WebVTT cue to "Tom & Jerry" but
    keeps an SRT "&amp;" as-is) — the same format-specific markup
    _srt_text already translates for tags. Decoding is not quite
    unconditional, though: an escaped tag ("&lt;p&gt;") must stay
    escaped, because the decoded "<p>" is real markup SRT readers
    drop, and an entity spelling out an ASS override
    ("&#123;\\an8}") must not become one SRT players honour. The
    tag/override checks run on entity-decoded context, so a tag
    spelled with numeric entities ("&lt;&#105;&gt;") is caught too.
    An unknown entity ("&foo;") is literal text and stays.
    """

    def decoded(segment: str) -> str:
        return _ENTITY_RE.sub(lambda m: html.unescape(m.group(0)), segment)

    def replace(match: re.Match) -> str:
        entity = match.group(0)
        value = html.unescape(entity)
        if value == entity:
            return entity
        for i, char in enumerate(value):
            if char not in "<>{}\\":
                continue
            before = decoded(match.string[max(0, match.start() - 200) : match.start()])
            before += value[:i]
            after = value[i + 1 :] + decoded(match.string[match.end() : match.end() + 200])
            if char == "<" and _ENTITY_TAG_AHEAD_RE.match(after):
                return entity
            if char == ">" and re.search(
                r"<(?:/?[A-Za-z][^>]*|!--(?:[^-]|-(?!->))*|![^>]*|\?[^>]*)$",
                before,
            ):
                # The closing bracket of an escaped tag kept above
                # ("&lt;p&gt;"): decoding only this half would leave
                # the inconsistent "&lt;p>".
                return entity
            if char == "{" and re.match(r"\\[^}]*\}", after):
                return entity
            if char == "}" and re.search(r"\{\\[^}]*$", before):
                return entity
            if char == "\\" and before.endswith("{") and "}" in after:
                return entity
        return value

    return _ENTITY_RE.sub(replace, text)


def _srt_text(text: str) -> str:
    """Translate cue text for an SRT payload.

    WebVTT-only markup has no meaning in SRT, so it used to be
    written out verbatim and shown as literal dialogue downstream
    (ffmpeg reads a converted YouTube-style cue back with the
    karaoke timestamp tag and the "<c.highlight>" tag still in the
    text). Timestamp, class, language and ruby tags are dropped,
    keeping the dialogue they wrapped; a voice tag becomes the
    "Speaker: " prefix SRT has no field for, so the speaker is not
    lost with the tag, HTML block tags become the line breaks
    they meant (see _block_breaks), and HTML entities are decoded
    to the characters they meant (see _decode_srt_entities).
    Markup both formats share ("<i>", "<b>", "<font>") and literal
    text that merely looks tag-like ("<3", "<12:30>", "{laughs}")
    pass through untouched,
    as does an ASS override ("{\\an8}"), which SRT players do
    honour for position.
    """

    text = _speaker_prefixes(_block_breaks(text))
    return _decode_srt_entities(_VTT_ONLY_TAG_RE.sub("", text))


def write_srt(cues: Iterable[Cue]) -> str:
    blocks = []
    for i, cue in enumerate(cues, start=1):
        blocks.append(
            f"{i}\n{format_timestamp(cue.start)} --> {format_timestamp(cue.end)}\n{_writable_text(_srt_text(_writable_text(cue.text)))}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


_VTT_TOKEN_RE = re.compile(
    r"(&(?:#\d+|#[xX][0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]+);"
    r"|</?[A-Za-z][^>]*>|<(?:\d+:)?\d+:\d+[,.]\d+>|\{\\[^}]+\})|([&<>])"
)


def _escape_vtt_text(text: str) -> str:
    """Escape literal &, < and > in cue text for a WebVTT payload.

    WebVTT payloads are markup: a bare "<" starts a tag, so dialogue
    that merely contains angle brackets — "5 < 10 > 3", "Tom <3
    Jerry" — was written out verbatim and real WebVTT readers ate
    everything from the "<" to the next ">" (ffmpeg reads the first
    example back as "5  3"), even though clean_text deliberately
    preserves such literal text. A bare "-->" in dialogue is not
    allowed in a payload either. Escaping the stray characters as
    entities keeps them visible, while real tags ("<i>", a karaoke
    timestamp tag) and entities already in the text ("&amp;",
    "&lt;") pass through untouched instead of being double-escaped.
    An ASS override block ("{\\an8}", "{\\pos(10,20)}") is dropped
    first: WebVTT has no such markup, so it used to be written out
    verbatim and shown as literal dialogue, while a literal brace
    phrase ("{laughs}", no backslash) is dialogue and stays. HTML
    block tags become real line breaks first too (see
    _block_breaks): WebVTT has no "<p>" either, so readers dropped
    the tags and glued the paragraphs together.
    """

    text = re.sub(r"\{\\[^}]+\}", "", _block_breaks(text))
    escapes = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}
    return _VTT_TOKEN_RE.sub(
        lambda match: match.group(1) or escapes[match.group(2)], text
    )


def write_vtt(cues: Iterable[Cue]) -> str:
    blocks = ["WEBVTT"]
    for cue in cues:
        # _writable_text runs after escaping, not before: dropping an
        # ASS override that sat on its own line ("a\n{\\an8}\nb") or
        # turning block tags into breaks can leave a blank line
        # inside the payload, and a blank line ends the cue block —
        # reading the file back silently lost everything after it.
        # Escaping never creates dialogue, so collapsing blank lines
        # afterwards loses nothing and keeps the round trip intact.
        blocks.append(
            f"{format_timestamp(cue.start, vtt=True)} --> {format_timestamp(cue.end, vtt=True)}\n{_writable_text(_escape_vtt_text(cue.text))}"
        )
    return "\n\n".join(blocks) + "\n"


def write_txt(cues: Iterable[Cue]) -> str:
    """Write cues as plain text, one cue per line.

    Plain text carries the visible dialogue only: markup that means
    something in SRT/WebVTT ("<i>world</i>", "{\\an8}") and HTML
    entities ("&amp;") used to leak into the .txt output verbatim,
    so converting to plain text produced text full of tags. The ASS
    writer already exports cleaned text for the same reason; a cue
    with no visible text left is skipped, like clean drops it.
    """

    lines = []
    for cue in cues:
        text = clean_text(cue.text).replace("\n", " ")
        if text:
            lines.append(text)
    return "\n".join(lines) + ("\n" if lines else "")


def shift_cues(cues: Iterable[Cue], offset_seconds: float) -> list[Cue]:
    """Return cues shifted by offset_seconds; cues ending before 0 are dropped."""

    if not math.isfinite(offset_seconds):
        # NaN/inf sailed through (every comparison is False for NaN) and
        # produced NaN timings, which only crashed later in
        # format_timestamp with a raw "cannot convert float NaN to
        # integer" — the same non-finite class the CLI already rejects
        # up front for --seconds. Fail here instead.
        raise ValueError("offset_seconds must be a finite number")
    shifted: list[Cue] = []
    for cue in cues:
        if not (math.isfinite(cue.start) and math.isfinite(cue.end)):
            # A NaN/inf cue timing (built directly; the parsers never
            # produce one) made the writable check below report a
            # misleading "overflow to infinity" for what is really a
            # non-finite input — name the actual problem, like
            # clean_cues does.
            raise ValueError("cue timings must be finite numbers")
        start = cue.start + offset_seconds
        end = cue.end + offset_seconds
        if not (math.isfinite(start) and math.isfinite(end)):
            # A finite offset can still overflow the timings (1e308 s
            # on a 3.5 s cue): the inf timings only crashed later in
            # format_timestamp with a raw OverflowError.
            raise ValueError("shifted timings overflow to infinity")
        if not (_is_writable_timestamp(start) and _is_writable_timestamp(end)):
            # Finite but above ~1.8e305 s: format_timestamp overflows
            # converting it to integer milliseconds, so the shifted
            # cue still could not be written out.
            raise ValueError("shifted timings are too large to write as timestamps")
        if end <= 0:
            continue
        shifted.append(replace(cue, start=max(0.0, start), end=end))
    return shifted


def clean_text(text: str) -> str:
    """Remove HTML/ASS tags and normalize whitespace inside one cue.

    HTML entities are decoded too: exports often write "&amp;", "&lt;"
    or "&nbsp;" where the dialogue really means "&", "<" or a space.
    Decoding happens after the tags are stripped, so an escaped tag in
    the source ("&lt;i&gt;") stays literal text instead of being
    removed as if it were markup. A "<br>" is a line break, not a tag
    to delete: removing it joined the words around it ("line
    one<br>line two" became "line oneline two"), so it is turned into
    a newline first, like the real line breaks already in the text.
    Block-level tags ("<p>", "<div>", "<li>", ...) are line breaks for
    the same reason: "<p>line one</p><p>line two</p>" from an HTML-ish
    export used to clean to the single glued line "line oneline two".
    Inline tags ("<i>", "<font>") still just disappear, but a voice
    tag becomes a "Speaker: " prefix (see _speaker_prefixes): this
    is the text the TXT/ASS writers export and split pieces are cut
    from, so dropping the tag here lost who spoke everywhere except
    SRT output, which already kept the speaker that way.
    """

    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _speaker_prefixes(text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def clean_cues(cues: Iterable[Cue], *, fix_overlaps: bool = True, min_duration: float = 0.4) -> list[Cue]:
    """Clean cue text, drop empties, optionally repair overlaps."""

    if not math.isfinite(min_duration):
        # NaN sailed past the < 0 check and poisoned a zero-duration
        # cue into a NaN end time (end = start + min_duration), the
        # same non-finite class the CLI already rejects up front.
        raise ValueError("min_duration must be a finite number")
    if min_duration < 0:
        # A negative minimum would manufacture invalid cues: a
        # zero-duration cue gets end = start + min_duration, i.e. an
        # end before its start, which validate then flags as an error.
        # clean is supposed to repair cues, not create broken ones.
        raise ValueError("min_duration must not be negative")
    cleaned: list[Cue] = []
    for cue in cues:
        text = clean_text(cue.text)
        if not text:
            continue
        if not (math.isfinite(cue.start) and math.isfinite(cue.end)):
            # A cue built directly with a NaN/inf timing (the parsers
            # never produce one) poisoned the sort and overlap repair
            # below: every NaN comparison is False, so a good cue after
            # a NaN one was moved to the NaN cue's end time, and the
            # result only crashed later in format_timestamp. Reject it
            # here instead — the same non-finite class the other core
            # functions already reject up front. (An empty cue is
            # dropped above either way, so it never reaches this.)
            raise ValueError("cue timings must be finite numbers")
        if not (_is_writable_timestamp(cue.start) and _is_writable_timestamp(cue.end)):
            # Finite is not enough: a timing above ~1.8e305 s (built
            # directly; the parsers now reject it) overflows the
            # seconds-to-milliseconds conversion in format_timestamp,
            # so the cleaned cue only crashed at write time. Reject
            # it here, like the non-finite case above.
            raise ValueError("cue timings are too large to write as timestamps")
        if cue.end < 0:
            # A cue entirely before 0 cannot be represented in
            # SRT/VTT: it used to pass through here and only surface
            # at write time, where format_timestamp clamped it into
            # a manufactured zero-length cue that validate then
            # flagged — clean producing a broken cue is the opposite
            # of its job. Drop it, like shift_cues drops cues that
            # end before 0; a cue straddling 0 (or ending exactly
            # at 0) is clamped to start at 0 below and repaired by
            # the min_duration rule, also like shift_cues.
            continue
        start = max(0.0, cue.start)
        end = cue.end
        if end <= start:
            end = start + min_duration
        cleaned.append(replace(cue, text=text, start=start, end=end))

    cleaned.sort(key=lambda c: (c.start, c.end))
    if fix_overlaps:
        for prev, cur in zip(cleaned, cleaned[1:]):
            if cur.start < prev.end:
                cur.start = prev.end
                if cur.end <= cur.start:
                    cur.end = cur.start + min_duration
    for cue in cleaned:
        if not (_is_writable_timestamp(cue.start) and _is_writable_timestamp(cue.end)):
            # A huge min_duration can push a repaired end (start +
            # min_duration, in either repair above) past the
            # formattable range even when every input cue was fine.
            raise ValueError(
                "min_duration is too large: a repaired cue end cannot be written as a timestamp"
            )
    return cleaned


def scale_cues(cues: Iterable[Cue], factor: float) -> list[Cue]:
    """Multiply every timing by factor.

    Used for frame-rate conversion: a subtitle authored for a video at
    ``from_fps`` is retimed for ``to_fps`` with ``factor = from_fps / to_fps``.
    """

    if not math.isfinite(factor):
        # NaN passed the <= 0 check (the comparison is False) and
        # produced NaN timings that only crashed later in
        # format_timestamp; inf crashed there with a raw OverflowError.
        # Same non-finite class the CLI already rejects up front.
        raise ValueError("factor must be a finite number")
    if factor <= 0:
        raise ValueError("factor must be positive")
    scaled: list[Cue] = []
    for cue in cues:
        if not (math.isfinite(cue.start) and math.isfinite(cue.end)):
            # Same non-finite-input case as shift_cues: name the
            # actual problem instead of a misleading overflow report.
            raise ValueError("cue timings must be finite numbers")
        if cue.start < 0 or cue.end < 0:
            # A negative timing cannot be written out (the formatter
            # clamps it to a manufactured zero-length cue), and a
            # positive factor keeps it negative, so scaling would
            # only pass the broken cue through. Reject it up front,
            # like the non-finite case; shift_cues is the transform
            # that legitimately moves cues across 0, and it already
            # clamps or drops them.
            raise ValueError("cue timings must not be negative")
        start = cue.start * factor
        end = cue.end * factor
        if not (math.isfinite(start) and math.isfinite(end)):
            # A finite factor can still overflow the timings (a 3.5 s
            # cue scaled by 1e308): the inf timings only crashed
            # later in format_timestamp with a raw OverflowError
            # traceback.
            raise ValueError("scaled timings overflow to infinity")
        if not (_is_writable_timestamp(start) and _is_writable_timestamp(end)):
            # Finite but above ~1.8e305 s: format_timestamp overflows
            # converting it to integer milliseconds, so the scaled
            # cue still could not be written out.
            raise ValueError("scaled timings are too large to write as timestamps")
        scaled.append(replace(cue, start=start, end=end))
    return scaled


_SENTENCE_ENDERS = "。！？…"
_SENTENCE_CLOSERS = "”’\"')）」』"


def _sentence_cut(rest: str, target: int, ceiling: int) -> int | None:
    """Length of a cut ending at sentence punctuation near target.

    A cut that ends a sentence reads far better than one that lands
    mid-sentence ("了。第二句话接着" / "here. Then ..."), so a
    sentence end near the even-split size wins over a plain word
    boundary. "Near" is bounded on both sides — at least half the
    target, at most twice it and never past the ceiling — so a
    distant sentence end cannot swallow the rest of the cue into one
    over-long piece or leave a tiny fragment; outside the window the
    caller falls back to the ordinary boundary logic. CJK enders
    (。！？…) count wherever they stand; Latin ".!?" count only at a
    real sentence end (followed by a space, a closing quote/bracket,
    or the end of the text), so a decimal ("3.5") is never cut after
    its dot. Consecutive enders and closers ("？！", "。”") stay with
    the sentence they close.
    """

    limit = min(ceiling, target * 2)
    best: int | None = None
    for i, char in enumerate(rest):
        if i + 1 > limit:
            break
        if char in _SENTENCE_ENDERS:
            end = i + 1
        elif char in ".!?":
            end = i + 1
            while end < len(rest) and rest[end] in _SENTENCE_CLOSERS:
                end += 1
            if end < len(rest) and rest[end] != " ":
                continue
        else:
            continue
        while end < len(rest) and rest[end] in _SENTENCE_ENDERS + _SENTENCE_CLOSERS:
            end += 1
        if end > limit or end >= len(rest) or end < max(1, target // 2):
            continue
        if best is None or abs(end - target) <= abs(best - target):
            best = end
    return best


def _split_text_chunks(text: str, parts: int, max_chars: int) -> list[str]:
    """Split text into about ``parts`` chunks, preferring sentence boundaries.

    A sentence end near the even-split size is the first choice (see
    ``_sentence_cut``), then a word boundary, then a character cut.
    Works for space-separated languages and for CJK text without spaces
    (falls back to character cuts when a single "word" is too long).

    ``max_chars`` caps each chunk when it is the driving limit; a value
    <= 0 disables the character rule (e.g. when the split is driven only
    by ``max_duration``) and the text is still divided into ``parts``
    roughly even chunks.
    """

    flat = " ".join(text.split())
    if parts <= 1 or not flat:
        return [flat] if flat else []
    target = max(1, len(flat) // parts)
    # Per-chunk hard ceiling: max_chars when it drives the split, otherwise
    # the target size itself (a duration-driven split of short text).
    ceiling = max_chars if max_chars > 0 else target
    chunks: list[str] = []
    rest = flat
    for _ in range(parts - 1):
        if not rest:
            break
        sentence_cut = _sentence_cut(rest, target, ceiling)
        if sentence_cut is not None:
            chunks.append(rest[:sentence_cut])
            rest = rest[sentence_cut:].lstrip()
            continue
        # Prefer a word boundary near the target size ...
        cut = rest.rfind(" ", 0, target + 1)
        if cut < target // 2 and ceiling > target:
            # ... but when max_chars drives the split, a later boundary up
            # to the ceiling is still better than a hard cut.
            cut = rest.rfind(" ", target + 1, min(len(rest), ceiling + 1))
        if cut < target // 2:  # no usable word boundary: hard cut (CJK etc.)
            if _CJK_RE.search(rest.split(" ", 1)[0]):
                # Cut at the even-split size, not the ceiling: cutting
                # at the ceiling swallowed a whole short CJK cue (28
                # chars under a 42-char ceiling) into a single piece,
                # so a duration-driven split silently did nothing, and
                # a longer CJK cue came out as one 26s piece plus a
                # tail. A CJK character is a word-sized unit, so a
                # character cut is a word boundary there.
                cut = min(target, len(rest))
                chunks.append(rest[:cut])
                rest = rest[cut:].lstrip()
            elif max_chars > 0:
                # The character cap is a hard limit, so a word longer
                # than it must be sliced at the ceiling to satisfy it.
                cut = min(max(target, ceiling), len(rest))
                chunks.append(rest[:cut])
                rest = rest[cut:].lstrip()
            else:
                # Duration-driven split (max_chars disabled): the
                # ceiling equals the target here, so the ceiling cut
                # above sliced a Latin word into letter fragments
                # ("xxxx…" at 25-char boundaries) purely to satisfy
                # the duration rule — exactly what split_cues promises
                # never to do. Take the whole first word as the chunk
                # instead; _refine_chunks_for_duration adds pieces at
                # other word boundaries, and a dominant word's piece
                # may exceed the cap, as documented.
                word_end = rest.find(" ")
                cut = word_end if word_end > 0 else len(rest)
                chunks.append(rest[:cut])
                rest = rest[cut:].lstrip()
        else:
            chunks.append(rest[:cut])
            rest = rest[cut + 1 :].lstrip()
    if rest:
        chunks.append(rest)
    # A long tail can remain if word boundaries were unfavourable; split it.
    # When max_chars is a real cap, no piece may exceed it: a
    # duration-driven split cuts near the (smaller) target size, so the
    # leftover tail can otherwise end up longer than max_chars. Split
    # such a tail into roughly even pieces at a word boundary (or a hard
    # cut for boundary-less text) so no tiny fragment is left behind.
    # With max_chars disabled, the target size is only a soft aim and the
    # old 2x tolerance is kept.
    final: list[str] = []
    for chunk in chunks:
        if max_chars > 0:
            while len(chunk) > max_chars:
                pieces = -(-len(chunk) // max_chars)
                cut = chunk.rfind(" ", 0, len(chunk) // pieces + 1)
                if cut <= 0:
                    cut = len(chunk) // pieces
                final.append(chunk[:cut])
                chunk = chunk[cut:].lstrip()
        else:
            # Duration-driven only: split an over-long tail at a word
            # boundary, never mid-word (the old hard slice at the
            # ceiling chopped a dominant Latin word into letter
            # fragments, the same violation the main loop now
            # avoids). A single-word chunk has no boundary to split
            # at and stays whole.
            while len(chunk) > ceiling * 2:
                split = _split_chunk_at_word_boundary(chunk)
                if split is None:
                    break
                final.append(split[0])
                chunk = split[1]
        final.append(chunk)
    return [c for c in final if c]


def _split_chunk_at_word_boundary(chunk: str) -> tuple[str, str] | None:
    """Split a chunk in two at the word boundary nearest its middle."""

    mid = len(chunk) // 2
    cut = chunk.rfind(" ", 0, mid + 1)
    if cut <= 0:
        cut = chunk.find(" ", mid)
    if cut <= 0:
        return None
    left, right = chunk[:cut].strip(), chunk[cut + 1 :].strip()
    if not left or not right:
        return None
    return left, right


def _refine_chunks_for_duration(
    chunks: list[str], span: float, max_duration: float
) -> list[str]:
    """Add pieces until the duration cap is reachable, if words allow.

    Piece timings are proportional to chunk length, so the piece
    count alone does not bound each piece: a 20s cue holding one
    40-char word plus three short words split into a 42-char chunk
    and a 3-char tail, and the long chunk's proportional share was
    18.67s — ``split --max-duration 5`` emitted an 18.67s piece.
    The capped allocation in ``_allocate_durations`` can keep every
    piece under the cap only when there are enough pieces
    (``len(chunks) * max_duration >= span``), so while there are
    too few, split the longest chunk that still has a word
    boundary. A chunk that is a single word is never sliced into
    letters for the duration rule, so a dominant word can leave
    the cap unreachable; the allocation then does its best.
    """

    while len(chunks) * max_duration < span - 1e-9:
        candidates = [i for i, chunk in enumerate(chunks) if " " in chunk]
        if not candidates:
            break
        worst = max(candidates, key=lambda i: len(chunks[i]))
        split = _split_chunk_at_word_boundary(chunks[worst])
        if split is None:
            break
        chunks[worst : worst + 1] = split
    return chunks


def _allocate_durations(
    lengths: list[int], span: float, max_duration: float
) -> list[float]:
    """Divide span between pieces, proportional to text length.

    When a duration cap applies and a piece's proportional share
    would exceed it (uneven chunks: five even pieces plus a longer
    tail gave the tail 6s at a 5s cap), the over-cap pieces are
    clamped to the cap and the freed time is redistributed
    proportionally among the rest, repeating until every piece is
    under the cap. That always succeeds when
    ``len(lengths) * max_duration >= span`` (see
    ``_refine_chunks_for_duration``); when even that is not enough
    pieces — a single dominant word that must not be sliced — the
    leftover time is spread proportionally, so the cap is exceeded
    as little as the allocation allows instead of one piece taking
    nearly the whole span.
    """

    total = sum(lengths) or 1
    durations = [span * n / total for n in lengths]
    if max_duration <= 0 or all(d <= max_duration + 1e-9 for d in durations):
        return durations
    clamped = [False] * len(lengths)
    remaining = span
    while True:
        open_idx = [i for i in range(len(lengths)) if not clamped[i]]
        if not open_idx:
            break
        open_total = sum(lengths[i] for i in open_idx) or 1
        over = [
            i
            for i in open_idx
            if remaining * lengths[i] / open_total > max_duration + 1e-9
        ]
        if not over:
            for i in open_idx:
                durations[i] = remaining * lengths[i] / open_total
            remaining = 0.0
            break
        for i in over:
            durations[i] = max_duration
            clamped[i] = True
            remaining -= max_duration
    if remaining > 0:
        for i in range(len(lengths)):
            durations[i] += remaining * lengths[i] / total
    return durations


def split_cues(
    cues: Iterable[Cue],
    *,
    max_chars: int = 42,
    max_duration: float = 5.0,
) -> list[Cue]:
    """Split over-long cues into shorter ones (the classic "断句" step).

    A cue is split when its text exceeds ``max_chars`` characters or its
    duration exceeds ``max_duration`` seconds (when > 0). A ``max_chars``
    of 0 disables the character rule so the duration rule works on its own.
    The original time span is divided between the pieces in proportion to
    their text length, capped so no piece exceeds ``max_duration`` when
    the word boundaries allow enough pieces (a single dominant word is
    never sliced into letters for the duration rule, so its piece may
    still exceed the cap). Length is measured on the visible dialogue (markup
    stripped, entities decoded), like ``validate``: a 40-char line wrapped
    in a ``<font>`` tag is not over-long, and the pieces are cut from the
    visible text so a cut can never slice through a tag or leave a piece
    carrying half a tag pair. A cue that needs no split passes through
    untouched, markup included. A cue with no usable time span (end <= start) is
    left untouched: splitting it would manufacture pieces with zero or
    backwards timings, which ``validate`` would then have to flag.
    A negative limit is rejected: 0 disables a rule, so a negative value
    can only be a typo, and silently disabling the rule (the old
    behaviour) hid it — the same nonsense-limit class the CLI and the
    other core functions already reject up front.
    """

    if max_chars < 0:
        raise ValueError("max_chars must not be negative (0 disables the character rule)")
    if not math.isfinite(max_duration):
        # NaN failed the > 0 check and silently disabled the duration
        # rule (a 20s cue came out unsplit) — the same non-finite class
        # the CLI already rejects up front for --max-duration.
        raise ValueError("max_duration must be a finite number")
    if max_duration < 0:
        raise ValueError("max_duration must not be negative (0 disables the duration rule)")
    result: list[Cue] = []
    for cue in cues:
        if not (math.isfinite(cue.start) and math.isfinite(cue.end)):
            # A NaN timing reads as duration 0 (max(0.0, nan) is 0.0),
            # so the cue used to pass through untouched and only
            # crash at write time; reject it up front, like
            # clean_cues does.
            raise ValueError("cue timings must be finite numbers")
        if cue.start < 0 or cue.end < 0:
            # A negative timing cannot be written out (the formatter
            # clamps it to a manufactured zero-length cue), and the
            # pieces would inherit it, so splitting only manufactures
            # more broken cues. Reject it up front, like the
            # non-finite case above.
            raise ValueError("cue timings must not be negative")
        if not (_is_writable_timestamp(cue.start) and _is_writable_timestamp(cue.end)):
            # Finite but above ~1.8e305 s: the pieces would inherit
            # timings format_timestamp cannot write.
            raise ValueError("cue timings are too large to write as timestamps")
        # Measure and cut the visible dialogue, not the raw markup,
        # like validate and info already do: "<font color=\"red\">"
        # plus 40 visible chars measured 65 raw, so a line validate
        # passes was split anyway, and the raw cut could slice
        # through the tag itself ("<font color=\"red\">wo" + "rd
        # ...") or leave a piece with half a tag pair. A cue that
        # needs no split still passes through below with its markup
        # untouched; only the pieces are visible text, which is
        # what a viewer reads and what the timing split is based on.
        visible = clean_text(cue.text)
        flat_len = len(" ".join(visible.split()))
        parts = 1
        if max_chars > 0 and flat_len > max_chars:
            parts = max(parts, -(-flat_len // max_chars))
        if max_duration > 0 and cue.duration > max_duration:
            # ceil, like the character rule above: a cue lasting exactly
            # a multiple of max_duration (e.g. 10s with a 5s limit) used
            # to be split into one piece too many (floor + 1 = 3 for
            # 10s), even though 2 pieces of exactly 5s each already
            # satisfy the limit.
            ratio = cue.duration / max_duration
            if not math.isfinite(ratio):
                # A max_duration so tiny that the piece count overflows
                # a float (e.g. 1e-308 on a 10s cue) used to crash
                # math.ceil with a raw OverflowError; fail with a usable
                # message instead, like the other bad-limit checks.
                raise ValueError("max_duration is too small to split a cue of this duration")
            parts = max(parts, math.ceil(ratio))
        if parts <= 1 or cue.duration <= 0:
            result.append(cue)
            continue
        chunks = _split_text_chunks(visible, parts, max_chars)
        if len(chunks) <= 1:
            result.append(cue)
            continue
        span = cue.end - cue.start
        if max_duration > 0:
            chunks = _refine_chunks_for_duration(chunks, span, max_duration)
        durations = _allocate_durations(
            [len(chunk) for chunk in chunks], span, max_duration
        )
        cursor = cue.start
        for i, (chunk, duration) in enumerate(zip(chunks, durations)):
            piece_end = cue.end if i == len(chunks) - 1 else cursor + duration
            result.append(Cue(start=cursor, end=piece_end, text=chunk))
            cursor = piece_end
    return result


def validate_cues(
    cues: Iterable[Cue],
    *,
    max_chars_per_line: int = 42,
    max_cps: float = 21.0,
    min_duration: float = 0.3,
    max_duration: float = 7.0,
) -> list[dict]:
    """Check cues for common quality problems; returns a list of issues.

    Each issue is a dict with ``cue`` (1-based position), ``level``
    ("error" or "warning"), ``kind`` and ``message``. A cue whose start
    or end time is not a finite number, is negative, or is too large
    to write as a timestamp, is an error: it cannot be written out as
    a usable cue. Line
    length and reading speed are measured on the visible dialogue
    (markup stripped, entities decoded), and a cue with no visible
    text is an empty-cue error. A cue can carry several issues at
    once: an empty cue with a broken timing reports both errors,
    instead of hiding the timing problem behind the empty one. A cue
    that starts before the previous usable cue is an out-of-order
    warning: subtitle files are expected in chronological order, and
    ``clean`` sorts them, so validate should say when that is needed.
    """

    if max_chars_per_line <= 0:
        # A zero or negative line limit would flag every line, and a
        # zero or negative reading-speed limit every cue — the same
        # nonsense-limit class the other commands already reject up
        # front, so fail here instead of reporting garbage issues.
        raise ValueError("max_chars_per_line must be positive")
    if not math.isfinite(max_cps):
        # NaN failed the <= 0 check and silently disabled the
        # reading-speed rule (a 100 chars/s cue was not flagged) — the
        # same non-finite class the CLI already rejects up front.
        raise ValueError("max_cps must be a finite number")
    if max_cps <= 0:
        raise ValueError("max_cps must be positive")
    if not math.isfinite(min_duration):
        raise ValueError("min_duration must be a finite number")
    if min_duration < 0:
        raise ValueError("min_duration must not be negative")
    if not math.isfinite(max_duration):
        raise ValueError("max_duration must be a finite number")
    if max_duration <= 0:
        raise ValueError("max_duration must be positive")
    if min_duration > max_duration:
        # Each limit passed its own check, but together they are
        # nonsense: a cue between the two (4s at min 5 / max 3) was
        # reported as both too_short and too_long at once, and no
        # duration could ever satisfy both rules. Reject the pair up
        # front, like the other nonsense limits above.
        raise ValueError("min_duration must not exceed max_duration")

    issues: list[dict] = []
    cues = list(cues)
    # Start time of the previous cue with a usable interval, for the
    # out-of-order check in the loop below.
    prev_start: float | None = None
    # Overlap tracking: a cue overlaps an earlier one exactly when some
    # earlier cue starts before this one ends and ends after this one
    # starts, so among earlier cues starting early enough only the
    # latest end matters. The old check rescanned every earlier cue
    # for each cue — O(n^2), and slowest on a clean file, where no
    # overlap short-circuits the scan: validating 10,000 cues took
    # ~4.6s. A Fenwick tree over the compressed start times answers
    # "latest end among earlier cues starting before X" in O(log n):
    # point updates record an earlier cue's end at its start, prefix
    # queries take the maximum end over all starts below X. Only cues
    # whose interval can really collide are ever recorded (finite,
    # non-negative, writable, positive duration — the same condition
    # the checks in the loop enforce before recording), and recording
    # happens after the query, so only cues earlier in the input
    # count, exactly as before.
    eligible_starts = sorted(
        {
            cue.start
            for cue in cues
            if math.isfinite(cue.start)
            and math.isfinite(cue.end)
            and cue.start >= 0
            and cue.end >= 0
            and _is_writable_timestamp(cue.start)
            and _is_writable_timestamp(cue.end)
            and cue.end > cue.start
        }
    )
    start_index = {start: i for i, start in enumerate(eligible_starts)}
    latest_end = [float("-inf")] * (len(eligible_starts) + 1)

    def record(cue: Cue) -> None:
        i = start_index[cue.start] + 1
        while i < len(latest_end):
            if cue.end > latest_end[i]:
                latest_end[i] = cue.end
            i += i & -i

    def latest_end_starting_before(limit: float) -> float:
        i = bisect_left(eligible_starts, limit)
        best = float("-inf")
        while i > 0:
            if latest_end[i] > best:
                best = latest_end[i]
            i -= i & -i
        return best

    for pos, cue in enumerate(cues, start=1):
        def add(level: str, kind: str, message: str) -> None:
            issues.append({"cue": pos, "level": level, "kind": kind, "message": message})

        # Measure the visible dialogue, not the raw markup: tags and
        # entities inflate every length-based check ("<i>Hi</i>" is 2
        # visible chars but counted as 9, so a 1s cue was flagged at
        # 9 chars/s), and a cue holding only markup has no dialogue
        # at all. clean_text is the project's visible-text form (the
        # ASS and TXT writers export it for the same reason).
        visible = clean_text(cue.text)
        empty = not visible
        if empty:
            # Report the empty cue but keep checking its timing: the
            # old `continue` here stopped at this one error, so an
            # empty cue that also had a negative, non-finite or
            # non-positive timing reported only "empty" — the timing
            # error surfaced only after the user fixed the text and
            # re-ran validate. The timing checks below are independent
            # of the text, so run them either way; the text-based
            # warnings are skipped for an empty cue further down.
            add("error", "empty", "cue has no text")
        if not (math.isfinite(cue.start) and math.isfinite(cue.end)):
            # A cue built directly with a NaN/inf timing (the parsers
            # never produce one) used to slip through as misleading
            # warnings: a NaN start reported "too_short" with a 0.00s
            # duration, an inf end "too_long" with an inf duration.
            # Name the real problem instead — the timing itself is not
            # a usable number and the cue cannot be written out — the
            # same non-finite class the other core functions already
            # reject up front.
            add("error", "non_finite_timing", "start or end time is not a finite number")
            continue
        if cue.start < 0 or cue.end < 0:
            # A negative timing (built directly; the parsers never
            # produce one and shift_cues clamps or drops such cues)
            # passed every check here — a -5s to -1s cue has a
            # positive 4s duration — and only surfaced at write time,
            # where format_timestamp clamps it to a manufactured
            # zero-length 00:00:00,000 --> 00:00:00,000 cue. SRT/VTT
            # cannot represent a time before 0, so name it here,
            # like the non-finite and unwritable cases.
            add("error", "negative_timing", "start or end time is negative")
            continue
        if not (_is_writable_timestamp(cue.start) and _is_writable_timestamp(cue.end)):
            # Finite but above ~1.8e305 s: format_timestamp overflows
            # converting it to integer milliseconds, so the cue still
            # cannot be written out — the same "cannot be written"
            # problem as the non-finite case above. Report it as its
            # own error instead of a too_long warning carrying a
            # 300-digit duration.
            add("error", "unwritable_timing", "start or end time is too large to write as a timestamp")
            continue
        if cue.end <= cue.start:
            add("error", "non_positive_duration", "end time is not after start time")
            continue
        # Check real interval overlap against earlier cues, not just
        # "starts before the latest end seen so far": for cues out of
        # chronological order, the old max-end check falsely flagged
        # disjoint cues (e.g. 10-12s followed by 0-2s) as overlapping.
        # The prefix query restricts to earlier cues starting before
        # this cue ends, and the latest end among them decides: if
        # even that ends before this cue starts, no earlier cue
        # overlaps it. The 1e-9 tolerances are the ones the old
        # pairwise check used, so touching cues still pass.
        if cue.start < latest_end_starting_before(cue.end - 1e-9) - 1e-9:
            add("warning", "overlap", "overlaps another cue")
        # Chronological order is part of the format, not a style
        # choice: players and upload pipelines expect cues sorted by
        # start time, and a file whose cues run 10s, 0s, 3s used to
        # validate as "OK, no issues" even though clean would
        # silently reorder it. Flag each descent against the
        # previous usable cue (the same cues that join the overlap
        # tracking below: broken timings already carry their own
        # error and must not become the baseline, an empty cue with
        # a sound interval still counts). Equal starts are not out
        # of order — simultaneous cues are legitimate and the
        # overlap warning already covers them — and the 1e-9
        # tolerance matches the overlap check.
        if prev_start is not None and cue.start < prev_start - 1e-9:
            add("warning", "out_of_order", "starts before the previous cue")
        prev_start = cue.start
        # Only cues that reach this point join the overlap tracking:
        # their interval is finite, writable and positive, so it can
        # really collide with another cue's. That now includes empty
        # cues with a sound interval — the old early `continue` kept
        # them out, so a blank cue spanning 0-5s hid its overlap with
        # the dialogue cue at 1-2s. Cues rejected above for a broken
        # timing stay out: their interval is not a usable span.
        record(cue)
        if empty:
            # The duration, line-length and reading-speed warnings
            # measure dialogue; an empty cue already carries its
            # error (plus any timing error and overlap above), so
            # they would only add noise about text that is not there.
            continue
        if cue.duration < min_duration:
            add("warning", "too_short", f"duration {cue.duration:.2f}s is below {min_duration}s")
        if cue.duration > max_duration:
            add("warning", "too_long", f"duration {cue.duration:.2f}s exceeds {max_duration}s")
        for line in visible.splitlines():
            if len(line) > max_chars_per_line:
                add("warning", "long_line", f"line has {len(line)} chars (limit {max_chars_per_line})")
                break
        chars = len(visible.replace("\n", ""))
        cps = chars / cue.duration if cue.duration > 0 else float("inf")
        if cps > max_cps:
            add("warning", "fast_cps", f"reading speed {cps:.1f} chars/s exceeds {max_cps}")
    return issues


def _format_ass_timestamp(seconds: float) -> str:
    if not math.isfinite(seconds):
        # Same non-finite hole as format_timestamp: a NaN cue timing
        # crashed here with a raw "cannot convert float NaN to integer"
        # instead of a usable message.
        raise ValueError("seconds must be a finite number")
    if seconds < 0:
        seconds = 0.0
    try:
        total_cs = int(round(seconds * 100))
    except OverflowError:
        # Same overflow as format_timestamp: a finite but absurd
        # timing overflows the seconds-to-centiseconds conversion.
        raise ValueError("seconds is too large to format as a timestamp") from None
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    secs, cs = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{cs:02d}"


_ASS_HEADER = """[Script Info]
Title: SubForge export
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,30,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _escape_ass_text(text: str) -> str:
    """Escape dialogue text so libass renders it literally.

    In ASS, ``{...}`` is an override block and ``\\N`` / ``\\n`` /
    ``\\h`` are control codes, so dialogue that merely contains them
    was silently reinterpreted when burned: "{laughs}" vanished from
    the picture and "C:\\New" split into two lines (both verified by
    rendering the exported file with ffmpeg's subtitles filter). A
    backslash before a brace makes libass print the brace, and a
    zero-width space between a backslash and N/n/h breaks the control
    code while rendering invisibly, so the backslash and the letter
    both survive. A backslash before any other character already
    renders literally and is left alone. Real line breaks are turned
    into ``\\N`` by the caller after this runs, so they are not
    affected.
    """

    text = text.replace("{", r"\{").replace("}", r"\}")
    escaped: list[str] = []
    for i, char in enumerate(text):
        if char == "\\" and i + 1 < len(text) and text[i + 1] in "NnHh":
            # \\N / \\n = newline, \\h = hard space in ASS; the
            # zero-width space keeps the pair from forming.
            escaped.append("\\\u200b")
        else:
            escaped.append(char)
    return "".join(escaped)


def write_ass(cues: Iterable[Cue]) -> str:
    """Write cues as a basic ASS/SSA file (default style, write-only export)."""

    lines = [_ASS_HEADER]
    for cue in cues:
        text = _escape_ass_text(clean_text(cue.text)).replace("\n", r"\N")
        lines.append(
            f"Dialogue: 0,{_format_ass_timestamp(cue.start)},{_format_ass_timestamp(cue.end)},Default,,0,0,0,,{text}"
        )
    return "\n".join(lines) + "\n"
