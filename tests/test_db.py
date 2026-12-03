"""Testes da camada SQLite (GradeDB)."""

from __future__ import annotations

import json
from pathlib import Path

from sigax_grade.db import GradeDB

FIXTURES = Path(__file__).parent / "fixtures"


def _load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _seed_db(db: GradeDB) -> None:
    deptos = _load_fixture("departamentos.json")["content"]
    discs = _load_fixture("disciplinas_dcc.json")
    turmas_by_disc = _load_fixture("turmas_por_disciplina.json")
    detalhes = _load_fixture("turma_detalhes.json")

    db.upsert_departamentos(deptos)
    for d in discs:
        db.upsert_disciplina(10, 2027, 1, d)
        for t in turmas_by_disc[str(d["idDisciplina"])]:
            tid = str(t["idTurma"])
            reservas = detalhes["reservas"][tid]["content"]
            db.upsert_turma_completa(
                id_depto=10,
                id_disciplina=d["idDisciplina"],
                ano=2027,
                semestre=1,
                turma=t,
                docentes=detalhes["docentes"][tid],
                reservas=reservas,
                horarios=detalhes["horarios"][tid],
            )


def test_upserts_idempotentes_e_substituicao_horarios(tmp_path: Path) -> None:
    db_file = tmp_path / "sigax.db"
    with GradeDB(db_file) as db:
        _seed_db(db)
        stats_first = db.get_stats()
        assert stats_first["departamentos"] == 2
        assert stats_first["disciplinas"] == 3
        assert stats_first["turmas"] == 5
        assert stats_first["horarios"] == 6

        # Re-inserir os mesmos dados mantém contagens idênticas
        _seed_db(db)
        stats_second = db.get_stats()
        assert stats_second == stats_first

        # Re-extrair turma 1267753 com apenas 1 horário remove o antigo obsoleto
        turmas_by_disc = _load_fixture("turmas_por_disciplina.json")
        detalhes = _load_fixture("turma_detalhes.json")
        db.upsert_turma_completa(
            id_depto=10,
            id_disciplina=2532,
            ano=2027,
            semestre=1,
            turma=turmas_by_disc["2532"][0],
            docentes=[],
            reservas=[],
            horarios=[detalhes["horarios"]["1267753"][0]],
        )
        res = db.get_disciplinas_por_codigos(["DCC008"], ano=2027, semestre=1)
        turma_a = [t for t in res[0]["turmas"] if t["id_turma"] == 1267753][0]
        assert len(turma_a["horarios"]) == 1
        assert turma_a["docentes"] == []
        assert turma_a["reservas"] == []


def test_consultas_catalogo_cursos_e_filtros() -> None:
    with GradeDB(":memory:") as db:
        _seed_db(db)

        assert db.resolve_departamento("dcc")["id_depto"] == 10
        assert db.resolve_departamento(20)["sigla"] == "MAT"
        assert db.resolve_departamento("INEXISTENTE") is None

        cursos = db.list_cursos(ano=2027, semestre=1)
        cods_curso = {c["codigo_curso"] for c in cursos}
        assert cods_curso == {"35A", "65C"}

        # Filtro por docente
        by_doc = db.list_disciplinas_catalogo(ano=2027, semestre=1, query="EPSILON")
        assert [d["codigo"] for d in by_doc] == ["DCC025"]

        # Filtro por vaga de curso (65C só tem vaga em DCC008)
        by_curso = db.list_disciplinas_catalogo(
            ano=2027,
            semestre=1,
            codigo_curso="65C",
            apenas_com_vaga_curso=True,
        )
        assert [d["codigo"] for d in by_curso] == ["DCC008"]

        # Preserva ordem solicitada e inclui disciplina sem turmas
        ordered = db.get_disciplinas_por_codigos(
            ["DCC025", "MAT999", "DCC008"], ano=2027, semestre=1
        )
        assert [d["codigo"] for d in ordered] == ["DCC025", "MAT999", "DCC008"]
        assert ordered[1]["turmas"] == []


def test_filtro_vagas_livres_rejeita_lotada_e_preserva_departamentos() -> None:
    with GradeDB(":memory:") as db:
        db.upsert_departamentos(
            [
                {"idDepto": 79, "depto": "DEP DCC", "nome": "COMPUTAÇÃO"},
                {"idDepto": 115, "depto": "DEP MAT", "nome": "MATEMÁTICA"},
            ]
        )
        # Turma lotada (40/40) no DEP DCC
        db.upsert_turma_completa(
            id_depto=79,
            id_disciplina=1,
            ano=2027,
            semestre=1,
            turma={
                "idTurma": 9001,
                "codigoDisciplina": "DCC100",
                "nomeDisciplina": "TURMA LOTADA",
                "turma": "A",
                "nome": "DCC100-A",
                "vagasOfer": 40,
                "situacao": "Aberta",
            },
            docentes=[],
            reservas=[
                {
                    "idReservaTurma": 5001,
                    "codigoCurso": "35A",
                    "nomeCurso": "CIÊNCIA DA COMPUTAÇÃO",
                    "vagasOfer": 40,
                    "vagasOcup": 40,
                }
            ],
            horarios=[],
        )
        # Turma com vagas livres (40 ofer, 35 ocup -> 5 livres) no DEP MAT
        db.upsert_turma_completa(
            id_depto=115,
            id_disciplina=2,
            ano=2027,
            semestre=1,
            turma={
                "idTurma": 9002,
                "codigoDisciplina": "MAT154",
                "nomeDisciplina": "CÁLCULO I",
                "turma": "A",
                "nome": "MAT154-A",
                "vagasOfer": 40,
                "situacao": "Aberta",
            },
            docentes=[],
            reservas=[
                {
                    "idReservaTurma": 5002,
                    "codigoCurso": "35A",
                    "nomeCurso": "CIÊNCIA DA COMPUTAÇÃO",
                    "vagasOfer": 40,
                    "vagasOcup": 35,
                }
            ],
            horarios=[],
        )

        # Sem filtro de vaga, ambos os departamentos aparecem independentes
        todos = db.list_disciplinas_catalogo(ano=2027, semestre=1)
        assert {d["codigo"]: d["depto_sigla"] for d in todos} == {
            "DCC100": "DEP DCC",
            "MAT154": "DEP MAT",
        }
        # Verifica campo vagas_livres hidratado
        by_cod = {d["codigo"]: d for d in todos}
        assert by_cod["DCC100"]["turmas"][0]["reservas"][0]["vagas_livres"] == 0
        assert by_cod["MAT154"]["turmas"][0]["reservas"][0]["vagas_livres"] == 5

        # Com apenas_com_vaga_curso=True, rejeita DCC100 (40/40 lotada) e mantém MAT154
        com_vaga = db.list_disciplinas_catalogo(
            ano=2027,
            semestre=1,
            codigo_curso="35A",
            apenas_com_vaga_curso=True,
        )
        assert [d["codigo"] for d in com_vaga] == ["MAT154"]


def test_list_departamentos_apenas_com_turmas_e_stats() -> None:
    with GradeDB(":memory:") as db:
        _seed_db(db)

        # Fixture tem DCC e MAT, mas só DCC possui turmas
        assert len(db.list_departamentos()) == 2
        com_turmas = db.list_departamentos(apenas_com_turmas=True)
        assert [d["sigla"] for d in com_turmas] == ["DCC"]
        assert com_turmas[0]["total_disciplinas"] == 3
        assert com_turmas[0]["total_turmas"] == 5

        assert db.get_stats()["departamentos_com_turmas"] == 1

        # Período sem turmas não deve listar departamento algum
        assert db.list_departamentos(apenas_com_turmas=True, ano=2027, semestre=2) == []
