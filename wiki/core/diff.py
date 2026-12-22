import difflib
from dataclasses import dataclass


def simple_merge(txt1, txt2):
    """Merges two texts"""
    differ = difflib.Differ(charjunk=difflib.IS_CHARACTER_JUNK)
    diff = differ.compare(txt1.splitlines(1), txt2.splitlines(1))

    return "".join([_l[2:] for _l in diff])


@dataclass(frozen=True)
class DiffLine:
    """One line of a revision's diff: ``kind`` is "insert", "delete" or "equal"; the line
    numbers are ``None`` for a side the line isn't on.
    """

    before: int | None
    after: int | None
    text: str
    kind: str


def diff_lines(base_text, new_text):
    """The lines that changed between ``base_text`` and ``new_text``, each followed by
    one unchanged line for context; the other unchanged lines are left out.

    Returns:
        ``DiffLine``s, empty if nothing changed.
    """
    differ = difflib.Differ(charjunk=difflib.IS_CHARACTER_JUNK)
    lines = []
    before = after = 1
    last = "equal"
    for change in differ.compare(
        base_text.splitlines(keepends=True), new_text.splitlines(keepends=True)
    ):
        code, text = change[0], change[2:].rstrip("\r\n")
        if code == " ":
            if last != "equal":
                lines.append(DiffLine(before, after, text, "equal"))
                last = "equal"
            before += 1
            after += 1
        elif code == "+":
            lines.append(DiffLine(None, after, text, "insert"))
            after += 1
            last = "insert"
        elif code == "-":
            lines.append(DiffLine(before, None, text, "delete"))
            before += 1
            last = "delete"
        # "?" lines only point at changes within the line above: not shown.
    return lines
