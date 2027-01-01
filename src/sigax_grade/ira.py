"""Calculadora oficial do IRA da UFJF (0–100), simulação 'E se?' e persistência SQLite."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from datetime import UTC, datetime
from typing import Any

from sigax_grade.db import GradeDB

STATUS_VALIDOS = ("aprovada", "reprovada", "cursando", "dispensada", "trancada")
STATUS_ENTRAM_IRA = frozenset({"aprovada", "reprovada"})
STATUS_INTEGRALIZAM = frozenset({"aprovada", "dispensada"})
DEFAULT_META_CREDITOS = 160.0

_STATUS_ALIASES: dict[str, str] = {
    "aprovada": "aprovada",
    "aprovado": "aprovada",
    "aprov": "aprovada",
    "apr": "aprovada",
    "ap": "aprovada",
    "reprovada": "reprovada",
    "reprovado": "reprovada",
    "reprovada_nota": "reprovada",
    "reprovado_nota": "reprovada",
    "reprovada_freq": "reprovada",
    "reprovado_freq": "reprovada",
    "reprovada_frequencia": "reprovada",
    "reprovada por nota": "reprovada",
    "reprovada por frequencia": "reprovada",
    "reprovada por frequência": "reprovada",
    "reprov": "reprovada",
    "rep": "reprovada",
    "rn": "reprovada",
    "rf": "reprovada",
    "cursando": "cursando",
    "matriculado": "cursando",
    "matriculada": "cursando",
    "em curso": "cursando",
    "cur": "cursando",
    "dispensada": "dispensada",
    "dispensado": "dispensada",
    "disp": "dispensada",
    "aproveitamento": "dispensada",
    "aproveitada": "dispensada",
    "equivalencia": "dispensada",
    "equivalência": "dispensada",
    "trancada": "trancada",
    "trancado": "trancada",
    "trancamento": "trancada",
    "tr": "trancada",
    "cancelada": "trancada",
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _parse_float(val: Any, *, field: str) -> float:
    if isinstance(val, bool):
        raise ValueError(f"Campo '{field}' inválido.")
    text = str(val).strip().replace(",", ".")
    if not text:
        raise ValueError(f"Campo '{field}' vazio.")
    try:
        num = float(text)
    except ValueError as exc:
        raise ValueError(f"Campo '{field}' numérico inválido: {val!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"Campo '{field}' deve ser um número finito: {val!r}")
    return num


def normalizar_status(raw: Any) -> str:
    key = str(raw or "").strip().lower()
    if key in _STATUS_ALIASES:
        return _STATUS_ALIASES[key]
    raise ValueError(
        f"Status inválido: {raw!r}. Use um de: {', '.join(STATUS_VALIDOS)}."
    )


def normalizar_item_historico(raw: dict[str, Any]) -> dict[str, Any]:
    """Valida e normaliza um registro de histórico acadêmico (escala 0–100 UFJF)."""
    if not isinstance(raw, dict):
        raise ValueError("Item do histórico deve ser um objeto.")

    codigo = str(
        raw.get("codigo")
        or raw.get("cod")
        or raw.get("disciplina")
        or ""
    ).strip().upper()
    if not codigo:
        raise ValueError("Código da disciplina é obrigatório.")

    nome = str(raw.get("nome") or raw.get("nome_disciplina") or codigo).strip()
    status = normalizar_status(raw.get("status") or raw.get("situacao") or "aprovada")

    cred_raw = raw.get("creditos")
    if cred_raw in (None, ""):
        cred_raw = raw.get("cred")
    ch_raw = raw.get("carga_horaria")
    if ch_raw in (None, ""):
        ch_raw = raw.get("ch")

    if cred_raw not in (None, ""):
        creditos = _parse_float(cred_raw, field="creditos")
        if creditos <= 0:
            raise ValueError("Créditos devem ser maiores que zero.")
        carga_horaria = (
            int(round(_parse_float(ch_raw, field="carga_horaria")))
            if ch_raw not in (None, "")
            else int(round(creditos * 15))
        )
    elif ch_raw not in (None, ""):
        carga_horaria = int(round(_parse_float(ch_raw, field="carga_horaria")))
        if carga_horaria <= 0:
            raise ValueError("Carga horária deve ser maior que zero.")
        creditos = round(carga_horaria / 15.0, 2)
    else:
        creditos = 4.0
        carga_horaria = 60

    nota_raw = raw.get("nota")
    if nota_raw in (None, ""):
        nota_raw = raw.get("media")
    if nota_raw in (None, ""):
        nota_raw = raw.get("nota_esperada")

    nota: float | None
    if status in ("trancada", "dispensada"):
        nota = None
    elif status == "cursando":
        if nota_raw in (None, ""):
            nota = None
        else:
            nota = _parse_float(nota_raw, field="nota")
            if not (0.0 <= nota <= 100.0):
                raise ValueError("Nota deve estar entre 0 e 100.")
    elif status == "reprovada":
        if nota_raw in (None, ""):
            # Reprovação por frequência sem nota registrada entra com 0 no IRA da UFJF
            nota = 0.0
        else:
            nota = _parse_float(nota_raw, field="nota")
            if not (0.0 <= nota <= 100.0):
                raise ValueError("Nota deve estar entre 0 e 100.")
    else:  # aprovada
        if nota_raw in (None, ""):
            raise ValueError(f"Disciplina aprovada ({codigo}) exige nota entre 0 e 100.")
        nota = _parse_float(nota_raw, field="nota")
        if not (0.0 <= nota <= 100.0):
            raise ValueError("Nota deve estar entre 0 e 100.")

    periodo = str(raw.get("periodo") or raw.get("semestre") or "").strip()

    return {
        "codigo": codigo,
        "nome": nome,
        "creditos": round(creditos, 2),
        "carga_horaria": carga_horaria,
        "nota": round(nota, 2) if nota is not None else None,
        "status": status,
        "periodo": periodo,
    }


def _periodo_sort_key(periodo: str) -> tuple[int, int, str]:
    m = re.match(r"^\s*(\d{4})\D+(\d+)\s*$", periodo or "")
    if m:
        return (int(m.group(1)), int(m.group(2)), periodo)
    return (9999, 99, periodo or "")


def calcular_ira(
    historico: list[dict[str, Any]],
    *,
    meta_creditos: float = DEFAULT_META_CREDITOS,
) -> dict[str, Any]:
    """Calcula o IRA oficial da UFJF (0–100) e estatísticas de integralização.

    Fórmula UFJF: IRA = soma(nota_i * creditos_i) / soma(creditos_i)
    - Entram na fórmula: 'aprovada' e 'reprovada' (nota ou frequência).
    - NÃO entram no denominador: 'trancada', 'dispensada' e 'cursando'.
    - Integralizam créditos do curso: 'aprovada' e 'dispensada' (sem dupla contagem por código).
    """
    soma_ponderada = 0.0
    creditos_ira = 0.0
    creditos_aprovados_raw = 0.0
    creditos_reprovados = 0.0
    creditos_dispensados_raw = 0.0
    creditos_trancados = 0.0
    creditos_cursando = 0.0

    # Evita dupla contagem caso o aluno tenha registro duplicado de código aprovado/dispensado
    integralizados_por_codigo: dict[str, float] = {}
    por_periodo: dict[str, list[tuple[float, float]]] = {}
    contagem_status: dict[str, int] = {s: 0 for s in STATUS_VALIDOS}

    for raw in historico:
        status = str(raw.get("status") or "aprovada").strip().lower()
        if status not in STATUS_VALIDOS:
            status = normalizar_status(status)
        contagem_status[status] = contagem_status.get(status, 0) + 1

        cred_val = raw.get("creditos")
        cred = 0.0 if cred_val in (None, "") else _parse_float(cred_val, field="creditos")
        if cred <= 0:
            continue
        cod = str(raw.get("codigo") or "").strip().upper()

        if status in STATUS_ENTRAM_IRA:
            nota_raw = raw.get("nota")
            nota_val = (
                0.0 if nota_raw in (None, "") else _parse_float(nota_raw, field="nota")
            )
            soma_ponderada += nota_val * cred
            creditos_ira += cred
            per = str(raw.get("periodo") or "Sem período").strip() or "Sem período"
            por_periodo.setdefault(per, []).append((nota_val, cred))

        if status == "aprovada":
            creditos_aprovados_raw += cred
            if cod:
                integralizados_por_codigo[cod] = max(integralizados_por_codigo.get(cod, 0.0), cred)
        elif status == "dispensada":
            creditos_dispensados_raw += cred
            if cod:
                integralizados_por_codigo[cod] = max(integralizados_por_codigo.get(cod, 0.0), cred)
        elif status == "reprovada":
            creditos_reprovados += cred
        elif status == "trancada":
            creditos_trancados += cred
        elif status == "cursando":
            creditos_cursando += cred

    ira_atual = round(soma_ponderada / creditos_ira, 2) if creditos_ira > 0 else 0.0
    creditos_integralizados = round(sum(integralizados_por_codigo.values()), 2)
    meta = max(0.0, _parse_float(meta_creditos, field="meta_creditos"))
    creditos_faltantes = round(max(meta - creditos_integralizados, 0.0), 2)
    percentual = round(min(100.0, (creditos_integralizados / meta) * 100.0), 1) if meta > 0 else 0.0

    # Evolução cronológica por período (IRA do semestre + IRA acumulado)
    evolucao: list[dict[str, Any]] = []
    acum_pond = 0.0
    acum_cred = 0.0
    for per in sorted(por_periodo.keys(), key=_periodo_sort_key):
        itens = por_periodo[per]
        p_pond = sum(n * c for n, c in itens)
        p_cred = sum(c for _, c in itens)
        acum_pond += p_pond
        acum_cred += p_cred
        evolucao.append(
            {
                "periodo": per,
                "creditos_periodo": round(p_cred, 2),
                "ira_periodo": round(p_pond / p_cred, 2) if p_cred > 0 else 0.0,
                "ira_acumulado": round(acum_pond / acum_cred, 2) if acum_cred > 0 else 0.0,
                "disciplinas": len(itens),
            }
        )

    return {
        "ira_atual": ira_atual,
        "soma_ponderada": round(soma_ponderada, 2),
        "creditos_ira": round(creditos_ira, 2),
        "creditos_aprovados": round(creditos_aprovados_raw, 2),
        "creditos_dispensados": round(creditos_dispensados_raw, 2),
        "creditos_integralizados": creditos_integralizados,
        "creditos_reprovados": round(creditos_reprovados, 2),
        "creditos_trancados": round(creditos_trancados, 2),
        "creditos_cursando": round(creditos_cursando, 2),
        "meta_creditos": round(meta, 2),
        "creditos_faltantes": creditos_faltantes,
        "percentual_concluido": percentual,
        "total_registros": len(historico),
        "contagem_status": contagem_status,
        "evolucao_por_periodo": evolucao,
    }


def simular_ira(
    historico: list[dict[str, Any]],
    simulacoes: list[dict[str, Any]],
    *,
    meta_creditos: float = DEFAULT_META_CREDITOS,
    meta_ira: float | None = None,
) -> dict[str, Any]:
    """Simula o impacto 'E se?' de disciplinas hipotéticas/atuais sobre o IRA."""
    base = calcular_ira(historico, meta_creditos=meta_creditos)
    # Recalcula soma ponderada e créditos sem arredondamento prévio para evitar deriva
    base_pond = 0.0
    base_cred = 0.0
    integralizados_sim: dict[str, float] = {}
    for h in historico:
        st = normalizar_status(h.get("status") or "aprovada")
        c_raw = h.get("creditos")
        c_val = 0.0 if c_raw in (None, "") else _parse_float(c_raw, field="creditos")
        if c_val <= 0:
            continue
        h_cod = str(h.get("codigo") or "").strip().upper()
        if st in STATUS_ENTRAM_IRA:
            n_raw = h.get("nota")
            n_val = 0.0 if n_raw in (None, "") else _parse_float(n_raw, field="nota")
            base_pond += n_val * c_val
            base_cred += c_val
        if st in STATUS_INTEGRALIZAM and h_cod:
            integralizados_sim[h_cod] = max(integralizados_sim.get(h_cod, 0.0), c_val)

    sim_pond = 0.0
    sim_cred = 0.0
    extra_int_sem_cod = 0.0
    itens_detalhes: list[dict[str, Any]] = []

    for raw in simulacoes or []:
        if not isinstance(raw, dict):
            continue
        status_raw = raw.get("status") or "aprovada"
        status = normalizar_status(status_raw)
        if status == "cursando":
            # Na simulação "E se?", disciplina marcada como cursando entra como projetada
            status = "aprovada"
        raw_cod = str(raw.get("codigo") or "").strip().upper()
        cod = raw_cod or "SIM"
        nome = str(raw.get("nome") or cod).strip()
        cred_raw = raw.get("creditos")
        if cred_raw in (None, ""):
            ch_raw = raw.get("carga_horaria") or 60
            cred = round(_parse_float(ch_raw, field="carga_horaria") / 15.0, 2)
        else:
            cred = _parse_float(cred_raw, field="creditos")
        if cred <= 0:
            raise ValueError(f"Créditos inválidos na simulação para {cod}.")

        if status in ("trancada", "dispensada"):
            nota_val = None
            entra = False
            if status == "dispensada":
                if raw_cod:
                    integralizados_sim[raw_cod] = max(integralizados_sim.get(raw_cod, 0.0), cred)
                else:
                    extra_int_sem_cod += cred
        else:
            nota_raw = raw.get("nota_esperada")
            if nota_raw in (None, ""):
                nota_raw = raw.get("nota")
            if nota_raw in (None, ""):
                nota_val = 0.0 if status == "reprovada" else 80.0
            else:
                nota_val = _parse_float(nota_raw, field="nota_esperada")
            if not (0.0 <= nota_val <= 100.0):
                raise ValueError(f"Nota simulada fora da faixa 0–100 para {cod}: {nota_val}")
            entra = True
            sim_pond += nota_val * cred
            sim_cred += cred
            if status == "aprovada":
                if raw_cod:
                    integralizados_sim[raw_cod] = max(integralizados_sim.get(raw_cod, 0.0), cred)
                else:
                    extra_int_sem_cod += cred

        impacto_individual = 0.0
        if entra and (base_cred + cred) > 0:
            ira_so_essa = (base_pond + (nota_val or 0.0) * cred) / (base_cred + cred)
            impacto_individual = round(ira_so_essa - base["ira_atual"], 2)

        itens_detalhes.append(
            {
                "codigo": cod,
                "nome": nome,
                "creditos": round(cred, 2),
                "nota_esperada": round(nota_val, 2) if nota_val is not None else None,
                "status": status,
                "entra_no_ira": entra,
                "impacto_individual": impacto_individual,
            }
        )

    total_cred_sim = base_cred + sim_cred
    ira_simulado = (
        round((base_pond + sim_pond) / total_cred_sim, 2) if total_cred_sim > 0 else 0.0
    )
    delta_ira = round(ira_simulado - base["ira_atual"], 2)
    ira_semestre_sim = round(sim_pond / sim_cred, 2) if sim_cred > 0 else 0.0

    meta_info: dict[str, Any] | None = None
    if meta_ira is not None:
        alvo = _parse_float(meta_ira, field="meta_ira")
        if not (0.0 <= alvo <= 100.0):
            raise ValueError("Meta de IRA deve estar entre 0 e 100.")
        if sim_cred > 0:
            needed = ((alvo * total_cred_sim) - base_pond) / sim_cred
            meta_info = {
                "meta_ira": round(alvo, 2),
                "nota_media_necessaria": round(needed, 2),
                "viavel": 0.0 <= needed <= 100.0,
            }
        else:
            meta_info = {
                "meta_ira": round(alvo, 2),
                "nota_media_necessaria": None,
                "viavel": base["ira_atual"] >= alvo,
            }

    return {
        "ira_atual": base["ira_atual"],
        "ira_simulado": ira_simulado,
        "delta_ira": delta_ira,
        "ira_semestre_simulado": ira_semestre_sim,
        "creditos_atuais_ira": base["creditos_ira"],
        "creditos_simulados_ira": round(sim_cred, 2),
        "novo_total_creditos_ira": round(total_cred_sim, 2),
        "creditos_integralizados_simulados": round(
            sum(integralizados_sim.values()) + extra_int_sem_cod, 2
        ),
        "itens": itens_detalhes,
        "meta_info": meta_info,
    }


# ---- Importação / Exportação JSON e CSV ----


def exportar_historico_json(historico: list[dict[str, Any]]) -> str:
    clean = [
        {
            "codigo": h["codigo"],
            "nome": h["nome"],
            "creditos": h["creditos"],
            "carga_horaria": h["carga_horaria"],
            "nota": h["nota"],
            "status": h["status"],
            "periodo": h["periodo"],
        }
        for h in historico
    ]
    return json.dumps({"historico": clean}, ensure_ascii=False, indent=2) + "\n"


def exportar_historico_csv(historico: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["codigo", "nome", "creditos", "carga_horaria", "nota", "status", "periodo"])
    for h in historico:
        writer.writerow(
            [
                h["codigo"],
                h["nome"],
                h["creditos"],
                h["carga_horaria"],
                "" if h["nota"] is None else h["nota"],
                h["status"],
                h["periodo"],
            ]
        )
    return buf.getvalue()


def parse_historico_json(raw: Any) -> list[dict[str, Any]]:
    data = json.loads(raw) if isinstance(raw, str) else raw
    if isinstance(data, dict):
        items = data.get("historico") or data.get("itens") or data.get("disciplinas") or []
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("JSON de histórico deve ser uma lista ou objeto com chave 'historico'.")
    return [normalizar_item_historico(it) for it in items]


_CSV_HEADER_ALIASES: dict[str, str] = {
    "código": "codigo",
    "cod": "codigo",
    "cod_disciplina": "codigo",
    "código_disciplina": "codigo",
    "disciplina": "codigo",
    "créditos": "creditos",
    "cred": "creditos",
    "cr": "creditos",
    "ch": "carga_horaria",
    "período": "periodo",
    "semestre": "periodo",
    "média": "nota",
    "media": "nota",
    "situação": "status",
    "situacao": "status",
}


def parse_historico_csv(raw_text: str) -> list[dict[str, Any]]:
    text = str(raw_text or "").lstrip("\ufeff").strip()
    if not text:
        return []
    first_line = text.splitlines()[0]
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise ValueError("CSV vazio ou sem cabeçalho.")

    items: list[dict[str, Any]] = []
    for row in reader:
        norm_row = {
            str(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v)
            for k, v in row.items()
            if k is not None
        }
        if not any(norm_row.values()):
            continue
        mapped = dict(norm_row)
        for alias, canon in _CSV_HEADER_ALIASES.items():
            if alias in norm_row and mapped.get(canon) in (None, ""):
                mapped[canon] = norm_row[alias]
        items.append(normalizar_item_historico(mapped))
    return items


# ---- Persistência SQLite ----


def listar_historico_db(db: GradeDB) -> list[dict[str, Any]]:
    rows = db.conn.execute(
        """
        SELECT id, codigo, nome, creditos, carga_horaria, nota, status, periodo, atualizado_em
        FROM historico_academico
        ORDER BY periodo DESC, codigo ASC
        """
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "codigo": r["codigo"],
            "nome": r["nome"],
            "creditos": float(r["creditos"]),
            "carga_horaria": int(r["carga_horaria"]),
            "nota": float(r["nota"]) if r["nota"] is not None else None,
            "status": r["status"],
            "periodo": r["periodo"],
            "atualizado_em": r["atualizado_em"],
        }
        for r in rows
    ]


def salvar_item_historico_db(db: GradeDB, raw: dict[str, Any]) -> dict[str, Any]:
    item = normalizar_item_historico(raw)
    now = _now_iso()
    with db._lock, db.conn:
        db.conn.execute(
            """
            INSERT INTO historico_academico (
                codigo, nome, creditos, carga_horaria, nota, status, periodo, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(codigo, periodo) DO UPDATE SET
                nome = excluded.nome,
                creditos = excluded.creditos,
                carga_horaria = excluded.carga_horaria,
                nota = excluded.nota,
                status = excluded.status,
                atualizado_em = excluded.atualizado_em
            """,
            (
                item["codigo"],
                item["nome"],
                item["creditos"],
                item["carga_horaria"],
                item["nota"],
                item["status"],
                item["periodo"],
                now,
            ),
        )
        row = db.conn.execute(
            """
            SELECT id, codigo, nome, creditos, carga_horaria, nota, status, periodo, atualizado_em
            FROM historico_academico
            WHERE codigo = ? AND periodo = ?
            """,
            (item["codigo"], item["periodo"]),
        ).fetchone()
    assert row is not None
    return {
        "id": int(row["id"]),
        "codigo": row["codigo"],
        "nome": row["nome"],
        "creditos": float(row["creditos"]),
        "carga_horaria": int(row["carga_horaria"]),
        "nota": float(row["nota"]) if row["nota"] is not None else None,
        "status": row["status"],
        "periodo": row["periodo"],
        "atualizado_em": row["atualizado_em"],
    }


def atualizar_item_historico_db(
    db: GradeDB, item_id: int, raw: dict[str, Any]
) -> dict[str, Any] | None:
    existing = db.conn.execute(
        "SELECT * FROM historico_academico WHERE id = ?", (int(item_id),)
    ).fetchone()
    if not existing:
        return None
    merged = {
        "codigo": raw.get("codigo", existing["codigo"]),
        "nome": raw.get("nome", existing["nome"]),
        "creditos": raw.get("creditos", existing["creditos"]),
        "carga_horaria": raw.get("carga_horaria", existing["carga_horaria"]),
        "nota": raw["nota"] if "nota" in raw else existing["nota"],
        "status": raw.get("status", existing["status"]),
        "periodo": raw.get("periodo", existing["periodo"]),
    }
    item = normalizar_item_historico(merged)
    now = _now_iso()
    with db._lock, db.conn:
        db.conn.execute(
            """
            UPDATE historico_academico
            SET codigo = ?, nome = ?, creditos = ?, carga_horaria = ?,
                nota = ?, status = ?, periodo = ?, atualizado_em = ?
            WHERE id = ?
            """,
            (
                item["codigo"],
                item["nome"],
                item["creditos"],
                item["carga_horaria"],
                item["nota"],
                item["status"],
                item["periodo"],
                now,
                int(item_id),
            ),
        )
        row = db.conn.execute(
            "SELECT * FROM historico_academico WHERE id = ?", (int(item_id),)
        ).fetchone()
    assert row is not None
    return {
        "id": int(row["id"]),
        "codigo": row["codigo"],
        "nome": row["nome"],
        "creditos": float(row["creditos"]),
        "carga_horaria": int(row["carga_horaria"]),
        "nota": float(row["nota"]) if row["nota"] is not None else None,
        "status": row["status"],
        "periodo": row["periodo"],
        "atualizado_em": row["atualizado_em"],
    }


def deletar_item_historico_db(db: GradeDB, item_id: int) -> bool:
    with db._lock, db.conn:
        cur = db.conn.execute(
            "DELETE FROM historico_academico WHERE id = ?", (int(item_id),)
        )
        return cur.rowcount > 0


def importar_historico_db(
    db: GradeDB,
    itens: list[dict[str, Any]],
    *,
    modo: str = "merge",
) -> int:
    normalized = [normalizar_item_historico(it) for it in itens]
    now = _now_iso()
    with db._lock, db.conn:
        if modo == "replace":
            db.conn.execute("DELETE FROM historico_academico")
        db.conn.executemany(
            """
            INSERT INTO historico_academico (
                codigo, nome, creditos, carga_horaria, nota, status, periodo, atualizado_em
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(codigo, periodo) DO UPDATE SET
                nome = excluded.nome,
                creditos = excluded.creditos,
                carga_horaria = excluded.carga_horaria,
                nota = excluded.nota,
                status = excluded.status,
                atualizado_em = excluded.atualizado_em
            """,
            [
                (
                    it["codigo"],
                    it["nome"],
                    it["creditos"],
                    it["carga_horaria"],
                    it["nota"],
                    it["status"],
                    it["periodo"],
                    now,
                )
                for it in normalized
            ],
        )
    return len(normalized)
