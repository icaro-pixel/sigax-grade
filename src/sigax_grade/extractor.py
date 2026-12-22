"""Extrator incremental do Plano Departamental da API REST do SigaX (UFJF)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sigax_grade.auth import SigaClient
from sigax_grade.db import GradeDB


@dataclass
class ExtractionReport:
    id_depto: int
    depto_sigla: str
    ano: int
    semestre: int
    disciplinas_count: int = 0
    turmas_count: int = 0
    erros: list[str] = field(default_factory=list)


class SigaExtractor:
    """Orquestra a coleta paginada e com throttle para o SQLite local."""

    def __init__(
        self,
        client: SigaClient,
        db: GradeDB,
        *,
        delay_seconds: float = 0.25,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client
        self.db = db
        self.delay_seconds = max(0.0, delay_seconds)
        self._sleep = sleep_fn

    def _throttle(self) -> None:
        if self.delay_seconds > 0:
            self._sleep(self.delay_seconds)

    def sync_departamentos(self) -> list[dict[str, Any]]:
        """Sincroniza todos os departamentos (/academico/departamento/?size=300)."""
        items = self.client.api_get_paginated("/academico/departamento/", page_size=300)
        self.db.upsert_departamentos(items)
        return self.db.list_departamentos()

    def extract_departamento(
        self,
        depto_ref: str | int,
        ano: int,
        semestre: int,
        *,
        progress_cb: Callable[[str], None] | None = None,
    ) -> ExtractionReport:
        """Extrai disciplinas, turmas, docentes, reservas e horários de um departamento."""
        depto = self.db.resolve_departamento(depto_ref)
        if depto is None:
            self.sync_departamentos()
            depto = self.db.resolve_departamento(depto_ref)
        if depto is None:
            raise LookupError(f"Departamento não encontrado: {depto_ref!r}")

        id_depto = int(depto["id_depto"])
        sigla = str(depto["sigla"])
        report = ExtractionReport(id_depto=id_depto, depto_sigla=sigla, ano=ano, semestre=semestre)

        if progress_cb:
            progress_cb(f"[{sigla}] Buscando disciplinas {ano}/{semestre}...")

        disciplinas_raw = self.client.api_get(
            "/academico/disciplina/planodepartamental",
            params={"idDepto": id_depto, "ano": ano, "semestre": semestre},
        )
        if isinstance(disciplinas_raw, list):
            disciplinas = disciplinas_raw
        elif isinstance(disciplinas_raw, dict) and isinstance(disciplinas_raw.get("content"), list):
            disciplinas = disciplinas_raw["content"]
        else:
            disciplinas = []

        report.disciplinas_count = len(disciplinas)
        for disc in disciplinas:
            if disc.get("idDisciplina") is None:
                continue
            id_disc = int(disc["idDisciplina"])
            cod_disc = str(disc.get("disciplina") or id_disc)
            self.db.upsert_disciplina(id_depto, ano, semestre, disc)

            self._throttle()
            try:
                turmas = self.client.api_get(
                    "/academico/turma/planodepartamental",
                    params={
                        "idDepto": id_depto,
                        "ano": ano,
                        "semestre": semestre,
                        "idDisciplina": id_disc,
                    },
                )
            except PermissionError:
                raise
            except Exception as exc:
                report.erros.append(f"{cod_disc}: falha ao listar turmas ({exc})")
                continue

            if isinstance(turmas, dict) and isinstance(turmas.get("content"), list):
                turmas = turmas["content"]
            if not isinstance(turmas, list):
                continue

            for turma in turmas:
                if turma.get("idTurma") is None:
                    continue
                id_turma = int(turma["idTurma"])
                turma_label = str(turma.get("nome") or f"{cod_disc}-{turma.get('turma', '')}")
                if progress_cb:
                    progress_cb(f"[{sigla}] Coletando turma {turma_label} (id={id_turma})...")

                try:
                    self._throttle()
                    docentes_raw = self.client.api_get(f"/academico/turma/{id_turma}/docentes")
                    docentes = docentes_raw if isinstance(docentes_raw, list) else []

                    self._throttle()
                    reservas = self.client.api_get_paginated(
                        f"/academico/turma/{id_turma}/reservas-turma",
                        page_size=200,
                    )

                    self._throttle()
                    horarios_raw = self.client.api_get(
                        f"/academico/turma/{id_turma}/horarios-dependencias"
                    )
                    horarios = horarios_raw if isinstance(horarios_raw, list) else []

                    self.db.upsert_turma_completa(
                        id_depto=id_depto,
                        id_disciplina=id_disc,
                        ano=ano,
                        semestre=semestre,
                        turma=turma,
                        docentes=docentes,
                        reservas=reservas,
                        horarios=horarios,
                    )
                    report.turmas_count += 1
                except PermissionError:
                    raise
                except Exception as exc:
                    report.erros.append(f"{turma_label} (id={id_turma}): {exc}")

        return report

    def extract_all(
        self,
        ano: int,
        semestre: int,
        *,
        progress_cb: Callable[[str], None] | None = None,
    ) -> list[ExtractionReport]:
        """Sincroniza departamentos e extrai todos os planos departamentais do período."""
        deptos = self.sync_departamentos()
        reports: list[ExtractionReport] = []
        for depto in deptos:
            reports.append(
                self.extract_departamento(
                    int(depto["id_depto"]), ano, semestre, progress_cb=progress_cb
                )
            )
        return reports
