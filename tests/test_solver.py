"""Testes do motor de combinações (MRV backtracking, ranqueamento e diagnóstico)."""

from __future__ import annotations

from sigax_grade.solver import solve_grades


def _turma(
    tid: int,
    cod: str,
    turma: str,
    horarios: list[tuple[int, str, str]],
    *,
    situacao: str = "Aberta",
    reservas: list[tuple[str, int]] | None = None,
) -> dict:
    return {
        "id_turma": tid,
        "codigo_disciplina": cod,
        "nome_disciplina": cod,
        "turma": turma,
        "nome": f"{cod}-{turma}",
        "situacao": situacao,
        "docentes": [],
        "reservas": [
            {"codigo_curso": c, "nome_curso": c, "vagas_ofer": v, "vagas_ocup": 0}
            for c, v in (reservas or [])
        ],
        "horarios": [
            {
                "id_horario": tid * 10 + i,
                "dia_numerico": d,
                "hora_inicio": ini,
                "hora_fim": fim,
            }
            for i, (d, ini, fim) in enumerate(horarios)
        ],
    }


def _disc(cod: str, turmas: list[dict]) -> dict:
    return {"codigo": cod, "nome": cod, "turmas": turmas}


def test_combinacoes_contagem_ranqueamento_e_travamento() -> None:
    d1 = _disc(
        "DCC008",
        [
            _turma(1, "DCC008", "A", [(1, "08:00", "10:00")], reservas=[("35A", 40)]),
            _turma(2, "DCC008", "B", [(1, "14:00", "16:00")], reservas=[("35A", 10)]),
        ],
    )
    d2 = _disc(
        "DCC012",
        [
            _turma(3, "DCC012", "A", [(1, "10:00", "12:00")], reservas=[("35A", 30)]),
            _turma(4, "DCC012", "B", [(2, "10:00", "12:00")], reservas=[("35A", 30)]),
        ],
    )
    # Sem horário (ex.: TCC/EAD) não gera conflito
    d3 = _disc("DCC099", [_turma(5, "DCC099", "A", [])])

    res = solve_grades([d1, d2, d3], codigo_curso="35A", ordenacao="menos_janelas")
    assert res["total_combinacoes"] == 4
    assert res["diagnostico"] is None
    # Melhor por menos_janelas: DCC008-A (08-10 Seg) + DCC012-A (10-12 Seg) -> 0 min janela, 1 dia
    melhor = res["combinacoes"][0]
    assert [t["id_turma"] for t in melhor["turmas"]] == [1, 3, 5]
    assert melhor["metricas"]["janelas_minutos"] == 0
    assert melhor["metricas"]["dias_ativos"] == 1
    assert melhor["metricas"]["vagas_curso_total"] == 70
    assert melhor["metricas"]["turmas_sem_horario"] == 1

    # Travar DCC008 na turma B (id=2) reduz para 2 combinações
    res_lock = solve_grades([d1, d2], turmas_travadas={"DCC008": 2})
    assert res_lock["total_combinacoes"] == 2
    assert all(c["turmas"][0]["id_turma"] == 2 for c in res_lock["combinacoes"])


def test_bloqueios_pessoais_e_filtro_curso() -> None:
    d1 = _disc(
        "DCC008",
        [
            _turma(1, "DCC008", "A", [(1, "08:00", "10:00")], reservas=[("35A", 40)]),
            _turma(2, "DCC008", "B", [(1, "14:00", "16:00")], reservas=[("65C", 40)]),
        ],
    )
    bloqueios = [
        {"dia_numerico": 1, "hora_inicio": "08:30", "hora_fim": "09:30", "label": "Estágio"}
    ]

    # Bloqueio elimina turma A; sobra turma B
    res = solve_grades([d1], bloqueios=bloqueios)
    assert res["total_combinacoes"] == 1
    assert res["combinacoes"][0]["turmas"][0]["id_turma"] == 2

    # Exigir vaga para 35A + bloqueio na turma A -> 0 combinações com diagnóstico claro
    res_zero = solve_grades(
        [d1],
        bloqueios=bloqueios,
        codigo_curso="35A",
        exigir_vaga_curso=True,
    )
    assert res_zero["total_combinacoes"] == 0
    assert res_zero["diagnostico"] is not None
    assert res_zero["diagnostico"]["disciplinas_sem_turmas"][0]["codigo"] == "DCC008"


def test_diagnostico_conflito_em_par_e_tripla() -> None:
    # Conflito direto em par (A x B)
    da = _disc("MAT001", [_turma(10, "MAT001", "A", [(1, "10:00", "12:00")])])
    db = _disc("FIS001", [_turma(20, "FIS001", "A", [(1, "11:00", "13:00")])])
    res_par = solve_grades([da, db])
    assert res_par["total_combinacoes"] == 0
    assert len(res_par["diagnostico"]["pares_incompativeis"]) == 1

    # Conflito somente em tripla (cada par é compatível, mas todas as 3 juntas não cabem em 2 slots)
    x = _disc(
        "X",
        [
            _turma(1, "X", "A", [(1, "08:00", "10:00")]),
            _turma(2, "X", "B", [(1, "10:00", "12:00")]),
        ],
    )
    y = _disc(
        "Y",
        [
            _turma(3, "Y", "A", [(1, "08:00", "10:00")]),
            _turma(4, "Y", "B", [(1, "10:00", "12:00")]),
        ],
    )
    z = _disc(
        "Z",
        [
            _turma(5, "Z", "A", [(1, "08:00", "10:00")]),
            _turma(6, "Z", "B", [(1, "10:00", "12:00")]),
        ],
    )
    res_tripla = solve_grades([x, y, z])
    assert res_tripla["total_combinacoes"] == 0
    assert res_tripla["diagnostico"]["pares_incompativeis"] == []
    assert len(res_tripla["diagnostico"]["subconjunto_maximo_compativel"]) == 2


def _turma_ocup(
    tid: int,
    cod: str,
    turma: str,
    horarios: list[tuple[int, str, str]],
    reservas: list[tuple[str, int, int]],
) -> dict:
    t = _turma(tid, cod, turma, horarios)
    t["reservas"] = [
        {"codigo_curso": c, "nome_curso": c, "vagas_ofer": ofer, "vagas_ocup": ocup}
        for c, ofer, ocup in reservas
    ]
    return t


def test_vagas_livres_rejeita_lotada_e_ordena_mais_vagas_curso() -> None:
    d1 = _disc(
        "DCC008",
        [
            # Lotada: 40/40 -> 0 livres
            _turma_ocup(1, "DCC008", "A", [(1, "08:00", "10:00")], [("35A", 40, 40)]),
            # 10 livres de 40
            _turma_ocup(2, "DCC008", "B", [(1, "10:00", "12:00")], [("35A", 40, 30)]),
            # 25 livres de 30
            _turma_ocup(3, "DCC008", "C", [(2, "10:00", "12:00")], [("35A", 30, 5)]),
        ],
    )

    res = solve_grades(
        [d1],
        codigo_curso="35A",
        exigir_vaga_curso=True,
        ordenacao="mais_vagas_curso",
    )
    assert res["total_combinacoes"] == 2
    ids = [c["turmas"][0]["id_turma"] for c in res["combinacoes"]]
    assert ids == [3, 2]  # Turma A (lotada) excluída; C (25 livres) antes de B (10 livres)
    assert res["combinacoes"][0]["metricas"]["vagas_curso_livres"] == 25
    assert res["combinacoes"][0]["metricas"]["vagas_curso_ofer"] == 30
    assert res["combinacoes"][1]["metricas"]["vagas_curso_livres"] == 10
    assert res["combinacoes"][1]["metricas"]["vagas_curso_ofer"] == 40


def test_disciplina_inativa_ignorada_no_solver_e_diagnostico() -> None:
    obrig_ok = _disc("DCC008", [_turma(1, "DCC008", "A", [(1, "08:00", "10:00")])])
    # Conflitante mas marcada como ativa=False -> não deve atrapalhar
    inativa_conflito = {
        **_disc("DCC999", [_turma(2, "DCC999", "A", [(1, "08:00", "10:00")])]),
        "ativa": False,
    }
    res = solve_grades([obrig_ok, inativa_conflito])
    assert res["total_combinacoes"] == 1
    assert [t["codigo_disciplina"] for t in res["combinacoes"][0]["turmas"]] == ["DCC008"]

    # Quando obrigatórias falham, disciplina inativa sem turmas não aparece no diagnóstico
    obrig_sem_turma = _disc("MAT001", [])
    inativa_sem_turma = {**_disc("FIS999", []), "ativa": False}
    res_diag = solve_grades([obrig_sem_turma, inativa_sem_turma])
    assert res_diag["total_combinacoes"] == 0
    cods_diag = [x["codigo"] for x in res_diag["diagnostico"]["disciplinas_sem_turmas"]]
    assert cods_diag == ["MAT001"]


def test_obrigatorias_e_opcionais_modos_nenhuma_maximo_exato() -> None:
    obrig = _disc("DCC008", [_turma(1, "DCC008", "A", [(1, "08:00", "10:00")])])
    opc1 = {
        **_disc("EST001", [_turma(2, "EST001", "A", [(1, "10:00", "12:00")])]),
        "obrigatoria": False,
    }
    # Conflita com obrig
    opc2_conflito = {
        **_disc("MAT002", [_turma(3, "MAT002", "A", [(1, "08:30", "10:30")])]),
        "obrigatoria": False,
    }
    opc3 = {
        **_disc("DCC050", [_turma(4, "DCC050", "A", [(2, "08:00", "10:00")])]),
        "obrigatoria": False,
    }
    discs = [obrig, opc1, opc2_conflito, opc3]

    # Modo "nenhuma": apenas obrigatória
    r_nenhuma = solve_grades(discs, modo_opcionais="nenhuma")
    assert r_nenhuma["total_combinacoes"] == 1
    assert [t["codigo_disciplina"] for t in r_nenhuma["combinacoes"][0]["turmas"]] == ["DCC008"]
    assert r_nenhuma["combinacoes"][0]["metricas"]["opcionais_incluidas"] == 0

    # Modo "maximo": encaixa 2 opcionais (EST001 e DCC050), ignorando MAT002 que conflita
    r_max = solve_grades(discs, modo_opcionais="maximo")
    assert r_max["total_combinacoes"] == 1
    assert [t["codigo_disciplina"] for t in r_max["combinacoes"][0]["turmas"]] == [
        "DCC008",
        "EST001",
        "DCC050",
    ]
    assert r_max["combinacoes"][0]["metricas"]["opcionais_incluidas"] == 2

    # Modo "exato" N=1: 2 combinações (DCC008+EST001 e DCC008+DCC050)
    r_ex1 = solve_grades(discs, modo_opcionais="exato", qtd_opcionais=1)
    assert r_ex1["total_combinacoes"] == 2
    assert all(c["metricas"]["opcionais_incluidas"] == 1 for c in r_ex1["combinacoes"])

    # Modo "exato" N=3: impossível porque MAT002 conflita com obrigatória
    r_ex3 = solve_grades(discs, modo_opcionais="exato", qtd_opcionais=3)
    assert r_ex3["total_combinacoes"] == 0
    assert "exatamente 3" in r_ex3["diagnostico"]["resumo"]


def test_fronteiras_horario_sem_horario_e_truncamento() -> None:
    # Adjacente: 10:00-12:00 vs 12:00-14:00 -> sem conflito
    a = _disc("A", [_turma(1, "A", "A", [(1, "10:00", "12:00")])])
    b = _disc("B", [_turma(2, "B", "A", [(1, "12:00", "14:00")])])
    r_adj = solve_grades([a, b])
    assert r_adj["total_combinacoes"] == 1
    assert r_adj["combinacoes"][0]["metricas"]["janelas_minutos"] == 0

    # Parcial: 10:00-12:00 vs 11:30-13:00 -> conflito
    c = _disc("C", [_turma(3, "C", "A", [(1, "11:30", "13:00")])])
    r_parcial = solve_grades([a, c])
    assert r_parcial["total_combinacoes"] == 0
    assert len(r_parcial["diagnostico"]["pares_incompativeis"]) == 1

    # Turma sem horário fixo (horarios=[]) convive sem conflito
    sem_hor = _disc("EAD1", [_turma(4, "EAD1", "A", [])])
    r_sem = solve_grades([a, sem_hor])
    assert r_sem["total_combinacoes"] == 1
    assert r_sem["combinacoes"][0]["metricas"]["turmas_sem_horario"] == 1

    # Teto max_contagem ativa contagem_truncada=True
    m1 = _disc("M1", [_turma(10 + i, "M1", f"T{i}", [(1, "08:00", "10:00")]) for i in range(4)])
    m2 = _disc("M2", [_turma(20 + i, "M2", f"T{i}", [(2, "08:00", "10:00")]) for i in range(4)])
    r_trunc = solve_grades([m1, m2], max_contagem=5)
    assert r_trunc["total_combinacoes"] == 5
    assert r_trunc["contagem_truncada"] is True


def test_modo_faixa_retorna_quantidades_intermediarias() -> None:
    a = {**_disc("OPT1", [_turma(1, "OPT1", "A", [(1, "08:00", "10:00")])]), "obrigatoria": False}
    b = {**_disc("OPT2", [_turma(2, "OPT2", "A", [(1, "10:00", "12:00")])]), "obrigatoria": False}
    # C sobrepõe A e B, mas A e B são compatíveis entre si
    c = {**_disc("OPT3", [_turma(3, "OPT3", "A", [(1, "09:00", "11:00")])]), "obrigatoria": False}
    discs = [a, b, c]

    faixa = solve_grades(discs, modo_opcionais="faixa", min_opcionais=1, max_opcionais=3)
    conjuntos = {
        frozenset(t["codigo_disciplina"] for t in combo["turmas"])
        for combo in faixa["combinacoes"]
    }
    assert conjuntos == {
        frozenset({"OPT1", "OPT2"}),
        frozenset({"OPT1"}),
        frozenset({"OPT2"}),
        frozenset({"OPT3"}),
    }
    assert faixa["total_combinacoes"] == 4

    # "maximo" só devolve o empacotamento completo {A, B}
    maximo = solve_grades(discs, modo_opcionais="maximo")
    assert maximo["total_combinacoes"] == 1
    assert {t["codigo_disciplina"] for t in maximo["combinacoes"][0]["turmas"]} == {
        "OPT1",
        "OPT2",
    }


def test_max_horas_semana_filtra_acima_do_teto_e_preserva_dentro() -> None:
    obrig = _disc("M", [_turma(1, "M", "A", [(1, "08:00", "10:00")])])
    o1 = {**_disc("O1", [_turma(2, "O1", "A", [(1, "10:00", "12:00")])]), "obrigatoria": False}
    o2 = {**_disc("O2", [_turma(3, "O2", "A", [(1, "12:00", "14:00")])]), "obrigatoria": False}
    discs = [obrig, o1, o2]

    sem_teto = solve_grades(discs, modo_opcionais="maximo")
    assert sem_teto["total_combinacoes"] == 1
    assert sem_teto["combinacoes"][0]["metricas"]["carga_horaria_horas"] == 6.0

    # Teto de 4h descarta a combinação de 6h e mantém as de 4h
    com_teto = solve_grades(discs, modo_opcionais="maximo", max_horas_semana=4)
    assert com_teto["total_combinacoes"] == 2
    assert all(c["metricas"]["carga_horaria_minutos"] <= 240 for c in com_teto["combinacoes"])
    assert all(c["metricas"]["carga_horaria_horas"] == 4.0 for c in com_teto["combinacoes"])


def test_ordenacao_mais_materias_e_metricas_de_carga_horaria() -> None:
    obrig = _disc("M", [_turma(1, "M", "A", [(1, "08:00", "10:00")])])
    o1 = {**_disc("O1", [_turma(2, "O1", "A", [(1, "10:00", "12:00")])]), "obrigatoria": False}
    o2 = {**_disc("O2", [_turma(3, "O2", "A", [(1, "12:00", "14:00")])]), "obrigatoria": False}

    res = solve_grades(
        [obrig, o1, o2],
        modo_opcionais="faixa",
        min_opcionais=0,
        max_opcionais=2,
        ordenacao="mais_materias",
    )
    assert res["total_combinacoes"] == 4
    primeira = res["combinacoes"][0]
    assert len(primeira["turmas"]) == 3
    assert primeira["metricas"]["carga_horaria_minutos"] == 360
    assert primeira["metricas"]["carga_horaria_horas"] == 6.0
    assert [len(c["turmas"]) for c in res["combinacoes"]] == [3, 2, 2, 1]
