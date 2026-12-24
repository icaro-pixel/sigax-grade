"""Testes de matérias obrigatórias, pré-requisitos, grafo topológico e importadores UFJF."""

from __future__ import annotations

from pathlib import Path

from sigax_grade.db import GradeDB
from sigax_grade.ira import salvar_item_historico_db
from sigax_grade.prereqs import (
    CATALOGO_INICIAL_UFJF,
    atualizar_obrigatoria_db,
    carregar_catalogo_ufjf_dcc,
    construir_grafo_prereqs,
    deletar_obrigatoria_db,
    importar_obrigatorias_db,
    importar_prereqs_auto,
    listar_obrigatorias_db,
    parse_planilha_ufjf,
    parse_prereqs_csv,
    parse_prereqs_json,
    salvar_obrigatoria_db,
    seed_catalogo_inicial_db,
    seed_catalogo_ufjf_dcc_db,
    verificar_prereqs_grade,
)


def test_grafo_prereqs_simples_multi_and_coreq_e_min_creditos() -> None:
    historico = [
        {"codigo": "MAT154", "creditos": 4, "nota": 85, "status": "aprovada", "periodo": "2024.1"},
        {"codigo": "MAT155", "creditos": 4, "nota": 80, "status": "aprovada", "periodo": "2024.1"},
        {"codigo": "DCC119", "creditos": 4, "nota": 90, "status": "aprovada", "periodo": "2024.1"},
    ]
    grafo = construir_grafo_prereqs(
        CATALOGO_INICIAL_UFJF,
        historico,
        codigos_grade_atual={"MAT156"},
        codigos_ofertados={"MAT156", "MAT158", "DCC013"},
    )
    by_code = {n["codigo"]: n for n in grafo["nodes"]}

    # Aprovadas no histórico
    assert by_code["MAT154"]["status"] == "aprovada"
    assert by_code["DCC119"]["status"] == "aprovada"
    # Na grade atual -> cursando
    assert by_code["MAT156"]["status"] == "cursando"
    assert by_code["MAT156"]["na_grade_atual"] is True
    # Multi-AND: MAT158 exige MAT155 (ok); DCC013 exige DCC119 (ok)
    assert by_code["MAT158"]["status"] == "liberada"
    assert by_code["MAT158"]["ofertada_no_periodo"] is True
    assert by_code["DCC013"]["status"] == "liberada"
    # Co-requisito DCC120 -> DCC119 (já aprovada) => liberada
    assert by_code["DCC120"]["status"] == "liberada"
    # Bloqueadas: MAT157 exige MAT156 (ainda cursando, não aprovada)
    assert by_code["MAT157"]["status"] == "bloqueada"
    assert any("MAT156" in m for m in by_code["MAT157"]["motivos_bloqueio"])
    # EST099 exige EST031 e 40 créditos mínimos
    assert by_code["EST099"]["status"] == "bloqueada"
    assert any("40" in m for m in by_code["EST099"]["motivos_bloqueio"])
    # Impacto transitivo e níveis topológicos
    assert by_code["MAT154"]["nivel_topologico"] == 0
    assert by_code["MAT156"]["nivel_topologico"] >= 1
    assert by_code["MAT154"]["cadeia_impacto"] >= 5
    assert grafo["ciclos"] == []


def test_grafo_detecta_ciclo_e_filtra_por_curso_e_status() -> None:
    itens = [
        {
            "codigo": "AAA101",
            "nome": "A",
            "curso": "CursoX",
            "periodo_sugerido": 1,
            "creditos": 4,
            "obrigatoria": True,
            "prereqs": ["BBB102"],
            "coreqs": [],
            "min_creditos": 0,
        },
        {
            "codigo": "BBB102",
            "nome": "B",
            "curso": "CursoX",
            "periodo_sugerido": 2,
            "creditos": 4,
            "obrigatoria": True,
            "prereqs": ["AAA101"],
            "coreqs": [],
            "min_creditos": 0,
        },
        {
            "codigo": "CCC103",
            "nome": "C",
            "curso": "Outro",
            "periodo_sugerido": 1,
            "creditos": 4,
            "obrigatoria": True,
            "prereqs": [],
            "coreqs": [],
            "min_creditos": 0,
        },
    ]
    g_all = construir_grafo_prereqs(itens)
    assert g_all["ciclos"] == ["AAA101", "BBB102"]

    g_filt = construir_grafo_prereqs(itens, filtro_curso="CursoX", filtro_status="bloqueada")
    assert [n["codigo"] for n in g_filt["nodes"]] == ["AAA101", "BBB102"]


def test_verificar_prereqs_grade_emite_alertas_prereq_coreq_e_creditos() -> None:
    turmas = [
        {"codigo_disciplina": "MAT156", "nome_disciplina": "Cálculo II"},
        {"codigo_disciplina": "EST032", "nome_disciplina": "Regressão"},
        {"codigo_disciplina": "EST099", "nome_disciplina": "TCC"},
    ]
    alertas = verificar_prereqs_grade(turmas, CATALOGO_INICIAL_UFJF, historico=[])
    tipos = {(a["codigo"], a["tipo"]) for a in alertas}
    assert ("MAT156", "prereq_pendente") in tipos
    assert ("EST032", "coreq_pendente") in tipos
    assert ("EST099", "prereq_creditos") in tipos


def test_importadores_json_csv_e_planilha_ufjf() -> None:
    # 1. JSON
    j_items = parse_prereqs_json(
        '{"obrigatorias": [{"codigo": "MAT154", "nome": "Cálculo I", "prereqs": []}, '
        '{"codigo": "MAT156", "nome": "Cálculo II", "prereqs": ["MAT154"]}]}'
    )
    assert [x["codigo"] for x in j_items] == ["MAT154", "MAT156"]

    # 2. CSV com cabeçalhos em português
    csv_txt = (
        "código;nome;período;créditos;pré-requisitos;co-requisitos;curso\n"
        "DCC119;Algoritmos;1;4;-;-;DCC\n"
        "DCC120;Lab Prog;1;2;-;DCC119;DCC\n"
        "DCC013;ED I;2;4;DCC119;-;DCC\n"
    )
    c_items = parse_prereqs_csv(csv_txt)
    assert len(c_items) == 3
    assert c_items[1]["coreqs"] == ["DCC119"]
    assert c_items[2]["prereqs"] == ["DCC119"]

    # 3. Planilha / texto colado UFJF com títulos de período, TSV e formato livre
    ufjf_txt = """
    1º Período
    MAT154\tCálculo I\t60h\t-
    2º Período
    MAT156 - Cálculo II (60h) - Pré-req: MAT154, MAT155
    3º Período
    EST032 | Regressão | 4 cr | MAT158, EST030 | Co-req: EST031
    """
    u_items = parse_planilha_ufjf(ufjf_txt, curso_padrao="Estatística")
    by_code = {i["codigo"]: i for i in u_items}
    assert set(by_code.keys()) == {"MAT154", "MAT156", "EST032"}
    assert by_code["MAT154"]["periodo_sugerido"] == 1
    assert by_code["MAT156"]["periodo_sugerido"] == 2
    assert by_code["MAT156"]["prereqs"] == ["MAT154", "MAT155"]
    assert by_code["EST032"]["periodo_sugerido"] == 3
    assert by_code["EST032"]["coreqs"] == ["EST031"]
    assert by_code["EST032"]["prereqs"] == ["MAT158", "EST030"]

    # Auto-detecção
    assert len(importar_prereqs_auto(csv_txt, formato="auto")) == 3
    assert len(importar_prereqs_auto(ufjf_txt, formato="auto")) == 3


def test_persistencia_sqlite_seed_crud_e_integracao_historico(tmp_path: Path) -> None:
    with GradeDB(tmp_path / "prereqs.db") as db:
        seeded = seed_catalogo_inicial_db(db)
        assert seeded == len(CATALOGO_INICIAL_UFJF)
        # Segunda chamada sem force não sobrescreve
        assert seed_catalogo_inicial_db(db) == 0

        saved = salvar_obrigatoria_db(
            db,
            {
                "codigo": "DCC999",
                "nome": "Tópicos Especiais",
                "curso": "DCC",
                "periodo_sugerido": 5,
                "creditos": 4,
                "prereqs": ["DCC013"],
            },
        )
        assert saved["codigo"] == "DCC999"

        patched = atualizar_obrigatoria_db(db, "DCC999", {"status_manual": "aprovada"})
        assert patched is not None and patched["status_manual"] == "aprovada"

        salvar_item_historico_db(
            db,
            {
                "codigo": "MAT154",
                "nome": "Cálculo I",
                "creditos": 4,
                "nota": 88,
                "status": "aprovada",
                "periodo": "2024.1",
            },
        )
        grafo = construir_grafo_prereqs(listar_obrigatorias_db(db))
        assert any(n["codigo"] == "DCC999" and n["status"] == "aprovada" for n in grafo["nodes"])

        assert deletar_obrigatoria_db(db, "DCC999") is True
        assert importar_obrigatorias_db(
            db, [{"codigo": "NEW001", "nome": "Nova", "creditos": 4}], modo="replace"
        ) == 1
        assert [r["codigo"] for r in listar_obrigatorias_db(db)] == ["NEW001"]


def test_catalogo_ufjf_dcc_54_e_prereqs_compostos_or_and(tmp_path: Path) -> None:
    itens = carregar_catalogo_ufjf_dcc()
    assert len(itens) == 54

    with GradeDB(tmp_path / "ufjf_dcc.db") as db:
        importados = seed_catalogo_ufjf_dcc_db(db, modo="replace")
        assert importados == 54
        salvas = listar_obrigatorias_db(db)
        assert len(salvas) == 54

        # 1. Sem histórico: DCC013 bloqueada com expressão (DCC119 + DCC120) OU DCC199
        g0 = construir_grafo_prereqs(salvas, [])
        by0 = {n["codigo"]: n for n in g0["nodes"]}
        assert g0["resumo"]["total"] == 54
        assert g0["resumo"]["requer_confirmacao_siga"] > 0
        assert by0["DCC013"]["status"] == "bloqueada"
        assert by0["DCC013"]["requer_confirmacao_siga"] is True
        assert "DCC199" in by0["DCC013"]["prereqs_texto"]
        assert "OU" in by0["DCC013"]["prereqs_texto"]
        assert "DCC-CC" in by0["DCC013"]["cursos"]
        assert by0["DCC059"]["periodo_sugerido"] == 0
        assert g0["ciclos"] == []

        def _aprov(cod: str, cred: int = 4, nota: int = 85) -> dict[str, object]:
            return {
                "codigo": cod,
                "creditos": cred,
                "nota": nota,
                "status": "aprovada",
                "periodo": "2024.1",
            }

        # 2. Apenas DCC119 não libera DCC013 (falta DCC120 do ramo AND)
        g1 = construir_grafo_prereqs(salvas, [_aprov("DCC119", 4, 80)])
        assert {n["codigo"]: n for n in g1["nodes"]}["DCC013"]["status"] == "bloqueada"

        # 3. DCC119 + DCC120 libera DCC013
        g2 = construir_grafo_prereqs(salvas, [_aprov("DCC119", 4, 80), _aprov("DCC120", 2, 85)])
        assert {n["codigo"]: n for n in g2["nodes"]}["DCC013"]["status"] == "liberada"

        # 4. Apenas DCC199 (ramo OR alternativo) libera DCC013 e zera alerta na grade
        h_or = [
            _aprov("DCC199", 6, 90),
            _aprov("EST077", 4, 82),
            _aprov("DCC200", 4, 85),
            _aprov("MAT143", 4, 80),
            _aprov("DCC160", 4, 88),
        ]
        g3 = construir_grafo_prereqs(salvas, h_or)
        by3 = {n["codigo"]: n for n in g3["nodes"]}
        assert by3["DCC013"]["status"] == "liberada"
        assert by3["EST053"]["status"] == "liberada"
        assert by3["DCC063"]["status"] == "liberada"

        alertas = verificar_prereqs_grade(
            [
                {"codigo_disciplina": "DCC013", "nome_disciplina": "Estrutura de Dados"},
                {"codigo_disciplina": "EST053", "nome_disciplina": "Inferência II"},
                {"codigo_disciplina": "DCC063", "nome_disciplina": "LFA"},
            ],
            salvas,
            h_or,
        )
        assert alertas == []

        # 5. Filtro por curso específico funciona com lista `cursos`
        g_est = construir_grafo_prereqs(salvas, filtro_curso="ESTATISTICA-2024")
        assert len(g_est["nodes"]) > 10
        assert all("ESTATISTICA-2024" in n["cursos"] for n in g_est["nodes"])
