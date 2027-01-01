"""Motor de combinações de grade: backtracking MRV, ranqueamento e diagnóstico."""

from __future__ import annotations

import math
from itertools import combinations
from typing import Any

DIAS_NOMES = {
    1: "Segunda",
    2: "Terça",
    3: "Quarta",
    4: "Quinta",
    5: "Sexta",
    6: "Sábado",
}


DIAS_CURTOS = {
    1: "Seg",
    2: "Ter",
    3: "Qua",
    4: "Qui",
    5: "Sex",
    6: "Sáb",
}


def parse_time_minutes(hhmm: str) -> int:
    """Converte 'HH:MM' (ou 'HH:MM:SS') em minutos desde 00:00."""
    parts = str(hhmm).strip().split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"Horário inválido: {hhmm!r}")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
    except ValueError as exc:
        raise ValueError(f"Horário inválido: {hhmm!r}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise ValueError(f"Horário inválido: {hhmm!r}")
    return hour * 60 + minute


def format_minutes_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _extract_intervals(horarios: list[dict[str, Any]]) -> list[tuple[int, int, int]]:
    intervals: list[tuple[int, int, int]] = []
    for h in horarios:
        raw_dia = h.get("dia_numerico")
        if raw_dia is None or isinstance(raw_dia, bool):
            continue
        try:
            dia = int(raw_dia)
        except (TypeError, ValueError):
            continue
        if not (1 <= dia <= 6):
            continue
        ini_raw = str(h.get("hora_inicio") or "").strip()
        fim_raw = str(h.get("hora_fim") or "").strip()
        if not ini_raw or not fim_raw:
            continue
        try:
            inicio = parse_time_minutes(ini_raw)
            fim = parse_time_minutes(fim_raw)
        except ValueError:
            continue
        if fim > inicio:
            intervals.append((dia, inicio, fim))
    return intervals


def _merge_day_slots(slots: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Mescla intervalos sobrepostos de um dia para evitar contagem dupla em métricas."""
    if not slots:
        return []
    ordered = sorted(slots)
    merged: list[tuple[int, int]] = [ordered[0]]
    for ini, fim in ordered[1:]:
        prev_ini, prev_fim = merged[-1]
        if ini <= prev_fim:
            merged[-1] = (prev_ini, max(prev_fim, fim))
        else:
            merged.append((ini, fim))
    return merged


def intervals_overlap(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
    return a[0] == b[0] and a[1] < b[2] and b[1] < a[2]


def turmas_conflitam(t1: dict[str, Any], t2: dict[str, Any]) -> bool:
    """Retorna True se houver sobreposição de horário entre duas turmas."""
    iv1 = _extract_intervals(t1.get("horarios") or [])
    iv2 = _extract_intervals(t2.get("horarios") or [])
    for a in iv1:
        for b in iv2:
            if intervals_overlap(a, b):
                return True
    return False


def _turma_vagas_curso(turma: dict[str, Any], codigo_curso: str | None) -> tuple[int, int]:
    """Retorna (vagas_livres, vagas_ofer) reservadas para o curso informado."""
    if not codigo_curso:
        return 0, 0
    curso_up = codigo_curso.strip().upper()
    livres = 0
    ofer = 0
    for r in turma.get("reservas") or []:
        if str(r.get("codigo_curso") or "").strip().upper() == curso_up:
            v_ofer = int(r.get("vagas_ofer") or 0)
            v_ocup = int(r.get("vagas_ocup") or 0)
            ofer += v_ofer
            livres += max(v_ofer - v_ocup, 0)
    return livres, ofer


def _turma_is_aberta(turma: dict[str, Any]) -> bool:
    situacao = str(turma.get("situacao") or "").strip().lower()
    return not situacao or situacao == "aberta"


def _calcular_metricas(
    turmas: list[dict[str, Any]],
    codigo_curso: str | None,
    opcionais_codigos: set[str] | None = None,
) -> dict[str, Any]:
    por_dia: dict[int, list[tuple[int, int]]] = {}
    sem_horario = 0
    vagas_curso_livres = 0
    vagas_curso_ofer = 0
    opc_set = opcionais_codigos or set()
    opcionais_incluidas = 0

    for t in turmas:
        livres, ofer = _turma_vagas_curso(t, codigo_curso)
        vagas_curso_livres += livres
        vagas_curso_ofer += ofer
        if str(t.get("codigo_disciplina") or "").strip().upper() in opc_set:
            opcionais_incluidas += 1
        ivs = _extract_intervals(t.get("horarios") or [])
        if not ivs:
            sem_horario += 1
        for dia, ini, fim in ivs:
            por_dia.setdefault(dia, []).append((ini, fim))

    janelas = 0
    min_ini: int | None = None
    max_fim: int | None = None
    carga_minutos = 0
    carga_por_dia: dict[int, int] = {d: 0 for d in range(1, 7)}
    for dia, raw_slots in por_dia.items():
        merged = _merge_day_slots(raw_slots)
        min_ini = merged[0][0] if min_ini is None else min(min_ini, merged[0][0])
        max_fim = merged[-1][1] if max_fim is None else max(max_fim, merged[-1][1])
        dia_min = sum(fim - ini for ini, fim in merged)
        carga_por_dia[dia] = dia_min
        carga_minutos += dia_min
        for prev, curr in zip(merged, merged[1:], strict=False):
            if curr[0] > prev[1]:
                janelas += curr[0] - prev[1]

    dias_livres = [d for d in range(1, 7) if d not in por_dia]
    dias_uteis_livres = [d for d in range(1, 6) if d not in por_dia]

    return {
        "dias_ativos": len(por_dia),
        "dias_livres": dias_livres,
        "dias_uteis_livres": dias_uteis_livres,
        "janelas_minutos": janelas,
        "carga_horaria_minutos": carga_minutos,
        "carga_horaria_horas": round(carga_minutos / 60, 2),
        "carga_por_dia": carga_por_dia,
        "hora_mais_cedo": format_minutes_hhmm(min_ini) if min_ini is not None else None,
        "hora_mais_tarde": format_minutes_hhmm(max_fim) if max_fim is not None else None,
        "vagas_curso_livres": vagas_curso_livres,
        "vagas_curso_ofer": vagas_curso_ofer,
        "vagas_curso_total": vagas_curso_livres,
        "turmas_sem_horario": sem_horario,
        "opcionais_incluidas": opcionais_incluidas,
    }


def analisar_grade(
    turmas: list[dict[str, Any]],
    *,
    bloqueios: list[dict[str, Any]] | None = None,
    codigo_curso: str | None = None,
    alertas_extras: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Gera estatísticas detalhadas, distribuição por dia, janelas e alertas da grade."""
    metricas = _calcular_metricas(turmas, codigo_curso)
    por_dia_blocos: dict[int, list[dict[str, Any]]] = {d: [] for d in range(1, 7)}
    for t in turmas:
        cod = str(t.get("codigo_disciplina") or "").strip().upper()
        turma_cod = str(t.get("turma") or "").strip()
        label = f"{cod}-{turma_cod}" if turma_cod else cod
        for dia, ini, fim in _extract_intervals(t.get("horarios") or []):
            por_dia_blocos[dia].append(
                {"tipo": "turma", "label": label, "codigo": cod, "ini": ini, "fim": fim}
            )
    for b in bloqueios or []:
        for dia, ini, fim in _extract_intervals([b]):
            por_dia_blocos[dia].append(
                {
                    "tipo": "bloqueio",
                    "label": str(b.get("label") or "Bloqueio").strip(),
                    "codigo": "",
                    "ini": ini,
                    "fim": fim,
                }
            )

    conflitos: list[dict[str, Any]] = []
    janelas_detalhes: list[dict[str, Any]] = []
    carga_por_dia: list[dict[str, Any]] = []
    alertas: list[dict[str, Any]] = []

    for dia in range(1, 7):
        blocos = por_dia_blocos[dia]
        for i in range(len(blocos)):
            for j in range(i + 1, len(blocos)):
                a, b = blocos[i], blocos[j]
                if a["tipo"] == "bloqueio" and b["tipo"] == "bloqueio":
                    continue
                if a["ini"] < b["fim"] and b["ini"] < a["fim"]:
                    ov_ini = format_minutes_hhmm(max(a["ini"], b["ini"]))
                    ov_fim = format_minutes_hhmm(min(a["fim"], b["fim"]))
                    tipo = "bloqueio" if "bloqueio" in (a["tipo"], b["tipo"]) else "turma"
                    msg = (
                        f"{DIAS_NOMES[dia]} ({ov_ini}–{ov_fim}): "
                        f"{a['label']} conflita com {b['label']}."
                    )
                    conflitos.append(
                        {
                            "dia_numerico": dia,
                            "dia": DIAS_NOMES[dia],
                            "tipo": tipo,
                            "item_a": a["label"],
                            "item_b": b["label"],
                            "inicio": ov_ini,
                            "fim": ov_fim,
                            "mensagem": msg,
                        }
                    )
                    alertas.append(
                        {
                            "nivel": "error",
                            "tipo": "conflito",
                            "codigo": a["codigo"] or b["codigo"],
                            "mensagem": msg,
                        }
                    )

        turma_slots = [(x["ini"], x["fim"]) for x in blocos if x["tipo"] == "turma"]
        merged = _merge_day_slots(turma_slots)
        dia_min = sum(fim - ini for ini, fim in merged)
        for prev, curr in zip(merged, merged[1:], strict=False):
            gap = curr[0] - prev[1]
            if gap > 0:
                janelas_detalhes.append(
                    {
                        "dia_numerico": dia,
                        "dia": DIAS_NOMES[dia],
                        "dia_curto": DIAS_CURTOS[dia],
                        "inicio": format_minutes_hhmm(prev[1]),
                        "fim": format_minutes_hhmm(curr[0]),
                        "minutos": gap,
                    }
                )
                if gap >= 180:
                    alertas.append(
                        {
                            "nivel": "warn",
                            "tipo": "janela_longa",
                            "codigo": "",
                            "mensagem": (
                                f"Janela longa na {DIAS_NOMES[dia]}: {gap // 60}h"
                                f"{f' {gap % 60}min' if gap % 60 else ''} "
                                f"({format_minutes_hhmm(prev[1])}–{format_minutes_hhmm(curr[0])})."
                            ),
                        }
                    )
        if dia_min > 480:
            alertas.append(
                {
                    "nivel": "warn",
                    "tipo": "dia_pesado",
                    "codigo": "",
                    "mensagem": (
                        f"Dia sobrecarregado ({DIAS_NOMES[dia]}): "
                        f"{round(dia_min / 60, 1)}h de aula."
                    ),
                }
            )
        carga_por_dia.append(
            {
                "dia_numerico": dia,
                "dia": DIAS_NOMES[dia],
                "dia_curto": DIAS_CURTOS[dia],
                "minutos": dia_min,
                "horas": round(dia_min / 60, 2),
                "aulas": len(turma_slots),
                "inicio": format_minutes_hhmm(merged[0][0]) if merged else None,
                "fim": format_minutes_hhmm(merged[-1][1]) if merged else None,
            }
        )

    if metricas["carga_horaria_horas"] > 26:
        alertas.append(
            {
                "nivel": "warn",
                "tipo": "carga_alta",
                "codigo": "",
                "mensagem": (
                    f"Carga semanal alta ({metricas['carga_horaria_horas']}h/sem). "
                    "Verifique o limite de créditos do seu curso."
                ),
            }
        )

    if alertas_extras:
        alertas.extend(alertas_extras)

    return {
        "total_disciplinas": len(turmas),
        "carga_horaria_minutos": metricas["carga_horaria_minutos"],
        "carga_horaria_horas": metricas["carga_horaria_horas"],
        "creditos_estimados": round(metricas["carga_horaria_horas"], 1),
        "dias_ativos": metricas["dias_ativos"],
        "dias_livres": [DIAS_NOMES[d] for d in metricas["dias_livres"]],
        "dias_uteis_livres": [DIAS_NOMES[d] for d in metricas["dias_uteis_livres"]],
        "janelas_minutos": metricas["janelas_minutos"],
        "janelas_detalhes": janelas_detalhes,
        "carga_por_dia": carga_por_dia,
        "hora_mais_cedo": metricas["hora_mais_cedo"],
        "hora_mais_tarde": metricas["hora_mais_tarde"],
        "vagas_curso_livres": metricas["vagas_curso_livres"],
        "vagas_curso_ofer": metricas["vagas_curso_ofer"],
        "turmas_sem_horario": metricas["turmas_sem_horario"],
        "conflitos": conflitos,
        "alertas": alertas,
    }


def _sort_key(item: dict[str, Any], ordenacao: str) -> tuple[Any, ...]:
    m = item["metricas"]
    ini = parse_time_minutes(m["hora_mais_cedo"]) if m["hora_mais_cedo"] else 24 * 60
    fim = parse_time_minutes(m["hora_mais_tarde"]) if m["hora_mais_tarde"] else 0
    if ordenacao == "mais_vagas_curso":
        return (-m["vagas_curso_livres"], m["janelas_minutos"], m["dias_ativos"], ini)
    if ordenacao == "mais_materias":
        return (
            -len(item["turmas"]),
            m["janelas_minutos"],
            m["dias_ativos"],
            -m["vagas_curso_livres"],
            ini,
        )
    if ordenacao == "menos_dias":
        return (m["dias_ativos"], m["janelas_minutos"], -m["vagas_curso_livres"], ini)
    if ordenacao == "mais_tarde":
        return (-ini, m["janelas_minutos"], m["dias_ativos"], -m["vagas_curso_livres"])
    if ordenacao == "mais_cedo":
        return (fim, m["janelas_minutos"], m["dias_ativos"], -m["vagas_curso_livres"])
    # Padrão: menos_janelas
    return (m["janelas_minutos"], m["dias_ativos"], -m["vagas_curso_livres"], ini)


def _describe_conflict(t1: dict[str, Any], t2: dict[str, Any]) -> str:
    iv1 = _extract_intervals(t1.get("horarios") or [])
    iv2 = _extract_intervals(t2.get("horarios") or [])
    for a in iv1:
        for b in iv2:
            if intervals_overlap(a, b):
                dia = DIAS_NOMES.get(a[0], f"Dia {a[0]}")
                return (
                    f"{dia} {format_minutes_hhmm(max(a[1], b[1]))}-"
                    f"{format_minutes_hhmm(min(a[2], b[2]))}"
                )
    return "conflito de horário"


def _diagnosticar(
    disciplinas: list[dict[str, Any]],
    candidatas: dict[str, list[dict[str, Any]]],
    motivos_vazia: list[dict[str, Any]],
    compat_matrix: dict[int, set[int]],
) -> dict[str, Any]:
    """Diagnostica exatamente por que não houve combinações válidas."""
    pares_incompativeis: list[dict[str, Any]] = []
    codigos_validos = [d["codigo"] for d in disciplinas if candidatas.get(d["codigo"])]

    for i, c1 in enumerate(codigos_validos):
        for c2 in codigos_validos[i + 1 :]:
            t1_list = candidatas[c1]
            t2_list = candidatas[c2]
            has_valid_pair = any(
                t2["id_turma"] in compat_matrix[t1["id_turma"]] for t1 in t1_list for t2 in t2_list
            )
            if not has_valid_pair:
                exemplo = _describe_conflict(t1_list[0], t2_list[0])
                pares_incompativeis.append(
                    {
                        "disciplina_a": c1,
                        "disciplina_b": c2,
                        "motivo": f"Todas as turmas de {c1} conflitam com {c2} (ex.: {exemplo}).",
                    }
                )

    # Encontra subconjunto máximo compatível (útil para conflito de 3+ disciplinas)
    melhor_subconjunto: list[str] = []
    if len(codigos_validos) >= 2:
        chosen_ids: list[int] = []
        chosen_codes: list[str] = []

        def _search_max(idx: int) -> None:
            nonlocal melhor_subconjunto
            if len(chosen_codes) > len(melhor_subconjunto):
                melhor_subconjunto = list(chosen_codes)
            if idx == len(codigos_validos) or (
                len(chosen_codes) + (len(codigos_validos) - idx) <= len(melhor_subconjunto)
            ):
                return

            cod = codigos_validos[idx]
            for t in candidatas[cod]:
                tid = t["id_turma"]
                if all(tid in compat_matrix[prev] for prev in chosen_ids):
                    chosen_ids.append(tid)
                    chosen_codes.append(cod)
                    _search_max(idx + 1)
                    chosen_ids.pop()
                    chosen_codes.pop()
            # Opção de pular esta disciplina
            _search_max(idx + 1)

        _search_max(0)

    partes: list[str] = []
    if motivos_vazia:
        cods = ", ".join(m["codigo"] for m in motivos_vazia)
        partes.append(f"Disciplinas sem turmas elegíveis: {cods}.")
    if pares_incompativeis:
        pares_txt = ", ".join(
            f"{p['disciplina_a']} × {p['disciplina_b']}" for p in pares_incompativeis
        )
        partes.append(f"Conflito direto entre pares: {pares_txt}.")
    if not partes and melhor_subconjunto:
        faltantes = [c for c in codigos_validos if c not in melhor_subconjunto]
        partes.append(
            "Conflito combinado entre 3+ disciplinas. "
            f"Maior subconjunto compatível ({len(melhor_subconjunto)}/{len(codigos_validos)}): "
            f"{', '.join(melhor_subconjunto)} "
            f"(sugestão: remover ou destravar {', '.join(faltantes)})."
        )

    return {
        "resumo": " ".join(partes) or "Nenhuma combinação sem conflito encontrada.",
        "disciplinas_sem_turmas": motivos_vazia,
        "pares_incompativeis": pares_incompativeis,
        "subconjunto_maximo_compativel": melhor_subconjunto,
    }


def solve_grades(
    disciplinas: list[dict[str, Any]],
    *,
    turmas_travadas: dict[str, int] | None = None,
    bloqueios: list[dict[str, Any]] | None = None,
    codigo_curso: str | None = None,
    exigir_vaga_curso: bool = False,
    apenas_abertas: bool = True,
    ordenacao: str = "menos_janelas",
    modo_opcionais: str = "nenhuma",
    qtd_opcionais: int = 0,
    min_opcionais: int = 0,
    max_opcionais: int | None = None,
    max_horas_semana: float | None = None,
    max_retornadas: int = 500,
    max_contagem: int = 50_000,
) -> dict[str, Any]:
    """Calcula, conta, ranqueia e diagnostica combinações válidas usando MRV backtracking."""
    if not disciplinas:
        return {
            "total_combinacoes": 0,
            "contagem_truncada": False,
            "combinacoes": [],
            "diagnostico": {
                "resumo": "Nenhuma disciplina selecionada.",
                "disciplinas_sem_turmas": [],
                "pares_incompativeis": [],
                "subconjunto_maximo_compativel": [],
            },
        }

    ativas_raw = [d for d in disciplinas if d.get("ativa", True)]
    if not ativas_raw:
        return {
            "total_combinacoes": 0,
            "contagem_truncada": False,
            "combinacoes": [],
            "diagnostico": {
                "resumo": "Nenhuma disciplina ativa selecionada.",
                "disciplinas_sem_turmas": [],
                "pares_incompativeis": [],
                "subconjunto_maximo_compativel": [],
            },
        }

    # Normaliza código em uppercase/strip e deduplica preservando a primeira ocorrência
    ativas: list[dict[str, Any]] = []
    seen_cods: set[str] = set()
    for d in ativas_raw:
        cod_up = str(d["codigo"]).strip().upper()
        if not cod_up or cod_up in seen_cods:
            continue
        seen_cods.add(cod_up)
        ativas.append({**d, "codigo": cod_up})

    if not ativas:
        return {
            "total_combinacoes": 0,
            "contagem_truncada": False,
            "combinacoes": [],
            "diagnostico": {
                "resumo": "Nenhuma disciplina ativa selecionada.",
                "disciplinas_sem_turmas": [],
                "pares_incompativeis": [],
                "subconjunto_maximo_compativel": [],
            },
        }

    obrigatorias = [d for d in ativas if d.get("obrigatoria", True)]
    opcionais = [d for d in ativas if not d.get("obrigatoria", True)]
    opcionais_codigos = {d["codigo"] for d in opcionais}
    modo = (
        modo_opcionais
        if modo_opcionais in ("nenhuma", "maximo", "exato", "faixa")
        else "nenhuma"
    )

    max_minutos: int | None = None
    max_horas_val: float | None = None
    if max_horas_semana is not None:
        if isinstance(max_horas_semana, bool):
            raise ValueError("max_horas_semana deve ser numérico.")
        horas_f = float(max_horas_semana)
        if not math.isfinite(horas_f):
            raise ValueError("max_horas_semana deve ser finito.")
        if horas_f > 0:
            max_horas_val = horas_f
            max_minutos = int(round(horas_f * 60))

    travadas_norm = {k.strip().upper(): int(v) for k, v in (turmas_travadas or {}).items()}
    bloqueio_ivs = _extract_intervals(bloqueios or [])

    candidatas: dict[str, list[dict[str, Any]]] = {}
    motivos_vazia_obrig: list[dict[str, Any]] = []

    for disc in ativas:
        cod = disc["codigo"]
        is_obrig = disc.get("obrigatoria", True)
        raw_turmas = list(disc.get("turmas") or [])
        if not raw_turmas:
            candidatas[cod] = []
            if is_obrig:
                motivos_vazia_obrig.append(
                    {
                        "codigo": cod,
                        "motivo": "Nenhuma turma cadastrada no banco para este período.",
                    }
                )
            continue

        pool = raw_turmas
        travada_id = travadas_norm.get(cod)
        if travada_id is not None:
            pool = [t for t in pool if int(t["id_turma"]) == travada_id]
            if not pool:
                candidatas[cod] = []
                if is_obrig:
                    motivos_vazia_obrig.append(
                        {
                            "codigo": cod,
                            "motivo": f"Turma travada (id={travada_id}) não encontrada.",
                        }
                    )
                continue

        if apenas_abertas:
            abertas = [t for t in pool if _turma_is_aberta(t)]
            if not abertas:
                candidatas[cod] = []
                if is_obrig:
                    motivos_vazia_obrig.append(
                        {"codigo": cod, "motivo": "Nenhuma turma com situação 'Aberta'."}
                    )
                continue
            pool = abertas

        if exigir_vaga_curso and codigo_curso:
            com_vaga = [t for t in pool if _turma_vagas_curso(t, codigo_curso)[0] > 0]
            if not com_vaga:
                candidatas[cod] = []
                if is_obrig:
                    motivos_vazia_obrig.append(
                        {
                            "codigo": cod,
                            "motivo": (
                                f"Nenhuma turma com vaga livre para o curso {codigo_curso}."
                            ),
                        }
                    )
                continue
            pool = com_vaga

        if bloqueio_ivs:
            sem_bloqueio = []
            for t in pool:
                t_ivs = _extract_intervals(t.get("horarios") or [])
                if not any(intervals_overlap(a, b) for a in t_ivs for b in bloqueio_ivs):
                    sem_bloqueio.append(t)
            if not sem_bloqueio:
                candidatas[cod] = []
                if is_obrig:
                    motivos_vazia_obrig.append(
                        {
                            "codigo": cod,
                            "motivo": "Todas as turmas conflitam com seus bloqueios pessoais.",
                        }
                    )
                continue
            pool = sem_bloqueio

        candidatas[cod] = pool

    # Pré-computa matriz de compatibilidade entre todas as turmas candidatas
    all_turmas = [t for pool in candidatas.values() for t in pool]
    intervals_by_id = {
        int(t["id_turma"]): _extract_intervals(t.get("horarios") or []) for t in all_turmas
    }
    compat: dict[int, set[int]] = {int(t["id_turma"]): set() for t in all_turmas}
    for i, t1 in enumerate(all_turmas):
        id1 = int(t1["id_turma"])
        iv1 = intervals_by_id[id1]
        for t2 in all_turmas[i + 1 :]:
            id2 = int(t2["id_turma"])
            iv2 = intervals_by_id[id2]
            if not any(intervals_overlap(a, b) for a in iv1 for b in iv2):
                compat[id1].add(id2)
                compat[id2].add(id1)

    if motivos_vazia_obrig:
        return {
            "total_combinacoes": 0,
            "contagem_truncada": False,
            "combinacoes": [],
            "diagnostico": _diagnosticar(obrigatorias, candidatas, motivos_vazia_obrig, compat),
        }

    max_retornadas = max(1, int(max_retornadas))
    max_contagem = max(1, int(max_contagem))
    ordem_index = {d["codigo"]: idx for idx, d in enumerate(ativas)}
    max_armazenadas = max(max_retornadas * 4, 2000)
    # Mescla intervalos sobrepostos por dia para alinhar o teto com _calcular_metricas
    minutos_by_id: dict[int, int] = {}
    for pool in candidatas.values():
        for t in pool:
            by_day: dict[int, list[tuple[int, int]]] = {}
            for dia, ini, fim in _extract_intervals(t.get("horarios") or []):
                by_day.setdefault(dia, []).append((ini, fim))
            minutos_by_id[int(t["id_turma"])] = sum(
                fim - ini for slots in by_day.values() for ini, fim in _merge_day_slots(slots)
            )

    def _solve_group(
        cods: list[str], *, limit_count: int = max_contagem, enforce_cap: bool = True
    ) -> tuple[int, bool, list[list[dict[str, Any]]]]:
        if not cods:
            return 0, False, []
        total_local = 0
        trunc_local = False
        sols_local: list[list[dict[str, Any]]] = []
        dominios_init = {c: candidatas[c] for c in cods}
        cap_min = max_minutos if enforce_cap else None

        def _backtrack(
            restantes: list[str],
            dominios: dict[str, list[dict[str, Any]]],
            escolha: list[dict[str, Any]],
            min_acum: int = 0,
        ) -> None:
            nonlocal total_local, trunc_local
            if total_local >= limit_count:
                trunc_local = True
                return

            if not restantes:
                total_local += 1
                if len(sols_local) < max_armazenadas:
                    ordenada = sorted(
                        escolha,
                        key=lambda t: ordem_index.get(
                            str(t["codigo_disciplina"]).strip().upper(), 0
                        ),
                    )
                    sols_local.append(ordenada)
                return

            # Heurística MRV: menor domínio primeiro
            prox = min(restantes, key=lambda c: len(dominios[c]))
            opcoes = dominios[prox]
            if not opcoes:
                return

            novas_restantes = [c for c in restantes if c != prox]
            for turma in opcoes:
                tid = int(turma["id_turma"])
                compat_tid = compat[tid]
                novos_dominios: dict[str, list[dict[str, Any]]] = {}
                viavel = True
                for outro in novas_restantes:
                    filtrado = [
                        cand for cand in dominios[outro] if int(cand["id_turma"]) in compat_tid
                    ]
                    if not filtrado:
                        viavel = False
                        break
                    novos_dominios[outro] = filtrado
                if not viavel:
                    continue

                novo_min = min_acum + minutos_by_id.get(tid, 0)
                if cap_min is not None and novo_min > cap_min:
                    continue

                escolha.append(turma)
                _backtrack(novas_restantes, novos_dominios, escolha, novo_min)
                escolha.pop()
                if trunc_local:
                    return

        _backtrack(cods, dominios_init, [])
        return total_local, trunc_local, sols_local

    def _solve_subsets(
        obrig_cods: list[str],
        opc_subsets: list[tuple[str, ...]],
        *,
        budget: int | None = None,
    ) -> tuple[int, bool, list[list[dict[str, Any]]]]:
        cap = max_contagem if budget is None else max(0, budget)
        total_acc = 0
        trunc_acc = False
        sols_acc: list[list[dict[str, Any]]] = []
        for sub in opc_subsets:
            rem = cap - total_acc
            if rem <= 0:
                trunc_acc = True
                break
            t_sub, tr_sub, s_sub = _solve_group(obrig_cods + list(sub), limit_count=rem)
            total_acc += t_sub
            if tr_sub:
                trunc_acc = True
            if len(sols_acc) < max_armazenadas:
                sols_acc.extend(s_sub[: max_armazenadas - len(sols_acc)])
            if trunc_acc:
                break
        return total_acc, trunc_acc, sols_acc

    obrig_cods = [d["codigo"] for d in obrigatorias]
    opc_valid_cods = [d["codigo"] for d in opcionais if candidatas.get(d["codigo"])]

    total = 0
    truncada = False
    solucoes_raw: list[list[dict[str, Any]]] = []
    diag_override: dict[str, Any] | None = None

    if modo == "nenhuma" or (modo == "exato" and int(qtd_opcionais) <= 0):
        if not obrig_cods:
            diag_override = {
                "resumo": "Nenhuma disciplina obrigatória ativa selecionada.",
                "disciplinas_sem_turmas": [],
                "pares_incompativeis": [],
                "subconjunto_maximo_compativel": [],
            }
        else:
            total, truncada, solucoes_raw = _solve_group(obrig_cods)
    elif modo == "exato":
        n_opc = int(qtd_opcionais)
        # Valida obrigatórias primeiro para não culpar opcionais quando obrigatórias conflitam
        obrig_ok = True
        if obrig_cods:
            t_check, _, _ = _solve_group(obrig_cods, limit_count=1)
            obrig_ok = t_check > 0
        if not obrig_ok:
            total = 0
        elif n_opc > len(opc_valid_cods):
            diag_override = {
                "resumo": (
                    f"Modo 'exato' exige {n_opc} opcional(is), mas apenas "
                    f"{len(opc_valid_cods)} possui(em) turma elegível."
                ),
                "disciplinas_sem_turmas": [],
                "pares_incompativeis": [],
                "subconjunto_maximo_compativel": obrig_cods,
            }
        else:
            total, truncada, solucoes_raw = _solve_subsets(
                obrig_cods, list(combinations(opc_valid_cods, n_opc))
            )
            if total == 0:
                diag_override = {
                    "resumo": (
                        f"As obrigatórias são compatíveis, mas não foi possível encaixar "
                        f"exatamente {n_opc} opcional(is) sem conflito."
                    ),
                    "disciplinas_sem_turmas": [],
                    "pares_incompativeis": [],
                    "subconjunto_maximo_compativel": obrig_cods,
                }
    elif modo == "faixa":
        lo = max(0, int(min_opcionais))
        hi_teto = len(opc_valid_cods) if max_opcionais is None else int(max_opcionais)
        hi = min(len(opc_valid_cods), hi_teto)
        obrig_ok = True
        if obrig_cods:
            t_check, _, _ = _solve_group(obrig_cods, limit_count=1)
            obrig_ok = t_check > 0
        if not obrig_ok:
            total = 0
        elif lo > hi:
            diag_override = {
                "resumo": (
                    f"Faixa inválida: mínimo de {lo} opcional(is) excede o máximo "
                    f"permitido ({hi})."
                ),
                "disciplinas_sem_turmas": [],
                "pares_incompativeis": [],
                "subconjunto_maximo_compativel": obrig_cods,
            }
        else:
            # Sem break entre valores de k: a faixa quer todas as quantidades permitidas
            for k in range(hi, lo - 1, -1):
                if k == 0 and not obrig_cods:
                    continue
                if total >= max_contagem:
                    truncada = True
                    break
                t_k, tr_k, s_k = _solve_subsets(
                    obrig_cods,
                    list(combinations(opc_valid_cods, k)),
                    budget=max_contagem - total,
                )
                total += t_k
                if tr_k:
                    truncada = True
                if len(solucoes_raw) < max_armazenadas:
                    solucoes_raw.extend(s_k[: max_armazenadas - len(solucoes_raw)])
                if truncada:
                    break
            if total == 0:
                if lo == 0 and hi == 0 and not obrig_cods:
                    resumo_faixa = (
                        "Nenhuma disciplina obrigatória ativa e faixa de opcionais 0–0 "
                        "não gera grade."
                    )
                else:
                    sufixo_cap = (
                        f" (limite de {max_horas_val:g}h/sem ativo)"
                        if max_horas_val is not None
                        else ""
                    )
                    resumo_faixa = (
                        f"As obrigatórias são compatíveis, mas nenhuma combinação "
                        f"entre {lo} e {hi} opcional(is) é viável sem conflito{sufixo_cap}."
                    )
                diag_override = {
                    "resumo": resumo_faixa,
                    "disciplinas_sem_turmas": [],
                    "pares_incompativeis": [],
                    "subconjunto_maximo_compativel": obrig_cods,
                }
    else:  # modo == "maximo"
        obrig_ok = True
        if obrig_cods:
            t_check, _, _ = _solve_group(obrig_cods, limit_count=1)
            obrig_ok = t_check > 0
        if obrig_ok:
            min_k = 0 if obrig_cods else 1
            for k in range(len(opc_valid_cods), min_k - 1, -1):
                if k == 0 and not obrig_cods:
                    continue
                t_k, tr_k, s_k = _solve_subsets(
                    obrig_cods,
                    list(combinations(opc_valid_cods, k)),
                    budget=max_contagem - total,
                )
                if t_k > 0:
                    total, truncada, solucoes_raw = t_k, tr_k, s_k
                    break

    if total == 0:
        if (
            diag_override is None
            and max_minutos is not None
            and max_horas_val is not None
            and obrig_cods
        ):
            sem_cap, _, _ = _solve_group(obrig_cods, limit_count=1, enforce_cap=False)
            if sem_cap > 0:
                diag_override = {
                    "resumo": (
                        f"As obrigatórias são compatíveis em horário, mas excedem o limite "
                        f"de {max_horas_val:g}h/semana."
                    ),
                    "disciplinas_sem_turmas": [],
                    "pares_incompativeis": [],
                    "subconjunto_maximo_compativel": obrig_cods,
                }
        return {
            "total_combinacoes": 0,
            "contagem_truncada": False,
            "combinacoes": [],
            "diagnostico": diag_override
            or _diagnosticar(obrigatorias, candidatas, motivos_vazia_obrig, compat),
        }

    combinacoes = [
        {
            "turmas": sol,
            "metricas": _calcular_metricas(sol, codigo_curso, opcionais_codigos),
        }
        for sol in solucoes_raw
    ]
    combinacoes.sort(key=lambda item: _sort_key(item, ordenacao))

    return {
        "total_combinacoes": total,
        "contagem_truncada": truncada,
        "combinacoes": combinacoes[:max_retornadas],
        "diagnostico": None,
    }
