# Changelog

All notable changes to SubForge are documented here.

## Unreleased

- **`clean` / TXT / ASS export** fix: a WebVTT voice tag's speaker
  is no longer lost outside SRT output. `clean_text` stripped
  `<v Alice>` like any inline tag, and since the TXT/ASS writers
  export cleaned text and `split` pieces are cut from it, who
  spoke vanished in every export except SRT, which already turned
  the tag into a `Speaker: ` prefix. `clean_text` now makes that
  prefix itself (dialogue already carrying it is not prefixed
  twice), so cleaned cues, plain-text transcripts, ASS dialogue
  and split pieces all keep the speaker. A voice tag wrapping no
  dialogue (`<v Alice></v>`) adds no prefix — SRT output used to
  manufacture a lone `Alice:` cue out of it, and such a cue still
  counts as empty for `validate`.
- **SRT export** fix: HTML entities in cue text are decoded
  instead of written out as literal dialogue. Entities are
  WebVTT/HTML markup (`&amp;` means `&`), but SRT has no entity
  mechanism, so a converted cue showed `Tom &amp; Jerry` verbatim
  in SRT players. Entities now decode to the characters they
  meant, while an escaped tag (`&lt;p&gt;`, also spelled with
  numeric entities) stays escaped — the decoded `<p>` is real
  markup SRT readers drop — an entity spelling out an ASS
  override does not become one, and an unknown entity stays
  literal text.
- **SRT / WebVTT export** fix: HTML block tags (`<p>`, `<br>`,
  `<div>`, ...) become real line breaks instead of being written
  out verbatim. Neither payload format has block markup, so
  readers dropped the tags and glued the paragraphs together
  (`para onepara two`); the break both formats do have is a
  newline, which is what `clean` already made of them. Escaped
  block tags (`&lt;p&gt;`) stay literal text.
- **`convert`** fix: format-specific markup is translated instead
  of emitted as dialogue. WebVTT-only tags (karaoke timestamp
  tags, `<c.highlight>`, `<lang>`, `<ruby>`/`<rt>`) written into
  an `.srt` file were shown as literal text by SRT players; they
  are now dropped keeping the dialogue, and a voice tag becomes
  a `Speaker: ` prefix so the speaker survives. In the other
  direction an ASS override block (`{\an8}`) is dropped from
  WebVTT output instead of showing as literal dialogue, while
  markup both formats share (`<i>`) and literal tag-like text
  (`<3`, `{laughs}`) pass through untouched.
- **parser** fix: a WebVTT `NOTE` comment missing the blank line
  after it no longer loses the following cue. The comment and the
  next cue landed in the same block, and skipping that block
  wholesale discarded the cue entirely (`STYLE`/`REGION` blocks
  already recovered, since nothing skips them). A timing line now
  ends the comment, like it ends the `WEBVTT` header; a `NOTE` block
  with no timing line is still just a comment.
- **parser** fix: a UTF-8 BOM mid-file no longer loses a cue.
  Concatenating two subtitle files (merging CD1/CD2 parts) puts the
  second part's BOM in the middle of the file when that part was
  saved with one, and its first cue vanished exactly like a
  leading-BOM first cue used to — or, with no blank line before it,
  its BOM index/timing line became literal dialogue of the previous
  cue. A BOM starting any line is now dropped (one inside a
  dialogue line is left alone), which also covers a BOM before the
  first WebVTT cue hiding it from the header scan.
- **parser** fix: a UTF-8 BOM at the start of SRT/WebVTT text is
  tolerated. Text read as plain utf-8 instead of utf-8-sig kept the
  BOM glued to the first line (it is not whitespace, so `strip()`
  left it): an index-less first cue's timing line no longer matched
  and the whole cue was dropped, an indexed first cue lost its
  index, and a BOM before `WEBVTT` hid the header. The BOM is now
  dropped before parsing.
- **`convert`** fix: writing WebVTT now escapes literal `&`, `<` and
  `>` in dialogue. WebVTT payloads are markup, so a bare `<` starts
  a tag: an SRT cue reading `5 < 10 > 3` converted to `.vtt` was
  read back by real WebVTT readers (ffmpeg) as `5  3`, and
  `Tom <3 Jerry & friends` lost everything from the `<` on, even
  though `clean` deliberately preserves such literal text. Stray
  characters are now written as entities (`&lt;`, `&gt;`, `&amp;` —
  which also covers a literal `-->` in dialogue, not allowed in a
  payload), while real tags (`<i>`, karaoke timestamp tags) and
  entities already in the text pass through without
  double-escaping.
- **parser** fix: a WebVTT file missing the blank line after the
  `WEBVTT` header no longer loses its first cue. The header was
  split off at the first blank line in the file, so when the first
  cue followed the header (or its metadata lines) directly, that
  whole cue was discarded along with the header whenever a later
  blank line existed; only a single-cue file survived, because
  there was no blank line to split at. A timing line now ends the
  header just as a blank line does.
- **`validate`** now flags out-of-order cues. Chronological order is
  part of the format — players and upload pipelines expect cues
  sorted by start time — but a file whose cues ran 10s, 0s, 3s
  validated as "OK, no issues" as long as nothing overlapped, even
  though `clean` would silently reorder it. Each cue that starts
  before the previous usable cue is now an `out_of_order` warning
  (so `--strict` catches it too). Equal starts are not flagged —
  simultaneous cues are legitimate and the overlap warning covers
  them — and a cue with a broken timing keeps its own error without
  becoming the comparison baseline, while an empty cue with a sound
  interval still counts, as it does for overlaps.
- **`validate`** performance fix: overlap checking no longer rescans
  every earlier cue for each cue. That pairwise scan was O(n²) and
  slowest on a clean file, where no overlap short-circuits it —
  validating 10,000 cues took ~4.6s. A Fenwick tree over the
  compressed start times now answers "latest end among earlier cues
  starting before this one ends" in O(log n) per cue (~0.07s at
  10,000 cues). The reported overlaps are unchanged: only cues
  earlier in the input count, touching cues still pass (same 1e-9
  tolerances), empty cues with a sound interval still take part, and
  cues with broken timings still stay out — a seeded equivalence
  test compares the new check against the pairwise definition on
  shuffled inputs.
- **`validate`** fix: an empty cue no longer hides its other
  problems. Validation stopped at the "empty" error, so a blank cue
  that also had a negative, non-finite, unwritable or non-positive
  timing reported only the missing text — the timing error surfaced
  only after fixing the text and re-running. The timing checks now
  run for empty cues too, so both errors are reported in one pass,
  and an empty cue with a sound interval takes part in overlap
  checks (a blank cue spanning 0–5s used to hide its collision with
  the dialogue cue at 1–2s). The dialogue-based warnings (duration,
  line length, reading speed) still stay off for empty cues.
- **CLI** fix: a GBK-encoded `.ass`/`.ssa` input now reports "ASS/SSA
  input is not supported yet" instead of "not valid UTF-8, convert it
  first". The unsupported-format guard ran after decoding, so the
  encoding error sent the user to convert a file that was only going
  to be rejected for its format anyway — a dead end. The guard now
  runs after the file is read (a missing `.ass` still reports "not
  found", not "not supported") but before it is decoded, since the
  format is unsupported whatever its encoding.
- **`split`** improvement: pieces now prefer sentence boundaries.
  The cut used to land at the word boundary (or, for CJK text, the
  character position) nearest the even-split size, so pieces
  routinely broke mid-sentence ("第一句话已经说完 /
  了。第二句话接着 / ...", "This is the first sentence / here.
  Then ..."). A sentence end near the target size — at least half
  of it, at most twice it, never past the character ceiling — now
  wins over a plain word boundary, in CJK and Latin text alike;
  outside that window the old boundary logic applies unchanged, so
  a distant sentence end cannot swallow the cue into one over-long
  piece. CJK enders (。！？…) count wherever they stand, Latin
  ".!?" only at a real sentence end (a decimal like "3.5" is never
  cut after its dot), and consecutive enders/closers ("？！",
  "。”") stay with the sentence they close. The character and
  duration caps, the span tiling and the text preservation are
  unchanged: under the duration rule the capped allocation keeps
  every piece at the cap despite the uneven sentence lengths.
- **parser** fix: fractionless and unpadded timestamps now parse
  instead of silently dropping the cue. An exporter built on
  `str(timedelta)` writes whole-second timings with no millisecond
  fraction (`0:01:05 --> 0:01:08`), and a naive f-string exporter
  writes unpadded fields (`1:2:3,4`); requiring a fraction and
  two-digit minutes/seconds fields rejected every such cue even
  though both readings are unambiguous. Out-of-range values stay
  invalid (seconds of 60+, minutes of 60+ with an hours field),
  writing normalizes recovered cues to the padded `HH:MM:SS,mmm`
  form, and an unpadded WebVTT karaoke timestamp tag (`<1:2:3,4>`)
  is stripped by `clean` like any other — the fraction stays
  required inline, so literal dialogue text like `<12:30>` is
  still not eaten as markup.
- **parser** fix: total-minutes timestamps with no hours field
  (`75:30.000`, `100:00.000`) now parse instead of silently dropping
  the cue. A naive exporter that formats a long video's timestamps
  as total minutes writes exactly that past the one-hour mark, and
  the exact-two-digit minutes pattern plus the unconditional
  minutes < 60 check rejected every such cue even though the
  reading is unambiguous. With an hours field present, minutes of
  60+ are still rejected (`00:75:00,000` stays invalid), and
  writing normalizes recovered cues to the hours form.
- **`split`** fix: pieces no longer exceed `max_duration` when the
  word boundaries allow enough pieces. Piece timings are
  proportional to chunk length, so the piece count alone did not
  bound each piece: a 20s cue holding one 40-char word plus three
  short words split into a 42-char chunk and a 3-char tail, and the
  long chunk's proportional share was 18.67s at a 5s cap. Chunks
  are now refined at word boundaries until the cap is reachable
  and the timings reallocated under it (over-cap pieces clamped,
  freed time redistributed proportionally). A single dominant word
  is still never sliced into letters for the duration rule, so its
  piece may exceed the cap when no allocation can meet it; it now
  gets less than its plain proportional share instead of nearly
  the whole span.
- **`split`** fix: cue length is now measured on the visible dialogue
  (markup stripped, entities decoded), like `validate` and `info`,
  and the pieces are cut from the visible text. Split used to measure
  the raw markup, so a 40-char line wrapped in a `<font>` tag
  measured 65 chars and was split even though `validate` passes it —
  and the raw cut could slice through the tag itself
  (`<font color="red">wo` + `rd ...`), leaving pieces with half a
  tag pair. A cue that needs no split still passes through with its
  markup untouched; a cue holding only markup has no dialogue to
  split and passes through for `validate` / `clean` to report.
- **`clean` / `fps` / `split`** fix: negative cue timings are no
  longer passed through to be clamped into manufactured zero-length
  cues at write time. `clean` now repairs them — a cue entirely
  before 0 is dropped and one straddling 0 starts at 0, like
  `shift` already did — so `clean`'s own output no longer fails
  `validate` with `negative_timing`; `fps` (scale) and `split`
  reject a negative timing up front, like the non-finite case.
  `shift` still accepts such cues and repairs them by moving them.
- **`info`** fix: `average_chars_per_cue` now counts the visible
  dialogue instead of the raw markup ("<i>Hi</i>" is 2 chars, not
  9), matching `validate` and the TXT writer; a file whose cues are
  all inverted now reports `duration_seconds: 0.0` instead of a
  negative span.
- **`validate`** fix: a cue with a negative start or end time is now
  reported as a `negative_timing` error. A cue entirely before 0
  (-5s to -1s) has a positive 4s duration, so it passed every check
  and only surfaced at write time, where the timestamp formatter
  clamped it into a manufactured zero-length
  `00:00:00,000 --> 00:00:00,000` cue. SRT/VTT cannot represent a
  time before 0; `shift` already clamps or drops such cues, and
  `validate` now names the problem like the non-finite and
  unwritable timing cases.
- **TXT export / `validate`** fix: plain-text output and the
  length-based quality checks now use the visible dialogue instead
  of the raw markup. Converting to `.txt` used to leak tags and
  entities verbatim ("Hello <i>world</i> &amp; friends"), and
  `validate` counted them too ("<i>Hi</i>" measured 9 chars, so a
  1s cue was flagged at 9 chars/s; a 40-char line in a font tag
  measured 58). TXT now exports cleaned text like the ASS writer
  already did, `validate` measures line length and reading speed
  on the visible text, and a cue holding only markup counts as
  empty — the same cue `clean` drops. Genuinely fast or long
  visible text is still flagged.
- **Parsing** fix: SRT / WebVTT cues missing the blank-line separator
  are now recovered instead of merged. The one-cue-per-block parse
  turned the next cue's index and timing lines into literal dialogue
  of the previous cue (the timing line shown on screen) and lost its
  timing entirely; every line matching the timing pattern now starts
  a new cue, with the digit line before it read as that cue's index.
  Well-formed files parse exactly as before.
- **`validate`** fix: `--min-duration` greater than `--max-duration`
  is now rejected up front ("min-duration must not exceed
  max-duration"). Each limit passed its own check, but together no
  duration could satisfy both, so a 4s cue at min 5 / max 3 was
  reported as too short and too long at the same time. Equal limits
  still work (exactly that duration passes); the library function
  `validate_cues` rejects the pair the same way.
- **`transcribe`** fix: an output path with an unsupported extension
  (e.g. `out.xyz`) is now rejected before the faster-whisper import
  and model load. The format was only checked when writing the
  result, so a typo'd extension cost a full transcription run before
  failing with "Output must end in .srt, .vtt, .txt, or .ass".
- **Timestamps** fix: a finite but unwritable timing (above
  ~1.8e305 s, e.g. a timestamp with 10**303 hours) no longer parses
  fine and then crashes at write time with a raw traceback through
  the CLI. `parse_timestamp` now rejects it like any other
  out-of-range timestamp, so the parsers skip just that cue and a
  parsed cue can always be written again. The same hole is closed
  in the transforms: `shift_cues` / `scale_cues` / `split_cues` /
  `clean_cues` reject unwritable cue timings up front (a huge
  `min_duration` that pushes a repaired end past the writable range
  is rejected too), `validate` reports them as an
  `unwritable_timing` error instead of a too-long warning with a
  300-digit duration, and a NaN cue timing is now named as
  non-finite instead of being misreported as an overflow.
- **`split`** fix: a duration-driven split of CJK (no-space) text now
  works under the default `--max-chars 42`. The hard-cut fallback cut
  at the 42-char ceiling instead of the even-split size, so a 28-char
  cue lasting 11s came out unsplit and a 48-char cue lasting 30s as
  one 26s piece plus a tail. CJK characters are word-sized units, so
  the fallback now cuts at the even-split size for CJK text; a
  one-word Latin cue is still never sliced into letters.
- **CLI** fix: `extract-audio`, `burn` and `transcribe` now reject an
  unwritable output path up front ("cannot write output file ...:
  parent directory does not exist") instead of handing it to ffmpeg,
  which dumped its full startup banner and ended with a cryptic
  "Command failed with exit code 234" — and for `transcribe` the
  failure only came after the Whisper model had been loaded. Same
  wording as the subtitle commands already use for an unwritable
  output path; an output path that is an existing directory is
  rejected the same way.
- **ASS export** fix: dialogue text containing literal braces or a
  backslash before N/n/h no longer loses text when burned. In ASS,
  `{...}` is an override block and `\N` / `\n` / `\h` are control
  codes, so "{laughs}" vanished from the picture and "C:\New" split
  into two lines (both verified by rendering the export with ffmpeg's
  subtitles filter). Braces are now backslash-escaped, and a
  zero-width space breaks a backslash away from N/n/h so the pair no
  longer forms a control code; ordinary backslashes and real line
  breaks are untouched.
- **`burn`** fix: a subtitle file ffmpeg's subtitles filter cannot read
  (e.g. `.txt`, or no extension at all) is now rejected up front
  (\"burn needs a subtitle file ffmpeg can read (.srt, .vtt, .ass, or
  .ssa)\") instead of failing inside ffmpeg with its full startup banner
  and a cryptic \"Command failed with exit code 183\". Same up-front
  treatment burn already gives a missing subtitle file.
- **`validate`** now exposes `--min-duration` (default 0.3s) and
  `--max-duration` (default 7.0s): the duration thresholds were already
  tunable in the library (`validate_cues`) but stuck at their defaults
  from the CLI. Bad values get the same up-front checks as the other
  numeric limits (negative / zero / non-finite rejected with a usable
  message).
- **`split`** fix: negative `--max-chars` / `--max-duration` values are
  now rejected up front ("must not be negative") instead of silently
  behaving like "disabled" (0 disables a rule, so a negative limit can
  only be a typo) and splitting nothing while still reporting success.
  Same up-front validation `clean` and `fps` already do for their
  limits.
- **CLI** fix: `extract-audio`, `burn` and `transcribe` now report a
  missing input video/audio file up front ("input file not found: ...")
  instead of handing the bad path on: `extract-audio` and `burn` used to
  dump ffmpeg's full startup banner and end with a cryptic "Command
  failed with exit code 254", and `transcribe` only failed after the
  Whisper model had been loaded. Same wording as the subtitle commands
  already use for a mistyped input path.
- **CLI** fix: a missing `.ass`/`.ssa` input file now reports "input file
  not found" instead of "ASS/SSA input is not supported yet" — the format
  guard ran before the file was read, so a mistyped filename looked like a
  format problem. A real `.ass`/`.ssa` file still reports the format as
  unsupported, as before.
- **`info`** fix: `info --json` on a file with no cues now prints valid
  JSON (`{"cues": 0, ...}` with null start/end) instead of plain text
  ("No cues found"), which broke scripts parsing stdout as JSON. The
  plain-text output is unchanged.
- **CLI** fix: reading a file that contains no parseable subtitle cues now
  prints a warning to stderr ("no subtitle cues found in ...") instead of
  silently writing an empty output file and reporting success ("Converted
  0 cues"). The exit code and output are unchanged — a genuinely empty
  subtitle file is still valid — but feeding the wrong file or format is
  now visible instead of quiet.
- **Writing** fix: blank lines inside cue text no longer survive into
  written SRT / WebVTT files. A blank line terminates a cue block, so
  writing such a cue out and reading it back silently dropped everything
  after the blank line; writers now collapse blank lines so the file
  round-trips losslessly.
- **Parsing** fix: timestamps with 100+ hours are now accepted. The writer
  already produced them for very long videos (e.g. `100:00:00,000`), but
  the parser's hour field only allowed 1-2 digits, so such a cue was
  silently dropped on re-parse instead of round-tripping.
- **`validate`** fix: overlap detection now checks real interval overlap
  against earlier cues instead of "starts before the latest end seen so
  far", so disjoint cues listed out of chronological order (e.g. 10-12s
  followed by 0-2s) are no longer falsely reported as overlapping, while
  genuinely overlapping pairs are still caught in either order.
- **`split`** fix: the `--max-duration` rule now actually splits cues whose
  text is shorter than `--max-chars` (previously such cues were never
  split, and `--max-chars 0` disabled splitting entirely). Word-boundary
  preference now favors cuts near the target chunk size, so
  duration-driven pieces come out roughly even.
- **`info`** fix: `starts_at` and `duration_seconds` now reflect the full
  time span (min start / max end) instead of assuming the first cue is the
  earliest, so unsorted cue files report correct statistics.

## 0.2.0 — 2026-10-21

Feature batch inspired by established subtitle tools (VideoLingo /
VideoCaptioner-style sentence splitting, ffsubsync-style sync work,
Subtitle Edit-style checking, Aegisub's ASS ecosystem):

- **`validate`** — new quality checker: reports overlaps, non-positive or
  extreme durations, over-long lines and reading-speed (chars/second)
  problems, with `--strict` and `--json` modes for scripting.
- **`split`** — new command that splits over-long cues into shorter ones
  (the classic 断句 step), preferring word boundaries, with proportional
  timing; works for CJK text without spaces too.
- **`fps`** — new command to retime subtitles between frame rates
  (e.g. 25 → 23.976), the standard fix when subtitles drift against a
  differently-encoded video.
- **`convert`** can now export **ASS** (`.ass`, basic default style,
  write-only for now).
- Unit tests grew from 4 to 9, covering all new behaviour.

## 0.1.0 — 2026-10-21

- Initial public release.
- Parse and write SRT / WebVTT, export plain text.
- `convert` / `shift` / `clean` / `info` commands; pure standard-library core.
- Optional `ffmpeg` helpers (`extract-audio`, `burn`) and optional
  `faster-whisper` transcription.
- Example subtitle, bilingual README, MIT license.
