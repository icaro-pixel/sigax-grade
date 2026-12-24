"""Camada SQLite do sigax-grade: schema, upserts idempotentes e queries."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS departamentos (
    id_depto INTEGER PRIMARY KEY,
    sigla TEXT NOT NULL,
    nome TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS disciplinas (
    id_disciplina INTEGER NOT NULL,
    id_depto INTEGER NOT NULL,
    ano INTEGER NOT NULL,
    semestre INTEGER NOT NULL,
    codigo TEXT NOT NULL,
    nome TEXT NOT NULL,
    PRIMARY KEY (id_disciplina, id_depto, ano, semestre),
    FOREIGN KEY (id_depto) REFERENCES departamentos(id_depto)
);

CREATE TABLE IF NOT EXISTS turmas (
    id_turma INTEGER PRIMARY KEY,
    id_disciplina INTEGER NOT NULL,
    id_depto INTEGER NOT NULL,
    ano INTEGER NOT NULL,
    semestre INTEGER NOT NULL,
    codigo_disciplina TEXT NOT NULL,
    nome_disciplina TEXT NOT NULL,
    turma TEXT NOT NULL,
    nome TEXT NOT NULL,
    vagas_ofer INTEGER NOT NULL DEFAULT 0,
    situacao TEXT NOT NULL DEFAULT '',
    atualizado_em TEXT NOT NULL,
    FOREIGN KEY (id_depto) REFERENCES departamentos(id_depto)
);

CREATE TABLE IF NOT EXISTS docentes (
    id_turma INTEGER NOT NULL,
    id_docente INTEGER NOT NULL,
    nome TEXT NOT NULL,
    PRIMARY KEY (id_turma, id_docente),
    FOREIGN KEY (id_turma) REFERENCES turmas(id_turma) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reservas (
    id_reserva INTEGER PRIMARY KEY,
    id_turma INTEGER NOT NULL,
    codigo_curso TEXT NOT NULL,
    nome_curso TEXT NOT NULL,
    vagas_ofer INTEGER NOT NULL DEFAULT 0,
    vagas_ocup INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (id_turma) REFERENCES turmas(id_turma) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS horarios (
    id_horario INTEGER PRIMARY KEY,
    id_turma INTEGER NOT NULL,
    dia TEXT NOT NULL,
    dia_numerico INTEGER NOT NULL,
    dia_abreviado TEXT NOT NULL DEFAULT '',
    hora_inicio TEXT NOT NULL,
    hora_fim TEXT NOT NULL,
    hora_inicio_abrev TEXT NOT NULL DEFAULT '',
    hora_fim_abrev TEXT NOT NULL DEFAULT '',
    dependencia TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (id_turma) REFERENCES turmas(id_turma) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_disciplinas_periodo ON disciplinas(ano, semestre, id_depto);
CREATE INDEX IF NOT EXISTS idx_disciplinas_codigo ON disciplinas(codigo);
CREATE INDEX IF NOT EXISTS idx_turmas_periodo ON turmas(ano, semestre, id_depto);
CREATE INDEX IF NOT EXISTS idx_turmas_codigo ON turmas(codigo_disciplina, ano, semestre);
CREATE INDEX IF NOT EXISTS idx_reservas_turma ON reservas(id_turma);
CREATE INDEX IF NOT EXISTS idx_reservas_curso ON reservas(codigo_curso);
CREATE INDEX IF NOT EXISTS idx_horarios_turma ON horarios(id_turma);

CREATE TABLE IF NOT EXISTS historico_academico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT NOT NULL,
    nome TEXT NOT NULL DEFAULT '',
    creditos REAL NOT NULL DEFAULT 4,
    carga_horaria INTEGER NOT NULL DEFAULT 60,
    nota REAL,
    status TEXT NOT NULL DEFAULT 'aprovada',
    periodo TEXT NOT NULL DEFAULT '',
    atualizado_em TEXT NOT NULL,
    UNIQUE(codigo, periodo)
);

CREATE TABLE IF NOT EXISTS obrigatorias_curso (
    codigo TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    curso TEXT NOT NULL DEFAULT 'BCX / Estatística',
    cursos_json TEXT NOT NULL DEFAULT '[]',
    periodo_sugerido INTEGER NOT NULL DEFAULT 1,
    creditos REAL NOT NULL DEFAULT 4,
    obrigatoria INTEGER NOT NULL DEFAULT 1,
    prereqs_json TEXT NOT NULL DEFAULT '[]',
    coreqs_json TEXT NOT NULL DEFAULT '[]',
    min_creditos REAL NOT NULL DEFAULT 0,
    status_manual TEXT NOT NULL DEFAULT '',
    requer_confirmacao_siga INTEGER NOT NULL DEFAULT 0,
    status_verificacao TEXT NOT NULL DEFAULT '',
    observacao TEXT NOT NULL DEFAULT '',
    fonte TEXT NOT NULL DEFAULT '',
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grades_favoritas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    cenario TEXT NOT NULL DEFAULT 'Plano A',
    ano INTEGER,
    semestre INTEGER,
    curso TEXT NOT NULL DEFAULT '',
    turmas_json TEXT NOT NULL DEFAULT '[]',
    metricas_json TEXT NOT NULL DEFAULT '{}',
    nota TEXT NOT NULL DEFAULT '',
    criado_em TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_historico_codigo ON historico_academico(codigo);
CREATE INDEX IF NOT EXISTS idx_historico_periodo ON historico_academico(periodo);
CREATE INDEX IF NOT EXISTS idx_obrigatorias_curso ON obrigatorias_curso(curso, periodo_sugerido);
"""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class GradeDB:
    """Persistência SQLite do plano departamental extraído do SigaX."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self._migrate_obrigatorias_columns()

    def _migrate_obrigatorias_columns(self) -> None:
        existing = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(obrigatorias_curso)").fetchall()
        }
        migrations = [
            ("cursos_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("requer_confirmacao_siga", "INTEGER NOT NULL DEFAULT 0"),
            ("status_verificacao", "TEXT NOT NULL DEFAULT ''"),
            ("observacao", "TEXT NOT NULL DEFAULT ''"),
            ("fonte", "TEXT NOT NULL DEFAULT ''"),
        ]
        with self.conn:
            for col, ddl in migrations:
                if col not in existing:
                    self.conn.execute(f"ALTER TABLE obrigatorias_curso ADD COLUMN {col} {ddl}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> GradeDB:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---- Escritas idempotentes ----

    def upsert_departamentos(self, items: list[dict[str, Any]]) -> int:
        now = _now_iso()
        rows = [
            (
                int(d["idDepto"]),
                str(d.get("depto") or "").strip(),
                str(d.get("nome") or "").strip(),
                now,
            )
            for d in items
            if d.get("idDepto") is not None
        ]
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO departamentos (id_depto, sigla, nome, atualizado_em)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id_depto) DO UPDATE SET
                    sigla = excluded.sigla,
                    nome = excluded.nome,
                    atualizado_em = excluded.atualizado_em
                """,
                rows,
            )
        return len(rows)

    def upsert_disciplina(
        self, id_depto: int, ano: int, semestre: int, item: dict[str, Any]
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO disciplinas (id_disciplina, id_depto, ano, semestre, codigo, nome)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_disciplina, id_depto, ano, semestre) DO UPDATE SET
                    codigo = excluded.codigo,
                    nome = excluded.nome
                """,
                (
                    int(item["idDisciplina"]),
                    int(id_depto),
                    int(ano),
                    int(semestre),
                    str(item.get("disciplina") or "").strip(),
                    str(item.get("nome") or "").strip(),
                ),
            )

    def upsert_turma_completa(
        self,
        *,
        id_depto: int,
        id_disciplina: int,
        ano: int,
        semestre: int,
        turma: dict[str, Any],
        docentes: list[dict[str, Any]],
        reservas: list[dict[str, Any]],
        horarios: list[dict[str, Any]],
    ) -> None:
        """Persiste turma e substitui seus docentes, reservas e horários em uma transação."""
        id_turma = int(turma["idTurma"])
        now = _now_iso()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO turmas (
                    id_turma, id_disciplina, id_depto, ano, semestre,
                    codigo_disciplina, nome_disciplina, turma, nome,
                    vagas_ofer, situacao, atualizado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id_turma) DO UPDATE SET
                    id_disciplina = excluded.id_disciplina,
                    id_depto = excluded.id_depto,
                    ano = excluded.ano,
                    semestre = excluded.semestre,
                    codigo_disciplina = excluded.codigo_disciplina,
                    nome_disciplina = excluded.nome_disciplina,
                    turma = excluded.turma,
                    nome = excluded.nome,
                    vagas_ofer = excluded.vagas_ofer,
                    situacao = excluded.situacao,
                    atualizado_em = excluded.atualizado_em
                """,
                (
                    id_turma,
                    int(id_disciplina),
                    int(id_depto),
                    int(turma.get("ano") or ano),
                    int(turma.get("semestre") or semestre),
                    str(turma.get("codigoDisciplina") or "").strip(),
                    str(turma.get("nomeDisciplina") or "").strip(),
                    str(turma.get("turma") or "").strip(),
                    str(turma.get("nome") or "").strip(),
                    int(turma.get("vagasOfer") or 0),
                    str(turma.get("situacao") or "").strip(),
                    now,
                ),
            )

            self.conn.execute("DELETE FROM docentes WHERE id_turma = ?", (id_turma,))
            if docentes:
                self.conn.executemany(
                    """
                    INSERT OR REPLACE INTO docentes (id_turma, id_docente, nome)
                    VALUES (?, ?, ?)
                    """,
                    [
                        (id_turma, int(doc["idDocente"]), str(doc.get("nome") or "").strip())
                        for doc in docentes
                        if doc.get("idDocente") is not None
                    ],
                )

            self.conn.execute("DELETE FROM reservas WHERE id_turma = ?", (id_turma,))
            if reservas:
                self.conn.executemany(
                    """
                    INSERT OR REPLACE INTO reservas (
                        id_reserva, id_turma, codigo_curso, nome_curso, vagas_ofer, vagas_ocup
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            int(r["idReservaTurma"]),
                            id_turma,
                            str(r.get("codigoCurso") or "").strip(),
                            str(r.get("nomeCurso") or "").strip(),
                            int(r.get("vagasOfer") or 0),
                            int(r.get("vagasOcup") or 0),
                        )
                        for r in reservas
                        if r.get("idReservaTurma") is not None
                    ],
                )

            self.conn.execute("DELETE FROM horarios WHERE id_turma = ?", (id_turma,))
            if horarios:
                self.conn.executemany(
                    """
                    INSERT OR REPLACE INTO horarios (
                        id_horario, id_turma, dia, dia_numerico, dia_abreviado,
                        hora_inicio, hora_fim, hora_inicio_abrev, hora_fim_abrev, dependencia
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            int(h["idHorarioTurma"]),
                            id_turma,
                            str(h.get("dia") or "").strip(),
                            int(h["diaNumerico"]),
                            str(h.get("diaAbreviado") or "").strip(),
                            str(h.get("horaInicio") or "").strip(),
                            str(h.get("horaFim") or "").strip(),
                            str(h.get("horaInicioAbreviada") or "").strip(),
                            str(h.get("horaFimAbreviada") or "").strip(),
                            str(h.get("dependencia") or "").strip(),
                        )
                        for h in horarios
                        if h.get("idHorarioTurma") is not None and h.get("diaNumerico") is not None
                    ],
                )

    # ---- Consultas estruturadas ----

    def list_departamentos(
        self,
        apenas_com_turmas: bool = False,
        ano: int | None = None,
        semestre: int | None = None,
    ) -> list[dict[str, Any]]:
        if not apenas_com_turmas:
            rows = self.conn.execute(
                "SELECT id_depto, sigla, nome, atualizado_em "
                "FROM departamentos ORDER BY sigla, nome"
            ).fetchall()
            return [dict(r) for r in rows]

        filtros: list[str] = []
        params: list[Any] = []
        if ano is not None:
            filtros.append("t.ano = ?")
            params.append(ano)
        if semestre is not None:
            filtros.append("t.semestre = ?")
            params.append(semestre)
        where = f"WHERE {' AND '.join(filtros)}" if filtros else ""

        rows = self.conn.execute(
            f"""
            SELECT d.id_depto, d.sigla, d.nome, d.atualizado_em,
                   COUNT(DISTINCT t.codigo_disciplina) AS total_disciplinas,
                   COUNT(t.id_turma) AS total_turmas
            FROM departamentos d
            JOIN turmas t ON t.id_depto = d.id_depto
            {where}
            GROUP BY d.id_depto, d.sigla, d.nome, d.atualizado_em
            ORDER BY d.sigla, d.nome
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _strip_dep_prefix(sigla: str) -> str:
        s = sigla.strip().upper()
        return s[4:].strip() if s.startswith("DEP ") else s

    def resolve_departamento(self, ref: str | int) -> dict[str, Any] | None:
        if isinstance(ref, int) or str(ref).strip().isdigit():
            row = self.conn.execute(
                "SELECT id_depto, sigla, nome FROM departamentos WHERE id_depto = ?",
                (int(ref),),
            ).fetchone()
            return dict(row) if row else None

        target = str(ref).strip().upper()
        if not target:
            return None

        rows = self.conn.execute(
            "SELECT id_depto, sigla, nome FROM departamentos ORDER BY id_depto"
        ).fetchall()

        exact = [dict(r) for r in rows if str(r["sigla"]).strip().upper() == target]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            opts = ", ".join(f"({d['id_depto']}, {d['sigla']!r}, {d['nome']!r})" for d in exact)
            raise ValueError(
                f"Sigla de departamento ambígua {ref!r}. Escolha pelo ID: {opts}"
            )

        prefixed = f"DEP {target}"
        target_stripped = self._strip_dep_prefix(target)
        candidates = [
            dict(r)
            for r in rows
            if str(r["sigla"]).strip().upper() == prefixed
            or self._strip_dep_prefix(str(r["sigla"])) == target_stripped
        ]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            opts = ", ".join(
                f"({d['id_depto']}, {d['sigla']!r}, {d['nome']!r})" for d in candidates
            )
            raise ValueError(
                f"Sigla de departamento ambígua {ref!r}. Escolha pelo ID: {opts}"
            )
        return None

    def list_periodos(self) -> list[dict[str, int]]:
        rows = self.conn.execute(
            """
            SELECT DISTINCT ano, semestre FROM turmas
            UNION
            SELECT DISTINCT ano, semestre FROM disciplinas
            ORDER BY ano DESC, semestre DESC
            """
        ).fetchall()
        return [{"ano": int(r["ano"]), "semestre": int(r["semestre"])} for r in rows]

    def list_cursos(
        self, ano: int | None = None, semestre: int | None = None
    ) -> list[dict[str, str]]:
        if ano is not None and semestre is not None:
            rows = self.conn.execute(
                """
                SELECT DISTINCT r.codigo_curso, r.nome_curso
                FROM reservas r
                JOIN turmas t ON t.id_turma = r.id_turma
                WHERE t.ano = ? AND t.semestre = ? AND r.codigo_curso != ''
                ORDER BY r.nome_curso, r.codigo_curso
                """,
                (ano, semestre),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT DISTINCT codigo_curso, nome_curso
                FROM reservas
                WHERE codigo_curso != ''
                ORDER BY nome_curso, codigo_curso
                """
            ).fetchall()
        return [{"codigo_curso": r["codigo_curso"], "nome_curso": r["nome_curso"]} for r in rows]

    def get_stats(self) -> dict[str, Any]:
        counts = {}
        for table in ("departamentos", "disciplinas", "turmas", "horarios", "reservas", "docentes"):
            counts[table] = int(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        counts["departamentos_com_turmas"] = int(
            self.conn.execute("SELECT COUNT(DISTINCT id_depto) FROM turmas").fetchone()[0]
        )
        counts["periodos"] = self.list_periodos()
        return counts

    def _hydrate_turmas(self, turma_rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
        if not turma_rows:
            return []
        ids = [int(r["id_turma"]) for r in turma_rows]
        docentes_map: dict[int, list[dict[str, Any]]] = {i: [] for i in ids}
        reservas_map: dict[int, list[dict[str, Any]]] = {i: [] for i in ids}
        horarios_map: dict[int, list[dict[str, Any]]] = {i: [] for i in ids}

        # Chunking evita estourar SQLITE_MAX_VARIABLE_NUMBER (999) em catálogos grandes.
        chunk_size = 500
        for start in range(0, len(ids), chunk_size):
            chunk = ids[start : start + chunk_size]
            placeholders = ",".join("?" for _ in chunk)

            for r in self.conn.execute(
                f"SELECT id_turma, id_docente, nome FROM docentes "
                f"WHERE id_turma IN ({placeholders}) ORDER BY nome",
                chunk,
            ):
                docentes_map[int(r["id_turma"])].append(
                    {"id_docente": int(r["id_docente"]), "nome": r["nome"]}
                )

            for r in self.conn.execute(
                f"""
                SELECT id_reserva, id_turma, codigo_curso, nome_curso, vagas_ofer, vagas_ocup
                FROM reservas WHERE id_turma IN ({placeholders}) ORDER BY nome_curso
                """,
                chunk,
            ):
                vagas_ofer = int(r["vagas_ofer"])
                vagas_ocup = int(r["vagas_ocup"])
                reservas_map[int(r["id_turma"])].append(
                    {
                        "id_reserva": int(r["id_reserva"]),
                        "codigo_curso": r["codigo_curso"],
                        "nome_curso": r["nome_curso"],
                        "vagas_ofer": vagas_ofer,
                        "vagas_ocup": vagas_ocup,
                        "vagas_livres": max(vagas_ofer - vagas_ocup, 0),
                    }
                )

            for r in self.conn.execute(
                f"""
                SELECT id_horario, id_turma, dia, dia_numerico, dia_abreviado,
                       hora_inicio, hora_fim, hora_inicio_abrev, hora_fim_abrev, dependencia
                FROM horarios WHERE id_turma IN ({placeholders})
                ORDER BY dia_numerico, hora_inicio
                """,
                chunk,
            ):
                horarios_map[int(r["id_turma"])].append(
                    {
                        "id_horario": int(r["id_horario"]),
                        "dia": r["dia"],
                        "dia_numerico": int(r["dia_numerico"]),
                        "dia_abreviado": r["dia_abreviado"],
                        "hora_inicio": r["hora_inicio"],
                        "hora_fim": r["hora_fim"],
                        "hora_inicio_abrev": r["hora_inicio_abrev"],
                        "hora_fim_abrev": r["hora_fim_abrev"],
                        "dependencia": r["dependencia"],
                    }
                )

        result: list[dict[str, Any]] = []
        for r in turma_rows:
            tid = int(r["id_turma"])
            result.append(
                {
                    "id_turma": tid,
                    "id_disciplina": int(r["id_disciplina"]),
                    "id_depto": int(r["id_depto"]),
                    "depto_sigla": r["depto_sigla"],
                    "ano": int(r["ano"]),
                    "semestre": int(r["semestre"]),
                    "codigo_disciplina": r["codigo_disciplina"],
                    "nome_disciplina": r["nome_disciplina"],
                    "turma": r["turma"],
                    "nome": r["nome"],
                    "vagas_ofer": int(r["vagas_ofer"]),
                    "situacao": r["situacao"],
                    "docentes": docentes_map[tid],
                    "reservas": reservas_map[tid],
                    "horarios": horarios_map[tid],
                }
            )
        return result

    def list_disciplinas_catalogo(
        self,
        *,
        ano: int | None = None,
        semestre: int | None = None,
        id_depto: int | None = None,
        query: str | None = None,
        codigo_curso: str | None = None,
        apenas_com_vaga_curso: bool = False,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []
        if ano is not None:
            where.append("t.ano = ?")
            params.append(ano)
        if semestre is not None:
            where.append("t.semestre = ?")
            params.append(semestre)
        if id_depto is not None:
            where.append("t.id_depto = ?")
            params.append(id_depto)

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        turma_rows = self.conn.execute(
            f"""
            SELECT t.*, d.sigla AS depto_sigla
            FROM turmas t
            JOIN departamentos d ON d.id_depto = t.id_depto
            {where_sql}
            ORDER BY t.codigo_disciplina, t.turma
            """,
            params,
        ).fetchall()

        turmas = self._hydrate_turmas(turma_rows)

        # Agrupa turmas por código de disciplina
        by_codigo: dict[str, dict[str, Any]] = {}
        for t in turmas:
            cod = t["codigo_disciplina"]
            if cod not in by_codigo:
                by_codigo[cod] = {
                    "codigo": cod,
                    "nome": t["nome_disciplina"],
                    "id_depto": t["id_depto"],
                    "depto_sigla": t["depto_sigla"],
                    "ano": t["ano"],
                    "semestre": t["semestre"],
                    "turmas": [],
                }
            by_codigo[cod]["turmas"].append(t)

        disciplinas = list(by_codigo.values())

        if query:
            q = query.strip().lower()
            filtered: list[dict[str, Any]] = []
            for d in disciplinas:
                docentes_txt = " ".join(
                    doc["nome"].lower() for t in d["turmas"] for doc in t["docentes"]
                )
                if (
                    q in d["codigo"].lower()
                    or q in d["nome"].lower()
                    or q in d["depto_sigla"].lower()
                    or q in docentes_txt
                ):
                    filtered.append(d)
            disciplinas = filtered

        if codigo_curso and apenas_com_vaga_curso:
            curso_up = codigo_curso.strip().upper()
            disciplinas = [
                d
                for d in disciplinas
                if any(
                    r["codigo_curso"].upper() == curso_up and r["vagas_livres"] > 0
                    for t in d["turmas"]
                    for r in t["reservas"]
                )
            ]

        return disciplinas

    def get_disciplinas_por_codigos(
        self,
        codigos: list[str],
        *,
        ano: int | None = None,
        semestre: int | None = None,
    ) -> list[dict[str, Any]]:
        if not codigos:
            return []
        norm_codigos = [c.strip().upper() for c in codigos if c.strip()]
        if not norm_codigos:
            return []

        placeholders = ",".join("?" for _ in norm_codigos)
        where = [f"UPPER(t.codigo_disciplina) IN ({placeholders})"]
        params: list[Any] = list(norm_codigos)
        if ano is not None:
            where.append("t.ano = ?")
            params.append(ano)
        if semestre is not None:
            where.append("t.semestre = ?")
            params.append(semestre)

        turma_rows = self.conn.execute(
            f"""
            SELECT t.*, d.sigla AS depto_sigla
            FROM turmas t
            JOIN departamentos d ON d.id_depto = t.id_depto
            WHERE {" AND ".join(where)}
            ORDER BY t.codigo_disciplina, t.turma
            """,
            params,
        ).fetchall()
        turmas = self._hydrate_turmas(turma_rows)

        by_codigo: dict[str, dict[str, Any]] = {}
        for t in turmas:
            cod = t["codigo_disciplina"].upper()
            if cod not in by_codigo:
                by_codigo[cod] = {
                    "codigo": t["codigo_disciplina"],
                    "nome": t["nome_disciplina"],
                    "id_depto": t["id_depto"],
                    "depto_sigla": t["depto_sigla"],
                    "ano": t["ano"],
                    "semestre": t["semestre"],
                    "turmas": [],
                }
            by_codigo[cod]["turmas"].append(t)

        # Preserva ordem solicitada pelo usuário e inclui disciplinas sem turmas encontradas
        ordered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for cod in norm_codigos:
            if cod in seen:
                continue
            seen.add(cod)
            if cod in by_codigo:
                ordered.append(by_codigo[cod])
            else:
                ordered.append(
                    {
                        "codigo": cod,
                        "nome": cod,
                        "id_depto": None,
                        "depto_sigla": "",
                        "ano": ano,
                        "semestre": semestre,
                        "turmas": [],
                    }
                )
        return ordered

    def list_codigos_ofertados(
        self,
        *,
        ano: int | None = None,
        semestre: int | None = None,
    ) -> set[str]:
        """Retorna códigos de disciplinas com turmas cadastradas no período."""
        where: list[str] = []
        params: list[Any] = []
        if ano is not None:
            where.append("ano = ?")
            params.append(ano)
        if semestre is not None:
            where.append("semestre = ?")
            params.append(semestre)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        rows = self.conn.execute(
            f"SELECT DISTINCT UPPER(codigo_disciplina) AS cod FROM turmas {where_sql}",
            params,
        ).fetchall()
        return {str(r["cod"]).strip().upper() for r in rows if r["cod"]}

    # ---- Persistência de Favoritos de Grade ----

    def list_favoritos(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT id, nome, cenario, ano, semestre, curso,
                   turmas_json, metricas_json, nota, criado_em
            FROM grades_favoritas
            ORDER BY id DESC
            """
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                turmas = json.loads(r["turmas_json"] or "[]")
            except json.JSONDecodeError:
                turmas = []
            try:
                metricas = json.loads(r["metricas_json"] or "{}")
            except json.JSONDecodeError:
                metricas = {}
            out.append(
                {
                    "id": int(r["id"]),
                    "nome": r["nome"],
                    "cenario": r["cenario"],
                    "ano": r["ano"],
                    "semestre": r["semestre"],
                    "curso": r["curso"],
                    "turmas": turmas if isinstance(turmas, list) else [],
                    "metricas": metricas if isinstance(metricas, dict) else {},
                    "nota": r["nota"],
                    "criado_em": r["criado_em"],
                }
            )
        return out

    def get_favorito(self, fav_id: int) -> dict[str, Any] | None:
        r = self.conn.execute(
            """
            SELECT id, nome, cenario, ano, semestre, curso,
                   turmas_json, metricas_json, nota, criado_em
            FROM grades_favoritas
            WHERE id = ?
            """,
            (int(fav_id),),
        ).fetchone()
        if not r:
            return None
        return {
            "id": int(r["id"]),
            "nome": r["nome"],
            "cenario": r["cenario"],
            "ano": r["ano"],
            "semestre": r["semestre"],
            "curso": r["curso"],
            "turmas": json.loads(r["turmas_json"] or "[]"),
            "metricas": json.loads(r["metricas_json"] or "{}"),
            "nota": r["nota"],
            "criado_em": r["criado_em"],
        }

    def save_favorito(
        self,
        *,
        nome: str,
        cenario: str = "Plano A",
        ano: int | None = None,
        semestre: int | None = None,
        curso: str = "",
        turmas: list[dict[str, Any]],
        metricas: dict[str, Any] | None = None,
        nota: str = "",
    ) -> dict[str, Any]:
        clean_nome = str(nome or "").strip()
        if not clean_nome:
            raise ValueError("Nome do favorito não pode ser vazio.")
        if not isinstance(turmas, list) or not turmas:
            raise ValueError("Selecione ao menos uma turma para salvar nos favoritos.")
        now = _now_iso()
        with self._lock, self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO grades_favoritas (
                    nome, cenario, ano, semestre, curso,
                    turmas_json, metricas_json, nota, criado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_nome,
                    str(cenario or "Plano A").strip(),
                    int(ano) if ano is not None else None,
                    int(semestre) if semestre is not None else None,
                    str(curso or "").strip().upper(),
                    json.dumps(turmas, ensure_ascii=False),
                    json.dumps(metricas or {}, ensure_ascii=False),
                    str(nota or "").strip(),
                    now,
                ),
            )
            fav_id = int(cur.lastrowid)
        saved = self.get_favorito(fav_id)
        assert saved is not None
        return saved

    def delete_favorito(self, fav_id: int) -> bool:
        with self._lock, self.conn:
            cur = self.conn.execute(
                "DELETE FROM grades_favoritas WHERE id = ?",
                (int(fav_id),),
            )
            return cur.rowcount > 0
