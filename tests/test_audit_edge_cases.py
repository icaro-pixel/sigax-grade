"""Suíte de auditoria de edge cases com fixtures sintéticas (sem data/sigax.db)."""

from __future__ import annotations

import http.client
import json
import math
import threading
from pathlib import Path
from typing import Any

import pytest

from sigax_grade.db import GradeDB
from sigax_grade.ira import (
    calcular_ira,
    normalizar_item_historico,
    parse_historico_csv,
    simular_ira,
)
from sigax_grade.prereqs import (
    _parse_prereq_list,
    construir_grafo_prereqs,
    normalizar_obrigatoria,
    parse_planilha_ufjf,
    seed_catalogo_inicial_db,
)
from sigax_grade.server import StateStore, create_server, generate_ics
from sigax_grade.solver import (
    _extract_intervals,
    analisar_grade,
    solve_grades,
    turmas_conflitam,
)

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


def _make_turma(
    id_turma: int,
    codigo: str,
    horarios: list[tuple[int, str, str]],
    *,
    turma: str = "A",
    situacao: str = "Aberta",
    reservas: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id_turma": id_turma,
        "codigo_disciplina": codigo,
        "nome_disciplina": f"Disciplina {codigo}",
        "turma": turma,
        "situacao": situacao,
        "horarios": [
            {
                "id_horario": f"{id_turma}-{idx}",
                "dia_numerico": dia,
                "hora_inicio": ini,
                "hora_fim": fim,
                "dependencia": "ICE-101",
            }
            for idx, (dia, ini, fim) in enumerate(horarios)
        ],
        "reservas": reservas or [],
        "docentes": [{"nome": "Prof. Sintético"}],
    }


def _make_disc(
    codigo: str,
    turmas: list[dict[str, Any]],
    *,
    obrigatoria: bool = True,
    ativa: bool = True,
) -> dict[str, Any]:
    return {
        "codigo": codigo,
        "nome": f"Disciplina {codigo}",
        "obrigatoria": obrigatoria,
        "ativa": ativa,
        "turmas": turmas,
    }


def _raw_request(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        req_headers = dict(headers or {})
        skip_host = any(k.lower() == "host" for k in req_headers)
        if body is not None and not any(k.lower() == "content-length" for k in req_headers):
            req_headers["Content-Length"] = str(len(body))
        conn.putrequest(method, path, skip_host=skip_host)
        for key, val in req_headers.items():
            conn.putheader(key, val)
        conn.endheaders(body)
        resp = conn.getresponse()
        data = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, data
    finally:
        conn.close()


def _seed_minimal_db(db: GradeDB) -> None:
    db.upsert_departamentos([{"idDepto": 99, "depto": "TST", "nome": "Depto Teste"}])
    db.upsert_disciplina(
        99,
        2027,
        1,
        {"idDisciplina": 1001, "codigo": "TST101", "nome": "Teste I"},
    )
    db.upsert_turma_completa(
        id_depto=99,
        id_disciplina=1001,
        ano=2027,
        semestre=1,
        turma={"idTurma": 5001, "turma": "A", "situacao": "Aberta"},
        docentes=[{"idDocente": 1, "nome": "Prof. Teste"}],
        reservas=[{"codigoCurso": "99A", "vagasOfer": 10, "vagasOcup": 2}],
        horarios=[
            {
                "idHorario": 9001,
                "diaNumerico": 1,
                "horaInicio": "08:00",
                "horaFim": "10:00",
                "dependencia": "Sala 1",
            }
        ],
    )


# ---- solver.py ----


def test_solver_adjacent_partial_hhmmss_and_invalid_dia() -> None:
    t_a = _make_turma(1, "AAA101", [(1, "10:00", "12:00")])
    t_adj = _make_turma(2, "BBB102", [(1, "12:00", "14:00")])
    t_ov = _make_turma(3, "CCC103", [(1, "11:30", "13:00")])
    t_sec_a = _make_turma(4, "DDD104", [(2, "10:00:00", "12:00:00")])
    t_sec_adj = _make_turma(5, "EEE105", [(2, "12:00:00", "14:00:00")])

    assert turmas_conflitam(t_a, t_adj) is False
    assert turmas_conflitam(t_a, t_ov) is True
    assert turmas_conflitam(t_sec_a, t_sec_adj) is False

    bad_horarios = [
        {"dia_numerico": 0, "hora_inicio": "08:00", "hora_fim": "10:00"},
        {"dia_numerico": 7, "hora_inicio": "08:00", "hora_fim": "10:00"},
        {"dia_numerico": True, "hora_inicio": "08:00", "hora_fim": "10:00"},
        {"dia_numerico": False, "hora_inicio": "08:00", "hora_fim": "10:00"},
        {"dia_numerico": None, "hora_inicio": "08:00", "hora_fim": "10:00"},
        {"dia_numerico": "abc", "hora_inicio": "08:00", "hora_fim": "10:00"},
        {"dia_numerico": 3, "hora_inicio": "08:00", "hora_fim": "10:00"},
    ]
    assert _extract_intervals(bad_horarios) == [(3, 480, 600)]


def test_solver_codigo_normalization_and_dedup() -> None:
    t1 = _make_turma(101, "dcc008", [(1, "08:00", "10:00")], turma="A")
    t2 = _make_turma(102, "dcc008", [(2, "08:00", "10:00")], turma="B")
    t_dup = _make_turma(103, "DCC008", [(3, "08:00", "10:00")], turma="C")

    res = solve_grades(
        [
            _make_disc(" dcc008 ", [t1, t2]),
            _make_disc("DCC008", [t_dup]),
        ],
        turmas_travadas={"dcc008": 102},
    )
    assert res["total_combinacoes"] == 1
    assert [t["id_turma"] for t in res["combinacoes"][0]["turmas"]] == [102]


def test_solver_max_horas_validation_merged_slots_and_diagnostics() -> None:
    t_overlap_self = _make_turma(
        1,
        "TST101",
        [(1, "08:00", "10:00"), (1, "09:00", "11:00")],
    )
    for bad_cap in (True, False, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            solve_grades(
                [_make_disc("TST101", [t_overlap_self])],
                max_horas_semana=bad_cap,  # type: ignore[arg-type]
            )

    # Intervalos sobrepostos dentro da mesma turma somam 3h (180 min), não 4h
    merged_res = solve_grades([_make_disc("TST101", [t_overlap_self])], max_horas_semana=3)
    assert merged_res["total_combinacoes"] == 1
    assert merged_res["combinacoes"][0]["metricas"]["carga_horaria_minutos"] == 180

    t_a = _make_turma(10, "AAA101", [(1, "08:00", "12:00")])
    t_b = _make_turma(11, "BBB102", [(2, "08:00", "12:00")])
    cap_res = solve_grades(
        [_make_disc("AAA101", [t_a]), _make_disc("BBB102", [t_b])],
        max_horas_semana=6,
    )
    assert cap_res["total_combinacoes"] == 0
    assert "excedem o limite" in cap_res["diagnostico"]["resumo"]
    assert "6h" in cap_res["diagnostico"]["resumo"]

    opc_res = solve_grades(
        [_make_disc("OPC101", [t_a], obrigatoria=False)],
        modo_opcionais="faixa",
        min_opcionais=0,
        max_opcionais=0,
    )
    assert opc_res["total_combinacoes"] == 0
    assert "0–0" in opc_res["diagnostico"]["resumo"]


def test_solver_analisar_grade_conflict_alert_codigo_fallback() -> None:
    t_empty_cod = _make_turma(1, "", [(1, "08:00", "10:00")])
    t_named = _make_turma(2, "MAT154", [(1, "09:00", "11:00")])
    res = analisar_grade(
        [t_empty_cod, t_named],
        bloqueios=[
            {
                "dia_numerico": 1,
                "hora_inicio": "09:30",
                "hora_fim": "10:30",
                "label": "Estágio",
            }
        ],
    )
    conflito_alertas = [a for a in res["alertas"] if a["tipo"] == "conflito"]
    assert any(a["codigo"] == "MAT154" for a in conflito_alertas)


# ---- ira.py ----


@pytest.mark.parametrize("bad_val", [math.nan, math.inf, -math.inf, "NaN", "inf", True, False])
def test_ira_rejects_non_finite_and_bool(bad_val: Any) -> None:
    with pytest.raises(ValueError):
        normalizar_item_historico(
            {
                "codigo": "MAT154",
                "creditos": bad_val,
                "nota": 80,
                "status": "aprovada",
            }
        )
    with pytest.raises(ValueError):
        calcular_ira(
            [
                {
                    "codigo": "MAT154",
                    "creditos": 4,
                    "nota": bad_val,
                    "status": "aprovada",
                }
            ]
        )
    with pytest.raises(ValueError):
        simular_ira(
            [],
            [{"codigo": "MAT154", "creditos": 4, "nota_esperada": bad_val}],
        )


def test_ira_status_edge_cases_and_same_code_reprovacao() -> None:
    hist = [
        {
            "codigo": "MAT154",
            "creditos": 4,
            "nota": None,
            "status": "reprovada",
            "periodo": "24.1",
        },
        {
            "codigo": "MAT154",
            "creditos": 4,
            "nota": 80.0,
            "status": "aprovada",
            "periodo": "24.2",
        },
        {
            "codigo": "MAT155",
            "creditos": 4,
            "nota": 90.0,
            "status": "trancada",
            "periodo": "24.1",
        },
        {
            "codigo": "EST028",
            "creditos": 4,
            "nota": None,
            "status": "dispensada",
            "periodo": "24.1",
        },
    ]
    res = calcular_ira(hist, meta_creditos=20)
    # Reprovada sem nota entra com 0.0; aprovada entra com 80.0; trancada/dispensada fora do IRA
    assert res["ira_atual"] == 40.0
    assert res["creditos_ira"] == 8.0
    assert res["creditos_integralizados"] == 8.0
    assert res["creditos_trancados"] == 4.0
    assert res["creditos_dispensados"] == 4.0
    assert res["creditos_faltantes"] == 12.0


def test_ira_simular_rounding_drift_and_integralizados_dedup() -> None:
    # base_pond = 0.1 * 50.04 = 5.004 (arredondado em base["soma_ponderada"] viraria 5.00)
    hist_drift = [
        {"codigo": "DRF001", "creditos": 0.1, "nota": 50.04, "status": "aprovada"},
    ]
    sim_drift = simular_ira(
        hist_drift,
        [{"codigo": "DRF002", "creditos": 0.1, "nota_esperada": 50.0, "status": "aprovada"}],
        meta_ira=50.02,
    )
    assert sim_drift["ira_simulado"] == 50.02
    assert sim_drift["meta_info"]["nota_media_necessaria"] == 50.0
    assert sim_drift["meta_info"]["viavel"] is True

    hist_dedup = [
        {"codigo": "MAT154", "creditos": 4.0, "nota": 75.0, "status": "aprovada"},
    ]
    sim_dedup = simular_ira(
        hist_dedup,
        [
            {"codigo": "MAT154", "creditos": 4.0, "status": "aprovada", "nota_esperada": 90.0},
            {"codigo": "EST028", "creditos": 4.0, "status": "dispensada"},
            {"codigo": "EST028", "creditos": 4.0, "status": "aprovada", "nota_esperada": 85.0},
            {"codigo": "", "creditos": 2.0, "status": "aprovada", "nota_esperada": 80.0},
            {"codigo": "", "creditos": 3.0, "status": "dispensada"},
        ],
    )
    # MAT154 (4) + EST028 (4) + dois registros sem código (2 + 3) = 13 créditos
    assert sim_dedup["creditos_integralizados_simulados"] == 13.0


def test_ira_parse_csv_portuguese_aliases() -> None:
    csv_accent = "Código;Créditos;Período;Média;Situação\nMAT154;4;2025.1;82,5;Aprovada\n"
    items_accent = parse_historico_csv(csv_accent)
    assert len(items_accent) == 1
    assert items_accent[0]["codigo"] == "MAT154"
    assert items_accent[0]["creditos"] == 4.0
    assert items_accent[0]["nota"] == 82.5
    assert items_accent[0]["status"] == "aprovada"

    csv_short = "cod;ch;media;situacao\nDCC119;60;;Reprovada\n"
    items_short = parse_historico_csv(csv_short)
    assert len(items_short) == 1
    assert items_short[0]["codigo"] == "DCC119"
    assert items_short[0]["carga_horaria"] == 60
    assert items_short[0]["creditos"] == 4.0
    assert items_short[0]["nota"] == 0.0
    assert items_short[0]["status"] == "reprovada"


# ---- prereqs.py ----


def test_prereqs_parse_or_and_planilha_variants() -> None:
    expected_or = [{"op": "OR", "itens": ["MAT154", "MAT155"]}]
    assert _parse_prereq_list("MAT154 OU MAT155") == expected_or
    assert _parse_prereq_list("MAT154 OR MAT155") == expected_or
    assert _parse_prereq_list("MAT154 | MAT155") == expected_or

    assert _parse_prereq_list("DCC119 + DCC120 OU DCC199") == [
        {"op": "OR", "itens": [{"op": "AND", "itens": ["DCC119", "DCC120"]}, "DCC199"]}
    ]
    assert _parse_prereq_list("MAT154 OU MAT155, DCC119") == [
        {"op": "OR", "itens": ["MAT154", "MAT155"]},
        "DCC119",
    ]

    free_items = parse_planilha_ufjf("MAT156 - Cálculo II (60h) - Pré-req: MAT154 OU MAT155")
    assert free_items[0]["prereqs"] == expected_or

    pipe_items = parse_planilha_ufjf("2 | MAT156 | Cálculo II | 60h | MAT154 OU MAT155")
    assert pipe_items[0]["prereqs"] == expected_or


def test_prereqs_normalizar_validation_and_zero_periodo() -> None:
    zero = normalizar_obrigatoria({"codigo": "OPT001", "periodo_sugerido": 0, "creditos": 2})
    assert zero["periodo_sugerido"] == 0

    for bad_per in (-1, "-2", True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            normalizar_obrigatoria({"codigo": "BAD001", "periodo_sugerido": bad_per})

    for bad_num in (True, float("nan"), float("inf"), -1):
        with pytest.raises(ValueError):
            normalizar_obrigatoria({"codigo": "BAD002", "creditos": bad_num})

    for bad_min in (True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            normalizar_obrigatoria({"codigo": "BAD003", "min_creditos": bad_min})


def test_prereqs_cycle_excludes_downstream_and_mutual_coreqs() -> None:
    obrig_cycle = [
        {"codigo": "AAA101", "nome": "A", "periodo_sugerido": 1, "prereqs": ["BBB102"]},
        {"codigo": "BBB102", "nome": "B", "periodo_sugerido": 2, "prereqs": ["AAA101"]},
        {"codigo": "CCC103", "nome": "C", "periodo_sugerido": 3, "prereqs": ["BBB102"]},
    ]
    g = construir_grafo_prereqs(obrig_cycle)
    assert g["ciclos"] == ["AAA101", "BBB102"]
    node_c = next(n for n in g["nodes"] if n["codigo"] == "CCC103")
    assert node_c["status"] == "bloqueada"
    assert isinstance(node_c["nivel_topologico"], int)

    obrig_coreq = [
        {"codigo": "CRQ101", "nome": "C1", "periodo_sugerido": 1, "coreqs": ["CRQ102"]},
        {"codigo": "CRQ102", "nome": "C2", "periodo_sugerido": 1, "coreqs": ["CRQ101"]},
    ]
    gc = construir_grafo_prereqs(obrig_coreq)
    assert gc["ciclos"] == []
    by_code = {n["codigo"]: n for n in gc["nodes"]}
    assert by_code["CRQ101"]["status"] == "liberada"
    assert by_code["CRQ102"]["status"] == "liberada"
    assert by_code["CRQ101"]["coreqs_simultaneos"] == ["CRQ102"]
    assert by_code["CRQ102"]["coreqs_simultaneos"] == ["CRQ101"]


def test_prereqs_seed_catalogo_inicial_idempotent() -> None:
    with GradeDB(":memory:") as db:
        first = seed_catalogo_inicial_db(db, force=False)
        second = seed_catalogo_inicial_db(db, force=False)
        assert first > 0
        assert second == 0


# ---- server.py ----


def test_ics_escapes_bare_cr_and_sanitizes_uid() -> None:
    turma = {
        "id_turma": "12\r\n3",
        "codigo_disciplina": "TST101",
        "turma": "A",
        "nome_disciplina": "Linha1\rLinha2",
        "docentes": [{"nome": "Prof\rX"}],
        "horarios": [
            {
                "id_horario": "h\r\n1",
                "dia_numerico": 1,
                "hora_inicio": "08:00",
                "hora_fim": "10:00",
                "dependencia": "Sala\r1",
            }
        ],
    }
    ics = generate_ics([turma])
    lines = ics.split("\r\n")
    uid_line = next(line for line in lines if line.startswith("UID:"))
    assert "\r" not in uid_line and "\n" not in uid_line
    assert "sigax-12-3-h-1@sigax-grade.local" == uid_line.removeprefix("UID:")
    assert any("Linha1\\nLinha2" in line for line in lines)
    assert any("Prof\\nX" in line for line in lines)
    assert any("Sala\\n1" in line for line in lines)


def test_state_store_recovers_from_corrupt_json(tmp_path: Path) -> None:
    state_file = tmp_path / "escolhidas.json"
    state_file.write_text("{corrupt json", encoding="utf-8")
    loaded = StateStore(state_file).load()
    assert loaded["cenario_ativo"] == "Plano A"
    assert loaded["cenarios"]["Plano A"]["disciplinas"] == []


def test_server_security_validation_and_conflict_409(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    state_path = tmp_path / "escolhidas.json"

    with GradeDB(db_path) as db:
        _seed_minimal_db(db)
        server = create_server(
            db=db,
            state_path=state_path,
            web_dir=WEB_DIR,
            host="127.0.0.1",
            port=0,
            seed_prereqs=False,
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Security headers em GET / e GET /api/meta
            for route in ("/", "/api/meta"):
                status, hdrs, _ = _raw_request(port, "GET", route)
                assert status == 200
                assert hdrs.get("x-frame-options") == "DENY"
                assert hdrs.get("referrer-policy") == "no-referrer"
                assert hdrs.get("x-content-type-options") == "nosniff"
                assert "default-src 'self'" in hdrs.get("content-security-policy", "")

            # Bloqueio de Host não-loopback (DNS rebinding)
            st, _, _ = _raw_request(port, "GET", "/api/meta", headers={"Host": "evil.example"})
            assert st == 403
            st, _, _ = _raw_request(
                port,
                "POST",
                "/api/combinacoes",
                body=b"{}",
                headers={"Host": "evil.example", "Content-Type": "application/json"},
            )
            assert st == 403

            # Bloqueio de Origin malicioso ou "null" (CSRF)
            st, _, _ = _raw_request(
                port,
                "POST",
                "/api/combinacoes",
                body=b"{}",
                headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
            assert st == 403
            st, _, _ = _raw_request(
                port,
                "PUT",
                "/api/escolhidas",
                body=b"{}",
                headers={"Origin": "null", "Content-Type": "application/json"},
            )
            assert st == 403
            st, _, _ = _raw_request(
                port,
                "DELETE",
                "/api/favoritos/999",
                headers={"Origin": "https://evil.example"},
            )
            assert st == 403

            # Origin loopback e Origin omitido permitidos
            st, _, _ = _raw_request(
                port,
                "POST",
                "/api/combinacoes",
                body=b"{}",
                headers={"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
            )
            assert st == 200
            st, _, _ = _raw_request(
                port,
                "POST",
                "/api/combinacoes",
                body=b"{}",
                headers={"Content-Type": "application/json"},
            )
            assert st == 200

            # Rejeição de NaN / Infinity em JSON
            for bad_json in (b'{"meta_ira": NaN}', b'{"meta_ira": Infinity}'):
                st, _, _ = _raw_request(
                    port,
                    "POST",
                    "/api/ira/simular",
                    body=bad_json,
                    headers={"Content-Type": "application/json"},
                )
                assert st == 400

            # Validação estrita de payloads (400, não 500)
            bad_cases: list[tuple[str, str, dict[str, Any]]] = [
                ("POST", "/api/export.ics", {"turmas": ["bad"]}),
                ("POST", "/api/grade/analise", {"turmas": "bad"}),
                ("POST", "/api/favoritos", {"turmas": ["bad"]}),
                ("PUT", "/api/escolhidas", {"disciplinas": "DCC008"}),
                ("PUT", "/api/escolhidas", {"preferencias": []}),
                ("PUT", "/api/escolhidas", {"bloqueios": "x"}),
                ("PUT", "/api/escolhidas", {"ano": True}),
                (
                    "PUT",
                    "/api/escolhidas",
                    {
                        "bloqueios": [
                            {
                                "dia_numerico": True,
                                "hora_inicio": "08:00",
                                "hora_fim": "10:00",
                            }
                        ]
                    },
                ),
                ("POST", "/api/ira/simular", {"meta_ira": "nan"}),
                ("POST", "/api/ira/simular", {"incluir_grade_atual": True, "nota_padrao": True}),
                ("POST", "/api/combinacoes", {"max_retornadas": True}),
                ("POST", "/api/favoritos/comparar", {"ids": [True, 2]}),
            ]
            for method, route, payload in bad_cases:
                st, _, _ = _raw_request(
                    port,
                    method,
                    route,
                    body=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                assert st == 400, f"{method} {route} com {payload!r} retornou {st}"

            # Conflito UNIQUE (codigo, periodo) no PUT /api/ira/itens/<id> -> 409
            st1, _, _ = _raw_request(
                port,
                "POST",
                "/api/ira/itens",
                body=json.dumps(
                    {
                        "codigo": "MAT154",
                        "nome": "Cálculo I",
                        "creditos": 4,
                        "nota": 80,
                        "status": "aprovada",
                        "periodo": "2024.1",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            assert st1 == 201
            st2, _, data2 = _raw_request(
                port,
                "POST",
                "/api/ira/itens",
                body=json.dumps(
                    {
                        "codigo": "MAT155",
                        "nome": "GA",
                        "creditos": 4,
                        "nota": 75,
                        "status": "aprovada",
                        "periodo": "2024.1",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            assert st2 == 201
            id2 = json.loads(data2.decode("utf-8"))["item"]["id"]

            st_conf, _, _ = _raw_request(
                port,
                "PUT",
                f"/api/ira/itens/{id2}",
                body=json.dumps({"codigo": "MAT154", "periodo": "2024.1"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            assert st_conf == 409
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
