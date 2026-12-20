"""Match declarations by token sequence and measure aligned names and line widths.

N and S denote GRH and standalone resolution. Four-way matches also include
embedded resolution (E) and arithmetic (D). All source positions refer to N
unless the output column specifies another tree.
"""

import bisect
import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from random import Random
from typing import BinaryIO

from matching import SourceFile, quartets, read_catalog, write


identifier = r"[\w'!?₀-₉]+"
"""Word pattern used for both declaration names and body tokens."""

header = re.compile(
    r"(?m)^(?:@\[[^]\n]*\][ \t]+)*"
    r"(?:(?:private|protected|noncomputable|public|local|scoped|unsafe|partial|nonrec|meta|opaque)"
    r"[ \t]+)*(theorem|lemma|def|abbrev|instance|structure|inductive|class)[ \t]+("
    + identifier
    + r"(?:\."
    + identifier
    + r")*)"
)
"""Match a column-zero header and capture its declaration kind and dotted name."""

stop = re.compile(
    r"(?m)^(?:end|section|noncomputable section|set_option|attribute|open|namespace|variable|"
    r"universe|omit|include|@\[|local notation|infix|notation|macro|syntax|example)\b"
)
"""Match commands that end a block before the next recognized declaration."""

lex = re.compile(identifier + r"|[^\s]")
"""Match one word or one non-whitespace character at a time."""

isword = re.compile(identifier).fullmatch
"""Test whether a complete token matches the word pattern."""

keep = set(
    "theorem lemma def instance class structure inductive abbrev where let have in by fun if then "
    "else with do match exact rw simp rfl refine cases open private protected noncomputable apply "
    "using at calc only intro show obtain change suffices rcases generalize unfold".split()
)
"""Words whose spelling contributes to a block's matching key."""

opaque = re.compile("[wv][0-9]{6}").fullmatch
"""Recognize a D code consisting of w or v followed by six digits."""


@dataclass
class Unit:
    """A declaration block with a source position and a gap before every token."""

    file: int
    """Zero-based archive file ID."""
    line: int
    """One-based line number of the declaration header."""
    kind: str
    """Declaration keyword, such as theorem or def."""
    name: str
    """Final component of the declared name."""
    top: int
    """Zero-based token index of the final name component."""
    text: str
    """Source block with trailing whitespace removed."""
    tokens: list[str]
    """Words and punctuation in source order."""
    gaps: list[str]
    """Exact whitespace preceding each token, including line breaks."""

    def render(self, words: Iterable[str]) -> str:
        """Interleave replacement tokens with the original gaps.

        Raise ValueError if the number of replacements differs from the token count.
        """
        return "".join(gap + word for gap, word in zip(self.gaps, words, strict=True))


def mask(w: str) -> str | None:
    """Return the matching key for one token, using None for replaceable words."""
    if w.isdecimal() or w in keep or not isword(w):
        return w
    return None


def _tokenize(text: str, name_end: int) -> tuple[list[str], list[str], int | None]:
    """Return tokens, gaps and the index of the token ending at name_end, if any.

    The exclusive end of the declared name is measured from the start of text.
    """
    tokens, gaps = [], []
    previous = 0
    head = None
    for match in lex.finditer(text):
        tokens.append(match[0])
        gaps.append(text[previous : match.start()])
        previous = match.end()
        if previous == name_end:
            head = len(tokens) - 1
    return tokens, gaps, head


def parse(i: int, t: str) -> Iterator[Unit]:
    """Yield recognized declaration blocks from the decoded text t of file ID i.

    Each block ends at the next header or intervening setup command. Skip headers
    with a reserved name or a name that ends inside a token.
    """
    headers = list(header.finditer(t))
    lines = [-1] + [m.start() for m in re.finditer("\n", t)]
    for num, match in enumerate(headers):
        end = headers[num + 1].start() if num + 1 < len(headers) else len(t)
        border = stop.search(t, match.end(), end)
        raw = t[match.start() : border.start() if border else end].rstrip()
        tokens, gaps, head = _tokenize(raw, match.end(2) - match.start())
        if head is None or match[2] in {"where", "by", "private"}:
            continue
        line = bisect.bisect_left(lines, match.start())
        yield Unit(i, line, match[1], tokens[head], head, raw, tokens, gaps)


def uniques(i: int, t: str) -> dict[tuple, Unit]:
    """Index blocks of at least 32 tokens whose matching key occurs once in file i.

    Keys combine declaration kind, heading position and the masked token sequence.
    The returned dictionary follows declaration order in the decoded text t.
    """
    keys = {}
    for unit in parse(i, t):
        if len(unit.tokens) < 32:
            continue
        key = unit.kind, unit.top, tuple(map(mask, unit.tokens))
        if key in keys:
            keys[key] = None
        else:
            keys[key] = unit
    return {key: unit for key, unit in keys.items() if unit is not None}


def _read_blocks(raw: BinaryIO, catalog: dict[int, SourceFile], file_id: int) -> dict[tuple, Unit]:
    """Read one indexed file from the shared byte stream and verify its SHA-256.

    Return the file's unique blocks or raise ValueError on a digest mismatch.
    """
    source = catalog[file_id]
    raw.seek(source.offset)
    data = raw.read(source.size)
    if hashlib.sha256(data).hexdigest() != source.sha256:
        raise ValueError(f"Bad source bytes at ID {file_id}")
    return uniques(file_id, data.decode("utf-8"))


def matched_blocks(
    tmp: Path, local: Path, maps
) -> Iterator[tuple[Unit, Unit | None, Unit, Unit | None]]:
    """Yield aligned (N, E, S, D) blocks in N–S file-pair and declaration order.

    Use the offsets in local/files.tsv to read tmp/release.bin. The pair maps
    determine which files to compare. E and D are both None unless all four
    files match one another and contain the same unique block key.
    """
    catalog = read_catalog(local)
    four = {n: (e, d) for n, e, s, d in quartets(maps)}
    with (tmp / "release.bin").open("rb") as raw:
        for i, j in maps["NS"].items():
            standalone = _read_blocks(raw, catalog, j)
            embedded, december = {}, {}
            if i in four:
                e, d = four[i]
                embedded = _read_blocks(raw, catalog, e)
                december = _read_blocks(raw, catalog, d)
            for key, n in _read_blocks(raw, catalog, i).items():
                if key not in standalone:
                    continue
                if key in embedded and key in december:
                    yield n, embedded[key], standalone[key], december[key]
                else:
                    yield n, None, standalone[key], None


def _shuffle_groups(positions, spellings):
    """Group changed N–S pairs with one S spelling per N word.

    Match occurrence count, N length, initial uppercase status and whether the
    S word is shorter. Retain only groups with at least two distinct S lengths.
    """
    pool = defaultdict(list)
    for (u, y), loci in positions.items():
        if len(spellings[u]) == 1:
            pool[len(loci), len(u), u[0].isupper(), len(y) < len(u)].append((u, y))
    return [group for group in pool.values() if len({len(y) for _, y in group}) > 1]


def _width_changes(rng: Random, groups, positions) -> dict[int, int]:
    """Shuffle S lengths within each group and return signed changes by line.

    Each occurrence of a pair receives the same length. Multiple occurrences
    on one line each contribute to its change. Raise ValueError if the
    total character count changes.
    """
    changes = defaultdict(int)
    for group in groups:
        lengths = [len(y) for _, y in group]
        rng.shuffle(lengths)
        for pair, length in zip(group, lengths):
            delta = length - len(pair[1])
            if delta:
                for i in positions[pair]:
                    changes[i] += delta
    if sum(changes.values()) != 0:
        raise ValueError("The shuffle changed the total number of characters")
    return changes


def width_trials(positions, spellings, widths) -> Iterator[tuple[int, int, int, int]]:
    """Yield 500 seeded permutations of S word lengths in four-way blocks.

    Use positions to locate every changed N–S word pair and spellings to
    identify words with a single S spelling. Apply each shuffle to the widths
    measured with S tokens and N spacing. Each row contains the trial index,
    eligible pair count, affected line count and number of lines over 100.
    """
    groups = _shuffle_groups(positions, spellings)
    pairs = [pair for group in groups for pair in group]
    lines = {i for pair in pairs for i in positions[pair]}
    rng = Random(419888)
    for trial in range(500):
        changes = _width_changes(rng, groups, positions)
        over = sum(width + changes.get(i, 0) > 100 for i, width in enumerate(widths))
        yield trial, len(pairs), len(lines), over


class _Measurements:
    """Accumulate table rows and word statistics in a single pass over matched blocks."""

    def __init__(self) -> None:
        """Start independent zero-based sequences for blocks, quartets and spellings."""
        self.blocks = []
        """Numeric metadata for all N–S blocks in encounter order."""
        self.widths = []
        """Original and substituted widths by block and line offset."""
        self.heads = []
        """Heading spellings for the local output."""
        self.word_ids = {}
        """Heading and code-related spellings indexed by first occurrence."""
        self.quartet_count = 0
        """Number of four-way matches recorded so far."""
        self.four_widths = []
        """Substituted widths concatenated across four-way blocks."""
        self.positions = defaultdict(list)
        """Four-way line indices for occurrences of each changed N–S word pair."""
        self.spellings = defaultdict(set)
        """Distinct S spellings aligned with each N word in four-way blocks."""
        self.coded = Counter()
        """Counts by D code, S file and N and S word IDs where N and E agree."""
        self.translations = Counter()
        """Counts of aligned replaceable words in N, E, S, D order."""

    def _word_id(self, word: str) -> int:
        """Return the spelling's existing ID or assign the next unused ID."""
        return self.word_ids.setdefault(word, len(self.word_ids))

    def _block_row(self, number: int, quad: int, units) -> tuple[int, ...]:
        """Build a numeric block row, using -1 for missing E and D fields.

        Assign heading IDs in N, E, S, D order before indexing any code readings.
        """
        n, _, s, _ = units
        return (
            number,
            quad,
            *(u.file if u else -1 for u in units),
            *(u.line if u else -1 for u in units),
            len(n.tokens),
            int(n.gaps == s.gaps),
            *(self._word_id(u.name) if u else -1 for u in units),
            len(n.name),
            len(s.name),
        )

    def add(self, units) -> None:
        """Record a matched block and measure both token sequences using N whitespace."""
        n, e, s, _ = units
        number = len(self.blocks)
        quad = self.quartet_count if e else -1
        before = list(map(len, n.text.splitlines()))
        after = list(map(len, n.render(s.tokens).splitlines()))
        self.widths.extend(
            (number, offset, a, b) for offset, (a, b) in enumerate(zip(before, after, strict=True))
        )
        self.blocks.append(self._block_row(number, quad, units))
        self.heads.append((number, quad, n.kind, *(u.name if u else "" for u in units)))
        if e:
            self._add_quartet(units, after)

    def _add_quartet(self, units, after: list[int]) -> None:
        """Index four-way word occurrences against the concatenated substituted widths.

        Count D codes only where N and E agree. Raise ValueError if aligned fixed
        tokens differ or token counts disagree.
        """
        n, _, s, _ = units
        self.quartet_count += 1
        line = len(self.four_widths)
        self.four_widths.extend(after)
        aligned = zip(*(unit.tokens for unit in units), strict=True)
        for gap, words in zip(n.gaps, aligned, strict=True):
            line += gap.count("\n")
            n_word, e_word, s_word, d_word = words
            if mask(n_word) is not None:
                if not n_word == e_word == s_word == d_word:
                    raise ValueError("Unmasked tokens differ")
                continue
            self.translations[words] += 1
            if n_word != s_word:
                self.positions[n_word, s_word].append(line)
            self.spellings[n_word].add(s_word)
            if opaque(d_word) and n_word == e_word:
                code = self._word_id(d_word)
                self.coded[code, s.file, self._word_id(n_word), self._word_id(s_word)] += 1

    def write_tables(self, local: Path, out: Path) -> None:
        """Write numeric tables to out and spelling records to local, then run width trials."""
        write(
            out / "blocks.tsv",
            "block quartet N E S D line_N line_E line_S line_D tokens "
            "same_gaps name_N name_E name_S name_D length_N length_S",
            self.blocks,
        )
        write(out / "widths.tsv", "block offset before after", self.widths)
        write(
            out / "codes.tsv",
            "code S_file N_word S_word count",
            ((*key, count) for key, count in sorted(self.coded.items())),
        )
        write(local / "headings.tsv", "block quartet kind N E S D", self.heads)
        spellings = ((i, word) for word, i in self.word_ids.items())
        write(local / "spellings.tsv", "id spelling", spellings)
        write(
            local / "identifier_counts.tsv",
            "N E S D count",
            ((*key, count) for key, count in sorted(self.translations.items())),
        )
        print(
            f"Matched {self.quartet_count:,} four-way blocks. Running width controls.", flush=True
        )
        write(
            out / "width_trials.tsv",
            "trial pairs affected_lines over100",
            width_trials(self.positions, self.spellings, self.four_widths),
        )


def analyze_blocks(tmp: Path, local: Path, out: Path, maps) -> None:
    """Measure declarations in the files selected by the pair maps.

    Read indexed bytes from tmp using local/files.tsv. Write four numeric tables
    to out and the heading, spelling and identifier count tables to local.
    """
    measurements = _Measurements()
    for units in matched_blocks(tmp, local, maps):
        measurements.add(units)
    measurements.write_tables(local, out)
