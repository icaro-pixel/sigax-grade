"""Testes unitarios de helpers de horario e ordenacoes alternativas do solver."""

from __future__ import annotations

import pytest

from sigax_grade.solver import (
    format_minutes_hhmm,
    intervals_overlap,
    parse_time_minutes,
    solve_grades,
    turmas_conflitam,
)


def _turma(tid: int, cod: str, turma: str, horarios: list[tuple[int, str, str]]) -> dict:
    return {
        "id_turma": tid,
        "codigo_disciplina": cod,
        "nome_disciplina": cod,
        "turma": turma,
        "nome": f"{cod}-{turma}",
        "situacao": "Aberta",
        "docentes": [],
        "reservas": [],
        "horarios": [
            {
                "id_horario": tid * 10 + i,
                "dia_numerico": dia,
                "hora_inicio": ini,
                "hora_fim": fim,
            }
            for i, (dia, ini, fim) in enumerate(horarios)
        ],
    }


def _disc(cod: str, turmas: list[dict]) -> dict:
    return {"codigo": cod, "nome": cod, "turmas": turmas}


def test_parse_e_format_horarios() -> None:
    assert parse_time_minutes("08:30") == 510
    assert parse_time_minutes(" 14:05 ") == 845
    assert format_minutes_hhmm(510) == "08:30"
    assert format_minutes_hhmm(0) == "00:00"

    with pytest.raises(ValueError, match="Horário inválido"):
        parse_time_minutes("0830")


def test_intervals_overlap_e_turmas_conflitam() -> None:
    # Mesma segunda-feira com sobreposicao parcial
    assert intervals_overlap((1, 480, 600), (1, 540, 660)) is True
    # Adjacentes (10:00-12:00 e 12:00-14:00) nao conflitam
    assert intervals_overlap((1, 600, 720), (1, 720, 840)) is False
    # Dias diferentes nao conflitam
    assert intervals_overlap((1, 480, 600), (2, 480, 600)) is False

    t1 = _turma(1, "DCC001", "A", [(1, "08:00", "10:00")])
    t2 = _turma(2, "DCC002", "A", [(1, "09:30", "11:30")])
    t3 = _turma(3, "DCC003", "A", [(1, "10:00", "12:00")])
    assert turmas_conflitam(t1, t2) is True
    assert turmas_conflitam(t1, t3) is False


def test_ordenacoes_menos_dias_mais_tarde_e_mais_cedo() -> None:
    d1 = _disc(
        "MAT001",
        [
            _turma(1, "MAT001", "A", [(1, "08:00", "10:00")]),
            _turma(2, "MAT001", "B", [(1, "14:00", "16:00")]),
        ],
    )
    d2 = _disc(
        "EST001",
        [
            _turma(3, "EST001", "A", [(1, "10:00", "12:00")]),
            _turma(4, "EST001", "B", [(2, "16:00", "18:00")]),
        ],
    )

    r_menos_dias = solve_grades([d1, d2], ordenacao="menos_dias")
    assert r_menos_dias["total_combinacoes"] == 4
    assert r_menos_dias["combinacoes"][0]["metricas"]["dias_ativos"] == 1

    r_mais_tarde = solve_grades([d1, d2], ordenacao="mais_tarde")
    assert r_mais_tarde["combinacoes"][0]["metricas"]["hora_mais_cedo"] == "14:00"
    assert [t["id_turma"] for t in r_mais_tarde["combinacoes"][0]["turmas"]] == [2, 4]

    r_mais_cedo = solve_grades([d1, d2], ordenacao="mais_cedo")
    assert r_mais_cedo["combinacoes"][0]["metricas"]["hora_mais_tarde"] == "12:00"
    assert [t["id_turma"] for t in r_mais_cedo["combinacoes"][0]["turmas"]] == [1, 3]
