from __future__ import annotations

import importlib.metadata
import math
import re
from fractions import Fraction
from typing import Any
from urllib.parse import quote

import httpx


SUBSCRIPT_TRANSLATION = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
ARROWS = ("<=>", "⇌", "→", "->", "=>")


def _version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def validator_status() -> dict[str, dict[str, Any]]:
    """Expose the real runtime state instead of claiming a validator is active."""
    packages = {
        "sympy": ("SymPy", "matematika dan persamaan fisika"),
        "pint": ("Pint", "satuan dan analisis dimensi"),
        "chempy": ("ChemPy", "stoikiometri dan rumus kimia"),
        "rdkit": ("RDKit", "struktur molekul dan valensi"),
    }
    return {
        key: {
            "name": label,
            "enabled": bool(version := _version(key)),
            "version": version,
            "role": role,
        }
        for key, (label, role) in packages.items()
    } | {
        "pubchem": {
            "name": "PubChem",
            "enabled": True,
            "version": "PUG REST",
            "role": "data senyawa dari PubChem NCBI",
        }
    }


def _unit_registry():
    try:
        import pint

        return pint.UnitRegistry(autoconvert_offset_to_baseunit=True)
    except Exception:
        return None


UREG = _unit_registry()


def _normalize_unit_text(value: str) -> str:
    text = value.strip().translate(SUBSCRIPT_TRANSLATION)
    text = text.replace("²", "^2").replace("³", "^3").replace("·", "*").replace("×", "*")
    aliases = {
        "km/jam": "kilometer/hour",
        "km per jam": "kilometer/hour",
        "m/detik": "meter/second",
        "m per detik": "meter/second",
        "m/s2": "meter/second^2",
        "m/s^2": "meter/second^2",
        "m/detik2": "meter/second^2",
        "derajat celsius": "degC",
        "°c": "degC",
    }
    lowered = text.lower()
    for source, target in aliases.items():
        lowered = lowered.replace(source, target)
    return lowered


def parse_quantity(value: str):
    if UREG is None:
        return None
    text = _normalize_unit_text(value)
    match = re.search(
        r"(?<![\w.])([-+]?\d+(?:[.,]\d+)?(?:e[-+]?\d+)?)\s*"
        r"([a-zA-Z°µμ][a-zA-Z0-9°µμ_/*^.\- ]*)",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    magnitude = float(match.group(1).replace(",", "."))
    unit_text = match.group(2).strip().rstrip(".,;:)")
    try:
        return UREG.Quantity(magnitude, unit_text)
    except Exception:
        return None


def compare_quantities(user_answer: str, expected_answer: str, tolerance: float = 1e-6) -> dict[str, Any] | None:
    """Return None when the pair is not a quantity problem Pint can judge."""
    expected = parse_quantity(expected_answer)
    user = parse_quantity(user_answer)
    if expected is None:
        return None
    if user is None:
        return {
            "handled": True,
            "correct": False,
            "score": 0.72,
            "error_type": "unit",
            "method": "pint",
            "detail": "Nilai mungkin sudah ada, tetapi satuan jawaban belum terbaca atau belum ditulis.",
            "expected_dimension": str(expected.dimensionality),
        }
    try:
        converted = user.to(expected.units)
    except Exception:
        return {
            "handled": True,
            "correct": False,
            "score": 0.35,
            "error_type": "unit",
            "method": "pint",
            "detail": f"Dimensi {user.units} tidak cocok dengan dimensi jawaban {expected.units}.",
            "user_dimension": str(user.dimensionality),
            "expected_dimension": str(expected.dimensionality),
        }
    scale = max(1.0, abs(float(expected.magnitude)))
    correct = math.isclose(
        float(converted.magnitude),
        float(expected.magnitude),
        rel_tol=tolerance,
        abs_tol=tolerance * scale,
    )
    return {
        "handled": True,
        "correct": correct,
        "score": 1.0 if correct else 0.3,
        "error_type": "none" if correct else "calculation",
        "method": "pint",
        "detail": (
            f"Nilai dan dimensinya ekuivalen ({converted:~P})."
            if correct
            else f"Satuannya kompatibel, tetapi setelah dikonversi nilainya menjadi {converted:~P}."
        ),
        "converted_user": f"{converted:~P}",
        "expected": f"{expected:~P}",
        "dimension": str(expected.dimensionality),
    }


def convert_quantity(value: float, from_unit: str, to_unit: str) -> dict[str, Any]:
    if UREG is None:
        raise RuntimeError("Pint belum tersedia.")
    try:
        source = UREG.Quantity(float(value), _normalize_unit_text(from_unit))
        converted = source.to(_normalize_unit_text(to_unit))
    except Exception as exc:
        raise ValueError(f"Satuan tidak dapat dikonversi: {exc}") from exc
    return {
        "input": f"{source:~P}",
        "result": f"{converted:~P}",
        "magnitude": float(converted.magnitude),
        "unit": str(converted.units),
        "dimension": str(converted.dimensionality),
        "validator": "Pint",
    }


def _split_equation(equation: str) -> tuple[list[str], list[str], list[Fraction], list[Fraction]]:
    normalized = equation.translate(SUBSCRIPT_TRANSLATION).replace("⇌", "->").replace("→", "->").replace("=>", "->")
    if "<=>" in normalized:
        left_text, right_text = normalized.split("<=>", 1)
    elif "->" in normalized:
        left_text, right_text = normalized.split("->", 1)
    else:
        raise ValueError("Gunakan tanda panah -> atau → pada persamaan reaksi.")

    def side(text: str) -> tuple[list[str], list[Fraction]]:
        species: list[str] = []
        coefficients: list[Fraction] = []
        for raw in text.split("+"):
            item = raw.strip()
            match = re.fullmatch(r"(?:(\d+(?:/\d+)?|\d*\.\d+)\s*)?([A-Z][A-Za-z0-9()\[\]{}·.]*?(?:[+-])?)", item)
            if not match:
                raise ValueError(f"Spesies kimia tidak terbaca: {item!r}.")
            coefficients.append(Fraction(match.group(1) or "1"))
            species.append(match.group(2))
        if not species:
            raise ValueError("Sisi reaksi tidak boleh kosong.")
        return species, coefficients

    reactants, left_coefficients = side(left_text)
    products, right_coefficients = side(right_text)
    return reactants, products, left_coefficients, right_coefficients


def _format_term(coefficient: Any, species: str) -> str:
    coefficient = int(coefficient)
    return species if coefficient == 1 else f"{coefficient}{species}"


def balance_equation(equation: str) -> dict[str, Any]:
    try:
        from chempy import Substance, balance_stoichiometry
    except Exception as exc:
        raise RuntimeError("ChemPy belum tersedia.") from exc

    reactants, products, given_left, given_right = _split_equation(equation)
    try:
        balanced_left, balanced_right = balance_stoichiometry(set(reactants), set(products))
        # Force formula parsing too: this catches unknown elements and malformed parentheses.
        for formula in reactants + products:
            Substance.from_formula(formula)
    except Exception as exc:
        raise ValueError(f"Persamaan kimia tidak dapat divalidasi: {exc}") from exc

    expected_left = [Fraction(balanced_left[item]) for item in reactants]
    expected_right = [Fraction(balanced_right[item]) for item in products]
    expected_all = expected_left + expected_right
    given_all = given_left + given_right
    ratios = [given / expected for given, expected in zip(given_all, expected_all) if expected]
    is_balanced = bool(ratios) and all(ratio == ratios[0] for ratio in ratios)
    formatted = " + ".join(_format_term(balanced_left[item], item) for item in reactants)
    formatted += " → " + " + ".join(_format_term(balanced_right[item], item) for item in products)
    return {
        "input": equation,
        "balanced_equation": formatted,
        "is_input_balanced": is_balanced,
        "reactants": [{"formula": item, "coefficient": int(balanced_left[item])} for item in reactants],
        "products": [{"formula": item, "coefficient": int(balanced_right[item])} for item in products],
        "validator": "ChemPy + SymPy exact arithmetic",
    }


def compare_chemical_equations(user_answer: str, expected_answer: str) -> dict[str, Any] | None:
    if not any(arrow in expected_answer for arrow in ARROWS):
        return None
    try:
        user = balance_equation(user_answer)
        expected = balance_equation(expected_answer)
    except (ValueError, RuntimeError) as exc:
        return {
            "handled": True,
            "correct": False,
            "score": 0.25,
            "error_type": "formula",
            "method": "chempy",
            "detail": str(exc),
        }
    correct = user["is_input_balanced"] and user["balanced_equation"] == expected["balanced_equation"]
    return {
        "handled": True,
        "correct": correct,
        "score": 1.0 if correct else 0.35,
        "error_type": "none" if correct else "formula",
        "method": "chempy",
        "detail": "Persamaan reaksi setara." if correct else "Spesies atau koefisien reaksinya belum setara.",
        "balanced_reference": expected["balanced_equation"],
    }


def analyze_molecule(smiles: str) -> dict[str, Any]:
    try:
        from rdkit import Chem
        from rdkit.Chem import Descriptors, rdMolDescriptors
    except Exception as exc:
        raise RuntimeError("RDKit belum tersedia.") from exc
    molecule = Chem.MolFromSmiles(smiles)
    if molecule is None:
        raise ValueError("SMILES tidak valid atau melanggar aturan valensi RDKit.")
    return {
        "input_smiles": smiles,
        "canonical_smiles": Chem.MolToSmiles(molecule),
        "formula": rdMolDescriptors.CalcMolFormula(molecule),
        "molar_mass": round(float(Descriptors.MolWt(molecule)), 5),
        "exact_mass": round(float(Descriptors.ExactMolWt(molecule)), 5),
        "atom_count": int(molecule.GetNumAtoms()),
        "formal_charge": int(Chem.GetFormalCharge(molecule)),
        "validator": "RDKit",
    }


async def lookup_pubchem(query: str, timeout: float = 15.0) -> dict[str, Any]:
    clean_query = query.strip()
    if not clean_query:
        raise ValueError("Nama atau rumus senyawa belum diisi.")
    properties = "MolecularFormula,MolecularWeight,IsomericSMILES,InChI,IUPACName,Title"
    url = (
        "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/"
        f"{quote(clean_query, safe='')}/property/{properties}/JSON"
    )
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.get(url, headers={"User-Agent": "JUL-CO/1.0 educational-validator"})
    if response.status_code == 404:
        raise KeyError(f"Senyawa {clean_query!r} tidak ditemukan di PubChem.")
    response.raise_for_status()
    rows = response.json().get("PropertyTable", {}).get("Properties", [])
    if not rows:
        raise KeyError(f"PubChem tidak mengembalikan data untuk {clean_query!r}.")
    item = rows[0]
    return {
        "query": clean_query,
        "cid": item.get("CID"),
        "title": item.get("Title"),
        "iupac_name": item.get("IUPACName"),
        "molecular_formula": item.get("MolecularFormula"),
        "molecular_weight": item.get("MolecularWeight"),
        "isomeric_smiles": item.get("SMILES") or item.get("IsomericSMILES"),
        "inchi": item.get("InChI"),
        "source": "PubChem PUG REST (NCBI)",
        "source_url": f"https://pubchem.ncbi.nlm.nih.gov/compound/{item.get('CID')}",
    }


def validate_generated_question(subject_slug: str, question: dict[str, Any]) -> dict[str, Any]:
    """Deterministic audit that complements, but does not pretend to replace, conceptual AI review."""
    checks: list[dict[str, Any]] = []
    valid = True
    answer = str(question.get("answer", ""))
    solution = str(question.get("solution", ""))

    if subject_slug == "physics":
        quantity = parse_quantity(answer)
        if quantity is not None:
            checks.append({
                "validator": "Pint",
                "valid": True,
                "detail": f"Jawaban memiliki dimensi {quantity.dimensionality}.",
            })
        else:
            checks.append({"validator": "Pint", "valid": True, "detail": "Jawaban bukan besaran bersatuan; audit konseptual tetap oleh AI."})

    if subject_slug == "chemistry":
        equation = answer if any(arrow in answer for arrow in ARROWS) else solution
        if any(arrow in equation for arrow in ARROWS):
            try:
                result = balance_equation(equation)
                equation_valid = result["is_input_balanced"]
                checks.append({
                    "validator": "ChemPy",
                    "valid": equation_valid,
                    "detail": "Koefisien reaksi setara." if equation_valid else f"Bentuk setara: {result['balanced_equation']}",
                })
                valid = valid and equation_valid
            except (ValueError, RuntimeError) as exc:
                checks.append({"validator": "ChemPy", "valid": False, "detail": str(exc)})
                valid = False
        smiles_match = re.search(r"SMILES\s*[:=]\s*([^\s,;]+)", f"{answer} {solution}", re.IGNORECASE)
        if smiles_match:
            try:
                molecule = analyze_molecule(smiles_match.group(1))
                checks.append({"validator": "RDKit", "valid": True, "detail": f"Struktur valid: {molecule['formula']}."})
            except (ValueError, RuntimeError) as exc:
                checks.append({"validator": "RDKit", "valid": False, "detail": str(exc)})
                valid = False

    return {"valid": valid, "subject": subject_slug, "checks": checks}


async def build_assistant_tool_context(message: str, subject_slug: str = "") -> dict[str, Any]:
    """Pre-run safe local validators so the chat model receives computed evidence, not just tool names."""
    results: list[dict[str, Any]] = []
    arrow_match = re.search(r"([A-Z0-9₀-₉()+. ]+(?:->|→|=>|⇌)[A-Z0-9₀-₉()+. ]+)", message)
    if arrow_match:
        try:
            results.append({"kind": "balanced_equation", **balance_equation(arrow_match.group(1).strip())})
        except (ValueError, RuntimeError) as exc:
            results.append({"kind": "balanced_equation", "error": str(exc)})

    conversion = re.search(
        r"([-+]?\d+(?:[.,]\d+)?)\s*([a-zA-Z°µμ/²³^]+)\s+(?:ke|menjadi|to)\s+([a-zA-Z°µμ/²³^]+)",
        message,
        re.IGNORECASE,
    )
    if conversion:
        try:
            results.append({
                "kind": "unit_conversion",
                **convert_quantity(float(conversion.group(1).replace(",", ".")), conversion.group(2), conversion.group(3)),
            })
        except (ValueError, RuntimeError) as exc:
            results.append({"kind": "unit_conversion", "error": str(exc)})

    smiles_match = re.search(r"smiles\s*[:=]?\s*([^\s,;]+)", message, re.IGNORECASE)
    if smiles_match:
        try:
            results.append({"kind": "molecule", **analyze_molecule(smiles_match.group(1))})
        except (ValueError, RuntimeError) as exc:
            results.append({"kind": "molecule", "error": str(exc)})

    pubchem_match = re.search(r"(?:pubchem|cek senyawa)\s*[:=]?\s*([\w\- ()]+)", message, re.IGNORECASE)
    if pubchem_match:
        try:
            results.append({"kind": "pubchem", **await lookup_pubchem(pubchem_match.group(1).strip())})
        except Exception as exc:
            results.append({"kind": "pubchem", "error": str(exc)})

    return {"subject": subject_slug, "runtime": validator_status(), "results": results}


def format_assistant_tool_reply(context: dict[str, Any]) -> str:
    """Render deterministic results honestly when no generative model is configured."""
    lines = ["Validator lokal sudah menghitungnya:"]
    for result in context.get("results", []):
        if result.get("error"):
            lines.append(f"- {result['kind']}: belum berhasil — {result['error']}")
        elif result.get("kind") == "unit_conversion":
            lines.append(f"- Pint: {result['input']} = {result['result']} ({result['dimension']}).")
        elif result.get("kind") == "balanced_equation":
            state = "sudah setara" if result["is_input_balanced"] else "bentuk setaranya"
            lines.append(f"- ChemPy + SymPy: input {state} adalah {result['balanced_equation']}.")
        elif result.get("kind") == "molecule":
            lines.append(
                f"- RDKit: {result['canonical_smiles']} valid, rumus {result['formula']}, "
                f"massa molar {result['molar_mass']} g/mol, muatan formal {result['formal_charge']}."
            )
        elif result.get("kind") == "pubchem":
            lines.append(
                f"- PubChem: {result.get('title') or result.get('iupac_name')} (CID {result['cid']}), "
                f"rumus {result['molecular_formula']}, massa molekul {result['molecular_weight']}. "
                f"Sumber: {result['source_url']}"
            )
    lines.append("Ini hasil mesin validasi deterministik; penjelasan tutor generatif membutuhkan API model aktif.")
    return "\n".join(lines)
