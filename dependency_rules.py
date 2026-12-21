"""Bounded numeric SemVer dependency rules. Author: ZiQi_Star.

This deliberately excludes prereleases, build metadata, v prefixes and partial
numeric versions. Wildcards are explicit (1.x, 1.2.*, *). Caret, tilde and hyphen
operands require three numeric components. Invalid grammar raises ValueError.
"""
import re

_N = r"(?:0|[1-9][0-9]{0,3})"
_VERSION = re.compile(rf"{_N}\.{_N}\.{_N}\Z")
_ID = re.compile(r"[a-zA-Z0-9_.-]{1,100}\Z")
_DEVICE = re.compile(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]|CONIN\$|CONOUT\$)\Z")
_TOKEN = re.compile(r"(>=|<=|==|>|<|=|\^|~)? *([0-9xX*]+(?:\.[0-9xX*]+){0,2})")


def _version(number):
    if not isinstance(number, str) or not _VERSION.fullmatch(number):
        raise ValueError("Version must be three ASCII numbers (0..9999), without leading zeroes")
    return tuple(map(int, number.split(".")))


def _atom(op, value):
    parts = value.split(".")
    if any(p in ("x", "X", "*") for p in parts):
        if op not in ("", "=", "=="):
            raise ValueError("Wildcard accepts equality only")
        first = next(i for i, p in enumerate(parts) if p in ("x", "X", "*"))
        if any(p not in ("x", "X", "*") for p in parts[first:]):
            raise ValueError("Numeric component after wildcard")
        if any(not re.fullmatch(_N, p) for p in parts[:first]):
            raise ValueError("Invalid numeric wildcard component")
        if not first:
            return []
        lower = tuple(map(int, parts[:first])) + (0,) * (3 - first)
        upper = list(lower)
        upper[first - 1] += 1
        return [(">=", lower), ("<", tuple(upper))]
    number = _version(value)
    if op == "^":
        index = next((i for i, n in enumerate(number) if n), 2)
        upper = list(number[:index]) + [number[index] + 1] + [0] * (2 - index)
        return [(">=", number), ("<", tuple(upper))]
    if op == "~":
        return [(">=", number), ("<", (number[0], number[1] + 1, 0))]
    return [(op or "=", number)]


def _parse(text):
    if (not isinstance(text, str) or not 1 <= len(text) <= 256 or
            not text.isascii() or any(c not in "0123456789xX*.=<>^~|,- " for c in text)):
        raise ValueError("Invalid dependency version range (max 256 ASCII characters)")
    text = text.strip()
    if not text:
        raise ValueError("Empty dependency version range")
    alternatives = []
    for branch in text.split("||"):
        branch = branch.strip()
        if not branch:
            raise ValueError("Empty range alternative")
        hyphen = re.fullmatch(r"([^ ]+) +- +([^ ]+)", branch)
        if hyphen:
            low, high = map(_version, hyphen.groups())
            if low > high:
                raise ValueError("Reversed hyphen range")
            alternatives.append([(">=", low), ("<=", high)])
            continue
        comparisons = []
        pos = 0
        while pos < len(branch):
            match = _TOKEN.match(branch, pos)
            if not match:
                raise ValueError("Unsupported dependency range syntax")
            comparisons.extend(_atom(match[1] or "", match[2]))
            pos = match.end()
            if pos == len(branch):
                break
            separator = re.match(r"(?: +,? *|, *)", branch[pos:])
            if not separator:
                raise ValueError("Comparators require a space or comma")
            pos += separator.end()
            if pos == len(branch):
                raise ValueError("Trailing comparator separator")
        alternatives.append(comparisons)
    return text, alternatives


def validate_range(text):
    """Validate the supported range grammar; return its trimmed ASCII string."""
    return _parse(text)[0]


def version_satisfies(number, range_text):
    """Match a strict package version; invalid version/range raises ValueError."""
    number = _version(number)
    _, alternatives = _parse(range_text)
    def matches(op, target):
        return {"=": number == target, "==": number == target,
                ">=": number >= target, ">": number > target,
                "<=": number <= target, "<": number < target}[op]
    return any(all(matches(op, target) for op, target in group) for group in alternatives)


def validate_rules(raw, *, id_validator=None):
    """Return fresh rule dictionaries; missing optional fields get defaults.

    The caller should pass package_format.safe_id to use the package's exact ID
    policy. None is not a rules array: callers handle an absent field with [].
    """
    if not isinstance(raw, list) or len(raw) > 256:
        raise ValueError("dependency_rules must be an array of at most 256 rules")
    result = []
    for rule in raw:
        if not isinstance(rule, dict) or set(rule) - {"id", "version_range", "required", "when"}:
            raise ValueError("Invalid dependency rule fields")
        ident = rule.get("id")
        if (not isinstance(ident, str) or not _ID.fullmatch(ident) or
                ident.endswith(".") or _DEVICE.fullmatch(ident.split(".")[0]) or
                (id_validator is not None and not id_validator(ident))):
            raise ValueError("Invalid dependency rule id")
        version_range = validate_range(rule.get("version_range"))
        required, when = rule.get("required", True), rule.get("when", "always")
        if type(required) is not bool or not isinstance(when, str) or when not in ("always", "multiplayer"):
            raise ValueError("Invalid dependency rule required/when")
        result.append({"id": ident, "version_range": version_range, "required": required, "when": when})
    return result
