from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from app.science_tools import compare_chemical_equations, compare_quantities


@dataclass(frozen=True)
class CheckResult:
    correct: bool
    score: float
    normalized_answer: str
    method: str
    error_type: str
    detail: str
    validation: dict[str, Any] | None = None


def _clean(value: str) -> str:
    return (
        value.strip()
        .lower()
        .replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace("^", "**")
        .replace(",", ".")
    )


def _numeric(value: str) -> float | None:
    match = re.search(r"[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?", _clean(value))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


_NUMBER_PATTERN = r"[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?"


def _final_part(value: str) -> str:
    """Take the right-hand side of 'x = 5' style answers."""
    return value.split("=")[-1].strip()


def _is_single_quantity(value: str) -> bool:
    """True for '29', 'x = 5', or '20 m/s' (one number, optional unit).

    Algebraic answers such as '4*x-8' contain several numbers and must be
    judged by SymPy instead of by comparing only their first number.
    """
    without_powers = re.sub(r"\*\*\s*\d+", "", _final_part(value))
    return len(re.findall(_NUMBER_PATTERN, without_powers)) == 1


def check_answer(
    user_answer: str,
    expected_answer: str,
    tolerance: float = 1e-6,
    subject_slug: str = "",
) -> CheckResult:
    """Deterministic first-pass checker, with SymPy when available."""
    user = _clean(user_answer)
    expected = _clean(expected_answer)
    if not user:
        return CheckResult(False, 0.0, user, "empty", "incomplete", "Jawaban masih kosong.")

    scientific: dict[str, Any] | None = None
    if subject_slug == "chemistry":
        scientific = compare_chemical_equations(user_answer, expected_answer)
    if scientific is None and subject_slug in {"physics", "chemistry"}:
        scientific = compare_quantities(user_answer, expected_answer, tolerance)
    if scientific and scientific.get("handled"):
        return CheckResult(
            bool(scientific["correct"]),
            float(scientific["score"]),
            user,
            str(scientific["method"]),
            str(scientific["error_type"]),
            str(scientific["detail"]),
            scientific,
        )

    user_num = _numeric(user) if _is_single_quantity(user) else None
    expected_num = _numeric(expected) if _is_single_quantity(expected) else None
    if user_num is not None and expected_num is not None:
        scale = max(1.0, abs(expected_num))
        if math.isclose(user_num, expected_num, rel_tol=tolerance, abs_tol=tolerance * scale):
            unit_expected = re.sub(r"\s+", "", re.sub(_NUMBER_PATTERN, "", expected))
            unit_user = re.sub(r"\s+", "", re.sub(_NUMBER_PATTERN, "", user))
            if unit_expected and unit_user and unit_expected != unit_user:
                return CheckResult(False, 0.72, user, "numeric", "unit", "Nilainya cocok, tetapi satuannya perlu dicek.")
            return CheckResult(True, 1.0, user, "numeric", "none", "Nilai akhir cocok.")

    try:
        from sympy import simplify
        from sympy.parsing.sympy_parser import (
            implicit_multiplication,
            parse_expr,
            standard_transformations,
        )

        # implicit_multiplication lets students write 4x - 8 or 2(x - 4).
        transformations = standard_transformations + (implicit_multiplication,)
        safe_user = parse_expr(_final_part(user), transformations=transformations)
        safe_expected = parse_expr(_final_part(expected), transformations=transformations)
        difference: Any = simplify(safe_user - safe_expected)
        if difference == 0:
            return CheckResult(True, 1.0, user, "sympy", "none", "Bentuk matematikanya ekuivalen.")
    except Exception:
        pass

    compact_user = re.sub(r"\s+", "", user)
    compact_expected = re.sub(r"\s+", "", expected)
    if compact_user == compact_expected:
        return CheckResult(True, 1.0, user, "text", "none", "Jawaban cocok.")

    return CheckResult(
        False,
        0.25,
        user,
        "deterministic",
        "calculation_or_concept",
        "Hasil belum cocok. Cek langkah terakhir dan operasi hitungnya.",
    )


def classify_error(answer: str, expected: str, question_type: str, detail: str = "") -> str:
    lowered = f"{answer} {detail}".lower()
    if not answer.strip():
        return "incomplete"
    if "satuan" in lowered or question_type == "unit":
        return "unit"
    if any(token in lowered for token in ("tanda", "minus", "positif", "negatif")):
        return "sign"
    if question_type in {"numeric", "expression", "equation"}:
        return "calculation"
    return "concept"
