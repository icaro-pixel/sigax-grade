"""Testes do cliente OAuth2/PKCE (mockado) e do extrator incremental."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from sigax_grade.auth import SigaClient, load_env_file
from sigax_grade.db import GradeDB
from sigax_grade.extractor import SigaExtractor

FIXTURES = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fake_resp(
    status_code: int = 200,
    json_data: Any = None,
    headers: dict[str, str] | None = None,
    text: str = "",
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.is_redirect = status_code in (301, 302, 303, 307)
    resp.text = text
    resp.url = "https://auth.ufjf.br/oauth2/authorize"
    resp.json.return_value = json_data
    return resp


def test_load_env_file_valida_chmod_600(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.test"
    env_file.write_text(
        "# comentario\nSIGA_CPF=12345678901\nSIGA_SENHA='segredo'\nSIGA_CLIENT_SECRET=abc\n",
        encoding="utf-8",
    )
    os.chmod(env_file, 0o644)
    with pytest.raises(PermissionError, match="chmod 600"):
        load_env_file(env_file)

    os.chmod(env_file, 0o600)
    data = load_env_file(env_file)
    assert data == {
        "SIGA_CPF": "12345678901",
        "SIGA_SENHA": "segredo",
        "SIGA_CLIENT_SECRET": "abc",
    }


def test_siga_client_pkce_auth_401_refresh_e_retry_429() -> None:
    session = MagicMock()
    session.headers = {}

    # Fluxo de 1ª autenticação + GET 429 -> 200 + GET 401 -> reauth -> 200
    session.get.side_effect = [
        _fake_resp(200),  # GET /login
        _fake_resp(302, headers={"Location": "https://sigax.ufjf.br?code=CODE_1&state=x"}),
        _fake_resp(429, headers={"Retry-After": "0"}),  # api_get tentativa 1
        _fake_resp(200, json_data={"ok": True}),  # api_get tentativa 2
        _fake_resp(401),  # 2º api_get recebe 401
        _fake_resp(200),  # reauth GET /login
        _fake_resp(302, headers={"Location": "https://sigax.ufjf.br?code=CODE_2&state=y"}),
        _fake_resp(200, json_data={"refreshed": True}),  # 2º api_get após reauth
    ]
    session.post.side_effect = [
        _fake_resp(302, headers={"Location": "/"}),  # POST /login
        _fake_resp(200, json_data={"access_token": "tok_1"}),  # POST /oauth2/token
        _fake_resp(302, headers={"Location": "/"}),  # reauth POST /login
        _fake_resp(200, json_data={"access_token": "tok_2"}),  # reauth POST /oauth2/token
    ]

    sleeps: list[float] = []
    client = SigaClient(
        "123.456.789-01",
        "senha_fake",
        "secret_fake",
        session=session,
        sleep_fn=sleeps.append,
    )
    assert client.username == "12345678901"

    assert client.api_get("/academico/ping") == {"ok": True}
    assert sleeps == [0.0]

    assert client.api_get("/academico/ping2") == {"refreshed": True}
    assert client.access_token == "tok_2"


def test_siga_client_401_persistente_aborta() -> None:
    session = MagicMock()
    session.headers = {}
    session.get.side_effect = [
        _fake_resp(401),  # 1ª tentativa com token já definido
        _fake_resp(200),  # reauth GET /login
        _fake_resp(302, headers={"Location": "https://sigax.ufjf.br?code=CODE_X"}),
        _fake_resp(401),  # 401 persistente
    ]
    session.post.side_effect = [
        _fake_resp(302, headers={"Location": "/"}),
        _fake_resp(200, json_data={"access_token": "tok_new"}),
    ]
    client = SigaClient("user", "pass", "sec", session=session, sleep_fn=lambda _: None)
    client.access_token = "tok_old"

    with pytest.raises(PermissionError, match="401 persistente"):
        client.api_get("/academico/teste")


def test_api_get_paginated_multiplas_paginas_e_fallback_lista() -> None:
    client = SigaClient("u", "p", "s", session=MagicMock(), sleep_fn=lambda _: None)
    client.access_token = "tok"

    pages = [
        {"content": [{"id": 1}, {"id": 2}], "last": False, "totalPages": 2},
        {"content": [{"id": 3}], "last": True, "totalPages": 2},
    ]
    client.api_get = MagicMock(side_effect=pages)  # type: ignore[method-assign]
    assert client.api_get_paginated("/x", page_size=2) == [{"id": 1}, {"id": 2}, {"id": 3}]

    client.api_get = MagicMock(return_value=[{"id": 99}])  # type: ignore[method-assign]
    assert client.api_get_paginated("/y") == [{"id": 99}]


def test_extractor_coleta_completa_com_throttle_e_persistencia(tmp_path: Path) -> None:
    deptos_payload = _load_fixture("departamentos.json")
    discs_payload = _load_fixture("disciplinas_dcc.json")
    turmas_by_disc = _load_fixture("turmas_por_disciplina.json")
    detalhes = _load_fixture("turma_detalhes.json")

    def fake_api_get(endpoint: str, params: dict[str, Any] | None = None) -> Any:
        params = params or {}
        if endpoint == "/academico/departamento/":
            return deptos_payload
        if endpoint == "/academico/disciplina/planodepartamental":
            return discs_payload
        if endpoint == "/academico/turma/planodepartamental":
            return turmas_by_disc[str(params["idDisciplina"])]
        if endpoint.endswith("/docentes"):
            tid = endpoint.split("/")[3]
            return detalhes["docentes"][tid]
        if endpoint.endswith("/reservas-turma"):
            tid = endpoint.split("/")[3]
            return detalhes["reservas"][tid]
        if endpoint.endswith("/horarios-dependencias"):
            tid = endpoint.split("/")[3]
            return detalhes["horarios"][tid]
        raise AssertionError(f"Endpoint inesperado: {endpoint}")

    client = SigaClient("u", "p", "s", session=MagicMock(), sleep_fn=lambda _: None)
    client.access_token = "tok"
    client.api_get = MagicMock(side_effect=fake_api_get)  # type: ignore[method-assign]

    sleeps: list[float] = []
    with GradeDB(tmp_path / "sigax.db") as db:
        extractor = SigaExtractor(client, db, delay_seconds=0.1, sleep_fn=sleeps.append)
        report = extractor.extract_departamento("dcc", 2027, 1)

        assert report.depto_sigla == "DCC"
        assert report.disciplinas_count == 3
        assert report.turmas_count == 5
        assert report.erros == []
        assert len(sleeps) > 0

        stats = db.get_stats()
        assert stats["turmas"] == 5
        assert stats["horarios"] == 6
        assert stats["reservas"] == 5


def test_extractor_resolve_depto_prefixo_dep_case_insensitive_e_ambiguo(tmp_path: Path) -> None:
    deptos_ufjf = {
        "content": [
            {"idDepto": 79, "depto": "DEP DCC", "nome": "DEPARTAMENTO DE CIÊNCIA DA COMPUTAÇÃO"},
            {"idDepto": 101, "depto": "DEP EST", "nome": "DEPARTAMENTO DE ESTATÍSTICA"},
            {"idDepto": 106, "depto": "DEP FSI", "nome": "DEPTO FISIOLOGIA - JF"},
            {"idDepto": 387, "depto": "DEP FSI", "nome": "DEPTO FISIOLOGIA - GV"},
        ],
        "last": True,
        "totalPages": 1,
    }

    def fake_api_get(endpoint: str, params: dict[str, Any] | None = None) -> Any:
        if endpoint == "/academico/departamento/":
            return deptos_ufjf
        if endpoint == "/academico/disciplina/planodepartamental":
            return []
        raise AssertionError(f"Endpoint inesperado: {endpoint}")

    client = SigaClient("u", "p", "s", session=MagicMock(), sleep_fn=lambda _: None)
    client.access_token = "tok"
    client.api_get = MagicMock(side_effect=fake_api_get)  # type: ignore[method-assign]

    with GradeDB(tmp_path / "sigax.db") as db:
        extractor = SigaExtractor(client, db, delay_seconds=0.0, sleep_fn=lambda _: None)

        # Sem prefixo e case-insensitive: "dcc" -> "DEP DCC" (id 79)
        rep = extractor.extract_departamento("dcc", 2027, 1)
        assert rep.id_depto == 79
        assert rep.depto_sigla == "DEP DCC"

        # Correspondência exata case-insensitive: "dep est" -> "DEP EST" (id 101)
        rep_est = extractor.extract_departamento("dep est", 2027, 1)
        assert rep_est.id_depto == 101
        assert rep_est.depto_sigla == "DEP EST"

        # Sigla ambígua (com e sem prefixo DEP) lista todos os candidatos com ID
        with pytest.raises(ValueError, match="ambígua") as exc_full:
            extractor.extract_departamento("DEP FSI", 2027, 1)
        assert "106" in str(exc_full.value)
        assert "387" in str(exc_full.value)

        with pytest.raises(ValueError, match="ambígua") as exc_short:
            extractor.extract_departamento("fsi", 2027, 1)
        assert "106" in str(exc_short.value)
        assert "387" in str(exc_short.value)

        # Desambiguação pelo ID inteiro funciona diretamente
        rep_gv = extractor.extract_departamento(387, 2027, 1)
        assert rep_gv.id_depto == 387
        assert rep_gv.depto_sigla == "DEP FSI"
