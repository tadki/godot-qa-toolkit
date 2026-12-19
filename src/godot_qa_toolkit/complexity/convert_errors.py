"""Narrow shared classifier for gd2py conversion / product validation errors
(SEE-1769 §SPEC-009).

The gdtoolkit chain has two distinct failure points: the lark parse / gd2py
conversion itself, and validation of the emitted Python product. Both must be
named ``convert_error`` (never ``read_error``) and carry the GDScript file
path, failure stage, mappable GDScript line and an actionable reason.
"""

from __future__ import annotations

import keyword
import re

from .sanitizer import sanitize_python_ir

CONVERT_ERROR = "convert_error"
CONVERT_ERROR_PREFIX = "convert_error:"


class ConvertError(ValueError):
    """GDScript could not be converted to a valid Python product."""


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else type(exc).__name__


def _gd_line(line: int | None) -> str:
    if line is None:
        return "GDScript line unavailable"
    return f"GDScript source line {int(line)}"


def _quoted_path(file_label: str) -> str:
    return str(file_label)


def conversion_error_message(file_label: str, gd_source: str,
                             exc: BaseException) -> str:
    """Diagnostic for the lark/gd2py conversion stage (source line directly)."""
    line = getattr(exc, "line", None)
    where = _gd_line(line)
    return (
        f"{CONVERT_ERROR_PREFIX} gd2py conversion failed for "
        f"{_quoted_path(file_label)} ({where}): "
        f"{type(exc).__name__}: {_first_line(exc)} — the gdtoolkit "
        "GDScript grammar rejected this source; fix the GDScript syntax or "
        "update the gdtoolkit grammar (this is not a file read failure)"
    )


def _offending_identifier(error_line: str) -> str | None:
    match = re.match(r"\s*([A-Za-z_]\w*)\s*=", error_line or "")
    if match:
        return match.group(1)
    names = re.findall(r"[A-Za-z_]\w*", error_line or "")
    keywords = [n for n in names if keyword.iskeyword(n)]
    if keywords:
        return keywords[0]
    return names[0] if names else None


def _gd_source_line_for(gd_source: str, ident: str | None) -> int | None:
    if not ident:
        return None
    decl = re.compile(
        rf"(?m)^[ \t]*(?:static[ \t]+)?(?:var|const)[ \t]+{re.escape(ident)}\b")
    match = decl.search(gd_source)
    if match is None:
        word = re.compile(rf"(?m)^(?!#).*\b{re.escape(ident)}\b.*$")
        match = word.search(gd_source)
    if match is None:
        return None
    return gd_source.count("\n", 0, match.start()) + 1


def product_error_message(file_label: str, gd_source: str,
                          python_code: str,
                          exc: SyntaxError) -> str:
    """Diagnostic for an invalid converted-Python product."""
    py_line = getattr(exc, "lineno", None) or 0
    py_text = getattr(exc, "text", None)
    if not py_text and 0 < py_line <= len(python_code.splitlines()):
        py_text = python_code.splitlines()[py_line - 1]
    ident = _offending_identifier(py_text or "")
    gd_line = _gd_source_line_for(gd_source, ident)
    if gd_line is not None:
        where = (f"GDScript source line {gd_line}"
                 + (f", identifier {ident!r}" if ident else "")
                 + f"; converted Python line {py_line}")
    elif py_line:
        where = (f"converted Python line {py_line} could not be mapped back "
                 "to a GDScript line")
    else:
        where = "GDScript line unavailable"
    if ident and keyword.iskeyword(ident):
        action = (f"GDScript identifier {ident!r} is a Python keyword in the "
                  "converted product — rename it or extend the IR sanitizer")
    else:
        action = ("gd2py emitted Python that fails validation — inspect the "
                  "converted product and report an upstream conversion defect")
    return (
        f"{CONVERT_ERROR_PREFIX} converted Python product validation failed "
        f"for {_quoted_path(file_label)} ({where}): "
        f"{type(exc).__name__}: {getattr(exc, 'msg', _first_line(exc))} — "
        f"{action} (this is not a file read failure)"
    )


def convert_and_validate(gd_source: str, file_label: str
                         ) -> tuple[str | None, str | None]:
    """Run the real gd2py convert + sanitize + compile validation pipeline.

    Returns ``(python_code, None)`` on success, ``(None, convert_error
    diagnostic)`` on any conversion or product-validation failure.
    """
    from gdtoolkit.gd2py import convert_code

    from ..grammar_override import GrammarDriftError

    try:
        python_code = convert_code(gd_source)
    except GrammarDriftError:
        # SEE-1769 §SPEC-003：语法漂移不转 convert_error——具名上抛，
        # CLI 边界转单 JSON 信封。
        raise
    except Exception as exc:  # noqa: BLE001 — conversion failures are data
        return None, conversion_error_message(file_label, gd_source, exc)
    try:
        python_code, _renames = sanitize_python_ir(python_code)
    except Exception as exc:  # noqa: BLE001 — sanitizer failure is conversion
        return None, (
            f"{CONVERT_ERROR_PREFIX} converted Python IR sanitization failed "
            f"for {_quoted_path(file_label)}: {type(exc).__name__}: "
            f"{_first_line(exc)} — the converted product could not be "
            "prepared for validation (this is not a file read failure)"
        )
    try:
        compile(python_code, f"<gqt gd2py product: {file_label}>", "exec")
    except SyntaxError as exc:
        return None, product_error_message(
            file_label, gd_source, python_code, exc)
    except Exception as exc:  # noqa: BLE001 — validation failure is data
        return None, (
            f"{CONVERT_ERROR_PREFIX} converted Python product validation "
            f"failed for {_quoted_path(file_label)}: {type(exc).__name__}: "
            f"{_first_line(exc)} — gd2py emitted an invalid Python product "
            "(this is not a file read failure)"
        )
    return python_code, None


def classify_failure(gd_source: str, file_label: str,
                     exc: BaseException | None = None) -> str:
    """Return a convert_error diagnostic, preferring the real conversion
    pipeline's message and falling back to the caller's exception."""
    _code, error = convert_and_validate(gd_source, file_label)
    if error is not None:
        return error
    if exc is not None:
        return (
            f"{CONVERT_ERROR_PREFIX} downstream consumer failed for "
            f"{_quoted_path(file_label)}: {type(exc).__name__}: "
            f"{_first_line(exc)} — the converted Python product could not be "
            "measured (this is not a file read failure)"
        )
    return (
        f"{CONVERT_ERROR_PREFIX} conversion failed for "
        f"{_quoted_path(file_label)}"
    )
