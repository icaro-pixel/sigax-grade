# sigax-grade

Extrator do Plano Departamental da UFJF (API REST oficial do SigaX) com persistência em SQLite local e planejador web de grade horária (`127.0.0.1`).

## Recursos

- **Extração incremental** da API REST do SigaX via OAuth2/OIDC + PKCE (`S256`), com throttle configurável, renovação única em HTTP `401` e retry com backoff em `429`/`5xx`.
- **Banco SQLite local** (`data/sigax.db`) com upserts idempotentes para departamentos, disciplinas, turmas, docentes, reservas por curso e horários.
- **Planejador Web Local** (`http://127.0.0.1:8765`) em HTML + CSS + JS vanilla (zero build Node) com 3 abas:
  1. **Catálogo**: busca por código, nome, docente, departamento e vagas para o seu curso.
  2. **Montador Manual**: grade semanal interativa (Seg–Sáb), detecção visual de conflitos, travamento de turmas e bloqueios pessoais persistidos em `data/escolhidas.json`.
  3. **Combinações Possíveis**: backtracking com heurística MRV, contagem, ranqueamento (`menos_janelas`, `menos_dias`, `mais_tarde`, `mais_cedo`) e diagnóstico detalhado quando há `0` combinações.

## Instalação (com `uv`)

```fish
uv sync --dev
```

## Credenciais e Segurança

Nenhuma credencial ou segredo OAuth fica hardcoded no código. Configure usando um arquivo externo protegido com `chmod 600` (veja `.env.example`):

```fish
cp .env.example ~/.config/sigax-grade.env
chmod 600 ~/.config/sigax-grade.env
# Edite o arquivo com SIGA_CPF, SIGA_SENHA e SIGA_CLIENT_SECRET
```

Ou passe via variáveis de ambiente no Fish Shell (`set -gx SIGA_CPF ...`) ou digite interativamente no terminal (`getpass`).

## Uso

```fish
# 1. Listar departamentos (sincronizando da API na primeira vez)
uv run sigax-grade list-deptos --sync --env-file ~/.config/sigax-grade.env

# 2. Extrair planos departamentais para SQLite
uv run sigax-grade extract --ano 2027 --semestre 1 --depto DCC --depto MAT --env-file ~/.config/sigax-grade.env

# 3. Abrir o planejador web local
uv run sigax-grade serve --port 8765
```

## Desenvolvimento e Testes

```fish
uv run pytest
uv run ruff check .
```
