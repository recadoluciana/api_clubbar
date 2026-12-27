from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException
from app.services.mercado_pago_diagnostico import registrar_erro_mercado_pago

from app.core.config import (
    MERCADO_PAGO_API_BASE_URL,
    MERCADO_PAGO_CLIENT_ID,
    MERCADO_PAGO_CLIENT_SECRET,
    MERCADO_PAGO_OAUTH_REDIRECT_URL,
    MERCADO_PAGO_OAUTH_TEST_TOKEN,
)


def validar_configuracao_marketplace() -> None:
    ausentes = [
        nome
        for nome, valor in {
            "MERCADO_PAGO_CLIENT_ID": MERCADO_PAGO_CLIENT_ID,
            "MERCADO_PAGO_CLIENT_SECRET": MERCADO_PAGO_CLIENT_SECRET,
            "MERCADO_PAGO_OAUTH_REDIRECT_URL": MERCADO_PAGO_OAUTH_REDIRECT_URL,
        }.items()
        if not valor
    ]
    if ausentes:
        raise HTTPException(
            status_code=503,
            detail=f"Integração Mercado Pago não configurada: {', '.join(ausentes)}",
        )


def montar_url_autorizacao(*, state: str) -> str:
    validar_configuracao_marketplace()
    parametros = urlencode(
        {
            "client_id": MERCADO_PAGO_CLIENT_ID,
            "response_type": "code",
            "platform_id": "mp",
            "redirect_uri": MERCADO_PAGO_OAUTH_REDIRECT_URL,
            "state": state,
        }
    )
    return f"https://auth.mercadopago.com.br/authorization?{parametros}"


async def trocar_codigo_por_tokens(*, code: str) -> dict:
    validar_configuracao_marketplace()
    dados = {
        "client_id": MERCADO_PAGO_CLIENT_ID,
        "client_secret": MERCADO_PAGO_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "test_token": "true" if MERCADO_PAGO_OAUTH_TEST_TOKEN else "false",
        "code": code,
        "redirect_uri": MERCADO_PAGO_OAUTH_REDIRECT_URL,
    }
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.post(f"{MERCADO_PAGO_API_BASE_URL}/oauth/token", data=dados)
    if resposta.is_error:
        registrar_erro_mercado_pago('autorizar_conta', resposta)
        raise HTTPException(502, "Mercado Pago recusou a autorização da conta.")
    retorno = resposta.json()
    if not retorno.get("access_token") or not retorno.get("user_id"):
        raise HTTPException(502, "Mercado Pago não retornou os dados da conta autorizada.")
    return retorno


class AutorizacaoOAuthInvalida(HTTPException):
    """O provedor recusou a renovação do OAuth."""

    def __init__(self):
        super().__init__(502, "Não foi possível renovar a autorização Mercado Pago da loja.")


async def renovar_tokens(*, refresh_token: str) -> dict:
    validar_configuracao_marketplace()
    dados = {
        "client_id": MERCADO_PAGO_CLIENT_ID,
        "client_secret": MERCADO_PAGO_CLIENT_SECRET,
        "grant_type": "refresh_token",
        "test_token": "true" if MERCADO_PAGO_OAUTH_TEST_TOKEN else "false",
        "refresh_token": refresh_token,
    }
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.post(f"{MERCADO_PAGO_API_BASE_URL}/oauth/token", data=dados)
    if resposta.is_error:
        registrar_erro_mercado_pago('renovar_autorizacao', resposta)
        if resposta.status_code in {400, 401, 403}:
            raise AutorizacaoOAuthInvalida()
        raise HTTPException(502, "Não foi possível renovar a autorização Mercado Pago da loja.")
    retorno = resposta.json()
    if not retorno.get("access_token"):
        raise HTTPException(502, "Mercado Pago não retornou um novo token de acesso.")
    return retorno


async def obter_nome_usuario(*, access_token: str, user_id: str) -> str | None:
    """Obtém um nome seguro para identificar a conta autorizada no Partner."""
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.get(
            f"{MERCADO_PAGO_API_BASE_URL}/users/{user_id}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('consultar_nome_conta', resposta)
        return None
    dados = resposta.json()
    nome = str(dados.get("nickname") or "").strip()
    if nome:
        return nome
    partes = [str(dados.get(chave) or "").strip() for chave in ("first_name", "last_name")]
    nome = " ".join(parte for parte in partes if parte)
    return nome or None


async def obter_dados_titular(*, access_token: str, user_id: str) -> dict[str, str | None]:
    """Consulta dados do próprio vendedor sem expor ou registrar credenciais."""
    async with httpx.AsyncClient(timeout=8) as cliente:
        resposta = await cliente.get(
            f"{MERCADO_PAGO_API_BASE_URL}/users/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('consultar_titular_conta', resposta)
        return {"nome": None, "email": None}
    dados = resposta.json()
    if not isinstance(dados, dict) or str(dados.get("id") or "") != str(user_id):
        return {"nome": None, "email": None}
    nome = " ".join(
        parte for parte in (str(dados.get(chave) or "").strip() for chave in ("first_name", "last_name"))
        if parte
    )
    email = str(dados.get("email") or "").strip()
    return {"nome": nome or None, "email": email or None}


def expira_em(tokens: dict) -> datetime:
    # Renovamos com margem para não iniciar um checkout com credencial vencendo.
    segundos = int(tokens.get("expires_in") or 0)
    return datetime.now() + timedelta(seconds=max(0, segundos - 300))
