"""Testes da calculadora oficial do IRA UFJF (0–100), simulação 'E se?' e persistência."""

from __future__ import annotations

from pathlib import Path

import pytest

from sigax_grade.db import GradeDB
from sigax_grade.ira import (
    atualizar_item_historico_db,
    calcular_ira,
    deletar_item_historico_db,
    exportar_historico_csv,
    exportar_historico_json,
    importar_historico_db,
    listar_historico_db,
    normalizar_item_historico,
    normalizar_status,
    parse_historico_csv,
    parse_historico_json,
    salvar_item_historico_db,
    simular_ira,
)


def test_calcular_ira_regras_ufjf_e_evolucao() -> None:
    historico = [
        {
            "codigo": "MAT154",
            "nome": "Cálculo I",
            "creditos": 4,
            "nota": 80,
            "status": "aprovada",
            "periodo": "2024.1",
        },
        {
            "codigo": "DCC119",
            "nome": "Algoritmos",
            "creditos": 4,
            "nota": 90,
            "status": "aprovada",
            "periodo": "2024.1",
        },
        # Reprovação por nota entra no denominador
        {
            "codigo": "FIS073",
            "nome": "Física I",
            "creditos": 4,
            "nota": 40,
            "status": "reprovada",
            "periodo": "2024.2",
        },
        # Reprovação por frequência (nota None -> 0) entra no denominador
        {
            "codigo": "MAT155",
            "nome": "GA",
            "creditos": 2,
            "nota": None,
            "status": "reprovada",
            "periodo": "2024.2",
        },
        # Dispensada integraliza créditos, NÃO entra no denominador do IRA
        {
            "codigo": "QUI125",
            "nome": "Química",
            "creditos": 4,
            "nota": None,
            "status": "dispensada",
            "periodo": "2024.1",
        },
        # Trancada e cursando NÃO entram no IRA nem integralizam
        {
            "codigo": "MAT156",
            "nome": "Cálculo II",
            "creditos": 4,
            "nota": None,
            "status": "trancada",
            "periodo": "2024.2",
        },
        {
            "codigo": "EST028",
            "nome": "Estatística",
            "creditos": 4,
            "nota": 95,
            "status": "cursando",
            "periodo": "2025.1",
        },
    ]

    res = calcular_ira(historico, meta_creditos=40)
    # Soma ponderada: 80*4 + 90*4 + 40*4 + 0*2 = 320 + 360 + 160 + 0 = 840
    # Créditos no IRA: 4 + 4 + 4 + 2 = 14 => 840 / 14 = 60.00
    assert res["soma_ponderada"] == 840.0
    assert res["creditos_ira"] == 14.0
    assert res["ira_atual"] == 60.0
    # Integralizados: MAT154(4) + DCC119(4) + QUI125(4) = 12
    assert res["creditos_integralizados"] == 12.0
    assert res["creditos_faltantes"] == 28.0
    assert res["percentual_concluido"] == 30.0
    assert res["creditos_trancados"] == 4.0
    assert res["creditos_cursando"] == 4.0

    # Evolução cronológica: 2024.1 -> 85.00; 2024.2 -> 160/6 = 26.67, acum 60.00
    assert [e["periodo"] for e in res["evolucao_por_periodo"]] == ["2024.1", "2024.2"]
    assert res["evolucao_por_periodo"][0]["ira_periodo"] == 85.0
    assert res["evolucao_por_periodo"][0]["ira_acumulado"] == 85.0
    assert res["evolucao_por_periodo"][1]["ira_periodo"] == 26.67
    assert res["evolucao_por_periodo"][1]["ira_acumulado"] == 60.0


def test_calcular_ira_sem_dupla_contagem_integralizacao() -> None:
    historico = [
        {"codigo": "MAT154", "creditos": 4, "nota": 45, "status": "reprovada", "periodo": "2024.1"},
        {"codigo": "MAT154", "creditos": 4, "nota": 85, "status": "aprovada", "periodo": "2024.2"},
        {
            "codigo": "MAT154",
            "creditos": 4,
            "nota": None,
            "status": "dispensada",
            "periodo": "2025.1",
        },
    ]
    res = calcular_ira(historico, meta_creditos=20)
    assert res["ira_atual"] == 65.0
    assert res["creditos_ira"] == 8.0
    assert res["creditos_integralizados"] == 4.0


def test_simular_ira_e_meta_viavel_e_inviavel() -> None:
    historico = [
        {"codigo": "MAT154", "creditos": 10, "nota": 70, "status": "aprovada", "periodo": "2024.1"},
    ]
    sim = simular_ira(
        historico,
        [
            {"codigo": "MAT156", "creditos": 5, "nota_esperada": 90, "status": "aprovada"},
            {"codigo": "EST028", "creditos": 5, "nota_esperada": 90, "status": "cursando"},
            {"codigo": "OPT001", "creditos": 4, "nota_esperada": None, "status": "trancada"},
        ],
        meta_ira=80.0,
    )
    # Base: 700 / 10 = 70. Sim: +900 / +10 = 1600 / 20 = 80.0 (trancada ignorada)
    assert sim["ira_atual"] == 70.0
    assert sim["ira_simulado"] == 80.0
    assert sim["delta_ira"] == 10.0
    assert sim["creditos_simulados_ira"] == 10.0
    assert sim["meta_info"] == {"meta_ira": 80.0, "nota_media_necessaria": 90.0, "viavel": True}
    assert sim["itens"][2]["entra_no_ira"] is False
    assert sim["itens"][0]["impacto_individual"] > 0

    sim_inv = simular_ira(
        historico,
        [{"codigo": "MAT156", "creditos": 2, "nota_esperada": 100}],
        meta_ira=95.0,
    )
    assert sim_inv["meta_info"]["viavel"] is False
    assert sim_inv["meta_info"]["nota_media_necessaria"] > 100.0


def test_normalizacao_validacoes_e_import_export_csv_json() -> None:
    assert normalizar_status("Aprovado") == "aprovada"
    assert normalizar_status("RF") == "reprovada"
    assert normalizar_status("Aproveitamento") == "dispensada"

    item = normalizar_item_historico(
        {"codigo": "dcc119", "carga_horaria": 60, "nota": "87,5", "status": "aprovada"}
    )
    assert item["codigo"] == "DCC119"
    assert item["creditos"] == 4.0
    assert item["nota"] == 87.5

    # Reprovada sem nota vira 0.0
    rep = normalizar_item_historico({"codigo": "MAT154", "status": "RF", "creditos": 4})
    assert rep["nota"] == 0.0

    with pytest.raises(ValueError):
        normalizar_item_historico({"codigo": "MAT154", "status": "aprovada", "nota": 105})
    with pytest.raises(ValueError):
        normalizar_item_historico({"codigo": "MAT154", "status": "aprovada"})

    csv_semicolon = (
        "\ufeffcodigo;nome;creditos;nota;status;periodo\n"
        "MAT154;Cálculo I;4;82,5;aprovada;2024.1\n"
        "FIS073;Física I;4;;trancada;2024.2\n"
    )
    parsed_csv = parse_historico_csv(csv_semicolon)
    assert len(parsed_csv) == 2
    assert parsed_csv[0]["nota"] == 82.5
    assert parsed_csv[1]["nota"] is None

    # Roundtrip JSON e CSV
    json_out = exportar_historico_json(parsed_csv)
    assert len(parse_historico_json(json_out)) == 2
    csv_out = exportar_historico_csv(parsed_csv)
    assert len(parse_historico_csv(csv_out)) == 2


def test_persistencia_sqlite_crud_e_modos_import(tmp_path: Path) -> None:
    with GradeDB(tmp_path / "ira.db") as db:
        it1 = salvar_item_historico_db(
            db,
            {
                "codigo": "MAT154",
                "nome": "Cálculo I",
                "creditos": 4,
                "nota": 75,
                "status": "aprovada",
                "periodo": "2024.1",
            },
        )
        assert it1["id"] > 0
        # Upsert no mesmo (codigo, periodo) atualiza sem duplicar
        it1_up = salvar_item_historico_db(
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
        assert it1_up["id"] == it1["id"]
        assert it1_up["nota"] == 88.0

        updated = atualizar_item_historico_db(db, it1["id"], {"nota": 92})
        assert updated is not None and updated["nota"] == 92.0

        # Merge adiciona novo sem apagar existente
        n_merge = importar_historico_db(
            db,
            [
                {
                    "codigo": "DCC119",
                    "creditos": 4,
                    "nota": 90,
                    "status": "aprovada",
                    "periodo": "2024.1",
                }
            ],
            modo="merge",
        )
        assert n_merge == 1
        assert len(listar_historico_db(db)) == 2

        # Replace substitui tudo
        n_rep = importar_historico_db(
            db,
            [
                {
                    "codigo": "EST028",
                    "creditos": 4,
                    "nota": 80,
                    "status": "aprovada",
                    "periodo": "2025.1",
                }
            ],
            modo="replace",
        )
        assert n_rep == 1
        rows = listar_historico_db(db)
        assert [r["codigo"] for r in rows] == ["EST028"]

        assert deletar_item_historico_db(db, rows[0]["id"]) is True
        assert listar_historico_db(db) == []
