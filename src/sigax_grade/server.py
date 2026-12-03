"""Mini-servidor HTTP local (127.0.0.1) usando stdlib ThreadingHTTPServer."""

from __future__ import annotations

import json
import os
import threading
import urllib.parse
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from sigax_grade.db import GradeDB
from sigax_grade.solver import parse_time_minutes, solve_grades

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
        .replace("\n", "\\n")
    )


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
            uid_part = h.get("id_horario") or f"{dia_num}-{idx}"
            uid = f"sigax-{t.get('id_turma', cod)}-{uid_part}@sigax-grade.local"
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


def _normalize_disciplinas_list(
    raw_list: Any, travadas_v1: dict[str, int] | None = None
) -> list[dict[str, Any]]:
    travadas = travadas_v1 or {}
    seen: set[str] = set()
    result: list[dict[str, Any]] = []

    for item in raw_list or []:
        if isinstance(item, dict):
            cod = str(item.get("codigo") or "").strip().upper()
            if not cod or cod in seen:
                continue
            seen.add(cod)
            ativa = bool(item.get("ativa", True))
            obrigatoria = bool(item.get("obrigatoria", True))
            raw_tid = item.get("turma_id")
            turma_id = int(raw_tid) if raw_tid not in (None, "") else None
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
    max_opc = int(max_opc_raw) if max_opc_raw not in (None, "") else None
    horas_raw = pref_raw.get("max_horas_semana")
    horas = float(horas_raw) if horas_raw not in (None, "") else None
    return {
        "min_opcionais": max(0, int(pref_raw.get("min_opcionais") or 0)),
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
        ano = int(raw["ano"]) if raw.get("ano") not in (None, "") else None
        semestre = int(raw["semestre"]) if raw.get("semestre") not in (None, "") else None
        curso = str(raw.get("curso") or "").strip().upper()

        travadas_raw = raw.get("turmas_travadas") or {}
        travadas_v1: dict[str, int] = {}
        if isinstance(travadas_raw, dict):
            for k, v in travadas_raw.items():
                cod = str(k).strip().upper()
                if cod and v not in (None, ""):
                    travadas_v1[cod] = int(v)

        disciplinas = _normalize_disciplinas_list(raw.get("disciplinas"), travadas_v1)

        bloqueios: list[dict[str, Any]] = []
        for b in raw.get("bloqueios") or []:
            if not isinstance(b, dict):
                continue
            dia = int(b["dia_numerico"])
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

        pref_raw = raw.get("preferencias") or {}
        ordenacao = str(pref_raw.get("ordenacao") or "menos_janelas")
        if ordenacao not in VALID_ORDENACOES:
            ordenacao = "menos_janelas"
        modo_opc = str(pref_raw.get("modo_opcionais") or "nenhuma")
        if modo_opc not in VALID_MODOS_OPCIONAIS:
            modo_opc = "nenhuma"
        qtd_opc = max(0, int(pref_raw.get("qtd_opcionais") or 0))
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
) -> ThreadingHTTPServer:
    """Instancia o ThreadingHTTPServer configurado com as rotas do planejador."""
    store = StateStore(state_path)
    index_file = Path(web_dir) / "index.html"
    db_lock = threading.Lock()

    class GradeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silencia logs ruidosos em testes; mantém padrão limpo quando desejado
            return

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html_bytes: bytes) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 2_000_000:
                raise ValueError("Payload JSON excede limite de 2MB.")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Payload JSON deve ser um objeto.")
            return data

        def _send_ics(self, ics_text: str, filename: str = "grade.ics") -> None:
            body = ics_text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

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

        def do_GET(self) -> None:  # noqa: N802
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

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {path}"})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/escolhidas":
                self._send_json(
                    HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {parsed.path}"}
                )
                return
            try:
                body = self._read_json_body()
                saved = store.save(body)
                self._send_json(HTTPStatus.OK, self._state_with_details(saved))
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/export.ics":
                try:
                    body = self._read_json_body()
                    cal_name = str(body.get("cal_name") or "sigax-grade").strip()
                    turmas = body.get("turmas")
                    if not isinstance(turmas, list):
                        # Fallback: usa turmas ativas selecionadas do cenário atual
                        state = store.load()
                        ativo_nome = state["cenario_ativo"]
                        ativo = state["cenarios"][ativo_nome]
                        cal_name = str(body.get("cal_name") or f"sigax-grade ({ativo_nome})")
                        codigos = [
                            d["codigo"] for d in ativo["disciplinas"] if d.get("ativa", True)
                        ]
                        tid_by_cod = {
                            d["codigo"].upper(): d.get("turma_id")
                            for d in ativo["disciplinas"]
                            if d.get("ativa", True)
                        }
                        with db_lock:
                            detalhes = db.get_disciplinas_por_codigos(
                                codigos, ano=ativo["ano"], semestre=ativo["semestre"]
                            )
                        turmas = []
                        for d in detalhes:
                            wanted_tid = tid_by_cod.get(d["codigo"].upper())
                            chosen = next(
                                (t for t in d["turmas"] if t["id_turma"] == wanted_tid),
                                d["turmas"][0] if d["turmas"] else None,
                            )
                            if chosen:
                                turmas.append(chosen)
                    ics_text = generate_ics(turmas, cal_name=cal_name)
                    self._send_ics(ics_text)
                except (ValueError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if parsed.path != "/api/combinacoes":
                self._send_json(
                    HTTPStatus.NOT_FOUND, {"error": f"Rota não encontrada: {parsed.path}"}
                )
                return
            try:
                body = self._read_json_body()
                state = store.load()
                cen_name = str(body.get("cenario") or state["cenario_ativo"]).strip()
                base_cen = state["cenarios"].get(cen_name) or state["cenarios"][
                    state["cenario_ativo"]
                ]
                merged = {**base_cen, **body} if body else base_cen
                pref = {**base_cen["preferencias"], **(body.get("preferencias") or {})}

                travadas_body = {
                    str(k).strip().upper(): int(v)
                    for k, v in (body.get("turmas_travadas") or {}).items()
                    if str(k).strip() and v not in (None, "")
                }
                disc_items = _normalize_disciplinas_list(merged.get("disciplinas"), travadas_body)
                codigos = [d["codigo"] for d in disc_items]
                meta_by_cod = {d["codigo"].upper(): d for d in disc_items}

                turmas_travadas = {
                    d["codigo"]: int(d["turma_id"])
                    for d in disc_items
                    if d.get("travada") and d.get("turma_id") is not None
                }
                turmas_travadas.update(travadas_body)

                ano = (
                    _parse_optional_int(str(merged["ano"]))
                    if merged.get("ano") is not None
                    else None
                )
                semestre = (
                    _parse_optional_int(str(merged["semestre"]))
                    if merged.get("semestre") is not None
                    else None
                )

                with db_lock:
                    disciplinas = db.get_disciplinas_por_codigos(
                        codigos, ano=ano, semestre=semestre
                    )

                for d in disciplinas:
                    info = meta_by_cod.get(d["codigo"].upper(), {})
                    d["ativa"] = bool(info.get("ativa", True))
                    d["obrigatoria"] = bool(info.get("obrigatoria", True))

                extras = _normalize_prefs_extras(pref)

                result = solve_grades(
                    disciplinas,
                    turmas_travadas=turmas_travadas,
                    bloqueios=merged.get("bloqueios") or [],
                    codigo_curso=merged.get("curso") or None,
                    exigir_vaga_curso=bool(pref.get("exigir_vaga_curso", False)),
                    apenas_abertas=bool(pref.get("apenas_abertas", True)),
                    ordenacao=str(pref.get("ordenacao") or "menos_janelas"),
                    modo_opcionais=str(pref.get("modo_opcionais") or "nenhuma"),
                    qtd_opcionais=int(pref.get("qtd_opcionais") or 0),
                    min_opcionais=extras["min_opcionais"],
                    max_opcionais=extras["max_opcionais"],
                    max_horas_semana=extras["max_horas_semana"],
                    max_retornadas=int(body.get("max_retornadas", 200)),
                )
                self._send_json(HTTPStatus.OK, result)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    return ThreadingHTTPServer((host, port), GradeHandler)
