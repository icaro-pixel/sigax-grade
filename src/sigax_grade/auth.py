"""Cliente OAuth2/OIDC com PKCE (S256) para a API REST oficial do SigaX (UFJF)."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

AUTH_SERVER = "https://auth.ufjf.br"
REST_API = "https://rest.ufjf.br/sigax"
OAUTH_CLIENT_ID = "sigax"
OAUTH_REDIRECT_URI = "https://sigax.ufjf.br"

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_CPF_FORMATTED_RE = re.compile(r"^\d{3}\.\d{3}\.\d{3}-\d{2}$")


def load_env_file(path: Path | str) -> dict[str, str]:
    """Lê arquivo .env validando permissão restrita (chmod 600) sem expor valores."""
    env_path = Path(path).expanduser()
    if not env_path.is_file():
        raise FileNotFoundError(f"Arquivo de credenciais não encontrado: {env_path}")

    st = os.stat(env_path)
    if st.st_mode & 0o077:
        mode_str = oct(stat.S_IMODE(st.st_mode))
        raise PermissionError(
            f"Permissões inseguras em {env_path} ({mode_str}). "
            f"Restrinja antes de continuar: chmod 600 {env_path}"
        )

    values: dict[str, str] = {}
    with env_path.open(encoding="utf-8-sig") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            values[key] = val
    return values


class SigaClient:
    """Cliente HTTP autenticado via OAuth2/OIDC + PKCE (S256) para o SigaX."""

    def __init__(
        self,
        username: str,
        password: str,
        client_secret: str,
        *,
        session: requests.Session | None = None,
        timeout: float = 20.0,
        max_retries: int = 3,
        backoff_base: float = 1.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        u = str(username).strip()
        if not u:
            raise ValueError("CPF/Matrícula do SIGA não informado.")
        if not password:
            raise ValueError("Senha do SIGA não informada.")
        if not client_secret:
            raise ValueError(
                "SIGA_CLIENT_SECRET não informado. Defina no ambiente ou via --env-file."
            )

        self.username = "".join(ch for ch in u if ch.isdigit()) if _CPF_FORMATTED_RE.match(u) else u
        self.password = password
        self.client_secret = client_secret
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self._sleep = sleep_fn
        self.access_token: str | None = None

        self.session = session if session is not None else requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
                ),
                "Accept": "application/json, text/plain, */*",
            }
        )

    def autenticar(self) -> str:
        """Executa o fluxo OAuth2/OIDC com PKCE S256 contra auth.ufjf.br."""
        code_verifier = base64.urlsafe_b64encode(os.urandom(32)).decode("utf-8").rstrip("=")
        code_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
            .decode("utf-8")
            .rstrip("=")
        )
        state = base64.urlsafe_b64encode(os.urandom(16)).decode("utf-8").rstrip("=")
        nonce = base64.urlsafe_b64encode(os.urandom(16)).decode("utf-8").rstrip("=")

        # 1. Inicia sessão na página de login
        login_url = f"{AUTH_SERVER}/login"
        self.session.get(login_url, timeout=self.timeout)

        # 2. Envia credenciais no formulário de login
        login_resp = self.session.post(
            login_url,
            data={"username": self.username, "password": self.password},
            headers={
                "Origin": AUTH_SERVER,
                "Referer": login_url,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            allow_redirects=False,
            timeout=self.timeout,
        )
        loc = login_resp.headers.get("Location", "")
        if login_resp.status_code >= 400:
            raise RuntimeError(
                f"Erro HTTP {login_resp.status_code} ao autenticar no auth.ufjf.br."
            )
        if "login?error" in loc or login_resp.status_code == 200:
            raise ValueError("Credenciais inválidas no auth.ufjf.br.")

        # 3. Solicita authorization code com PKCE S256
        auth_resp = self.session.get(
            f"{AUTH_SERVER}/oauth2/authorize",
            params={
                "client_id": OAUTH_CLIENT_ID,
                "response_type": "code",
                "scope": "openid profile",
                "redirect_uri": OAUTH_REDIRECT_URI,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "state": state,
                "nonce": nonce,
            },
            allow_redirects=False,
            timeout=self.timeout,
        )

        auth_code = self._extract_auth_code(auth_resp)
        if not auth_code:
            raise RuntimeError(
                f"Não foi possível obter código OAuth após login (HTTP {auth_resp.status_code})."
            )

        # 4. Troca o authorization code pelo access_token (JWT)
        token_resp = self.session.post(
            f"{AUTH_SERVER}/oauth2/token",
            data={
                "client_id": OAUTH_CLIENT_ID,
                "client_secret": self.client_secret,
                "grant_type": "authorization_code",
                "code": auth_code,
                "code_verifier": code_verifier,
                "redirect_uri": OAUTH_REDIRECT_URI,
            },
            timeout=self.timeout,
        )
        if token_resp.status_code != 200:
            raise RuntimeError(
                f"Falha ao trocar código OAuth por token (HTTP {token_resp.status_code})."
            )

        try:
            token_data = token_resp.json()
        except ValueError as exc:
            raise RuntimeError("Resposta não-JSON ao trocar código OAuth por token.") from exc
        self.access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
        if not self.access_token:
            raise RuntimeError("Servidor OAuth não retornou access_token.")
        return self.access_token

    def _extract_auth_code(self, auth_resp: requests.Response) -> str | None:
        if auth_resp.is_redirect or auth_resp.status_code in (301, 302, 303, 307):
            target = auth_resp.headers.get("Location", "")
            query = urllib.parse.parse_qs(urllib.parse.urlparse(target).query)
            if "code" in query:
                return query["code"][0]
            if "error" in query:
                err = query.get("error_description", query["error"])[0]
                raise RuntimeError(f"Servidor OAuth recusou autorização: {err}")
            return None

        if "<form" in auth_resp.text and "consent" in auth_resp.text.lower():
            action_match = re.search(r'<form[^>]*action=["\']([^"\']+)["\']', auth_resp.text)
            action = action_match.group(1) if action_match else "/oauth2/authorize"
            consent_url = urllib.parse.urljoin(auth_resp.url, action)
            consent_data: dict[str, str] = {}
            for inp in re.finditer(r"<input[^>]+>", auth_resp.text):
                tag = inp.group(0)
                name_m = re.search(r'name=["\']([^"\']+)["\']', tag)
                val_m = re.search(r'value=["\']([^"\']*)["\']', tag)
                if name_m:
                    consent_data[name_m.group(1)] = val_m.group(1) if val_m else "on"
            consent_resp = self.session.post(
                consent_url, data=consent_data, allow_redirects=False, timeout=self.timeout
            )
            loc = consent_resp.headers.get("Location", "")
            query = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
            if "code" in query:
                return query["code"][0]
        return None

    def _compute_backoff(self, attempt: int, resp: requests.Response | None) -> float:
        if resp is not None:
            retry_after = resp.headers.get("Retry-After")
            if retry_after:
                try:
                    return max(0.0, float(retry_after))
                except ValueError:
                    pass
        return self.backoff_base * (2**attempt)

    def api_get(self, endpoint: str, params: dict[str, Any] | None = None) -> Any:
        """Executa GET autenticado com renovação única em 401 e retry em 429/5xx."""
        if not self.access_token:
            self.autenticar()

        url = f"{REST_API}{endpoint}"
        refreshed = False
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            headers = {"Authorization": f"Bearer {self.access_token}"}
            try:
                resp = self.session.get(url, headers=headers, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    self._sleep(self._compute_backoff(attempt, None))
                    continue
                raise RuntimeError(f"Erro de rede em {endpoint}: {exc}") from exc

            if resp.status_code == 401:
                if refreshed:
                    raise PermissionError(
                        f"Acesso negado (401 persistente) em {endpoint}. Abortando."
                    )
                refreshed = True
                self.autenticar()
                continue

            if resp.status_code in _RETRYABLE_STATUS and attempt < self.max_retries:
                self._sleep(self._compute_backoff(attempt, resp))
                continue

            if resp.status_code != 200:
                snippet = (resp.text or "")[:200]
                raise RuntimeError(f"Erro HTTP {resp.status_code} em {endpoint}: {snippet}")

            try:
                return resp.json()
            except ValueError as exc:
                snippet = (resp.text or "")[:200]
                raise RuntimeError(
                    f"Resposta não-JSON recebida em {endpoint}: {snippet}"
                ) from exc

        raise RuntimeError(f"Falha após retries em {endpoint}: {last_exc}")

    def api_get_paginated(
        self,
        endpoint: str,
        params: dict[str, Any] | None = None,
        *,
        page_size: int = 200,
    ) -> list[dict[str, Any]]:
        """Coleta todas as páginas de endpoints Spring Data Page (ou lista direta)."""
        base_params = dict(params or {})
        base_params.setdefault("size", page_size)

        results: list[dict[str, Any]] = []
        page = 0
        while True:
            page_params = {**base_params, "page": page}
            data = self.api_get(endpoint, params=page_params)
            if isinstance(data, list):
                return data
            if not isinstance(data, dict):
                return results

            content = data.get("content")
            if isinstance(content, list):
                results.extend(content)

            if data.get("last") is True:
                break
            total_pages = data.get("totalPages")
            if isinstance(total_pages, int) and page + 1 >= total_pages:
                break
            if not content:
                break
            page += 1

        return results
