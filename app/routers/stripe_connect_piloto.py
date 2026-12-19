import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.usuario import Usuario


PREFIXO = "/stripe-connect/piloto"
CHAVE_COOKIE = "__Host-clubbar-stripe-connect"
EMAIL_GESTOR = "recadoluciana@gmail.com"
EMAIL_ANGELA = "angelabinatto@gmail.com"
EMISSOR = "clubbar-stripe-connect"
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
router = APIRouter(prefix=PREFIXO, tags=["Stripe Connect piloto"])


@dataclass(frozen=True)
class Configuracao:
    conta: str
    client_id: str
    api_key: str
    segredo: str
    origem: str
    producao: bool

    @property
    def callback(self) -> str:
        return f"{self.origem}{PREFIXO}/callback"


def configuracao() -> Configuracao | None:
    conta = os.getenv("STRIPE_CONNECT_PILOTO_CONTA_ID", "").strip()
    client_id = os.getenv("STRIPE_CONNECT_PILOTO_CLIENT_ID", "").strip()
    api_key = os.getenv("STRIPE_CONNECT_PILOTO_API_KEY", "").strip()
    segredo = os.getenv("STRIPE_CONNECT_PILOTO_SEGREDO", "").strip()
    origem = os.getenv("STRIPE_CONNECT_PILOTO_ORIGEM_API", "").strip().rstrip("/")
    producao = origem == "https://api.clubbar.com.br"
    if origem not in (
        "https://api.clubbar.com.br",
        "https://apiclubbar-desenvolvimento.up.railway.app",
    ):
        return None
    if not re.fullmatch(r"acct_[A-Za-z0-9]{12,64}", conta):
        return None
    if producao and not conta.startswith("acct_1UoUFxQ6"):
        return None
    if not re.fullmatch(r"ca_[A-Za-z0-9]{12,100}", client_id) or len(segredo) < 32:
        return None
    prefixo_chave = "rk_live_" if producao else "rk_test_"
    if not api_key.startswith(prefixo_chave):
        return None
    return Configuracao(conta, client_id, api_key, segredo, origem, producao)


def _gestor_autorizado(usuario: dict, db: Session) -> bool:
    if usuario.get("role") != "usuario":
        return False
    try:
        usuario_id = int(usuario["sub"])
    except (KeyError, TypeError, ValueError):
        return False
    cadastro = db.get(Usuario, usuario_id)
    return bool(
        cadastro
        and cadastro.situsuario == "ATIVO"
        and cadastro.loja_id is None
        and cadastro.emailuser.strip().lower() == EMAIL_GESTOR
    )


def _assinar(config: Configuracao, tipo: str, validade: timedelta) -> str:
    agora = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "iss": EMISSOR,
            "aud": tipo,
            "sub": config.conta,
            "origem": config.origem,
            "iat": agora,
            "exp": agora + validade,
            "jti": secrets.token_urlsafe(24),
        },
        config.segredo,
        algorithm="HS256",
    )


def _token_valido(config: Configuracao, token: str, tipo: str) -> bool:
    if not token or len(token) > 1800:
        return False
    try:
        dados = jwt.decode(
            token,
            config.segredo,
            algorithms=["HS256"],
            issuer=EMISSOR,
            audience=tipo,
            options={"require_exp": True, "require_iat": True, "require_jti": True},
        )
    except JWTError:
        return False
    return dados.get("sub") == config.conta and dados.get("origem") == config.origem


def gerar_convite(config: Configuracao) -> str:
    convite = _assinar(config, "convite", timedelta(hours=24))
    return f"{config.origem}{PREFIXO}/convite#convite={convite}"


@router.get("/status")
def consultar_status(
    response: Response,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    response.headers.update(HEADERS)
    config = configuracao()
    if not config or not _gestor_autorizado(usuario, db):
        return {"disponivel": False}
    return {"disponivel": True, "email": EMAIL_ANGELA, "conta_id": config.conta}


@router.post("/convite")
def criar_convite(
    response: Response,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    response.headers.update(HEADERS)
    config = configuracao()
    if not config or not _gestor_autorizado(usuario, db):
        raise HTTPException(404, "Piloto Stripe Connect indisponível.", headers=HEADERS)
    return {"url": gerar_convite(config), "email": EMAIL_ANGELA}


def _pagina(titulo: str, conteudo: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f"""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>{escape(titulo)}</title>
        <style>
        body{{font:1rem system-ui,sans-serif;margin:auto;max-width:30rem;padding:2rem 1rem}}
        p{{line-height:1.5}}button{{font:inherit;padding:.75rem 1rem;cursor:pointer}}
        </style><main><h1>{escape(titulo)}</h1>{conteudo}</main></html>""",
        status_code=status,
        headers={
            **HEADERS,
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "form-action 'self' https://connect.stripe.com; base-uri 'none'; frame-ancestors 'none'"
            ),
        },
    )


@router.get("/convite", include_in_schema=False)
async def abrir_convite():
    config = configuracao()
    if not config:
        return _pagina("Convite indisponível", "<p>Peça um novo convite ao Clubbar.</p>", 404)
    return _pagina(
        "Conectar sua conta ao Clubbar",
        f"""<p>Entre no Stripe com <strong>{EMAIL_ANGELA}</strong> e selecione
        a conta <strong>{escape(config.conta)}</strong>, que está em análise.</p>
        <form method="post" action="{PREFIXO}/iniciar">
        <input type="hidden" name="convite" id="convite">
        <button type="submit" id="continuar" disabled>Continuar para o Stripe</button>
        </form><p id="erro" hidden>Abra o link completo do convite enviado pelo Clubbar.</p>
        <script>
        const convite = new URLSearchParams(location.hash.slice(1)).get('convite');
        if (convite) document.getElementById('convite').value = convite;
        document.getElementById('continuar').disabled = !convite;
        document.getElementById('erro').hidden = Boolean(convite);
        if (convite) history.replaceState(null, '', location.pathname);
        </script>""",
    )


@router.post("/iniciar", include_in_schema=False)
async def iniciar_autorizacao(convite: str = Form(default="")):
    config = configuracao()
    if not config or not _token_valido(config, convite, "convite"):
        return _pagina("Convite inválido ou expirado", "<p>Peça um novo convite ao Clubbar.</p>", 400)
    state = _assinar(config, "oauth", timedelta(minutes=15))
    parametros = urlencode({
        "response_type": "code",
        "client_id": config.client_id,
        "scope": "read_write",
        "redirect_uri": config.callback,
        "stripe_user[email]": EMAIL_ANGELA,
        "state": state,
    })
    resposta = RedirectResponse(
        f"https://connect.stripe.com/oauth/authorize?{parametros}",
        status_code=303,
        headers=HEADERS,
    )
    resposta.set_cookie(
        CHAVE_COOKIE, state, max_age=900, secure=True, httponly=True, samesite="lax",
    )
    return resposta


async def _trocar_codigo(config: Configuracao, codigo: str) -> dict:
    async with httpx.AsyncClient(timeout=12.0) as cliente:
        resposta = await cliente.post(
            "https://connect.stripe.com/oauth/token",
            auth=(config.api_key, ""),
            data={"grant_type": "authorization_code", "code": codigo},
        )
        resposta.raise_for_status()
        dados = resposta.json()
    if not isinstance(dados, dict):
        raise ValueError("Resposta Stripe inválida")
    return dados


@router.get("/callback", include_in_schema=False)
async def concluir_autorizacao(request: Request):
    config = configuracao()
    state = request.query_params.get("state", "")
    codigo = request.query_params.get("code", "")
    cancelado = bool(request.query_params.get("error"))
    # O código OAuth e o state não precisam constar no access log da API.
    request.scope["query_string"] = b""
    cookie = request.cookies.get(CHAVE_COOKIE, "")
    if (
        not config
        or not state.isascii()
        or not cookie.isascii()
        or not secrets.compare_digest(state, cookie)
        or not _token_valido(config, state, "oauth")
    ):
        return _pagina("Autorização expirada", "<p>Reabra o convite enviado pelo Clubbar.</p>", 400)

    if cancelado or not re.fullmatch(r"[A-Za-z0-9_\-]{8,512}", codigo):
        resposta = _pagina("Autorização interrompida", "<p>Reabra o convite para tentar novamente.</p>", 400)
    else:
        try:
            dados = await _trocar_codigo(config, codigo)
        except (httpx.HTTPError, ValueError):
            resposta = _pagina("Não foi possível concluir a autorização", "<p>Reabra o convite e tente novamente.</p>", 502)
        else:
            if (
                dados.get("stripe_user_id") != config.conta
                or dados.get("livemode") is not config.producao
                or dados.get("scope") != "read_write"
            ):
                resposta = _pagina(
                    "Conta fora do piloto",
                    "<p>Reabra o convite e confira o ID da conta que deve selecionar no Stripe.</p>",
                    409,
                )
            else:
                resposta = _pagina(
                    "Conta conectada ao Clubbar",
                    "<p>Autorização recebida. A situação de pagamentos e repasses pode ser consultada no Stripe.</p>",
                )
    resposta.delete_cookie(CHAVE_COOKIE, secure=True, httponly=True, samesite="lax")
    return resposta
