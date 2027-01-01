"""Gerenciamento de matérias obrigatórias, pré-requisitos, grafo topológico e importação UFJF."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sigax_grade.db import GradeDB
from sigax_grade.ira import calcular_ira

STATUS_MANUAIS_VALIDOS = ("", "aprovada", "cursando", "pendente", "dispensada")
CATALOGO_UFJF_DCC_PATH = Path(__file__).resolve().parent / "catalogos" / "catalogo_ufjf_dcc.json"

# Catálogo inicial editável de disciplinas comuns do BCX, Estatística e DCC da UFJF.
CATALOGO_INICIAL_UFJF: list[dict[str, Any]] = [
    # 1º Período — Base BCX
    {
        "codigo": "MAT154",
        "nome": "Cálculo I",
        "curso": "BCX",
        "periodo_sugerido": 1,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "MAT155",
        "nome": "Geometria Analítica e Sistemas Lineares",
        "curso": "BCX",
        "periodo_sugerido": 1,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC119",
        "nome": "Algoritmos",
        "curso": "BCX / DCC",
        "periodo_sugerido": 1,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC120",
        "nome": "Laboratório de Programação",
        "curso": "BCX / DCC",
        "periodo_sugerido": 1,
        "creditos": 2,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": ["DCC119"],
        "min_creditos": 0,
    },
    {
        "codigo": "ICE001",
        "nome": "Introdução às Ciências Exatas",
        "curso": "BCX",
        "periodo_sugerido": 1,
        "creditos": 2,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "QUI125",
        "nome": "Química Fundamental",
        "curso": "BCX",
        "periodo_sugerido": 1,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": [],
        "min_creditos": 0,
    },
    # 2º Período
    {
        "codigo": "MAT156",
        "nome": "Cálculo II",
        "curso": "BCX",
        "periodo_sugerido": 2,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT154", "MAT155"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "MAT158",
        "nome": "Álgebra Linear",
        "curso": "BCX / Estatística",
        "periodo_sugerido": 2,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT155"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "FIS073",
        "nome": "Física I",
        "curso": "BCX",
        "periodo_sugerido": 2,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT154"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST028",
        "nome": "Introdução à Estatística",
        "curso": "BCX / Estatística",
        "periodo_sugerido": 2,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": [],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC013",
        "nome": "Estrutura de Dados",
        "curso": "DCC",
        "periodo_sugerido": 2,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["DCC119"],
        "coreqs": [],
        "min_creditos": 0,
    },
    # 3º Período
    {
        "codigo": "MAT157",
        "nome": "Cálculo III",
        "curso": "BCX / Estatística",
        "periodo_sugerido": 3,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT156"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST029",
        "nome": "Probabilidade I",
        "curso": "Estatística",
        "periodo_sugerido": 3,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT154", "EST028"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC025",
        "nome": "Orientação a Objetos",
        "curso": "DCC",
        "periodo_sugerido": 3,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["DCC119"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC012",
        "nome": "Estrutura de Dados II",
        "curso": "DCC",
        "periodo_sugerido": 3,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["DCC013"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST035",
        "nome": "Estatística Computacional I",
        "curso": "Estatística",
        "periodo_sugerido": 3,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["DCC119", "EST028"],
        "coreqs": [],
        "min_creditos": 0,
    },
    # 4º Período
    {
        "codigo": "EST030",
        "nome": "Probabilidade II",
        "curso": "Estatística",
        "periodo_sugerido": 4,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT156", "EST029"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC059",
        "nome": "Teoria dos Grafos",
        "curso": "DCC",
        "periodo_sugerido": 4,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["DCC013"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "DCC060",
        "nome": "Banco de Dados",
        "curso": "DCC",
        "periodo_sugerido": 4,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["DCC013"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST036",
        "nome": "Amostragem",
        "curso": "Estatística",
        "periodo_sugerido": 4,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["EST029"],
        "coreqs": [],
        "min_creditos": 0,
    },
    # 5º Período
    {
        "codigo": "EST031",
        "nome": "Inferência Estatística I",
        "curso": "Estatística",
        "periodo_sugerido": 5,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["EST030"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST032",
        "nome": "Análise de Regressão",
        "curso": "Estatística",
        "periodo_sugerido": 5,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT158", "EST030"],
        "coreqs": ["EST031"],
        "min_creditos": 0,
    },
    # 6º Período
    {
        "codigo": "EST033",
        "nome": "Análise Multivariada",
        "curso": "Estatística",
        "periodo_sugerido": 6,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["MAT158", "EST031"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST040",
        "nome": "Séries Temporais",
        "curso": "Estatística",
        "periodo_sugerido": 6,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["EST031", "EST032"],
        "coreqs": [],
        "min_creditos": 0,
    },
    {
        "codigo": "EST099",
        "nome": "Trabalho de Conclusão de Curso (TCC)",
        "curso": "Estatística",
        "periodo_sugerido": 7,
        "creditos": 4,
        "obrigatoria": True,
        "prereqs": ["EST031"],
        "coreqs": [],
        "min_creditos": 40,
    },
]

_CODE_TOKEN_RE = re.compile(r"\b[A-Z]{2,5}\d{3,4}[A-Z]?\b")
_PERIODO_HEADING_RE = re.compile(r"^\s*(\d{1,2})\s*[º°o]?\s*(?:per[ií]odo|semestre)", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_code_list(raw: Any, *, exclude: str = "") -> list[str]:
    if raw is None or raw == "":
        return []
    tokens: list[str] = []
    if isinstance(raw, list):
        for x in raw:
            s = str(x or "").strip().upper()
            if s:
                tokens.append(s)
    else:
        text = str(raw).strip().upper()
        if text in ("-", "NENHUM", "NENHUMA", "NONE", "N/A", "SEM", "[]"):
            return []
        # Extrai códigos separados por vírgula, ponto-e-vírgula, +, / ou " E "
        for part in re.split(r"[,;+/|]|\bE\b|\bAND\b", text):
            clean = part.strip()
            if not clean:
                continue
            found = _CODE_TOKEN_RE.findall(clean)
            if found:
                tokens.extend(found)
            elif re.match(r"^[A-Z0-9_-]{3,16}$", clean):
                tokens.append(clean)

    seen: set[str] = set()
    out: list[str] = []
    ex = exclude.upper()
    for t in tokens:
        if t and t != ex and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _parse_prereq_text(raw_text: str, *, exclude: str = "") -> list[str | dict[str, Any]]:
    text = str(raw_text or "").strip().upper()
    if not text or text in ("-", "NENHUM", "NENHUMA", "NONE", "N/A", "SEM", "[]"):
        return []
    out: list[str | dict[str, Any]] = []
    seen_keys: set[str] = set()
    for clause in re.split(r"[,;]", text):
        clean_clause = clause.strip()
        if not clean_clause:
            continue
        if re.search(r"\b(?:OU|OR)\b|\|", clean_clause):
            alt_items: list[str | dict[str, Any]] = []
            seen_alt: set[str] = set()
            for alt in re.split(r"\b(?:OU|OR)\b|\|", clean_clause):
                codes = _parse_code_list(alt, exclude=exclude)
                if not codes:
                    continue
                node: str | dict[str, Any] = (
                    codes[0] if len(codes) == 1 else {"op": "AND", "itens": codes}
                )
                key = json.dumps(node, sort_keys=True, ensure_ascii=False)
                if key not in seen_alt:
                    seen_alt.add(key)
                    alt_items.append(node)
            if not alt_items:
                continue
            item: str | dict[str, Any] = (
                alt_items[0] if len(alt_items) == 1 else {"op": "OR", "itens": alt_items}
            )
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if key not in seen_keys:
                seen_keys.add(key)
                out.append(item)
        else:
            for code in _parse_code_list(clean_clause, exclude=exclude):
                key = json.dumps(code, sort_keys=True, ensure_ascii=False)
                if key not in seen_keys:
                    seen_keys.add(key)
                    out.append(code)
    return out


def _parse_prereq_item(raw: Any, *, exclude: str = "") -> str | dict[str, Any] | None:
    ex = exclude.upper()
    if isinstance(raw, dict):
        op = str(raw.get("op") or "AND").strip().upper()
        if op not in ("OR", "AND"):
            raise ValueError(f"Operador de pré-requisito inválido: {op!r}. Use 'AND' ou 'OR'.")
        raw_itens = raw.get("itens") if "itens" in raw else raw.get("items", [])
        if not isinstance(raw_itens, list):
            raw_itens = [raw_itens]
        parsed_itens: list[str | dict[str, Any]] = []
        seen_keys: set[str] = set()
        for child in raw_itens:
            parsed = _parse_prereq_item(child, exclude=ex)
            if parsed is None:
                continue
            key = json.dumps(parsed, sort_keys=True, ensure_ascii=False)
            if key not in seen_keys:
                seen_keys.add(key)
                parsed_itens.append(parsed)
        if not parsed_itens:
            return None
        if len(parsed_itens) == 1:
            return parsed_itens[0]
        return {"op": op, "itens": parsed_itens}

    if isinstance(raw, str) and re.search(r"\b(?:OU|OR)\b|\|", raw.upper()):
        items = _parse_prereq_text(raw, exclude=ex)
        if not items:
            return None
        if len(items) == 1:
            return items[0]
        return {"op": "AND", "itens": items}

    codes = _parse_code_list(raw, exclude=ex)
    if not codes:
        return None
    if len(codes) == 1:
        return codes[0]
    return {"op": "AND", "itens": codes}


def _parse_prereq_list(raw: Any, *, exclude: str = "") -> list[str | dict[str, Any]]:
    if raw is None or raw == "":
        return []
    ex = exclude.upper()
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith(("[", "{")):
            try:
                raw = json.loads(text)
            except json.JSONDecodeError:
                return _parse_prereq_text(text, exclude=ex)
        else:
            return _parse_prereq_text(text, exclude=ex)

    if isinstance(raw, dict):
        parsed = _parse_prereq_item(raw, exclude=ex)
        return [parsed] if parsed is not None else []

    if isinstance(raw, list):
        out: list[str | dict[str, Any]] = []
        seen_keys: set[str] = set()
        for entry in raw:
            parsed = _parse_prereq_item(entry, exclude=ex)
            if parsed is None:
                continue
            key = json.dumps(parsed, sort_keys=True, ensure_ascii=False)
            if key not in seen_keys:
                seen_keys.add(key)
                out.append(parsed)
        return out

    return _parse_code_list(raw, exclude=ex)


def _extract_prereq_edges_meta(
    prereqs: list[Any], *, in_or: bool = False
) -> list[tuple[str, bool]]:
    """Extrai pares (codigo, alternativo_or) mantendo ordem e sem duplicar códigos."""
    found: dict[str, bool] = {}

    def _walk(node: Any, alt: bool) -> None:
        if isinstance(node, str):
            cod = node.strip().upper()
            if not cod:
                return
            # Se aparecer em algum ramo obrigatório (alt=False), prevalece obrigatório.
            found[cod] = found[cod] and alt if cod in found else alt
        elif isinstance(node, dict):
            op = str(node.get("op") or "AND").strip().upper()
            child_alt = alt or (op == "OR")
            for it in node.get("itens") or node.get("items") or []:
                _walk(it, child_alt)

    for item in prereqs or []:
        _walk(item, in_or)
    return list(found.items())


def _extract_prereq_codes(prereqs: list[Any]) -> list[str]:
    return [cod for cod, _ in _extract_prereq_edges_meta(prereqs)]


def formatar_prereq_node(node: Any, *, parent_op: str | None = None) -> str:
    if isinstance(node, str):
        return node.strip().upper()
    if isinstance(node, dict):
        op = str(node.get("op") or "AND").strip().upper()
        sep = " OU " if op == "OR" else " + "
        parts = [
            formatar_prereq_node(it, parent_op=op)
            for it in (node.get("itens") or node.get("items") or [])
        ]
        parts = [p for p in parts if p]
        if not parts:
            return ""
        joined = sep.join(parts)
        if len(parts) > 1 and parent_op is not None and parent_op != op:
            return f"({joined})"
        return joined
    return str(node or "").strip().upper()


def formatar_prereqs(prereqs: list[Any]) -> str:
    parts = [formatar_prereq_node(it, parent_op="AND") for it in (prereqs or [])]
    return ", ".join(p for p in parts if p)


def _avaliar_prereq_node(node: Any, aprovadas: set[str]) -> tuple[bool, str]:
    if isinstance(node, str):
        cod = node.strip().upper()
        return (cod in aprovadas), cod
    if isinstance(node, dict):
        op = str(node.get("op") or "AND").strip().upper()
        itens = node.get("itens") or node.get("items") or []
        if not itens:
            return True, ""
        if op == "OR":
            for it in itens:
                ok, _ = _avaliar_prereq_node(it, aprovadas)
                if ok:
                    return True, ""
            return False, formatar_prereq_node(node, parent_op="AND")
        faltantes: list[str] = []
        for it in itens:
            ok, desc = _avaliar_prereq_node(it, aprovadas)
            if not ok and desc:
                faltantes.append(desc)
        return (len(faltantes) == 0), " + ".join(faltantes)
    return True, ""


def _avaliar_prereqs(prereqs: list[Any], aprovadas: set[str]) -> tuple[bool, list[str]]:
    faltantes: list[str] = []
    for item in prereqs or []:
        ok, desc = _avaliar_prereq_node(item, aprovadas)
        if not ok and desc:
            faltantes.append(desc)
    return (len(faltantes) == 0), faltantes


def _parse_bool_flag(raw: Any, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    return str(raw).strip().lower() in ("1", "true", "sim", "yes", "on")


def normalizar_obrigatoria(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida e normaliza uma disciplina obrigatória e suas regras de pré-requisito."""
    if not isinstance(raw, dict):
        raise ValueError("Disciplina obrigatória deve ser um objeto.")

    codigo = str(
        raw.get("codigo") or raw.get("cod") or raw.get("disciplina") or ""
    ).strip().upper()
    if not codigo:
        raise ValueError("Código da disciplina obrigatória é obrigatório.")

    nome = str(raw.get("nome") or raw.get("nome_disciplina") or codigo).strip()

    cursos_raw = raw.get("cursos")
    cursos: list[str] = []
    if isinstance(cursos_raw, list):
        cursos = [str(c).strip() for c in cursos_raw if str(c or "").strip()]
    elif isinstance(cursos_raw, str) and cursos_raw.strip():
        cursos = [c.strip() for c in re.split(r"[,;/]+", cursos_raw) if c.strip()]

    curso_raw = str(raw.get("curso") or "").strip()
    if curso_raw:
        curso = curso_raw
        if not cursos:
            cursos = [c.strip() for c in curso.split("/") if c.strip()]
    elif cursos:
        curso = " / ".join(cursos)
    else:
        curso = "BCX / Estatística"
        cursos = ["BCX", "Estatística"]

    has_periodo_key = "periodo_sugerido" in raw or "periodo" in raw
    per_raw = raw.get("periodo_sugerido")
    if per_raw in (None, ""):
        per_raw = raw.get("periodo")
    if per_raw in (None, ""):
        explicit_null_periodo = (
            has_periodo_key and raw.get("periodo") is None and "periodo_sugerido" not in raw
        )
        periodo = 0 if explicit_null_periodo else 1
    else:
        if isinstance(per_raw, bool):
            raise ValueError(f"periodo_sugerido inválido para {codigo}: {per_raw!r}")
        if isinstance(per_raw, (int, float)):
            if not math.isfinite(float(per_raw)) or per_raw < 0:
                raise ValueError(f"periodo_sugerido inválido para {codigo}: {per_raw!r}")
            per_int = int(per_raw)
        else:
            per_str = str(per_raw).strip()
            if re.fullmatch(r"-\d+(?:[.,]\d+)?", per_str):
                raise ValueError(f"periodo_sugerido inválido para {codigo}: {per_raw!r}")
            m = re.search(r"\d+", per_str)
            per_int = int(m.group(0)) if m else 1
        periodo = 0 if per_int == 0 else max(1, min(12, per_int))

    cred_raw = raw.get("creditos")
    if cred_raw in (None, ""):
        ch_raw = raw.get("carga_horaria") or raw.get("ch")
        if ch_raw not in (None, ""):
            if isinstance(ch_raw, bool):
                raise ValueError(f"carga_horaria inválida para {codigo}: {ch_raw!r}")
            m_ch = re.search(r"[\d.,]+", str(ch_raw))
            ch_val = float(m_ch.group(0).replace(",", ".")) if m_ch else 60.0
            if not math.isfinite(ch_val):
                raise ValueError(f"carga_horaria inválida para {codigo}: {ch_raw!r}")
            creditos = round(ch_val / 15.0, 2) if ch_val >= 15 else ch_val
        else:
            creditos = 4.0
    else:
        if isinstance(cred_raw, bool):
            raise ValueError(f"Créditos inválidos para {codigo}: {cred_raw!r}")
        creditos = float(str(cred_raw).strip().replace(",", "."))
    if not math.isfinite(creditos) or creditos <= 0:
        raise ValueError(f"Créditos inválidos para {codigo}: {creditos}")

    obrig_raw = raw.get("obrigatoria", True)
    if isinstance(obrig_raw, str):
        obrigatoria = obrig_raw.strip().lower() not in (
            "0",
            "false",
            "nao",
            "não",
            "opc",
            "opcional",
        )
    else:
        obrigatoria = bool(obrig_raw)

    prereqs_raw = (
        raw.get("prereqs")
        if "prereqs" in raw
        else raw.get("pre_requisitos", raw.get("prerequisitos", raw.get("prereq", [])))
    )
    coreqs_raw = (
        raw.get("coreqs")
        if "coreqs" in raw
        else raw.get("co_requisitos", raw.get("corequisitos", raw.get("coreq", [])))
    )
    prereqs = _parse_prereq_list(prereqs_raw, exclude=codigo)
    prereq_codes_set = set(_extract_prereq_codes(prereqs))
    coreqs = [c for c in _parse_code_list(coreqs_raw, exclude=codigo) if c not in prereq_codes_set]

    min_cred_raw = raw.get("min_creditos", raw.get("creditos_minimos", 0))
    if min_cred_raw in (None, ""):
        min_creditos = 0.0
    else:
        if isinstance(min_cred_raw, bool):
            raise ValueError(f"min_creditos inválido para {codigo}: {min_cred_raw!r}")
        parsed_min = float(str(min_cred_raw).strip().replace(",", "."))
        if not math.isfinite(parsed_min):
            raise ValueError(f"min_creditos inválido para {codigo}: {min_cred_raw!r}")
        min_creditos = max(0.0, parsed_min)

    status_manual = str(raw.get("status_manual") or raw.get("status") or "").strip().lower()
    if status_manual in ("liberada", "bloqueada", "auto"):
        status_manual = ""
    if status_manual not in STATUS_MANUAIS_VALIDOS:
        raise ValueError(
            f"status_manual inválido para {codigo}: {status_manual!r}. "
            f"Use: {', '.join(s or '(auto)' for s in STATUS_MANUAIS_VALIDOS)}."
        )

    requer_confirmacao_siga = _parse_bool_flag(raw.get("requer_confirmacao_siga"), False)
    status_verificacao = str(raw.get("status_verificacao") or "").strip()
    observacao = str(raw.get("observacao") or "").strip()
    fonte = str(raw.get("fonte") or "").strip()

    return {
        "codigo": codigo,
        "nome": nome,
        "curso": curso,
        "cursos": cursos,
        "periodo_sugerido": periodo,
        "creditos": round(creditos, 2),
        "obrigatoria": obrigatoria,
        "prereqs": prereqs,
        "coreqs": coreqs,
        "min_creditos": round(min_creditos, 2),
        "status_manual": status_manual,
        "requer_confirmacao_siga": requer_confirmacao_siga,
        "status_verificacao": status_verificacao,
        "observacao": observacao,
        "fonte": fonte,
    }


def _resolver_estados_e_grafo(
    obrigatorias: list[dict[str, Any]],
    historico: list[dict[str, Any]] | None = None,
    *,
    codigos_grade_atual: set[str] | None = None,
    codigos_ofertados: set[str] | None = None,
) -> dict[str, Any]:
    hist = historico or []
    ira_base = calcular_ira(hist)
    grade_set = {c.strip().upper() for c in (codigos_grade_atual or set()) if c.strip()}
    ofertados_set = {c.strip().upper() for c in (codigos_ofertados or set()) if c.strip()}

    hist_aprovadas: set[str] = set()
    hist_cursando: set[str] = set()
    for h in hist:
        cod = str(h.get("codigo") or "").strip().upper()
        st = str(h.get("status") or "").strip().lower()
        if not cod:
            continue
        if st in ("aprovada", "dispensada"):
            hist_aprovadas.add(cod)
        elif st == "cursando":
            hist_cursando.add(cod)

    by_code: dict[str, dict[str, Any]] = {}
    for ob in obrigatorias:
        cod = str(ob["codigo"]).strip().upper()
        by_code[cod] = dict(ob, codigo=cod)

    aprovadas = set(hist_aprovadas)
    cursando = set(hist_cursando) | grade_set
    creditos_integralizados = float(ira_base["creditos_integralizados"])

    for cod, ob in by_code.items():
        sm = str(ob.get("status_manual") or "").strip().lower()
        if sm in ("aprovada", "dispensada"):
            if cod not in aprovadas:
                creditos_integralizados += float(ob.get("creditos") or 0.0)
            aprovadas.add(cod)
            cursando.discard(cod)
        elif sm == "cursando":
            if cod not in hist_aprovadas:
                cursando.add(cod)
        elif sm == "pendente":
            if cod not in hist_aprovadas:
                aprovadas.discard(cod)
            if cod not in hist_cursando:
                cursando.discard(cod)

    cursando -= aprovadas

    # Pré-requisitos diretos e compostos (AND/OR) satisfeitos
    def _prereqs_ok(ob: dict[str, Any]) -> tuple[bool, list[str]]:
        ok_pr, faltando_pr = _avaliar_prereqs(ob.get("prereqs") or [], aprovadas)
        motivos: list[str] = []
        if not ok_pr and faltando_pr:
            motivos.append(f"Pré-requisito(s) pendente(s): {', '.join(faltando_pr)}")
        min_c = float(ob.get("min_creditos") or 0.0)
        if min_c > 0 and creditos_integralizados < min_c:
            motivos.append(
                f"Exige {min_c:g} créditos integralizados "
                f"(você possui {creditos_integralizados:g})."
            )
        return (len(motivos) == 0), motivos

    prereq_ok_map: dict[str, tuple[bool, list[str]]] = {
        cod: _prereqs_ok(ob) for cod, ob in by_code.items()
    }

    # Monta arestas e calcula ordenação topológica (Kahn)
    adj_prereq: dict[str, list[str]] = {cod: [] for cod in by_code}
    in_deg: dict[str, int] = {cod: 0 for cod in by_code}
    edges: list[dict[str, Any]] = []

    for cod, ob in by_code.items():
        for p, is_alt in _extract_prereq_edges_meta(ob.get("prereqs") or []):
            if p in by_code:
                adj_prereq[p].append(cod)
                in_deg[cod] += 1
                edges.append(
                    {
                        "from": p,
                        "to": cod,
                        "tipo": "prereq",
                        "alternativo": is_alt,
                        "satisfeita": p in aprovadas,
                    }
                )
        for c in ob.get("coreqs") or []:
            if c in by_code:
                edges.append(
                    {
                        "from": c,
                        "to": cod,
                        "tipo": "coreq",
                        "alternativo": False,
                        "satisfeita": c in aprovadas or c in cursando,
                    }
                )

    q: deque[str] = deque(sorted(c for c, deg in in_deg.items() if deg == 0))
    level: dict[str, int] = {c: 0 for c in q}
    topo_order: list[str] = []

    while q:
        u = q.popleft()
        topo_order.append(u)
        for v in adj_prereq[u]:
            level[v] = max(level.get(v, 0), level[u] + 1)
            in_deg[v] -= 1
            if in_deg[v] == 0:
                q.append(v)

    ciclos: list[str] = []
    if len(topo_order) < len(by_code):
        nao_resolvidos = sorted(c for c in by_code if c not in level)
        for c in nao_resolvidos:
            level[c] = max(0, int(by_code[c].get("periodo_sugerido") or 1) - 1)
            topo_order.append(c)
        # Poda nós dependentes à jusante (out_deg == 0) para reportar só participantes do ciclo
        rem = set(nao_resolvidos)
        out_deg = {u: sum(1 for v in adj_prereq[u] if v in rem) for u in rem}
        rev_adj: dict[str, list[str]] = {u: [] for u in rem}
        for u in rem:
            for v in adj_prereq[u]:
                if v in rem:
                    rev_adj[v].append(u)
        sinks = deque(u for u, deg in out_deg.items() if deg == 0)
        while sinks:
            s = sinks.popleft()
            rem.discard(s)
            for prev in rev_adj[s]:
                if prev in rem:
                    out_deg[prev] -= 1
                    if out_deg[prev] == 0:
                        sinks.append(prev)
        ciclos = sorted(rem)

    # Impacto transitivo (quantas disciplinas dependem direta ou indiretamente deste nó)
    def _count_descendants(start: str) -> int:
        visited: set[str] = set()
        stack = list(adj_prereq.get(start, []))
        while stack:
            nxt = stack.pop()
            if nxt in visited or nxt == start:
                continue
            visited.add(nxt)
            stack.extend(adj_prereq.get(nxt, []))
        return len(visited)

    nodes: list[dict[str, Any]] = []
    for cod, ob in by_code.items():
        ok_pr, motivos = prereq_ok_map[cod]
        motivos = list(motivos)
        coreqs_simultaneos: list[str] = []

        if cod in aprovadas:
            status = "aprovada"
            motivos = []
        elif cod in cursando:
            status = "cursando"
            motivos = []
        else:
            for c in ob.get("coreqs") or []:
                if c in aprovadas or c in cursando:
                    continue
                c_ob = by_code.get(c)
                c_ok = prereq_ok_map[c][0] if c_ob else False
                if c_ok:
                    coreqs_simultaneos.append(c)
                else:
                    motivos.append(f"Co-requisito bloqueado: {c}")
            status = "liberada" if (ok_pr and not motivos) else "bloqueada"

        prereqs_val = list(ob.get("prereqs") or [])
        cursos_val = list(ob.get("cursos") or [])
        if not cursos_val and ob.get("curso"):
            cursos_val = [c.strip() for c in str(ob["curso"]).split("/") if c.strip()]

        nodes.append(
            {
                "codigo": cod,
                "nome": ob.get("nome") or cod,
                "curso": ob.get("curso") or "",
                "cursos": cursos_val,
                "periodo_sugerido": int(ob.get("periodo_sugerido", 1)),
                "creditos": float(ob.get("creditos") or 0.0),
                "obrigatoria": bool(ob.get("obrigatoria", True)),
                "prereqs": prereqs_val,
                "prereqs_codigos": _extract_prereq_codes(prereqs_val),
                "prereqs_texto": formatar_prereqs(prereqs_val),
                "coreqs": list(ob.get("coreqs") or []),
                "min_creditos": float(ob.get("min_creditos") or 0.0),
                "status_manual": ob.get("status_manual") or "",
                "requer_confirmacao_siga": bool(ob.get("requer_confirmacao_siga", False)),
                "status_verificacao": str(ob.get("status_verificacao") or ""),
                "observacao": str(ob.get("observacao") or ""),
                "fonte": str(ob.get("fonte") or ""),
                "status": status,
                "pendente": status in ("liberada", "bloqueada"),
                "motivos_bloqueio": motivos,
                "coreqs_simultaneos": coreqs_simultaneos,
                "nivel_topologico": int(level.get(cod, 0)),
                "desbloqueia": sorted(adj_prereq.get(cod, [])),
                "cadeia_impacto": _count_descendants(cod),
                "ofertada_no_periodo": cod in ofertados_set,
                "na_grade_atual": cod in grade_set,
            }
        )

    nodes.sort(
        key=lambda n: (
            99 if n["periodo_sugerido"] <= 0 else n["periodo_sugerido"],
            n["nivel_topologico"],
            n["codigo"],
        )
    )
    return {
        "nodes": nodes,
        "edges": edges,
        "ciclos": ciclos,
        "creditos_integralizados": round(creditos_integralizados, 2),
        "aprovadas": sorted(aprovadas),
        "cursando": sorted(cursando),
    }


def construir_grafo_prereqs(
    obrigatorias: list[dict[str, Any]],
    historico: list[dict[str, Any]] | None = None,
    *,
    codigos_grade_atual: set[str] | None = None,
    codigos_ofertados: set[str] | None = None,
    filtro_curso: str | None = None,
    filtro_status: str | None = None,
) -> dict[str, Any]:
    """Constrói grafo topológico completo com filtros opcionais e resumo por status."""
    full = _resolver_estados_e_grafo(
        obrigatorias,
        historico,
        codigos_grade_atual=codigos_grade_atual,
        codigos_ofertados=codigos_ofertados,
    )
    all_nodes = full["nodes"]
    cursos_set: set[str] = set()
    for n in all_nodes:
        if n.get("cursos"):
            cursos_set.update(n["cursos"])
        elif n.get("curso"):
            cursos_set.add(n["curso"])
    cursos_disponiveis = sorted(cursos_set)

    nodes = all_nodes
    if filtro_curso:
        fc = filtro_curso.strip().lower()
        nodes = [
            n
            for n in nodes
            if fc in n["curso"].lower() or any(fc in c.lower() for c in n.get("cursos") or [])
        ]
    if filtro_status:
        fs = filtro_status.strip().lower()
        if fs == "pendente":
            nodes = [n for n in nodes if n["pendente"]]
        else:
            nodes = [n for n in nodes if n["status"] == fs]

    visible_codes = {n["codigo"] for n in nodes}
    edges = [
        e for e in full["edges"] if e["from"] in visible_codes and e["to"] in visible_codes
    ]

    contagem = {"aprovada": 0, "cursando": 0, "liberada": 0, "bloqueada": 0}
    total_creditos_obrig = 0.0
    creditos_concluidos_obrig = 0.0
    for n in all_nodes:
        contagem[n["status"]] = contagem.get(n["status"], 0) + 1
        if n["obrigatoria"]:
            total_creditos_obrig += n["creditos"]
            if n["status"] == "aprovada":
                creditos_concluidos_obrig += n["creditos"]

    niveis: dict[int, list[str]] = {}
    for n in nodes:
        niveis.setdefault(n["nivel_topologico"], []).append(n["codigo"])

    return {
        "nodes": nodes,
        "edges": edges,
        "niveis": [
            {"nivel": lvl, "codigos": cods} for lvl, cods in sorted(niveis.items())
        ],
        "ciclos": full["ciclos"],
        "cursos": cursos_disponiveis,
        "resumo": {
            "total": len(all_nodes),
            "visiveis": len(nodes),
            "aprovadas": contagem["aprovada"],
            "cursando": contagem["cursando"],
            "liberadas": contagem["liberada"],
            "bloqueadas": contagem["bloqueada"],
            "pendentes": contagem["liberada"] + contagem["bloqueada"],
            "creditos_integralizados": full["creditos_integralizados"],
            "creditos_obrigatorias_total": round(total_creditos_obrig, 2),
            "creditos_obrigatorias_concluidos": round(creditos_concluidos_obrig, 2),
            "requer_confirmacao_siga": sum(
                1 for n in all_nodes if n.get("requer_confirmacao_siga")
            ),
        },
    }


def verificar_prereqs_grade(
    turmas: list[dict[str, Any]],
    obrigatorias: list[dict[str, Any]],
    historico: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Retorna alertas caso alguma disciplina na grade tenha pré-requisito não cumprido."""
    if not turmas or not obrigatorias:
        return []
    codigos_na_grade = {
        str(t.get("codigo_disciplina") or "").strip().upper()
        for t in turmas
        if t.get("codigo_disciplina")
    }
    full = _resolver_estados_e_grafo(obrigatorias, historico)
    aprovadas = set(full["aprovadas"])
    cursando = set(full["cursando"]) | codigos_na_grade
    creditos_int = float(full["creditos_integralizados"])
    by_code = {n["codigo"]: n for n in full["nodes"]}

    alertas: list[dict[str, Any]] = []
    for cod in sorted(codigos_na_grade):
        node = by_code.get(cod)
        if not node or cod in aprovadas:
            continue
        ok_pr, faltando = _avaliar_prereqs(node["prereqs"], aprovadas)
        if not ok_pr and faltando:
            alertas.append(
                {
                    "nivel": "error",
                    "tipo": "prereq_pendente",
                    "codigo": cod,
                    "mensagem": (
                        f"{cod} ({node['nome']}): pré-requisito(s) não cumprido(s): "
                        f"{', '.join(faltando)}."
                    ),
                }
            )
        min_c = float(node.get("min_creditos") or 0.0)
        if min_c > 0 and creditos_int < min_c:
            alertas.append(
                {
                    "nivel": "warn",
                    "tipo": "prereq_creditos",
                    "codigo": cod,
                    "mensagem": (
                        f"{cod} exige {min_c:g} créditos integralizados "
                        f"(atual: {creditos_int:g})."
                    ),
                }
            )
        coreq_faltando = [c for c in node["coreqs"] if c not in aprovadas and c not in cursando]
        if coreq_faltando:
            alertas.append(
                {
                    "nivel": "warn",
                    "tipo": "coreq_pendente",
                    "codigo": cod,
                    "mensagem": (
                        f"{cod}: co-requisito(s) ausente(s) na grade/histórico: "
                        f"{', '.join(coreq_faltando)}."
                    ),
                }
            )
    return alertas


# ---- Importadores flexíveis (JSON, CSV, Planilha/Tabela UFJF/DCC) ----


def parse_prereqs_json(raw: Any) -> list[dict[str, Any]]:
    data = json.loads(raw) if isinstance(raw, str) else raw
    if isinstance(data, dict):
        items = (
            data.get("obrigatorias")
            or data.get("disciplinas")
            or data.get("nodes")
            or data.get("itens")
            or []
        )
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("JSON de obrigatórias deve ser uma lista ou objeto com 'obrigatorias'.")
    return [normalizar_obrigatoria(it) for it in items]


def parse_prereqs_csv(raw_text: str) -> list[dict[str, Any]]:
    text = str(raw_text or "").lstrip("\ufeff").strip()
    if not text:
        return []
    first = text.splitlines()[0]
    if "\t" in first:
        delimiter = "\t"
    elif first.count(";") > first.count(","):
        delimiter = ";"
    else:
        delimiter = ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise ValueError("CSV vazio ou sem cabeçalho.")

    items: list[dict[str, Any]] = []
    for row in reader:
        norm_row = {
            str(k or "").strip().lower().replace("-", "_").replace(" ", "_"): (
                v.strip() if isinstance(v, str) else v
            )
            for k, v in row.items()
            if k is not None
        }
        if not any(norm_row.values()):
            continue
        # Normaliza nomes comuns em planilhas UFJF/SIGA
        mapped: dict[str, Any] = dict(norm_row)
        for alias in ("código", "cod_disciplina", "código_disciplina"):
            if alias in norm_row and not mapped.get("codigo"):
                mapped["codigo"] = norm_row[alias]
        for alias in ("período", "periodo_sugerido", "semestre", "etapa"):
            if alias in norm_row and not mapped.get("periodo_sugerido"):
                mapped["periodo_sugerido"] = norm_row[alias]
        for alias in ("créditos", "cr", "cred"):
            if alias in norm_row and not mapped.get("creditos"):
                mapped["creditos"] = norm_row[alias]
        for alias in ("pré_requisitos", "pre_requisitos", "prerequisitos", "pré-requisitos"):
            if alias in norm_row and "prereqs" not in mapped:
                mapped["prereqs"] = norm_row[alias]
        for alias in ("co_requisitos", "corequisitos", "co-requisitos"):
            if alias in norm_row and "coreqs" not in mapped:
                mapped["coreqs"] = norm_row[alias]
        items.append(normalizar_obrigatoria(mapped))
    return items


def parse_planilha_ufjf(raw_text: str, *, curso_padrao: str = "UFJF") -> list[dict[str, Any]]:
    """Parser tolerante para tabelas copiadas do site da UFJF / SIGA / DCC.

    Suporta:
    - Cabeçalhos de período ("1º Período", "2° Semestre")
    - Linhas tabuladas (TSV) ou separadas por '|' / ';' / ' - '
    - Rótulos inline como "Pré-req: MAT154, MAT155", "Co-req: DCC119", "60h" ou "4 cr"
    """
    text = str(raw_text or "").lstrip("\ufeff").strip()
    if not text:
        return []

    # Se a primeira linha parecer cabeçalho CSV/TSV estruturado, delega para parse_prereqs_csv
    first_low = text.splitlines()[0].lower()
    if any(k in first_low for k in ("codigo", "código")) and any(
        sep in first_low for sep in ("\t", ";", ",")
    ):
        return parse_prereqs_csv(text)

    periodo_atual = 1
    items: list[dict[str, Any]] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_per = _PERIODO_HEADING_RE.match(line)
        if m_per and not _CODE_TOKEN_RE.search(line):
            periodo_atual = max(1, min(12, int(m_per.group(1))))
            continue

        codes_in_line = _CODE_TOKEN_RE.findall(line.upper())
        if not codes_in_line:
            continue

        # Detecta colunas por TAB ou PIPE
        if "\t" in line or "|" in line:
            sep = "\t" if "\t" in line else "|"
            cols = [c.strip() for c in line.split(sep) if c.strip() != "" or sep == "\t"]
            # Encontra coluna com código
            cod_idx = -1
            codigo = ""
            for idx, col in enumerate(cols):
                found = _CODE_TOKEN_RE.findall(col.upper())
                if found:
                    cod_idx = idx
                    codigo = found[0]
                    break
            if not codigo:
                continue

            # Período antes do código (se houver número isolado)
            per_item = periodo_atual
            if cod_idx > 0:
                m_num = re.search(r"\d+", cols[0])
                if m_num:
                    per_item = max(1, min(12, int(m_num.group(0))))

            nome = cols[cod_idx + 1] if cod_idx + 1 < len(cols) else codigo
            rest_cols = cols[cod_idx + 2 :]
            creditos = 4.0
            prereqs: list[Any] = []
            coreqs: list[str] = []
            min_cred = 0.0

            for col in rest_cols:
                low = col.lower()
                m_ch = re.match(r"^\s*(\d+)\s*h(?:oras?)?\s*$", low)
                m_cr = re.match(r"^\s*(\d+(?:[.,]\d+)?)\s*(?:cr(?:[eé]ditos?)?)?\s*$", low)
                if m_ch:
                    creditos = round(int(m_ch.group(1)) / 15.0, 2)
                elif m_cr and float(m_cr.group(1).replace(",", ".")) <= 12:
                    creditos = float(m_cr.group(1).replace(",", "."))
                elif "co-req" in low or "coreq" in low:
                    coreqs.extend(_parse_code_list(col, exclude=codigo))
                elif "crédito" in low or "credito" in low:
                    m_mc = re.search(r"\d+", col)
                    if m_mc:
                        min_cred = float(m_mc.group(0))
                else:
                    prereqs.extend(_parse_prereq_list(col, exclude=codigo))

            items.append(
                normalizar_obrigatoria(
                    {
                        "codigo": codigo,
                        "nome": nome or codigo,
                        "curso": curso_padrao,
                        "periodo_sugerido": per_item,
                        "creditos": creditos,
                        "prereqs": prereqs,
                        "coreqs": coreqs,
                        "min_creditos": min_cred,
                    }
                )
            )
            continue

        # Linha livre: "MAT156 - Cálculo II (60h) - Pré-req: MAT154, MAT155; Co-req: MAT158"
        codigo = codes_in_line[0]
        after_code = line[line.upper().find(codigo) + len(codigo) :].strip(" -–—:\t")

        prereqs = []
        coreqs = []
        min_cred = 0.0
        creditos = 4.0

        m_co = re.search(r"co[\s-]*req(?:uisitos?)?\s*[:=]?\s*([^;|\n]+)", after_code, re.I)
        if m_co:
            coreqs = _parse_code_list(m_co.group(1), exclude=codigo)
            after_code = after_code[: m_co.start()] + " " + after_code[m_co.end() :]

        m_pr = re.search(r"pr[eé][\s-]*req(?:uisitos?)?\s*[:=]?\s*([^;\n]+)", after_code, re.I)
        if m_pr:
            prereqs = _parse_prereq_list(m_pr.group(1), exclude=codigo)
            after_code = after_code[: m_pr.start()] + " " + after_code[m_pr.end() :]

        m_mc = re.search(r"(\d+)\s*cr[eé]ditos?\s*m[ií]n", after_code, re.I)
        if m_mc:
            min_cred = float(m_mc.group(1))
            after_code = after_code[: m_mc.start()] + " " + after_code[m_mc.end() :]

        m_ch = re.search(r"\(?\s*(\d{2,3})\s*h(?:oras?)?\s*\)?", after_code, re.I)
        if m_ch:
            creditos = round(int(m_ch.group(1)) / 15.0, 2)
            after_code = after_code[: m_ch.start()] + " " + after_code[m_ch.end() :]

        nome = re.sub(r"\s+", " ", after_code).strip(" -–—;:,()") or codigo
        items.append(
            normalizar_obrigatoria(
                {
                    "codigo": codigo,
                    "nome": nome,
                    "curso": curso_padrao,
                    "periodo_sugerido": periodo_atual,
                    "creditos": creditos,
                    "prereqs": prereqs,
                    "coreqs": coreqs,
                    "min_creditos": min_cred,
                }
            )
        )

    return items


def importar_prereqs_auto(
    conteudo: Any,
    *,
    formato: str = "auto",
    curso_padrao: str = "UFJF",
) -> list[dict[str, Any]]:
    """Detecta automaticamente JSON, CSV ou planilha/texto UFJF e normaliza."""
    fmt = str(formato or "auto").strip().lower()
    if fmt == "json" or isinstance(conteudo, (list, dict)):
        return parse_prereqs_json(conteudo)
    text = str(conteudo or "").strip()
    if not text:
        return []
    if fmt == "auto" and (text.startswith("{") or text.startswith("[")):
        return parse_prereqs_json(text)
    if fmt == "csv":
        return parse_prereqs_csv(text)
    if fmt in ("ufjf", "planilha", "tabela", "dcc"):
        return parse_planilha_ufjf(text, curso_padrao=curso_padrao)
    # Auto fallback: tenta planilha UFJF (que já delega CSV/TSV com cabeçalho)
    return parse_planilha_ufjf(text, curso_padrao=curso_padrao)


# ---- Persistência SQLite ----


def _row_to_obrigatoria(row: Any) -> dict[str, Any]:
    keys = set(row.keys())
    cursos = json.loads(row["cursos_json"] or "[]") if "cursos_json" in keys else []
    if not cursos and row["curso"]:
        cursos = [c.strip() for c in str(row["curso"]).split("/") if c.strip()]
    return {
        "codigo": row["codigo"],
        "nome": row["nome"],
        "curso": row["curso"],
        "cursos": cursos,
        "periodo_sugerido": int(row["periodo_sugerido"]),
        "creditos": float(row["creditos"]),
        "obrigatoria": bool(row["obrigatoria"]),
        "prereqs": json.loads(row["prereqs_json"] or "[]"),
        "coreqs": json.loads(row["coreqs_json"] or "[]"),
        "min_creditos": float(row["min_creditos"] or 0.0),
        "status_manual": row["status_manual"] or "",
        "requer_confirmacao_siga": (
            bool(row["requer_confirmacao_siga"]) if "requer_confirmacao_siga" in keys else False
        ),
        "status_verificacao": (
            row["status_verificacao"] or "" if "status_verificacao" in keys else ""
        ),
        "observacao": row["observacao"] or "" if "observacao" in keys else "",
        "fonte": row["fonte"] or "" if "fonte" in keys else "",
        "atualizado_em": row["atualizado_em"],
    }


def listar_obrigatorias_db(db: GradeDB) -> list[dict[str, Any]]:
    rows = db.conn.execute(
        """
        SELECT codigo, nome, curso, cursos_json, periodo_sugerido, creditos, obrigatoria,
               prereqs_json, coreqs_json, min_creditos, status_manual,
               requer_confirmacao_siga, status_verificacao, observacao, fonte, atualizado_em
        FROM obrigatorias_curso
        ORDER BY CASE WHEN periodo_sugerido <= 0 THEN 99 ELSE periodo_sugerido END ASC, codigo ASC
        """
    ).fetchall()
    return [_row_to_obrigatoria(r) for r in rows]


def salvar_obrigatoria_db(db: GradeDB, raw: dict[str, Any]) -> dict[str, Any]:
    item = normalizar_obrigatoria(raw)
    now = _now_iso()
    with db._lock, db.conn:
        db.conn.execute(
            """
            INSERT INTO obrigatorias_curso (
                codigo, nome, curso, cursos_json, periodo_sugerido, creditos, obrigatoria,
                prereqs_json, coreqs_json, min_creditos, status_manual,
                requer_confirmacao_siga, status_verificacao, observacao, fonte, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(codigo) DO UPDATE SET
                nome = excluded.nome,
                curso = excluded.curso,
                cursos_json = excluded.cursos_json,
                periodo_sugerido = excluded.periodo_sugerido,
                creditos = excluded.creditos,
                obrigatoria = excluded.obrigatoria,
                prereqs_json = excluded.prereqs_json,
                coreqs_json = excluded.coreqs_json,
                min_creditos = excluded.min_creditos,
                status_manual = excluded.status_manual,
                requer_confirmacao_siga = excluded.requer_confirmacao_siga,
                status_verificacao = excluded.status_verificacao,
                observacao = excluded.observacao,
                fonte = excluded.fonte,
                atualizado_em = excluded.atualizado_em
            """,
            (
                item["codigo"],
                item["nome"],
                item["curso"],
                json.dumps(item["cursos"], ensure_ascii=False),
                item["periodo_sugerido"],
                item["creditos"],
                1 if item["obrigatoria"] else 0,
                json.dumps(item["prereqs"], ensure_ascii=False),
                json.dumps(item["coreqs"], ensure_ascii=False),
                item["min_creditos"],
                item["status_manual"],
                1 if item["requer_confirmacao_siga"] else 0,
                item["status_verificacao"],
                item["observacao"],
                item["fonte"],
                now,
            ),
        )
        row = db.conn.execute(
            "SELECT * FROM obrigatorias_curso WHERE codigo = ?", (item["codigo"],)
        ).fetchone()
    assert row is not None
    return _row_to_obrigatoria(row)


def atualizar_obrigatoria_db(
    db: GradeDB, codigo: str, patch: dict[str, Any]
) -> dict[str, Any] | None:
    cod_up = str(codigo or "").strip().upper()
    row = db.conn.execute(
        "SELECT * FROM obrigatorias_curso WHERE codigo = ?", (cod_up,)
    ).fetchone()
    if not row:
        return None
    current = _row_to_obrigatoria(row)
    merged = {**current, **patch, "codigo": cod_up}
    if "status" in patch and "status_manual" not in patch:
        merged["status_manual"] = patch["status"]
    return salvar_obrigatoria_db(db, merged)


def deletar_obrigatoria_db(db: GradeDB, codigo: str) -> bool:
    cod_up = str(codigo or "").strip().upper()
    with db._lock, db.conn:
        cur = db.conn.execute(
            "DELETE FROM obrigatorias_curso WHERE codigo = ?", (cod_up,)
        )
        return cur.rowcount > 0


def importar_obrigatorias_db(
    db: GradeDB,
    itens: list[dict[str, Any]],
    *,
    modo: str = "merge",
) -> int:
    normalized = [normalizar_obrigatoria(it) for it in itens]
    now = _now_iso()
    with db._lock, db.conn:
        if modo == "replace":
            db.conn.execute("DELETE FROM obrigatorias_curso")
        db.conn.executemany(
            """
            INSERT INTO obrigatorias_curso (
                codigo, nome, curso, cursos_json, periodo_sugerido, creditos, obrigatoria,
                prereqs_json, coreqs_json, min_creditos, status_manual,
                requer_confirmacao_siga, status_verificacao, observacao, fonte, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(codigo) DO UPDATE SET
                nome = excluded.nome,
                curso = excluded.curso,
                cursos_json = excluded.cursos_json,
                periodo_sugerido = excluded.periodo_sugerido,
                creditos = excluded.creditos,
                obrigatoria = excluded.obrigatoria,
                prereqs_json = excluded.prereqs_json,
                coreqs_json = excluded.coreqs_json,
                min_creditos = excluded.min_creditos,
                status_manual = excluded.status_manual,
                requer_confirmacao_siga = excluded.requer_confirmacao_siga,
                status_verificacao = excluded.status_verificacao,
                observacao = excluded.observacao,
                fonte = excluded.fonte,
                atualizado_em = excluded.atualizado_em
            """,
            [
                (
                    it["codigo"],
                    it["nome"],
                    it["curso"],
                    json.dumps(it["cursos"], ensure_ascii=False),
                    it["periodo_sugerido"],
                    it["creditos"],
                    1 if it["obrigatoria"] else 0,
                    json.dumps(it["prereqs"], ensure_ascii=False),
                    json.dumps(it["coreqs"], ensure_ascii=False),
                    it["min_creditos"],
                    it["status_manual"],
                    1 if it["requer_confirmacao_siga"] else 0,
                    it["status_verificacao"],
                    it["observacao"],
                    it["fonte"],
                    now,
                )
                for it in normalized
            ],
        )
    return len(normalized)


def carregar_catalogo_ufjf_dcc(path: Path | None = None) -> list[dict[str, Any]]:
    """Carrega e normaliza o catálogo validado UFJF/DCC (54 disciplinas)."""
    target = path or CATALOGO_UFJF_DCC_PATH
    raw_text = target.read_text(encoding="utf-8")
    return parse_prereqs_json(raw_text)


def seed_catalogo_ufjf_dcc_db(db: GradeDB, *, modo: str = "replace") -> int:
    """Importa o catálogo oficial UFJF/DCC (54 disciplinas) no SQLite."""
    itens = carregar_catalogo_ufjf_dcc()
    return importar_obrigatorias_db(db, itens, modo=modo)


def seed_catalogo_inicial_db(db: GradeDB, *, force: bool = False) -> int:
    """Popula o catálogo inicial BCX/Estatística/DCC se vazio (ou se force=True)."""
    with db._lock:
        count = int(db.conn.execute("SELECT COUNT(*) FROM obrigatorias_curso").fetchone()[0])
        if count > 0 and not force:
            return 0
        return importar_obrigatorias_db(
            db,
            CATALOGO_INICIAL_UFJF,
            modo="replace" if force else "merge",
        )
