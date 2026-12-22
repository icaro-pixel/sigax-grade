# Auditoria de Código e Upgrade — `sigax-grade` (2026-12-22)

Relatório da auditoria técnica e das melhorias entregues na branch `feat/audit-ira-prereqs-ui`.

## 1. Bugs Encontrados e Corrigidos

### `src/sigax_grade/auth.py`
- **BOM UTF-8 e prefixo `export ` em `.env`**: `load_env_file()` agora abre com `utf-8-sig` e remove `export ` inicial, evitando falhas silenciosas de credenciais no Linux/Windows.
- **Erros HTTP no login OAuth**: `login()` agora valida explicitamente `status_code >= 400` no POST de autenticação (antes apenas checava `login?error` ou `200`).
- **Respostas não-JSON na troca de token e `api_get()`**: capturado `ValueError` em `resp.json()` com mensagem diagnóstica contendo trecho da resposta em vez de traceback cru.

### `src/sigax_grade/cli.py`
- **Validação de porta**: `_cmd_serve()` valida faixa `0..65535` antes de tentar abrir o socket.
- **Tratamento de `OSError`**: `main()` agora captura `OSError` (ex.: porta já em uso / permissão de escrita) retornando código de saída `1` limpo.

### `src/sigax_grade/extractor.py`
- **Respostas paginadas do SIGA**: `extract_departamento()` aceita tanto listas puras (`list`) quanto envelopes paginados `{"content": [...]}` em disciplinas e turmas.

### `src/sigax_grade/db.py`
- **Limite de 999 parâmetros SQLite em `_hydrate_turmas()`**: consultas `IN (?, ...)` agora são fatiadas em lotes de 500 IDs, eliminando `sqlite3.OperationalError: too many SQL variables` em catálogos grandes.
- **Concorrência multi-thread do `ThreadingHTTPServer`**: adicionado `threading.RLock` (`self._lock`), `check_same_thread=False`, `timeout=30.0`, `PRAGMA busy_timeout = 5000` e `PRAGMA synchronous = NORMAL`.

### `src/sigax_grade/solver.py`
- **Horários malformados ou invertidos**: `_extract_intervals()` valida `dia_numerico` e ignora intervalos sem início/fim válidos ou com `fim <= inicio`; `_merge_day_slots()` funde intervalos sobrepostos/adjacentes corretamente.
- **Limites de busca**: `max_retornadas` e `max_contagem` agora têm piso `>= 1` e propagação correta de orçamento de contagem em `_solve_subsets()`.

### `src/sigax_grade/server.py`
- **Validação de corpo HTTP e headers**: `_read_json_body()` trata `Content-Length` inválido/negativo, limite de 2MB e `UnicodeDecodeError` retornando `400 Bad Request`; adicionado `X-Content-Type-Options: nosniff` e sanitização de nomes de arquivo em `Content-Disposition`.
- **Clamp de `max_retornadas`**: limitado entre `1` e `1000` em `POST /api/combinacoes`.
- **Suporte a `DELETE`**: implementado `do_DELETE` para CRUD completo de IRA, obrigatórias e favoritos.

### `web/index.html`
- **Paridade de `isTurmaAberta()`**: alinhado com a regra do backend para status de abertura de turma.
- **Proteção em `toMin()` e clipboard**: validação contra horários ausentes e fallback de cópia quando `navigator.clipboard` não está disponível.
- **Race condition no catálogo**: adicionado `catalogReqToken` em `loadCatalog()` para descartar respostas antigas de buscas rápidas.

### `tests/test_server.py`
- **Proxy de ambiente em loopback**: requisições de teste agora usam `urllib.request.build_opener(urllib.request.ProxyHandler({}))`, evitando `HTTP 400` quando `HTTP_PROXY` está ativo no ambiente.

---

## 2. Novas Funcionalidades Implementadas

1. **Calculadora Oficial de IRA UFJF (`src/sigax_grade/ira.py`)**
   - Fórmula ponderada 0–100 (`aprovada` e `reprovada` entram no denominador; `trancada`, `dispensada` e `cursando` ficam fora do denominador; `aprovada` + `dispensada` integralizam sem dupla contagem por código).
   - Evolução cronológica por período, simulação **"E se?"** (com opção de puxar a grade atual e cálculo de nota média necessária para atingir `meta_ira`), persistência SQLite (`historico_academico`) e import/export JSON/CSV.
   - Endpoints: `GET /api/ira/resumo`, `POST/PUT/DELETE /api/ira/itens`, `POST /api/ira/simular`, `POST /api/ira/import`, `GET /api/ira/export?formato=json|csv`.

2. **Obrigatórias & Grafo de Pré-requisitos (`src/sigax_grade/prereqs.py`)**
   - Suporte a pré-requisitos simples, múltiplos (AND), co-requisitos e mínimo de créditos integralizados (`min_creditos`).
   - Ordenação topológica (Kahn), detecção de ciclos, contagem de impacto em cadeia, integração automática com `historico_academico` e grade ativa, e indicação de oferta no período atual.
   - Catálogo inicial editável de 25 disciplinas UFJF (BCX / Estatística / DCC) com seed automático quando vazio, além de importador flexível (JSON, CSV e tabelas/texto colado UFJF/DCC).
   - Endpoints: `GET/POST/PUT/DELETE /api/obrigatorias`, `GET /api/prereqs/grafo`, `POST /api/prereqs/import`, `POST /api/prereqs/seed`.

3. **Exportação `.ics`, Análise/Alertas da Grade e Favoritos + Comparador**
   - Exportação RFC 5545 (`POST /api/export.ics`) com nomes sanitizados e suporte à grade ativa ou combinações.
   - `analisar_grade()` + `verificar_prereqs_grade()` (`POST /api/grade/analise`): carga semanal, distribuição por dia, janelas, dias livres, conflitos, sobrecarga e alertas de pré-requisitos/co-requisitos/créditos pendentes.
   - Persistência de grades favoritas (`grades_favoritas`) e comparador lado a lado (`GET/POST/DELETE /api/favoritos`, `POST /api/favoritos/comparar`).

4. **Redesign `web/index.html`**
   - Visual dark-academic (`#0b0d14` / `#121622`) com destaque violeta `#7C3AED`.
   - 4 abas principais (`Montar Grade`, `Obrigatórias & Pré-requisitos`, `Calculadora de IRA`, `Favoritos`), grafo SVG interativo com inspetor lateral e gráfico SVG de evolução do IRA.
