"""Testes do servidor HTTP local (127.0.0.1) e persistência de escolhidas.json."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from sigax_grade.db import GradeDB
from sigax_grade.server import StateStore, create_server, generate_ics

FIXTURES = Path(__file__).parent / "fixtures"
WEB_DIR = Path(__file__).resolve().parents[1] / "web"


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _urlopen(req_or_url: str | urllib.request.Request, timeout: float = 5):
    return _NO_PROXY_OPENER.open(req_or_url, timeout=timeout)


def _http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with _urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _http_status_err(url: str, method: str = "GET", payload: dict | None = None) -> int:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with _urlopen(req, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def _seed(db: GradeDB) -> None:
    deptos = json.loads((FIXTURES / "departamentos.json").read_text(encoding="utf-8"))["content"]
    discs = json.loads((FIXTURES / "disciplinas_dcc.json").read_text(encoding="utf-8"))
    turmas_by_disc = json.loads(
        (FIXTURES / "turmas_por_disciplina.json").read_text(encoding="utf-8")
    )
    detalhes = json.loads((FIXTURES / "turma_detalhes.json").read_text(encoding="utf-8"))

    db.upsert_departamentos(deptos)
    for d in discs:
        db.upsert_disciplina(10, 2027, 1, d)
        for t in turmas_by_disc[str(d["idDisciplina"])]:
            tid = str(t["idTurma"])
            db.upsert_turma_completa(
                id_depto=10,
                id_disciplina=d["idDisciplina"],
                ano=2027,
                semestre=1,
                turma=t,
                docentes=detalhes["docentes"][tid],
                reservas=detalhes["reservas"][tid]["content"],
                horarios=detalhes["horarios"][tid],
            )


def test_server_rotas_catalogo_escolhidas_e_combinacoes(tmp_path: Path) -> None:
    db_path = tmp_path / "sigax.db"
    state_path = tmp_path / "escolhidas.json"

    with GradeDB(db_path) as db:
        _seed(db)
        server = create_server(
            db=db, state_path=state_path, web_dir=WEB_DIR, host="127.0.0.1", port=0
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            # 1. HTML da SPA
            with _urlopen(f"{base}/", timeout=5) as resp:
                assert resp.status == 200
                html = resp.read().decode("utf-8")
                assert "sigax-grade" in html

            # 2. Meta + Catálogo
            status, meta = _http_json(f"{base}/api/meta?ano=2027&semestre=1")
            assert status == 200
            assert meta["stats"]["turmas"] == 5

            status, cat = _http_json(f"{base}/api/catalogo?ano=2027&semestre=1&q=DCC008")
            assert status == 200
            assert [d["codigo"] for d in cat["disciplinas"]] == ["DCC008"]

            # 3. Persistência em escolhidas.json via PUT /api/escolhidas
            payload = {
                "ano": 2027,
                "semestre": 1,
                "curso": "35A",
                "disciplinas": ["DCC008", "DCC012", "DCC025"],
                "turmas_travadas": {"DCC008": 1267753},
                "bloqueios": [
                    {
                        "dia_numerico": 5,
                        "hora_inicio": "14:00",
                        "hora_fim": "18:00",
                        "label": "Estágio",
                    }
                ],
                "preferencias": {
                    "apenas_abertas": True,
                    "exigir_vaga_curso": True,
                    "ordenacao": "menos_janelas",
                },
            }
            status, saved = _http_json(f"{base}/api/escolhidas", method="PUT", payload=payload)
            assert status == 200
            assert state_path.is_file()
            assert len(saved["disciplinas_detalhes"]) == 3

            # Recarrega via GET e confirma persistência
            status, loaded = _http_json(f"{base}/api/escolhidas")
            assert status == 200
            assert loaded["curso"] == "35A"
            assert loaded["turmas_travadas"] == {"DCC008": 1267753}

            # 4. Combinações válidas via POST /api/combinacoes
            status, solved = _http_json(f"{base}/api/combinacoes", method="POST", payload={})
            assert status == 200
            assert solved["total_combinacoes"] == 1
            assert solved["diagnostico"] is None
            assert [t["codigo_disciplina"] for t in solved["combinacoes"][0]["turmas"]] == [
                "DCC008",
                "DCC012",
                "DCC025",
            ]
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


def test_migracao_legado_v1_para_cenarios_sem_perda(tmp_path: Path) -> None:
    state_path = tmp_path / "escolhidas.json"
    legacy_v1 = {
        "ano": 2027,
        "semestre": 1,
        "curso": "35A",
        "disciplinas": ["DCC008", "DCC012"],
        "turmas_travadas": {"DCC008": 1267753},
        "bloqueios": [
            {"dia_numerico": 2, "hora_inicio": "12:00", "hora_fim": "14:00", "label": "Almoço"}
        ],
        "preferencias": {
            "apenas_abertas": True,
            "exigir_vaga_curso": True,
            "ordenacao": "menos_dias",
        },
    }
    state_path.write_text(json.dumps(legacy_v1), encoding="utf-8")

    store = StateStore(state_path)
    migrated = store.load()
    assert migrated["cenario_ativo"] == "Plano A"
    assert "Plano A" in migrated["cenarios"]
    plano_a = migrated["cenarios"]["Plano A"]
    assert plano_a["ano"] == 2027
    assert plano_a["semestre"] == 1
    assert plano_a["curso"] == "35A"
    assert plano_a["bloqueios"] == legacy_v1["bloqueios"]
    assert plano_a["preferencias"]["ordenacao"] == "menos_dias"
    assert plano_a["preferencias"]["modo_opcionais"] == "nenhuma"
    assert plano_a["disciplinas"] == [
        {
            "codigo": "DCC008",
            "ativa": True,
            "obrigatoria": True,
            "turma_id": 1267753,
            "travada": True,
        },
        {
            "codigo": "DCC012",
            "ativa": True,
            "obrigatoria": True,
            "turma_id": None,
            "travada": False,
        },
    ]


def test_cenarios_bloqueios_multidia_opcionais_e_export_ics(tmp_path: Path) -> None:
    db_path = tmp_path / "sigax.db"
    state_path = tmp_path / "escolhidas.json"

    with GradeDB(db_path) as db:
        _seed(db)
        server = create_server(
            db=db, state_path=state_path, web_dir=WEB_DIR, host="127.0.0.1", port=0
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            # Salva 2 cenários: Plano A e Plano B (com bloqueio multi-dia e opcional)
            v2_payload = {
                "cenario_ativo": "Plano B",
                "cenarios": {
                    "Plano A": {
                        "ano": 2027,
                        "semestre": 1,
                        "curso": "35A",
                        "disciplinas": [
                            {
                                "codigo": "DCC008",
                                "ativa": True,
                                "obrigatoria": True,
                                "turma_id": 1267753,
                                "travada": True,
                            }
                        ],
                        "bloqueios": [],
                        "preferencias": {"ordenacao": "menos_janelas"},
                    },
                    "Plano B": {
                        "ano": 2027,
                        "semestre": 1,
                        "curso": "35A",
                        "disciplinas": [
                            {
                                "codigo": "DCC008",
                                "ativa": True,
                                "obrigatoria": True,
                                "turma_id": None,
                                "travada": False,
                            },
                            {
                                "codigo": "DCC012",
                                "ativa": True,
                                "obrigatoria": False,
                                "turma_id": None,
                                "travada": False,
                            },
                            {
                                "codigo": "DCC025",
                                "ativa": False,
                                "obrigatoria": True,
                                "turma_id": None,
                                "travada": False,
                            },
                        ],
                        "bloqueios": [
                            {
                                "dia_numerico": 1,
                                "hora_inicio": "12:00",
                                "hora_fim": "14:00",
                                "label": "Almoço",
                            },
                            {
                                "dia_numerico": 3,
                                "hora_inicio": "12:00",
                                "hora_fim": "14:00",
                                "label": "Almoço",
                            },
                        ],
                        "preferencias": {
                            "apenas_abertas": True,
                            "exigir_vaga_curso": True,
                            "ordenacao": "mais_vagas_curso",
                            "modo_opcionais": "maximo",
                            "qtd_opcionais": 0,
                        },
                    },
                },
            }
            status, saved = _http_json(f"{base}/api/escolhidas", method="PUT", payload=v2_payload)
            assert status == 200
            assert saved["cenario_ativo"] == "Plano B"
            assert set(saved["cenarios"].keys()) == {"Plano A", "Plano B"}
            assert len(saved["bloqueios"]) == 2

            # POST /api/combinacoes no Plano B: ignora DCC025 (ativa=False) e inclui DCC012 (opc)
            status, solved = _http_json(f"{base}/api/combinacoes", method="POST", payload={})
            assert status == 200
            assert solved["total_combinacoes"] >= 1
            cods_combo = [t["codigo_disciplina"] for t in solved["combinacoes"][0]["turmas"]]
            assert "DCC008" in cods_combo
            assert "DCC012" in cods_combo
            assert "DCC025" not in cods_combo
            assert solved["combinacoes"][0]["metricas"]["opcionais_incluidas"] == 1

            # POST /api/export.ics gera RFC 5545 válido
            req = urllib.request.Request(
                f"{base}/api/export.ics",
                data=json.dumps(
                    {"cal_name": "Plano B", "turmas": solved["combinacoes"][0]["turmas"]}
                ).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with _urlopen(req, timeout=5) as resp:
                assert resp.status == 200
                assert "text/calendar" in resp.headers.get("Content-Type", "")
                ics_body = resp.read().decode("utf-8")
                assert "BEGIN:VCALENDAR" in ics_body
                assert "END:VCALENDAR" in ics_body
                assert "BEGIN:VEVENT" in ics_body
                assert "TZID=America/Sao_Paulo" in ics_body
                assert "RRULE:FREQ=WEEKLY;BYDAY=" in ics_body
                assert "DCC008-" in ics_body
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


def test_generate_ics_campos_rfc5545() -> None:
    turmas = [
        {
            "id_turma": 42,
            "codigo_disciplina": "DCC008",
            "nome_disciplina": "Algoritmos",
            "turma": "A",
            "docentes": [{"nome": "Prof. Ada Lovelace"}],
            "horarios": [
                {
                    "id_horario": 100,
                    "dia_numerico": 1,
                    "hora_inicio": "08:00",
                    "hora_fim": "10:00",
                    "dependencia": "ICE 3401",
                }
            ],
        }
    ]
    ics = generate_ics(turmas, cal_name="Plano A", reference_date=date(2027, 3, 10))
    assert "\r\n" in ics
    assert "BEGIN:VCALENDAR\r\n" in ics
    assert "SUMMARY:DCC008-A — Algoritmos\r\n" in ics
    assert "LOCATION:ICE 3401\r\n" in ics
    assert "DESCRIPTION:Docentes: Prof. Ada Lovelace\r\n" in ics
    assert "DTSTART;TZID=America/Sao_Paulo:20270308T080000\r\n" in ics
    assert "DTEND;TZID=America/Sao_Paulo:20270308T100000\r\n" in ics
    assert "RRULE:FREQ=WEEKLY;BYDAY=MO\r\n" in ics


def test_meta_apenas_com_turmas_e_faixa_aplicada_nas_combinacoes(tmp_path: Path) -> None:
    db_path = tmp_path / "sigax.db"
    state_path = tmp_path / "escolhidas.json"

    with GradeDB(db_path) as db:
        _seed(db)
        server = create_server(
            db=db, state_path=state_path, web_dir=WEB_DIR, host="127.0.0.1", port=0
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            # Fixture tem DCC e MAT, mas só DCC possui turmas
            status, meta = _http_json(f"{base}/api/meta?ano=2027&semestre=1")
            assert status == 200
            assert [d["sigla"] for d in meta["departamentos"]] == ["DCC"]
            assert meta["stats"]["departamentos_com_turmas"] == 1
            assert meta["departamentos"][0]["total_turmas"] == 5
            assert meta["departamentos"][0]["total_disciplinas"] == 3

            payload = {
                "ano": 2027,
                "semestre": 1,
                "curso": "35A",
                "disciplinas": [
                    {"codigo": "DCC008", "ativa": True, "obrigatoria": True},
                    {"codigo": "DCC012", "ativa": True, "obrigatoria": False},
                    {"codigo": "DCC025", "ativa": True, "obrigatoria": False},
                ],
                "bloqueios": [],
                "preferencias": {
                    "apenas_abertas": True,
                    "exigir_vaga_curso": False,
                    "ordenacao": "menos_janelas",
                    "modo_opcionais": "faixa",
                    "qtd_opcionais": 0,
                    "min_opcionais": 1,
                    "max_opcionais": 2,
                    "max_horas_semana": 20,
                },
            }
            status, saved = _http_json(f"{base}/api/escolhidas", method="PUT", payload=payload)
            assert status == 200
            prefs = saved["preferencias"]
            assert prefs["modo_opcionais"] == "faixa"
            assert prefs["min_opcionais"] == 1
            assert prefs["max_opcionais"] == 2
            assert prefs["max_horas_semana"] == 20

            status, loaded = _http_json(f"{base}/api/escolhidas")
            assert status == 200
            assert loaded["preferencias"] == prefs

            # GET + POST usam a faixa persistida (inclui combinações de 1 e 2 opcionais)
            status, solved = _http_json(f"{base}/api/combinacoes", method="POST", payload={})
            assert status == 200
            assert solved["total_combinacoes"] > 0
            opcionais = {c["metricas"]["opcionais_incluidas"] for c in solved["combinacoes"]}
            assert 2 in opcionais
            assert 1 in opcionais

            # Teto de 5h de carga semanal filtra as combinações mais longas
            payload["preferencias"]["max_horas_semana"] = 5
            status, saved_teto = _http_json(f"{base}/api/escolhidas", method="PUT", payload=payload)
            assert status == 200
            assert saved_teto["preferencias"]["max_horas_semana"] == 5
            status, ceiling_5h = _http_json(f"{base}/api/combinacoes", method="POST", payload={})
            assert status == 200
            assert all(
                c["metricas"]["carga_horaria_minutos"] <= 300 for c in ceiling_5h["combinacoes"]
            )
            assert ceiling_5h["total_combinacoes"] < solved["total_combinacoes"]
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


def test_endpoints_ira_prereqs_analise_e_favoritos(tmp_path: Path) -> None:
    db_path = tmp_path / "sigax_full.db"
    state_path = tmp_path / "escolhidas.json"

    with GradeDB(db_path) as db:
        _seed(db)
        server = create_server(
            db=db, state_path=state_path, web_dir=WEB_DIR, host="127.0.0.1", port=0
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            # 1. IRA: CRUD + simulação + import/export
            st, created = _http_json(
                f"{base}/api/ira/itens",
                method="POST",
                payload={
                    "codigo": "MAT154",
                    "nome": "Cálculo I",
                    "creditos": 4,
                    "nota": 80,
                    "status": "aprovada",
                    "periodo": "2024.1",
                },
            )
            assert st == 201
            assert created["resumo"]["ira_atual"] == 80.0
            item_id = created["item"]["id"]

            st, upd = _http_json(
                f"{base}/api/ira/itens/{item_id}",
                method="PUT",
                payload={"nota": 90},
            )
            assert st == 200
            assert upd["resumo"]["ira_atual"] == 90.0

            st, sim = _http_json(
                f"{base}/api/ira/simular",
                method="POST",
                payload={
                    "simulacoes": [
                        {
                            "codigo": "MAT156",
                            "creditos": 4,
                            "nota_esperada": 70,
                            "status": "aprovada",
                        }
                    ],
                    "meta_ira": 85,
                },
            )
            assert st == 200
            assert sim["ira_simulado"] == 80.0
            assert sim["delta_ira"] == -10.0
            assert sim["meta_info"]["nota_media_necessaria"] == 80.0

            st, imp_ira = _http_json(
                f"{base}/api/ira/import",
                method="POST",
                payload={
                    "formato": "csv",
                    "modo": "merge",
                    "conteudo": (
                        "codigo,nome,creditos,nota,status,periodo\n"
                        "DCC119,Algoritmos,4,100,aprovada,2024.1\n"
                    ),
                },
            )
            assert st == 200
            assert imp_ira["importados"] == 1
            assert imp_ira["resumo"]["ira_atual"] == 95.0

            with _urlopen(f"{base}/api/ira/export?formato=csv", timeout=5) as resp:
                assert resp.status == 200
                csv_body = resp.read().decode("utf-8")
                assert "MAT154" in csv_body and "DCC119" in csv_body

            # 2. Obrigatórias & Pré-requisitos (seed automático ativo)
            st, grafo = _http_json(f"{base}/api/prereqs/grafo")
            assert st == 200
            assert grafo["resumo"]["total"] >= 20
            nodes = {n["codigo"]: n for n in grafo["nodes"]}
            assert nodes["MAT154"]["status"] == "aprovada"
            assert nodes["DCC013"]["status"] == "liberada"

            st, ob_new = _http_json(
                f"{base}/api/obrigatorias",
                method="POST",
                payload={
                    "codigo": "DCC008",
                    "nome": "Algoritmos Avançados",
                    "curso": "DCC",
                    "periodo_sugerido": 4,
                    "creditos": 4,
                    "prereqs": ["DCC013"],
                },
            )
            assert st == 201
            assert ob_new["item"]["codigo"] == "DCC008"

            st, ob_upd = _http_json(
                f"{base}/api/obrigatorias/DCC008",
                method="PUT",
                payload={"periodo_sugerido": 5},
            )
            assert st == 200
            assert ob_upd["item"]["periodo_sugerido"] == 5

            st, imp_pr = _http_json(
                f"{base}/api/prereqs/import",
                method="POST",
                payload={
                    "formato": "ufjf",
                    "modo": "merge",
                    "curso_padrao": "DCC",
                    "conteudo": "4º Período\nDCC777 - Compiladores (60h) - Pré-req: DCC013",
                },
            )
            assert st == 200
            assert imp_pr["importados"] == 1

            # 3. Análise da grade + alerta de pré-requisito pendente (DCC008 exige DCC013)
            _http_json(
                f"{base}/api/escolhidas",
                method="PUT",
                payload={
                    "ano": 2027,
                    "semestre": 1,
                    "curso": "35A",
                    "disciplinas": ["DCC008", "DCC012"],
                },
            )
            st, analise = _http_json(f"{base}/api/grade/analise", method="POST", payload={})
            assert st == 200
            assert analise["total_disciplinas"] == 2
            assert analise["carga_horaria_horas"] > 0
            assert any(
                a["tipo"] == "prereq_pendente" and a["codigo"] == "DCC008"
                for a in analise["alertas"]
            )

            # Simular IRA puxando grade atual
            st, sim_grade = _http_json(
                f"{base}/api/ira/simular",
                method="POST",
                payload={"incluir_grade_atual": True, "nota_padrao": 85},
            )
            assert st == 200
            assert len(sim_grade["itens"]) == 2

            # 4. Favoritos & Comparador lado a lado
            st, solved = _http_json(f"{base}/api/combinacoes", method="POST", payload={})
            assert st == 200
            turmas_combo = solved["combinacoes"][0]["turmas"]

            st, f1 = _http_json(
                f"{base}/api/favoritos",
                method="POST",
                payload={"nome": "Grade Manhã", "turmas": turmas_combo},
            )
            assert st == 201
            st, f2 = _http_json(
                f"{base}/api/favoritos",
                method="POST",
                payload={"nome": "Grade Compacta", "turmas": turmas_combo[:1]},
            )
            assert st == 201
            id1, id2 = f1["favorito"]["id"], f2["favorito"]["id"]

            st, fav_list = _http_json(f"{base}/api/favoritos")
            assert st == 200
            assert len(fav_list["favoritos"]) == 2

            st, comp = _http_json(
                f"{base}/api/favoritos/comparar",
                method="POST",
                payload={"ids": [id1, id2]},
            )
            assert st == 200
            assert len(comp["itens"]) == 2
            assert len(comp["disciplinas_comuns"]) == 1
            assert comp["disciplinas_exclusivas"][str(id1)]
            assert "menos_janelas" in comp["destaques"]

            # Delete favorito e item IRA + validação 400 em payload inválido
            st, _ = _http_json(f"{base}/api/favoritos/{id2}", method="DELETE")
            assert st == 200
            st, _ = _http_json(f"{base}/api/ira/itens/{item_id}", method="DELETE")
            assert st == 200
            assert (
                _http_status_err(f"{base}/api/ira/itens", method="POST", payload={"codigo": ""})
                == 400
            )
            assert (
                _http_status_err(
                    f"{base}/api/favoritos/comparar", method="POST", payload={"ids": [id1]}
                )
                == 400
            )

            # 5. Seed 1-clique do catálogo validado UFJF/DCC (54 disciplinas)
            st, seeded_ufjf = _http_json(
                f"{base}/api/prereqs/seed",
                method="POST",
                payload={"catalogo": "ufjf_dcc", "modo": "replace"},
            )
            assert st == 200
            assert seeded_ufjf["importados"] == 54
            assert seeded_ufjf["grafo"]["resumo"]["total"] == 54
            assert seeded_ufjf["grafo"]["resumo"]["requer_confirmacao_siga"] > 0
            dcc013 = next(
                n for n in seeded_ufjf["grafo"]["nodes"] if n["codigo"] == "DCC013"
            )
            assert dcc013["requer_confirmacao_siga"] is True
            assert "OU" in dcc013["prereqs_texto"]
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
