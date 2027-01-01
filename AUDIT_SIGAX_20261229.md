# Auditoria Técnica — SigaX Grade (`sigax-grade-lab`)

- **Data:** 2026-12-29
- **Escopo:** `pyproject.toml`, `src/sigax_grade/` (`solver.py`, `ira.py`, `prereqs.py`, `server.py`, `db.py`, `auth.py`, `cli.py`), `web/index.html` e `tests/`.
- **Branch isolada:** `lab/tests-audit` (sem alterações no repositório original).
- **Metodologia:** Análise estática e revisão manual linha a linha. **Execução de shell/terminal bloqueada neste modo headless** — `pytest` e `ruff` **não** foram executados automaticamente.

---

## 1. Resumo de Achados

| ID | Severidade | Módulo | Descrição / Causa Raiz | Status |
|----|------------|--------|------------------------|--------|
| A-01 | Alta | `prereqs.py` | Expressões textuais de pré-requisito com `OU`, `OR` ou `|` eram convertidas como `AND`. | Corrigido |
| A-02 | Alta | `server.py` | Ausência de validação de `Host` (DNS rebinding), `Origin` (CSRF) e headers de segurança (`CSP`, `X-Frame-Options`, `Referrer-Policy`). | Corrigido |
| A-03 | Alta | `server.py` | `_read_json_body` aceitava constantes não-padrão `NaN`/`Infinity`; payloads mal tipados (`bool`, strings, não-dicts) geravam HTTP `500`. | Corrigido |
| A-04 | Alta | `server.py` | `PUT /api/ira/itens/<id>` com colisão `(codigo, periodo)` retornava `500` (`sqlite3.IntegrityError`) em vez de `409`; erros `500` vazavam `str(exc)`. | Corrigido |
| A-05 | Alta | `web/index.html` | Editar disciplina pré-requisito sempre enviava `POST`, sobrescrevendo metadados fora do formulário (`requer_confirmacao_siga`, `observacao`, `fonte`, etc.) e convertendo `periodo_sugerido === 0` em `1`. | Corrigido |
| A-06 | Média | `server.py` | Rotas `POST`/`PUT`/`DELETE` acessavam `db` sem `with db_lock:`; `.ics` não escapava `\r` isolado nem sanitizava `UID`. | Corrigido |
| A-07 | Média | `solver.py` | `max_horas_semana` não rejeitava `bool`/`NaN`/`inf`; `minutos_by_id` somava slots brutos em vez de mesclados por dia; normalização/deduplicação inconsistente de `codigo`. | Corrigido |
| A-08 | Média | `solver.py` | Diagnóstico omitia quando obrigatórias compatíveis excediam `max_horas_semana`, e `modo="faixa"` com `0–0` sem obrigatórias retornava mensagem enganosa. | Corrigido |
| A-09 | Média | `ira.py` | `_parse_float` aceitava `NaN`/`inf`; `simular_ira` sofria deriva de arredondamento ao reutilizar `base["soma_ponderada"]` e duplicava créditos integralizados já cursados/repetidos. | Corrigido |
| A-10 | Média | `prereqs.py` | `ciclos` incluía nós acíclicos à jusante de um ciclo; `normalizar_obrigatoria` aceitava `periodo_sugerido` negativo/não-finito e `creditos`/`min_creditos` booleanos ou não-finitos; `seed_catalogo_inicial_db` fazia check-then-act sem `db._lock`. | Corrigido |
| A-11 | Baixa | `ira.py` | `parse_historico_csv` não mapeava cabeçalhos comuns em português (`Código`, `Créditos`, `Período`, `Média`, `Situação`, `cod`, `ch`). | Corrigido |
| A-12 | Baixa | `solver.py` | Alerta de conflito em `analisar_grade` usava apenas `a["codigo"]`, podendo ficar vazio se `a` fosse sem código. | Corrigido |
| A-13 | Baixa | `web/index.html` | Excluir item do IRA em edição mantinha `iraEditId` obsoleto; excluir favorito selecionado mantinha `#fav-compare-panel` visível. | Corrigido |
| R-01 | Alta | `auth.py` | `autenticar()` gera `state` e `nonce` OAuth2/OIDC, mas não valida `state` retornado no callback nem `nonce` no `id_token`. | Documentado |
| R-02 | Média | `solver.py` | `max_armazenadas = max(max_retornadas * 4, 2000)` trunca a coleta durante o DFS; quando `total > max_armazenadas`, o ranqueamento considera apenas as primeiras soluções encontradas. | Documentado |
| R-03 | Média | `ira.py` | `exportar_historico_csv` não neutraliza prefixos de fórmula (`=`, `+`, `-`, `@`) contra CSV formula injection em planilhas. | Documentado |
| R-04 | Média | `prereqs.py` | `parse_planilha_ufjf` detecta tabela pipe por `"|" in line`, então linhas livres com `Pré-req: A | B` são tratadas como colunas pipe em vez de operador `OR`. | Documentado |
| R-05 | Baixa | `prereqs.py` | A poda reverse-Kahn remove nós à jusante de ciclos, mas um nó-ponte acíclico entre dois ciclos distintos (`A↔B → X → C↔D`) permaneceria em `ciclos` (evoluir para Tarjan/Kosaraju SCC se necessário). | Documentado |
| R-06 | Baixa | `prereqs.py` | Ambos os ramos de um `OR` geram arestas no algoritmo de Kahn (ciclo em ramo alternativo também é reportado); filtro `curso` usa substring (`fc in n["curso"].lower()`). | Documentado |
| R-07 | Média | `cli.py` / `server.py` | `cli.py` aceita `--host` fora de `127.0.0.1` sem autenticação; `_read_json_body` exige `Content-Length` (sem `Transfer-Encoding: chunked`). | Documentado |
| R-08 | Baixa | `db.py` | Métodos de leitura em `GradeDB` dependem de o chamador (`server.py`) adquirir `db._lock`. | Documentado |
| R-09 | Baixa | `web/index.html` | `toMin` não valida faixas `0..23`/`0..59`; debounce de `scheduleSolve` pode disputar estado com `saveState()`. | Documentado |

---

## 2. Correções Aplicadas

### `src/sigax_grade/solver.py`
- Adicionada validação de `bool` e `math.isfinite()` para `max_horas_semana` (`ValueError`).
- Normalização (`strip().upper()`) e deduplicação de `codigo` das disciplinas ativas preservando a primeira ocorrência em `candidatas`, `obrig_cods`, `opc_valid_cods`, `ordem_index` e ordenação no `_backtrack`.
- `minutos_by_id` agora mescla intervalos sobrepostos por dia via `_merge_day_slots`, alinhado a `_calcular_metricas`.
- `_solve_group` ganhou `enforce_cap: bool = True` para diagnosticar quando as obrigatórias são compatíveis em horário mas excedem `max_horas_semana`.
- Diagnóstico ajustado para `modo == "faixa"` com `0–0` sem obrigatórias e para incluir `(limite de Xh/sem ativo)` quando aplicável.
- Alerta de conflito em `analisar_grade` agora usa `a["codigo"] or b["codigo"]`.

### `src/sigax_grade/ira.py`
- `_parse_float` rejeita `NaN`/`inf`/`-inf` via `math.isfinite()` (além de `bool`).
- `calcular_ira` passa `creditos`, `nota` e `meta_creditos` por `_parse_float`.
- `simular_ira` recalcula `base_pond`, `base_cred` e `integralizados_sim` sem arredondamento prévio diretamente de `historico`, eliminando deriva de arredondamento e dupla contagem de códigos já aprovados/dispensados ou repetidos nas simulações (mantendo itens sem código distintos via `extra_int_sem_cod`).
- Adicionado `_CSV_HEADER_ALIASES` em `parse_historico_csv` para cabeçalhos em português acentuados e abreviados.

### `src/sigax_grade/prereqs.py`
- Adicionado `_parse_prereq_text` e atualizados `_parse_prereq_item`, `_parse_prereq_list` e `parse_planilha_ufjf` para preservar alternativas `OU`/`OR`/`|` como `{"op": "OR", "itens": [...]}`.
- `normalizar_obrigatoria` rejeita `bool` e valores não-finitos para `creditos`, `carga_horaria`, `min_creditos` e `periodo_sugerido`, além de `periodo_sugerido` negativo (preservando `0`).
- `_resolver_estados_e_grafo` aplica poda reverse-Kahn (`out_deg == 0`) sobre `nao_resolvidos` para excluir nós acíclicos dependentes de `ciclos`, mantendo atribuição de `nivel_topologico` para todos.
- `seed_catalogo_inicial_db` executa contagem e importação atomicamente sob `with db._lock:`.

### `src/sigax_grade/server.py`
- Headers de segurança em `_send_bytes`: `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` e `Content-Security-Policy` (`_CSP_HEADER`).
- `_validate_request_headers`: validação de `Host` em `GET`/`POST`/`PUT`/`DELETE` (anti-DNS rebinding) e `Origin` em `POST`/`PUT`/`DELETE` (anti-CSRF, retornando `403` para origens externas/`null` e mantendo `Origin` omitido permitido para CLI/`urllib`).
- `_reject_json_constant` em `json.loads` (`parse_constant`) para rejeitar `NaN`/`Infinity`/`-Infinity`.
- `_ics_escape` escapa `\r` isolado; `_ics_uid_part` sanitiza `UID`.
- Helpers estritos `_parse_int_strict`, `_parse_float_strict` e `_validate_turmas_list` aplicados em normalização e endpoints.
- Operações de escrita/leitura em `db` protegidas por `with db_lock:`.
- `sqlite3.IntegrityError` em `do_PUT` mapeado para HTTP `409 Conflict`; exceções genéricas `500` retornam mensagem fixa sem vazar `str(exc)`.

### `web/index.html`
- `#pr-f-periodo` ajustado de `min="1"` para `min="0"`.
- Estado `editingPrereqCode`: `openPrereqForm(existing)` define o código; `#btn-pr-save` envia `PUT /api/obrigatorias/{code}` na edição (preservando metadados fora do formulário e `periodo_sugerido === 0`).
- Exclusão do item IRA atualmente em edição limpa `iraEditId` e restaura `#btn-ira-add` para `"Salvar Registro"`.
- Exclusão de favorito selecionado limpa `#fav-compare-panel`.

---

## 3. Nova Suíte de Testes

Arquivo: `tests/test_audit_edge_cases.py` (100% fixtures sintéticas, sem depender de `data/sigax.db` ou `tests/fixtures/`).

Cobertura:
- **`solver.py`:** horários adjacentes/parciais/`HH:MM:SS`, `dia_numerico` inválido (`0`, `7`, `bool`, `None`, texto), normalização/deduplicação de `codigo`, rejeição de `max_horas_semana` inválido, fusão de intervalos sobrepostos da mesma turma, diagnósticos de limite de horas e `faixa 0–0`, fallback de `codigo` em alerta de conflito.
- **`ira.py`:** rejeição de `NaN`/`inf`/`-inf`/`bool`, reprovada sem nota (`0.0`) + aprovada mesmo código + trancada + dispensada, deriva de arredondamento em `simular_ira`, deduplicação de créditos integralizados em `simular_ira`, aliases CSV em português.
- **`prereqs.py`:** parsing `OU`/`OR`/`|` e combinações `AND`+`OR` (texto livre e pipe), validação de `periodo_sugerido`/`creditos`/`min_creditos` e preservação de `0`, poda de nó à jusante em ciclo, co-requisitos mútuos sem ciclo, idempotência de `seed_catalogo_inicial_db` em `:memory:`.
- **`server.py`:** headers de segurança, bloqueio `403` para `Host`/`Origin` inválidos e `null`, aceitação de `Origin` loopback/omitido, rejeição `400` de `NaN`/`Infinity` e payloads mal tipados, conflito `409` em `PUT /api/ira/itens/<id>`, escape de `\r` e sanitização de `UID` no `.ics`, recuperação de `StateStore` com JSON corrompido.

---

## 4. Recomendações Futuras (Riscos Residuais)

1. **`auth.py`:** Validar `state` no redirect do `/oauth2/authorize` (e `nonce` se consumir `id_token`).
2. **`solver.py`:** Trocar coleta truncada (`max_armazenadas`) por heap limitado (top-K) ou amostragem estratificada quando `total > max_armazenadas`.
3. **`ira.py`:** Prefixar células de texto iniciadas por `=`, `+`, `-`, `@` com `'` em `exportar_historico_csv` (ou oferecer opção de sanitização para Excel/Calc).
4. **`prereqs.py`:** Detectar se `|` na linha está dentro de `Pré-req:` antes de classificar como tabela pipe; considerar Tarjan/Kosaraju SCC caso existam grafos com pontes entre ciclos distintos; trocar filtro substring `curso` por igualdade de token.
5. **`cli.py` / `server.py`:** Emitir aviso explícito (ou bloquear sem flag) ao usar `--host` não-loopback; validar `toMin` e race de debounce em `web/index.html`.
6. **`db.py`:** Centralizar `with self._lock:` nos métodos de leitura/escrita internos de `GradeDB`.

---

## 5. Checklist de Validação Manual (Fish Shell)

```fish
cd /mnt/ssd_jogos/Hub/01-Projetos/ufjf/sigax-grade-lab
git status -s
git diff --stat
uv run pytest -v
uv run ruff check .
```

Smoke check opcional de UI (após `pytest` e `ruff` passarem):

```fish
uv run sigax-grade serve --port 8765
# Em outro terminal:
agent-webcheck http://127.0.0.1:8765 --shot /tmp/sigax-check.png
```
