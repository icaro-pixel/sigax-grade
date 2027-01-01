"""Mini-servidor HTTP local (127.0.0.1) usando stdlib ThreadingHTTPServer."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import threading
import urllib.parse
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from sigax_grade.db import GradeDB
from sigax_grade.ira import (
    DEFAULT_META_CREDITOS,
    atualizar_item_historico_db,
    calcular_ira,
    deletar_item_historico_db,
    exportar_historico_csv,
    exportar_historico_json,
    importar_historico_db,
    listar_historico_db,
    parse_historico_csv,
    parse_historico_json,
    salvar_item_historico_db,
    simular_ira,
)
from sigax_grade.prereqs import (
    atualizar_obrigatoria_db,
    construir_grafo_prereqs,
    deletar_obrigatoria_db,
    importar_obrigatorias_db,
    importar_prereqs_auto,
    listar_obrigatorias_db,
    salvar_obrigatoria_db,
    seed_catalogo_inicial_db,
    seed_catalogo_ufjf_dcc_db,
    verificar_prereqs_grade,
)
from sigax_grade.solver import analisar_grade, parse_time_minutes, solve_grades

VALID_ORDENACOES = (
    "menos_janelas",
    "menos_dias",
    "mais_tarde",
    "mais_cedo",
    "mais_vagas_curso",
    "mais_materias",
)
VALID_MODOS_OPCIONAIS = ("nenhuma", "maximo", "exato", "faixa")
ICS_BYDAY = {1: "MO", 2: "TU", 3: "WE", 4: "TH", 5: "FR", 6: "SA"}
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CSP_HEADER = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "connect-src 'self'; font-src 'self' data:; object-src 'none'; "
    "frame-ancestors 'none'; base-uri 'self'"
)

DEFAULT_CENARIO: dict[str, Any] = {
    "ano": None,
    "semestre": None,
    "curso": "",
    "disciplinas": [],
    "bloqueios": [],
    "preferencias": {
        "apenas_abertas": True,
        "exigir_vaga_curso": False,
        "ordenacao": "menos_janelas",
        "modo_opcionais": "nenhuma",
        "qtd_opcionais": 0,
        "min_opcionais": 0,
        "max_opcionais": None,
        "max_horas_semana": None,
    },
}

DEFAULT_STATE: dict[str, Any] = {
    "cenario_ativo": "Plano A",
    "cenarios": {"Plano A": deepcopy(DEFAULT_CENARIO)},
}


def _ics_escape(text: str) -> str:
    return (
        str(text or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\r", "\\n")
        .replace("\n", "\\n")
    )


def _ics_uid_part(value: Any, default: str = "item") -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value or "").strip()).strip("-")
    return clean or default


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Constante JSON não permitida: {token}")


def _extract_hostname(netloc: str) -> str:
    raw = str(netloc or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(f"//{raw}")
    except ValueError:
        return ""
    return (parsed.hostname or "").strip().lower()


def _allowed_hosts(bound_host: str) -> frozenset[str]:
    h = bound_host.strip().lower().strip("[]")
    if h in ("", "0.0.0.0", "::"):
        return _LOOPBACK_HOSTS
    return _LOOPBACK_HOSTS | {h}


def _parse_int_strict(val: Any, *, field: str = "valor") -> int:
    if isinstance(val, bool):
        raise ValueError(f"Campo '{field}' não pode ser booleano.")
    if isinstance(val, float) and (not math.isfinite(val) or not val.is_integer()):
        raise ValueError(f"Campo '{field}' deve ser inteiro: {val!r}")
    return int(val)


def _parse_float_strict(val: Any, *, field: str = "valor") -> float:
    if isinstance(val, bool):
        raise ValueError(f"Campo '{field}' não pode ser booleano.")
    if isinstance(val, str):
        val = val.strip().replace(",", ".")
    num = float(val)
    if not math.isfinite(num):
        raise ValueError(f"Campo '{field}' deve ser um número finito.")
    return num


def _validate_turmas_list(turmas: Any) -> list[dict[str, Any]]:
    if not isinstance(turmas, list):
        raise ValueError("Campo 'turmas' deve ser uma lista.")
    for item in turmas:
        if not isinstance(item, dict):
            raise ValueError("Cada item em 'turmas' deve ser um objeto.")
    return turmas


def _safe_filename(name: str, default: str = "grade.ics") -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(name or "").strip()).strip("-.")
    return clean or default


def generate_ics(
    turmas: list[dict[str, Any]],
    *,
    cal_name: str = "sigax-grade",
    reference_date: date | None = None,
) -> str:
    """Gera calendário semanal RFC 5545 (.ics) no fuso America/Sao_Paulo."""
    ref = reference_date or date.today()
    # Segunda-feira da semana de referência para alinhar DTSTART ao BYDAY
    monday = ref - timedelta(days=ref.weekday())
    dtstamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//sigax-grade//UFJF//PT-BR",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_ics_escape(cal_name)}",
        "X-WR-TIMEZONE:America/Sao_Paulo",
        "BEGIN:VTIMEZONE",
        "TZID:America/Sao_Paulo",
        "BEGIN:STANDARD",
        "DTSTART:19700101T000000",
        "TZOFFSETFROM:-0300",
        "TZOFFSETTO:-0300",
        "TZNAME:BRT",
        "END:STANDARD",
        "END:VTIMEZONE",
    ]

    for t in turmas:
        cod = str(t.get("codigo_disciplina") or "").strip()
        turma_cod = str(t.get("turma") or "").strip()
        nome_disc = str(t.get("nome_disciplina") or cod).strip()
        summary = f"{cod}-{turma_cod} — {nome_disc}" if turma_cod else f"{cod} — {nome_disc}"
        docentes = ", ".join(
            str(d.get("nome") or "").strip()
            for d in (t.get("docentes") or [])
            if str(d.get("nome") or "").strip()
        )
        desc = f"Docentes: {docentes}" if docentes else "Docente não definido"

        for idx, h in enumerate(t.get("horarios") or []):
            dia_num = int(h.get("dia_numerico") or 0)
            byday = ICS_BYDAY.get(dia_num)
            if not byday:
                continue
            ini_str = str(h.get("hora_inicio") or "").strip()
            fim_str = str(h.get("hora_fim") or "").strip()
            if not ini_str or not fim_str:
                continue
            ini_m = parse_time_minutes(ini_str)
            fim_m = parse_time_minutes(fim_str)
            if fim_m <= ini_m:
                continue

            event_date = monday + timedelta(days=dia_num - 1)
            dt_prefix = event_date.strftime("%Y%m%d")
            dtstart = f"{dt_prefix}T{ini_m // 60:02d}{ini_m % 60:02d}00"
            dtend = f"{dt_prefix}T{fim_m // 60:02d}{fim_m % 60:02d}00"
            uid_raw = h.get("id_horario") or f"{dia_num}-{idx}"
            tid_part = _ics_uid_part(t.get("id_turma", cod), "turma")
            uid_part = _ics_uid_part(uid_raw, f"{dia_num}-{idx}")
            uid = f"sigax-{tid_part}-{uid_part}@sigax-grade.local"
            loc = str(h.get("dependencia") or "").strip()

            lines.extend(
                [
                    "BEGIN:VEVENT",
                    f"UID:{uid}",
                    f"DTSTAMP:{dtstamp}",
                    f"DTSTART;TZID=America/Sao_Paulo:{dtstart}",
                    f"DTEND;TZID=America/Sao_Paulo:{dtend}",
                    f"RRULE:FREQ=WEEKLY;BYDAY={byday}",
                    f"SUMMARY:{_ics_escape(summary)}",
                    f"DESCRIPTION:{_ics_escape(desc)}",
                ]
            )
            if loc:
                lines.append(f"LOCATION:{_ics_escape(loc)}")
            lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def comparar_favoritos(itens: list[dict[str, Any]]) -> dict[str, Any]:
    """Compara lado a lado 2+ grades favoritas com métricas e destaques."""
    enriched: list[dict[str, Any]] = []
    sets_codigos: list[set[str]] = []

    for fav in itens:
        turmas = fav.get("turmas") or []
        analise = analisar_grade(turmas, codigo_curso=fav.get("curso") or None)
        codigos = {
            str(t.get("codigo_disciplina") or "").strip().upper()
            for t in turmas
            if t.get("codigo_disciplina")
        }
        sets_codigos.append(codigos)
        enriched.append({**fav, "analise": analise})

    destaques: dict[str, list[int]] = {}
    if enriched:
        min_jan = min(x["analise"]["janelas_minutos"] for x in enriched)
        destaques["menos_janelas"] = [
            x["id"] for x in enriched if x["analise"]["janelas_minutos"] == min_jan
        ]

        max_livres = max(len(x["analise"]["dias_uteis_livres"]) for x in enriched)
        destaques["mais_dias_livres"] = [
            x["id"]
            for x in enriched
            if len(x["analise"]["dias_uteis_livres"]) == max_livres
        ]

        com_ini = [
            (x["id"], parse_time_minutes(x["analise"]["hora_mais_cedo"]))
            for x in enriched
            if x["analise"]["hora_mais_cedo"]
        ]
        if com_ini:
            max_ini = max(v for _, v in com_ini)
            destaques["comeca_mais_tarde"] = [fid for fid, v in com_ini if v == max_ini]

        com_fim = [
            (x["id"], parse_time_minutes(x["analise"]["hora_mais_tarde"]))
            for x in enriched
            if x["analise"]["hora_mais_tarde"]
        ]
        if com_fim:
            min_fim = min(v for _, v in com_fim)
            destaques["termina_mais_cedo"] = [fid for fid, v in com_fim if v == min_fim]

        max_vagas = max(x["analise"]["vagas_curso_livres"] for x in enriched)
        if max_vagas > 0:
            destaques["mais_vagas_curso"] = [
                x["id"] for x in enriched if x["analise"]["vagas_curso_livres"] == max_vagas
            ]

    comuns = sorted(set.intersection(*sets_codigos)) if sets_codigos else []
    exclusivas = {
        str(enriched[i]["id"]): sorted(sets_codigos[i] - set(comuns))
        for i in range(len(enriched))
    }

    return {
        "itens": enriched,
        "destaques": destaques,
        "disciplinas_comuns": comuns,
        "disciplinas_exclusivas": exclusivas,
    }


def _normalize_disciplinas_list(
    raw_list: Any, travadas_v1: dict[str, int] | None = None
) -> list[dict[str, Any]]:
    if raw_list is None:
        return []
    if not isinstance(raw_list, list):
        raise ValueError("Campo 'disciplinas' deve ser uma lista.")
    travadas = travadas_v1 or {}
    seen: set[str] = set()
    result: list[dict[str, Any]] = []

    for item in raw_list:
        if isinstance(item, dict):
            cod = str(item.get("codigo") or "").strip().upper()
            if not cod or cod in seen:
                continue
            seen.add(cod)
            ativa = bool(item.get("ativa", True))
            obrigatoria = bool(item.get("obrigatoria", True))
            raw_tid = item.get("turma_id")
            turma_id = (
                _parse_int_strict(raw_tid, field="turma_id")
                if raw_tid not in (None, "")
                else None
            )
            travada = bool(item.get("travada", False))
            if cod in travadas:
                if turma_id is None:
                    turma_id = travadas[cod]
                travada = True
            if turma_id is None:
                travada = False
            result.append(
                {
                    "codigo": cod,
                    "ativa": ativa,
                    "obrigatoria": obrigatoria,
                    "turma_id": turma_id,
                    "travada": travada,
                }
            )
        else:
            cod = str(item).strip().upper()
            if not cod or cod in seen:
                continue
            seen.add(cod)
            turma_id = travadas.get(cod)
            result.append(
                {
                    "codigo": cod,
                    "ativa": True,
                    "obrigatoria": True,
                    "turma_id": turma_id,
                    "travada": turma_id is not None,
                }
            )
    return result


def _normalize_prefs_extras(pref_raw: dict[str, Any]) -> dict[str, Any]:
    """Normaliza as preferências de faixa/horas, tolerando JSON legado sem as chaves."""
    max_opc_raw = pref_raw.get("max_opcionais")
    max_opc = (
        _parse_int_strict(max_opc_raw, field="max_opcionais")
        if max_opc_raw not in (None, "")
        else None
    )
    horas_raw = pref_raw.get("max_horas_semana")
    horas = (
        _parse_float_strict(horas_raw, field="max_horas_semana")
        if horas_raw not in (None, "")
        else None
    )
    min_opc_raw = pref_raw.get("min_opcionais")
    min_opc = (
        _parse_int_strict(min_opc_raw, field="min_opcionais")
        if min_opc_raw not in (None, "")
        else 0
    )
    return {
        "min_opcionais": max(0, min_opc),
        "max_opcionais": max(0, max_opc) if max_opc is not None else None,
        "max_horas_semana": horas if horas is not None and horas > 0 else None,
    }


class StateStore:
    """Persistência atômica e thread-safe de data/escolhidas.json (com suporte a cenários)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read_unlocked(self) -> dict[str, Any]:
        state = deepcopy(DEFAULT_STATE)
        if not self.path.is_file():
            return state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return state
        if isinstance(raw, dict):
            return self._normalize(raw)
        return state

    def load(self) -> dict[str, Any]:
        with self._lock:
            return self._read_unlocked()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Corpo JSON deve ser um objeto.")
        with self._lock:
            if isinstance(payload.get("cenarios"), dict) and payload["cenarios"]:
                normalized = self._normalize(payload)
            else:
                # Payload no formato legado v1: preserva outros cenários existentes
                existing = self._read_unlocked()
                ativo_nome = existing["cenario_ativo"]
                existing["cenarios"][ativo_nome] = self._normalize_cenario(payload)
                normalized = existing

            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.path.with_suffix(f".json.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp_path.write_text(
                json.dumps(normalized, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp_path, self.path)
        return normalized

    @classmethod
    def _normalize_cenario(cls, raw: dict[str, Any]) -> dict[str, Any]:
        ano = (
            _parse_int_strict(raw["ano"], field="ano")
            if raw.get("ano") not in (None, "")
            else None
        )
        semestre = (
            _parse_int_strict(raw["semestre"], field="semestre")
            if raw.get("semestre") not in (None, "")
            else None
        )
        curso = str(raw.get("curso") or "").strip().upper()

        travadas_raw = raw.get("turmas_travadas") or {}
        travadas_v1: dict[str, int] = {}
        if isinstance(travadas_raw, dict):
            for k, v in travadas_raw.items():
                cod = str(k).strip().upper()
                if cod and v not in (None, ""):
                    travadas_v1[cod] = _parse_int_strict(v, field="turmas_travadas")

        disciplinas = _normalize_disciplinas_list(raw.get("disciplinas"), travadas_v1)

        raw_bloqueios = raw.get("bloqueios")
        if raw_bloqueios is not None and not isinstance(raw_bloqueios, list):
            raise ValueError("Campo 'bloqueios' deve ser uma lista.")
        bloqueios: list[dict[str, Any]] = []
        for b in raw_bloqueios or []:
            if not isinstance(b, dict):
                continue
            dia = _parse_int_strict(b["dia_numerico"], field="dia_numerico")
            if not (1 <= dia <= 6):
                raise ValueError(f"dia_numerico fora do intervalo 1..6: {dia}")
            ini = str(b["hora_inicio"]).strip()
            fim = str(b["hora_fim"]).strip()
            if parse_time_minutes(fim) <= parse_time_minutes(ini):
                raise ValueError(f"Bloqueio inválido: {ini} >= {fim}")
            bloqueios.append(
                {
                    "dia_numerico": dia,
                    "hora_inicio": ini,
                    "hora_fim": fim,
                    "label": str(b.get("label") or "Bloqueio").strip(),
                }
            )

        pref_raw = raw.get("preferencias")
        if pref_raw is None:
            pref_raw = {}
        elif not isinstance(pref_raw, dict):
            raise ValueError("Campo 'preferencias' deve ser um objeto.")
        ordenacao = str(pref_raw.get("ordenacao") or "menos_janelas")
        if ordenacao not in VALID_ORDENACOES:
            ordenacao = "menos_janelas"
        modo_opc = str(pref_raw.get("modo_opcionais") or "nenhuma")
        if modo_opc not in VALID_MODOS_OPCIONAIS:
            modo_opc = "nenhuma"
        qtd_opc_raw = pref_raw.get("qtd_opcionais")
        qtd_opc = max(
            0,
            _parse_int_strict(qtd_opc_raw, field="qtd_opcionais")
            if qtd_opc_raw not in (None, "")
            else 0,
        )
        extras = _normalize_prefs_extras(pref_raw)

        return {
            "ano": ano,
            "semestre": semestre,
            "curso": curso,
            "disciplinas": disciplinas,
            "bloqueios": bloqueios,
            "preferencias": {
                "apenas_abertas": bool(pref_raw.get("apenas_abertas", True)),
                "exigir_vaga_curso": bool(pref_raw.get("exigir_vaga_curso", False)),
                "ordenacao": ordenacao,
                "modo_opcionais": modo_opc,
                "qtd_opcionais": qtd_opc,
                **extras,
            },
        }

    @classmethod
    def _normalize(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if isinstance(raw.get("cenarios"), dict) and raw["cenarios"]:
            cenarios: dict[str, dict[str, Any]] = {}
            for name, c_raw in raw["cenarios"].items():
                clean_name = str(name).strip()
                if not clean_name or not isinstance(c_raw, dict):
                    continue
                cenarios[clean_name] = cls._normalize_cenario(c_raw)
            if not cenarios:
                cenarios = {"Plano A": deepcopy(DEFAULT_CENARIO)}
            ativo = str(raw.get("cenario_ativo") or "").strip()
            if ativo not in cenarios:
                ativo = next(iter(cenarios))
            return {"cenario_ativo": ativo, "cenarios": cenarios}

        # Migração automática do formato legado v1 -> cenário inicial "Plano A"
        return {
            "cenario_ativo": "Plano A",
            "cenarios": {"Plano A": cls._normalize_cenario(raw)},
        }


def _parse_optional_int(val: str | None) -> int | None:
    if val is None or val.strip() == "":
        return None
    return int(val)


def _parse_optional_float(val: str | None) -> float | None:
    if val is None or val.strip() == "":
        return None
    num = float(val.strip().replace(",", "."))
    if not math.isfinite(num):
        raise ValueError("Parâmetro numérico deve ser finito.")
    return num


def _parse_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "sim", "yes", "on")


def create_server(
    *,
    db: GradeDB,
    state_path: Path | str,
    web_dir: Path | str,
    host: str = "127.0.0.1",
    port: int = 8765,
    seed_prereqs: bool = True,
) -> ThreadingHTTPServer:
    """Instancia o ThreadingHTTPServer configurado com as rotas do planejador."""
    store = StateStore(state_path)
    index_file = Path(web_dir) / "index.html"
    db_lock = db._lock
    allowed_hosts = _allowed_hosts(host)

    if seed_prereqs:
        with db_lock:
            seed_catalogo_inicial_db(db, force=False)

    class GradeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _validate_request_headers(self, *, check_origin: bool) -> bool:
            host_hdr = self.headers.get("Host")
            if host_hdr is not None and _extract_hostname(host_hdr) not in allowed_hosts:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cabeçalho Host não permitido."})
                return False
            if check_origin:
                origin = self.headers.get("Origin")
                if origin is not None:
                    parsed_origin = urllib.parse.urlsplit(origin.strip())
                    origin_host = (parsed_origin.hostname or "").strip().lower()
                    if (
                        parsed_origin.scheme not in ("http", "https")
                        or origin_host not in allowed_hosts
                    ):
                        self._send_json(
                            HTTPStatus.FORBIDDEN, {"error": "Origem da requisição não permitida."}
                        )
                        return False
            return True

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            *,
            download_filename: str | None = None,
            no_store: bool = True,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", _CSP_HEADER)
            if no_store:
                self.send_header("Cache-Control", "no-store")
            if download_filename:
                safe = _safe_filename(download_filename)
                self.send_header("Content-Disposition", f'attachment; filename="{safe}"')
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8")

        def _send_html(self, html_bytes: bytes) -> None:
            self._send_bytes(
                HTTPStatus.OK, html_bytes, "text/html; charset=utf-8", no_store=False
            )

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            try:
                length = int(raw_len) if raw_len not in (None, "") else 0
            except ValueError as exc:
                raise ValueError("Cabeçalho Content-Length inválido.") from exc
            if length < 0:
                raise ValueError("Content-Length negativo.")
            if length == 0:
                return {}
            if length > 2_000_000:
                raise ValueError("Payload JSON excede limite de 2MB.")
            raw = self.rfile.read(length)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Payload não está em UTF-8 válido.") from exc
            data = json.loads(text, parse_constant=_reject_json_constant)
            if not isinstance(data, dict):
                raise ValueError("Payload JSON deve ser um objeto.")
            return data

        def _send_ics(self, ics_text: str, filename: str = "grade.ics") -> None:
            self._send_bytes(
                HTTPStatus.OK,
                ics_text.encode("utf-8"),
                "text/calendar; charset=utf-8",
                download_filename=filename,
            )

        def _active_turmas_from_state(self, state: dict[str, Any]) -> list[dict[str, Any]]:
            ativo = state["cenarios"][state["cenario_ativo"]]
            codigos = [d["codigo"] for d in ativo["disciplinas"] if d.get("ativa", True)]
            tid_by_cod = {
                d["codigo"].upper(): d.get("turma_id")
                for d in ativo["disciplinas"]
                if d.get("ativa", True)
            }
            with db_lock:
                detalhes = db.get_disciplinas_por_codigos(
                    codigos, ano=ativo["ano"], semestre=ativo["semestre"]
                )
            turmas: list[dict[str, Any]] = []
            for d in detalhes:
                wanted_tid = tid_by_cod.get(d["codigo"].upper())
                chosen = next(
                    (t for t in d["turmas"] if t["id_turma"] == wanted_tid),
                    d["turmas"][0] if d["turmas"] else None,
                )
                if chosen:
                    turmas.append(chosen)
            return turmas

        def _state_with_details(self, state: dict[str, Any]) -> dict[str, Any]:
            ativo_nome = state["cenario_ativo"]
            ativo = state["cenarios"][ativo_nome]
            disc_items = ativo["disciplinas"]
            codigos = [d["codigo"] for d in disc_items]
            meta_by_cod = {d["codigo"].upper(): d for d in disc_items}

            with db_lock:
                detalhes = db.get_disciplinas_por_codigos(
                    codigos,
                    ano=ativo["ano"],
                    semestre=ativo["semestre"],
                )

            for d in detalhes:
                info = meta_by_cod.get(d["codigo"].upper(), {})
                d["ativa"] = bool(info.get("ativa", True))
                d["obrigatoria"] = bool(info.get("obrigatoria", True))
                d["turma_id"] = info.get("turma_id")
                d["travada"] = bool(info.get("travada", False))

            turmas_travadas = {
                d["codigo"]: int(d["turma_id"])
                for d in disc_items
                if d.get("travada") and d.get("turma_id") is not None
            }
            return {
                "cenario_ativo": ativo_nome,
                "cenarios": state["cenarios"],
                "ano": ativo["ano"],
                "semestre": ativo["semestre"],
                "curso": ativo["curso"],
                "disciplinas": disc_items,
                "turmas_travadas": turmas_travadas,
                "bloqueios": ativo["bloqueios"],
                "preferencias": ativo["preferencias"],
                "disciplinas_detalhes": detalhes,
            }

        def _build_grafo_payload(
            self,
            *,
            filtro_curso: str | None = None,
            filtro_status: str | None = None,
        ) -> dict[str, Any]:
            state = store.load()
            ativo = state["cenarios"][state["cenario_ativo"]]
            grade_codigos = {
                str(d["codigo"]).strip().upper()
                for d in ativo["disciplinas"]
                if d.get("ativa", True)
            }
            with db_lock:
                obrigatorias = listar_obrigatorias_db(db)
                historico = listar_historico_db(db)
                ofertados = db.list_codigos_ofertados(
                    ano=ativo["ano"], semestre=ativo["semestre"]
                )
            return construir_grafo_prereqs(
                obrigatorias,
                historico,
                codigos_grade_atual=grade_codigos,
                codigos_ofertados=ofertados,
                filtro_curso=filtro_curso,
                filtro_status=filtro_status,
            )

        def _ira_resumo_payload(self, meta_creditos: float | None = None) -> dict[str, Any]:
            meta_val = (
                DEFAULT_META_CREDITOS if meta_creditos is None else max(0.0, float(meta_creditos))
            )
            with db_lock:
                historico = listar_historico_db(db)
            resumo = calcular_ira(historico, meta_creditos=meta_val)
            return {
                "historico": historico,
                "resumo": resumo,
                "meta_creditos": meta_val,
            }

        def do_GET(self) -> None:  # noqa: N802
            if not self._validate_request_headers(check_origin=False):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            q1 = lambda k: qs[k][0] if k in qs and qs[k] else None  # noqa: E731

            try:
                if path in ("/", "/index.html"):
                    if not index_file.is_file():
                        self._send_json(
                            HTTPStatus.NOT_FOUND, {"error": "index.html não encontrado"}
                        )
                        return
                    self._send_html(index_file.read_bytes())
                    return

                if path == "/favicon.ico":
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if path == "/api/meta":
                    ano = _parse_optional_int(q1("ano"))
                    semestre = _parse_optional_int(q1("semestre"))
                    with db_lock:
                        payload = {
                            "stats": db.get_stats(),
                            "periodos": db.list_periodos(),
                            "departamentos": db.list_departamentos(
                                apenas_com_turmas=True, ano=ano, semestre=semestre
                            ),
                            "cursos": db.list_cursos(ano=ano, semestre=semestre),
                        }
                    self._send_json(HTTPStatus.OK, payload)
                    return

                if path == "/api/catalogo":
                    ano = _parse_optional_int(q1("ano"))
                    semestre = _parse_optional_int(q1("semestre"))
                    id_depto = _parse_optional_int(q1("id_depto"))
                    query = q1("q")
                    curso = q1("curso")
                    apenas_vaga = _parse_bool(q1("apenas_vaga_curso"), False)
                    with db_lock:
                        disciplinas = db.list_disciplinas_catalogo(
                            ano=ano,
                            semestre=semestre,
                            id_depto=id_depto,
                            query=query,
                            codigo_curso=curso,
                            apenas_com_vaga_curso=apenas_vaga,
                        )
                    self._send_json(HTTPStatus.OK, {"disciplinas": disciplinas})
                    return

                if path == "/api/escolhidas":
                    state = store.load()
                    self._send_json(HTTPStatus.OK, self._state_with_details(state))
                    return

                # ---- IRA ----
                if path in ("/api/ira/resumo", "/api/ira"):
                    meta_cred = _parse_optional_float(q1("meta_creditos"))
                    self._send_json(HTTPStatus.OK, self._ira_resumo_payload(meta_cred))
                    return

                if path == "/api/ira/export":
                    formato = (q1("formato") or "json").strip().lower()
                    with db_lock:
                        historico = listar_historico_db(db)
                    if formato == "csv":
                        csv_text = exportar_historico_csv(historico)
                        self._send_bytes(
                            HTTPStatus.OK,
                            csv_text.encode("utf-8"),
                            "text/csv; charset=utf-8",
                            download_filename="historico-ira.csv",
                        )
                    else:
                        json_text = exportar_historico_json(historico)
                        self._send_bytes(
                            HTTPStatus.OK,
                            json_text.encode("utf-8"),
                            "application/json; charset=utf-8",
                            download_filename="historico-ira.json",
                        )
                    return

                # ---- Obrigatórias & Pré-requisitos ----
                if path == "/api/obrigatorias":
                    grafo = self._build_grafo_payload(
                        filtro_curso=q1("curso"),
                        filtro_status=q1("status"),
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "obrigatorias": grafo["nodes"],
                            "cursos": grafo["cursos"],
                            "resumo": grafo["resumo"],
                        },
                    )
                    return

                if path == "/api/prereqs/grafo":
                    grafo = self._build_grafo_payload(
                        filtro_curso=q1("curso"),
                        filtro_status=q1("status"),
                    )
                    self._send_json(HTTPStatus.OK, grafo)
                    return

                # ---- Favoritos ----
                if path == "/api/favoritos":
                    with db_lock:
                        favs = db.list_favoritos()
                    enriched = [
                        {
                            **f,
                            "analise": analisar_grade(
                                f["turmas"], codigo_curso=f.get("curso") or None
                            ),
                        }
                        for f in favs
                    ]
                    self._send_json(HTTPStatus.OK, {"favoritos": enriched})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {path}"})
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Erro interno do servidor."}
                )

        def do_PUT(self) -> None:  # noqa: N802
            if not self._validate_request_headers(check_origin=True):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path == "/api/escolhidas":
                    body = self._read_json_body()
                    saved = store.save(body)
                    self._send_json(HTTPStatus.OK, self._state_with_details(saved))
                    return

                if path.startswith("/api/ira/itens/"):
                    raw_id = path.removeprefix("/api/ira/itens/").strip("/")
                    item_id = int(raw_id)
                    body = self._read_json_body()
                    with db_lock:
                        updated = atualizar_item_historico_db(db, item_id, body)
                    if not updated:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Registro não encontrado."})
                        return
                    meta_cred = (
                        _parse_float_strict(body["meta_creditos"], field="meta_creditos")
                        if body.get("meta_creditos") not in (None, "")
                        else None
                    )
                    self._send_json(
                        HTTPStatus.OK, {"item": updated, **self._ira_resumo_payload(meta_cred)}
                    )
                    return

                if path.startswith("/api/obrigatorias/"):
                    codigo = urllib.parse.unquote(
                        path.removeprefix("/api/obrigatorias/").strip("/")
                    ).upper()
                    body = self._read_json_body()
                    with db_lock:
                        updated = atualizar_obrigatoria_db(db, codigo, body)
                    if not updated:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": f"Disciplina obrigatória não encontrada: {codigo}"},
                        )
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {"item": updated, "grafo": self._build_grafo_payload()},
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {path}"})
            except sqlite3.IntegrityError:
                self._send_json(
                    HTTPStatus.CONFLICT,
                    {"error": "Conflito: já existe registro com o mesmo código e período."},
                )
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Erro interno do servidor."}
                )

        def do_DELETE(self) -> None:  # noqa: N802
            if not self._validate_request_headers(check_origin=True):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                if path.startswith("/api/ira/itens/"):
                    item_id = int(path.removeprefix("/api/ira/itens/").strip("/"))
                    with db_lock:
                        deleted = deletar_item_historico_db(db, item_id)
                    if not deleted:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Registro não encontrado."})
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {"deleted": True, **self._ira_resumo_payload()},
                    )
                    return

                if path.startswith("/api/obrigatorias/"):
                    codigo = urllib.parse.unquote(
                        path.removeprefix("/api/obrigatorias/").strip("/")
                    ).upper()
                    with db_lock:
                        deleted = deletar_obrigatoria_db(db, codigo)
                    if not deleted:
                        self._send_json(
                            HTTPStatus.NOT_FOUND,
                            {"error": f"Disciplina obrigatória não encontrada: {codigo}"},
                        )
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {"deleted": True, "grafo": self._build_grafo_payload()},
                    )
                    return

                if path.startswith("/api/favoritos/"):
                    fav_id = int(path.removeprefix("/api/favoritos/").strip("/"))
                    with db_lock:
                        deleted = db.delete_favorito(fav_id)
                    if not deleted:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Favorito não encontrado."})
                        return
                    self._send_json(HTTPStatus.OK, {"deleted": True})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {path}"})
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Erro interno do servidor."}
                )

        def do_POST(self) -> None:  # noqa: N802
            if not self._validate_request_headers(check_origin=True):
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                if path == "/api/export.ics":
                    body = self._read_json_body()
                    cal_name = str(body.get("cal_name") or "sigax-grade").strip()
                    ref_date: date | None = None
                    if body.get("semana_inicio"):
                        ref_date = date.fromisoformat(str(body["semana_inicio"]).strip())
                    turmas_raw = body.get("turmas")
                    if turmas_raw is not None:
                        turmas = _validate_turmas_list(turmas_raw)
                    else:
                        state = store.load()
                        cal_name = str(
                            body.get("cal_name") or f"sigax-grade ({state['cenario_ativo']})"
                        )
                        turmas = self._active_turmas_from_state(state)
                    ics_text = generate_ics(turmas, cal_name=cal_name, reference_date=ref_date)
                    slug = _safe_filename(f"{cal_name}.ics", "grade.ics")
                    self._send_ics(ics_text, filename=slug)
                    return

                if path == "/api/grade/analise":
                    body = self._read_json_body()
                    state = store.load()
                    ativo = state["cenarios"][state["cenario_ativo"]]
                    turmas_raw = body.get("turmas")
                    if turmas_raw is not None:
                        turmas = _validate_turmas_list(turmas_raw)
                    else:
                        turmas = self._active_turmas_from_state(state)
                    bloqueios = (
                        body["bloqueios"]
                        if isinstance(body.get("bloqueios"), list)
                        else ativo["bloqueios"]
                    )
                    curso = str(body.get("curso") or ativo["curso"] or "").strip() or None
                    with db_lock:
                        obrigatorias = listar_obrigatorias_db(db)
                        historico = listar_historico_db(db)
                    alertas_pr = verificar_prereqs_grade(turmas, obrigatorias, historico)
                    analise = analisar_grade(
                        turmas,
                        bloqueios=bloqueios,
                        codigo_curso=curso,
                        alertas_extras=alertas_pr,
                    )
                    self._send_json(HTTPStatus.OK, analise)
                    return

                # ---- IRA ----
                if path == "/api/ira/itens":
                    body = self._read_json_body()
                    with db_lock:
                        saved_item = salvar_item_historico_db(db, body)
                    meta_cred = (
                        _parse_float_strict(body["meta_creditos"], field="meta_creditos")
                        if body.get("meta_creditos") not in (None, "")
                        else None
                    )
                    self._send_json(
                        HTTPStatus.CREATED,
                        {"item": saved_item, **self._ira_resumo_payload(meta_cred)},
                    )
                    return

                if path == "/api/ira/simular":
                    body = self._read_json_body()
                    meta_cred = (
                        _parse_float_strict(body["meta_creditos"], field="meta_creditos")
                        if body.get("meta_creditos") not in (None, "")
                        else DEFAULT_META_CREDITOS
                    )
                    meta_ira = (
                        _parse_float_strict(body["meta_ira"], field="meta_ira")
                        if body.get("meta_ira") not in (None, "")
                        else None
                    )
                    simulacoes = body.get("simulacoes")
                    if simulacoes is not None and not isinstance(simulacoes, list):
                        raise ValueError("Campo 'simulacoes' deve ser uma lista.")
                    if simulacoes is None and body.get("incluir_grade_atual"):
                        state = store.load()
                        turmas = self._active_turmas_from_state(state)
                        nota_padrao = _parse_float_strict(
                            body.get("nota_padrao", 80.0), field="nota_padrao"
                        )
                        simulacoes = []
                        for t in turmas:
                            analise_t = analisar_grade([t])
                            horas = analise_t["carga_horaria_horas"]
                            cred = round(horas, 1) if horas > 0 else 4.0
                            simulacoes.append(
                                {
                                    "codigo": t["codigo_disciplina"],
                                    "nome": t["nome_disciplina"],
                                    "creditos": cred,
                                    "nota_esperada": nota_padrao,
                                    "status": "aprovada",
                                }
                            )
                    with db_lock:
                        historico = listar_historico_db(db)
                    sim = simular_ira(
                        historico,
                        simulacoes or [],
                        meta_creditos=meta_cred,
                        meta_ira=meta_ira,
                    )
                    self._send_json(HTTPStatus.OK, sim)
                    return

                if path == "/api/ira/import":
                    body = self._read_json_body()
                    formato = str(body.get("formato") or "auto").strip().lower()
                    modo = str(body.get("modo") or "merge").strip().lower()
                    if modo not in ("merge", "replace"):
                        raise ValueError("Modo de importação inválido. Use 'merge' ou 'replace'.")
                    conteudo = body.get("conteudo")
                    if conteudo is None and "itens" in body:
                        conteudo = body["itens"]
                    if conteudo is None and "historico" in body:
                        conteudo = body["historico"]
                    if formato == "csv":
                        itens = parse_historico_csv(str(conteudo or ""))
                    elif formato == "json" or isinstance(conteudo, (list, dict)):
                        itens = parse_historico_json(conteudo)
                    else:
                        txt = str(conteudo or "").strip()
                        itens = (
                            parse_historico_json(txt)
                            if txt.startswith(("{", "["))
                            else parse_historico_csv(txt)
                        )
                    with db_lock:
                        count = importar_historico_db(db, itens, modo=modo)
                    self._send_json(
                        HTTPStatus.OK,
                        {"importados": count, **self._ira_resumo_payload()},
                    )
                    return

                # ---- Obrigatórias & Pré-requisitos ----
                if path == "/api/obrigatorias":
                    body = self._read_json_body()
                    with db_lock:
                        saved_ob = salvar_obrigatoria_db(db, body)
                    self._send_json(
                        HTTPStatus.CREATED,
                        {"item": saved_ob, "grafo": self._build_grafo_payload()},
                    )
                    return

                if path == "/api/prereqs/import":
                    body = self._read_json_body()
                    formato = str(body.get("formato") or "auto").strip().lower()
                    modo = str(body.get("modo") or "merge").strip().lower()
                    if modo not in ("merge", "replace"):
                        raise ValueError("Modo inválido. Use 'merge' ou 'replace'.")
                    curso_padrao = str(body.get("curso_padrao") or "UFJF").strip() or "UFJF"
                    conteudo = body.get("conteudo")
                    if conteudo is None and "obrigatorias" in body:
                        conteudo = body["obrigatorias"]
                    itens = importar_prereqs_auto(
                        conteudo, formato=formato, curso_padrao=curso_padrao
                    )
                    with db_lock:
                        count = importar_obrigatorias_db(db, itens, modo=modo)
                    self._send_json(
                        HTTPStatus.OK,
                        {"importados": count, "grafo": self._build_grafo_payload()},
                    )
                    return

                if path == "/api/prereqs/seed":
                    body = self._read_json_body()
                    catalogo = str(body.get("catalogo") or "inicial").strip().lower()
                    force = bool(body.get("force", True))
                    default_modo = "replace" if force else "merge"
                    modo = str(body.get("modo") or default_modo).strip().lower()
                    if modo not in ("merge", "replace"):
                        raise ValueError("Modo inválido. Use 'merge' ou 'replace'.")
                    with db_lock:
                        if catalogo in ("ufjf_dcc", "ufjf-dcc", "dcc", "completo"):
                            count = seed_catalogo_ufjf_dcc_db(db, modo=modo)
                        else:
                            count = seed_catalogo_inicial_db(db, force=force)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "importados": count,
                            "catalogo": catalogo,
                            "grafo": self._build_grafo_payload(),
                        },
                    )
                    return

                # ---- Favoritos & Comparador ----
                if path == "/api/favoritos":
                    body = self._read_json_body()
                    state = store.load()
                    ativo_nome = state["cenario_ativo"]
                    ativo = state["cenarios"][ativo_nome]
                    turmas_raw = body.get("turmas")
                    if turmas_raw is not None:
                        turmas = _validate_turmas_list(turmas_raw)
                    else:
                        turmas = self._active_turmas_from_state(state)
                    curso = str(body.get("curso") or ativo["curso"] or "").strip().upper()
                    analise = analisar_grade(turmas, codigo_curso=curso or None)
                    with db_lock:
                        saved_fav = db.save_favorito(
                            nome=str(body.get("nome") or f"Grade {ativo_nome}"),
                            cenario=str(body.get("cenario") or ativo_nome),
                            ano=body.get("ano", ativo["ano"]),
                            semestre=body.get("semestre", ativo["semestre"]),
                            curso=curso,
                            turmas=turmas,
                            metricas=analise,
                            nota=str(body.get("nota") or ""),
                        )
                    self._send_json(
                        HTTPStatus.CREATED,
                        {"favorito": {**saved_fav, "analise": analise}},
                    )
                    return

                if path == "/api/favoritos/comparar":
                    body = self._read_json_body()
                    raw_ids = body.get("ids") or []
                    if not isinstance(raw_ids, list) or len(raw_ids) < 2:
                        raise ValueError("Selecione pelo menos 2 favoritos para comparar.")
                    ids = [_parse_int_strict(x, field="ids") for x in raw_ids[:4]]
                    with db_lock:
                        itens = [f for fid in ids if (f := db.get_favorito(fid)) is not None]
                    if len(itens) < 2:
                        raise ValueError("Pelo menos 2 favoritos válidos são necessários.")
                    self._send_json(HTTPStatus.OK, comparar_favoritos(itens))
                    return

                # ---- Combinações (Solver) ----
                if path == "/api/combinacoes":
                    body = self._read_json_body()
                    state = store.load()
                    cen_name = str(body.get("cenario") or state["cenario_ativo"]).strip()
                    base_cen = state["cenarios"].get(cen_name) or state["cenarios"][
                        state["cenario_ativo"]
                    ]
                    merged = {**base_cen, **body} if body else base_cen
                    pref_body = body.get("preferencias")
                    if pref_body is not None and not isinstance(pref_body, dict):
                        raise ValueError("Campo 'preferencias' deve ser um objeto.")
                    pref = {**base_cen["preferencias"], **(pref_body or {})}

                    travadas_raw_body = body.get("turmas_travadas")
                    if travadas_raw_body is not None and not isinstance(travadas_raw_body, dict):
                        raise ValueError("Campo 'turmas_travadas' deve ser um objeto.")
                    travadas_body = {
                        str(k).strip().upper(): _parse_int_strict(v, field="turmas_travadas")
                        for k, v in (travadas_raw_body or {}).items()
                        if str(k).strip() and v not in (None, "")
                    }
                    disc_items = _normalize_disciplinas_list(
                        merged.get("disciplinas"), travadas_body
                    )
                    codigos = [d["codigo"] for d in disc_items]
                    meta_by_cod = {d["codigo"].upper(): d for d in disc_items}

                    turmas_travadas = {
                        d["codigo"]: int(d["turma_id"])
                        for d in disc_items
                        if d.get("travada") and d.get("turma_id") is not None
                    }
                    turmas_travadas.update(travadas_body)

                    ano = (
                        _parse_int_strict(merged["ano"], field="ano")
                        if merged.get("ano") not in (None, "")
                        else None
                    )
                    semestre = (
                        _parse_int_strict(merged["semestre"], field="semestre")
                        if merged.get("semestre") not in (None, "")
                        else None
                    )
                    raw_bloqueios = merged.get("bloqueios")
                    if raw_bloqueios is not None and not isinstance(raw_bloqueios, list):
                        raise ValueError("Campo 'bloqueios' deve ser uma lista.")

                    with db_lock:
                        disciplinas = db.get_disciplinas_por_codigos(
                            codigos, ano=ano, semestre=semestre
                        )

                    for d in disciplinas:
                        info = meta_by_cod.get(d["codigo"].upper(), {})
                        d["ativa"] = bool(info.get("ativa", True))
                        d["obrigatoria"] = bool(info.get("obrigatoria", True))

                    extras = _normalize_prefs_extras(pref)
                    max_ret = max(
                        1,
                        min(
                            1000,
                            _parse_int_strict(
                                body.get("max_retornadas", 200), field="max_retornadas"
                            ),
                        ),
                    )
                    qtd_opc_raw = pref.get("qtd_opcionais")
                    qtd_opc = (
                        _parse_int_strict(qtd_opc_raw, field="qtd_opcionais")
                        if qtd_opc_raw not in (None, "")
                        else 0
                    )

                    result = solve_grades(
                        disciplinas,
                        turmas_travadas=turmas_travadas,
                        bloqueios=raw_bloqueios or [],
                        codigo_curso=merged.get("curso") or None,
                        exigir_vaga_curso=bool(pref.get("exigir_vaga_curso", False)),
                        apenas_abertas=bool(pref.get("apenas_abertas", True)),
                        ordenacao=str(pref.get("ordenacao") or "menos_janelas"),
                        modo_opcionais=str(pref.get("modo_opcionais") or "nenhuma"),
                        qtd_opcionais=qtd_opc,
                        min_opcionais=extras["min_opcionais"],
                        max_opcionais=extras["max_opcionais"],
                        max_horas_semana=extras["max_horas_semana"],
                        max_retornadas=max_ret,
                    )
                    self._send_json(HTTPStatus.OK, result)
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {path}"})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception:
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Erro interno do servidor."}
                )

    return ThreadingHTTPServer((host, port), GradeHandler)
