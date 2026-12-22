"""Interface de linha de comando (CLI) do sigax-grade."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import webbrowser
from pathlib import Path

from sigax_grade.auth import SigaClient, load_env_file
from sigax_grade.db import GradeDB
from sigax_grade.extractor import SigaExtractor
from sigax_grade.server import create_server


def _default_web_dir() -> Path:
    # Localiza web/ relativo à raiz do repositório ou ao cwd
    repo_candidate = Path(__file__).resolve().parents[2] / "web"
    if repo_candidate.is_dir():
        return repo_candidate
    return Path.cwd() / "web"


def _resolve_credentials(env_file: str | None) -> tuple[str, str, str]:
    """Carrega credenciais via --env-file (chmod 600), variáveis de ambiente ou prompt seguro."""
    file_env = load_env_file(env_file) if env_file else {}

    cpf = file_env.get("SIGA_CPF") or os.environ.get("SIGA_CPF", "")
    senha = file_env.get("SIGA_SENHA") or os.environ.get("SIGA_SENHA", "")
    client_secret = file_env.get("SIGA_CLIENT_SECRET") or os.environ.get("SIGA_CLIENT_SECRET", "")

    if not (cpf and senha and client_secret):
        if not sys.stdin.isatty():
            raise RuntimeError(
                "Credenciais incompletas (SIGA_CPF, SIGA_SENHA, SIGA_CLIENT_SECRET). "
                "Forneça via --env-file, variáveis de ambiente ou terminal interativo."
            )
        if not cpf:
            cpf = input("CPF ou Matrícula SIGA: ").strip()
        if not senha:
            senha = getpass.getpass("Senha SIGA (oculta): ")
        if not client_secret:
            client_secret = getpass.getpass("SIGA_CLIENT_SECRET (oculto): ").strip()

    return cpf, senha, client_secret


def _cmd_list_deptos(args: argparse.Namespace) -> int:
    with GradeDB(args.db) as db:
        deptos = db.list_departamentos()
        if args.sync or not deptos:
            cpf, senha, secret = _resolve_credentials(args.env_file)
            client = SigaClient(cpf, senha, secret)
            extractor = SigaExtractor(client, db)
            deptos = extractor.sync_departamentos()

        if not deptos:
            print("Nenhum departamento encontrado.")
            return 0

        print(f"{'ID':>5}  {'SIGLA':<10}  NOME")
        print("-" * 60)
        for d in deptos:
            print(f"{d['id_depto']:>5}  {d['sigla']:<10}  {d['nome']}")
        print(f"\nTotal: {len(deptos)} departamentos.")
    return 0


def _cmd_extract(args: argparse.Namespace) -> int:
    if not args.all and not args.depto:
        sys.stderr.write("Erro: informe ao menos um --depto (sigla ou ID) ou use --all.\n")
        return 2

    cpf, senha, secret = _resolve_credentials(args.env_file)
    client = SigaClient(cpf, senha, secret)

    with GradeDB(args.db) as db:
        extractor = SigaExtractor(client, db, delay_seconds=args.delay)

        def _log(msg: str) -> None:
            print(msg, flush=True)

        if args.all:
            reports = extractor.extract_all(args.ano, args.semestre, progress_cb=_log)
        else:
            reports = [
                extractor.extract_departamento(ref, args.ano, args.semestre, progress_cb=_log)
                for ref in args.depto
            ]

    total_disc = sum(r.disciplinas_count for r in reports)
    total_turmas = sum(r.turmas_count for r in reports)
    total_erros = sum(len(r.erros) for r in reports)
    print(
        f"\nExtração concluída ({args.ano}/{args.semestre}): "
        f"{len(reports)} depto(s), {total_disc} disciplina(s), "
        f"{total_turmas} turma(s), {total_erros} erro(s)."
    )
    for r in reports:
        for err in r.erros:
            sys.stderr.write(f"  [AVISO {r.depto_sigla}] {err}\n")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    if not (0 <= args.port <= 65535):
        raise ValueError(f"Porta inválida: {args.port}. Use um valor entre 0 e 65535.")
    web_dir = Path(args.web_dir) if args.web_dir else _default_web_dir()
    with GradeDB(args.db) as db:
        server = create_server(
            db=db,
            state_path=args.state,
            web_dir=web_dir,
            host=args.host,
            port=args.port,
        )
        url = f"http://{args.host}:{args.port}"
        print(f"sigax-grade rodando em {url} (Ctrl+C para encerrar)")
        print(f"  Banco:  {Path(args.db).resolve()}")
        print(f"  Estado: {Path(args.state).resolve()}")
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nServidor encerrado.")
        finally:
            server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sigax-grade",
        description="Extrator do Plano Departamental UFJF (SigaX) + Planejador Web Local",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list-deptos", help="Lista departamentos salvos ou sincroniza da API")
    p_list.add_argument("--db", default="data/sigax.db", help="Caminho do banco SQLite")
    p_list.add_argument("--sync", action="store_true", help="Força sincronização com a API SigaX")
    p_list.add_argument("--env-file", help="Arquivo .env externo (permissão 600 obrigatória)")
    p_list.set_defaults(func=_cmd_list_deptos)

    p_ext = sub.add_parser("extract", help="Extrai plano departamental da API SigaX para SQLite")
    p_ext.add_argument("--ano", type=int, required=True, help="Ano letivo (ex.: 2027)")
    p_ext.add_argument(
        "--semestre", type=int, required=True, choices=[1, 2, 3, 4], help="Semestre letivo"
    )
    p_ext.add_argument(
        "--depto", action="append", help="Sigla (ex.: DCC) ou ID do departamento (repetível)"
    )
    p_ext.add_argument("--all", action="store_true", help="Extrai todos os departamentos")
    p_ext.add_argument("--db", default="data/sigax.db", help="Caminho do banco SQLite")
    p_ext.add_argument(
        "--delay", type=float, default=0.25, help="Intervalo entre requisições em segundos"
    )
    p_ext.add_argument("--env-file", help="Arquivo .env externo (permissão 600 obrigatória)")
    p_ext.set_defaults(func=_cmd_extract)

    p_srv = sub.add_parser("serve", help="Inicia o planejador web local em 127.0.0.1")
    p_srv.add_argument("--host", default="127.0.0.1", help="Endereço local (padrão: 127.0.0.1)")
    p_srv.add_argument("--port", type=int, default=8765, help="Porta HTTP (padrão: 8765)")
    p_srv.add_argument("--db", default="data/sigax.db", help="Caminho do banco SQLite")
    p_srv.add_argument(
        "--state", default="data/escolhidas.json", help="Arquivo JSON de estado persistido"
    )
    p_srv.add_argument("--web-dir", default=None, help="Diretório contendo index.html")
    p_srv.add_argument("--no-browser", action="store_true", help="Não abre o navegador")
    p_srv.set_defaults(func=_cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (
        ValueError,
        PermissionError,
        LookupError,
        FileNotFoundError,
        RuntimeError,
        OSError,
    ) as exc:
        sys.stderr.write(f"Erro: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
