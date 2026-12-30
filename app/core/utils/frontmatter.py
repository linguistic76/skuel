"""
Frontmatter Parser - Shared YAML frontmatter extraction for Markdown files.

Provides three levels of parsing:
- load_note_yaml: Reads a note's YAML text, frontmatter or a whole YAML file: a value or a YAMLError
- split_frontmatter: Returns raw YAML text + body (for scripts that modify frontmatter text)
- parse_frontmatter: Returns parsed dict + body (the common case)

Authoring a ``---`` fence is a statement of intent, so the two failure shapes
are NOT the same: a file with no fence is a plain note and parses to empty
frontmatter, while a fence whose YAML does not parse is a broken statement and
fails with a VALIDATION Result carrying the author's line/column. Collapsing
the second into the first made a broken file indistinguishable from a
deliberate one and let callers report a misleading reason for it.

Used by ingestion parser, hierarchy parser, and ~12 scripts.
"""

import re
import reprlib
from typing import Any, NoReturn

import yaml

from core.utils.exception_types import YAML_CONSTRUCTOR_EXCEPTIONS
from core.utils.result_simplified import Errors, Result

# Matches YAML frontmatter block: --- (optional whitespace) \n content \n --- (optional whitespace)
# terminated by a newline OR end-of-file (frontmatter-only files, e.g. approval
# report files with no body, end right at the closing fence).
_FRONTMATTER_PATTERN = re.compile(r"^---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)

# The pattern captures the text AFTER the opening `---` line, so a YAML error's
# line number is one short of the line the author sees in the file.
FRONTMATTER_LINE_OFFSET = 1


class NoteValueError(yaml.MarkedYAMLError):
    """A value nobody can read, in a text that is YAML; ``problem`` names it to its author.

    Raised for the text alone, so whoever reads the same text meets it.
    """


class _NoteLoader(yaml.SafeLoader):
    """PyYAML's safe loader, with a note's refusals in its author's words.

    A note writes each value out where it is used, so what is read is no larger than
    what is written; and a value the safe loader's constructors raise their own exception
    for is refused at its line.
    """

    def fetch_alias(self) -> NoReturn:
        """Refuse a value written elsewhere (``*name``) where the scanner meets it."""
        raise yaml.MarkedYAMLError(
            problem=(
                "'*' at the start of a value stands for one written elsewhere: write the "
                "value out where it is used, or put quotes around a text that starts with '*'"
            ),
            problem_mark=self.get_mark(),
        )


#: The tags whose constructors turn text into another kind of value, and that kind.
_READ_FROM_TEXT = {
    "tag:yaml.org,2002:bool": "true or false",
    "tag:yaml.org,2002:int": "a whole number",
    "tag:yaml.org,2002:float": "a number",
    "tag:yaml.org,2002:timestamp": "a date or time",
}


def _construct_from_text(
    loader: _NoteLoader, node: yaml.Node
) -> Any:  # boundary: a YAML scalar's value
    """The safe loader's own value for ``node``, or its refusal naming the value."""
    try:
        value = yaml.SafeLoader.yaml_constructors[node.tag](loader, node)
        repr(value)  # A whole number too long to print is one no reader of the note can name.
        return value
    except YAML_CONSTRUCTOR_EXCEPTIONS as error:
        raise NoteValueError(
            problem=(
                f"{reprlib.repr(node.value)} cannot be read as {_READ_FROM_TEXT[node.tag]}: "
                "correct it, or put quotes around it to keep it as text"
            ),
            problem_mark=node.start_mark,
        ) from error


def _construct_text(loader: _NoteLoader, node: yaml.Node) -> str:
    """The safe loader's own text for ``node``, or its refusal when UTF-8 has no form for it."""
    text: str = yaml.SafeLoader.construct_yaml_str(loader, node)
    try:
        text.encode()
    except UnicodeEncodeError as error:
        raise NoteValueError(
            problem=(
                f"{reprlib.repr(text)} holds half of a character (\\uD800 to \\uDFFF): "
                "write the character itself"
            ),
            problem_mark=node.start_mark,
        ) from error
    return text


for _tag in _READ_FROM_TEXT:
    _NoteLoader.add_constructor(_tag, _construct_from_text)
_NoteLoader.add_constructor("tag:yaml.org,2002:str", _construct_text)


class _TextLoader(_NoteLoader):
    """A note's document with every value left as the text written.

    With no constructor and no implicit type, each value is built by the shape of its
    node. What a document is stays the note loader's: ``*name`` is refused, and ``<<``
    adds a map's lines to the one holding it.
    """


_TextLoader.yaml_constructors = {}
_TextLoader.yaml_implicit_resolvers = {}
_TextLoader.add_implicit_resolver("tag:yaml.org,2002:merge", re.compile("^<<$"), ["<"])


def load_note_yaml(text: str, *, as_text: bool = False) -> Any:  # boundary: a parsed YAML document
    """The value of a note's YAML: a markdown file's frontmatter, or a YAML file.

    Every reader of a note calls this, so what one note holds is that note's refusal and
    never an exception its caller did not expect. ``as_text``: every value is left as the
    text written, so a note refused for one value can still be asked what its other lines
    say.

    Raises:
        NoteValueError: the text is YAML and holds a value nobody can read (an impossible
            date).
        yaml.YAMLError: any other text it does not read: a line that is no YAML, a value
            written elsewhere and named here, nesting too deep. The ``problem`` of each
            refusal of this module's own tells the author what to write.
    """
    try:
        return yaml.load(text, Loader=_TextLoader if as_text else _NoteLoader)
    except RecursionError as error:
        raise yaml.MarkedYAMLError(
            problem="it nests too deeply to be read: write it with fewer levels"
        ) from error
    except YAML_CONSTRUCTOR_EXCEPTIONS as error:
        # The scanner's own: a character a quoted text names by a number that is none.
        raise yaml.MarkedYAMLError(problem=f"a value in it cannot be read ({error})") from error


def extract_yaml_error_location(error: yaml.YAMLError) -> tuple[int | None, int | None]:
    """
    Extract line and column numbers from a YAML error.

    Args:
        error: YAML parsing error

    Returns:
        Tuple of (line_number, column) or (None, None)
    """
    problem_mark = getattr(error, "problem_mark", None)
    if problem_mark is not None:
        mark = problem_mark
        # YAML uses 0-based indexing, convert to 1-based for display
        return (mark.line + 1, mark.column + 1)
    return (None, None)


def yaml_error_location(error: yaml.YAMLError, line_offset: int = 0) -> str:
    """Render a YAML error's position as ``" at line N, column M"``, else ``""``.

    ``line_offset`` shifts the line into the enclosing FILE's numbering: YAML
    sees only the text handed to it, so a frontmatter error's line 5 is the
    file's line 6 once the opening ``---`` fence is counted. An author who is
    sent to the wrong line has to find the fault themselves, which is most of
    the work this message exists to save.
    """
    line_num, col = extract_yaml_error_location(error)
    if line_num is None:
        return ""
    line_num += line_offset
    if col is None:
        return f" at line {line_num}"
    return f" at line {line_num}, column {col}"


def yaml_error_text(error: yaml.YAMLError, line_offset: int = 0) -> str:
    """What the author reads of a YAML error: ``"syntax error at line N, column M: why"``.

    ``line_offset`` is :func:`yaml_error_location`'s. The reason is left out where PyYAML
    gives none.
    """
    problem = getattr(error, "problem", None)
    location = yaml_error_location(error, line_offset)
    return f"syntax error{location}: {problem}" if problem else f"syntax error{location}"


def split_frontmatter(content: str) -> tuple[str | None, str]:
    """
    Split markdown content into raw YAML frontmatter text and body.

    Returns (raw_yaml_text, body). Returns (None, content) if no frontmatter found.
    Useful when you need to manipulate the raw frontmatter string.
    """
    match = _FRONTMATTER_PATTERN.match(content)
    if match:
        return match.group(1), content[match.end() :]
    return None, content


def parse_frontmatter(content: str) -> Result[tuple[dict[str, Any], str]]:
    """
    Parse markdown content into frontmatter dict and body.

    No fence → ok with ``({}, content)``: a plain note, which is a legitimate
    thing to be. A fence that does not parse, or parses to something other than
    a mapping of fields (a YAML list or a bare value) → VALIDATION failure
    carrying the author's line/column where YAML gives one, because a broken
    opt-in is not an absent one.

    What the failure displays names the place and never the value there: a caller
    logs it, and the text is private.
    """
    raw, body = split_frontmatter(content)
    if raw is None:
        return Result.ok(({}, content))

    try:
        frontmatter = load_note_yaml(raw)
    except yaml.YAMLError as e:
        location = yaml_error_location(e, line_offset=FRONTMATTER_LINE_OFFSET)
        return Result.fail(
            Errors.validation(
                f"Invalid YAML frontmatter{location}: {e}",
                field="yaml_syntax",
                user_message=f"Frontmatter has a syntax error{location}",
            )
        )

    # An empty fence is no fields; any other value that is not a mapping is refused.
    if frontmatter is None:
        frontmatter = {}
    if not isinstance(frontmatter, dict):
        return Result.fail(
            Errors.validation(
                f"Frontmatter is a YAML {type(frontmatter).__name__}, not a mapping of fields",
                field="yaml_syntax",
                user_message="Frontmatter must be 'key: value' fields, not a list or a single value",
            )
        )
    return Result.ok((frontmatter, body))


__all__ = [
    "FRONTMATTER_LINE_OFFSET",
    "NoteValueError",
    "extract_yaml_error_location",
    "load_note_yaml",
    "parse_frontmatter",
    "split_frontmatter",
    "yaml_error_location",
    "yaml_error_text",
]
