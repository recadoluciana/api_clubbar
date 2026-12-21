import asyncio
import os
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from jose import jwt
from sqlalchemy.orm import Session

from app.models.cliente import Cliente
from app.models.loja import Loja
from app.services import stripe_connect


EMAIL_CLIENTE = 'recadoluciana@gmail.com'
EMISSOR = 'clubbar-api'
DESTINATARIO = 'clubbar-stripe-apple-pay-piloto'


def _configuracao(loja_id: int) -> tuple[str, str] | None:
    if (not stripe_connect.novos_pagamentos_habilitados()
            or str(loja_id) != os.getenv('STRIPE_APPLE_PAY_PILOTO_LOJA_ID', '').strip()):
        return None
    url = os.getenv('STRIPE_APPLE_PAY_PILOTO_URL', '').strip()
    chave = os.getenv('STRIPE_APPLE_PAY_PILOTO_TICKET_SECRET', '').strip()
    try:
        destino = urlsplit(url)
        if (destino.scheme == 'https' and destino.hostname
                and re.fullmatch(r'/piloto-apple-pay/[A-Za-z0-9_-]{32,80}', destino.path)
                and not destino.username and not destino.password and destino.port in (None, 443)
                and not destino.query and not destino.fragment and len(chave) >= 32):
            return url, chave
    except ValueError:
        pass
    return None


def _cliente_autorizado(db: Session, usuario: dict) -> int | None:
    if usuario.get('role') != 'cliente':
        return None
    try:
        cliente_id = int(usuario['sub'])
    except (KeyError, ValueError, TypeError):
        return None
    email = db.query(Cliente.emailcliente).filter(Cliente.cliente_id == cliente_id).scalar()
    return cliente_id if isinstance(email, str) and email.strip().lower() == EMAIL_CLIENTE else None


@lru_cache(maxsize=8)
def _prontidao(url: str, janela: int) -> bool:
    try:
        resposta = httpx.get(f'{url}/preflight', timeout=3.0, follow_redirects=False)
    except httpx.HTTPError:
        return False
    return resposta.status_code == 204


def _checkout_pronto(url: str) -> bool:
    return _prontidao(url, int(time.monotonic() // 20))


async def disponivel(db: Session, usuario: dict, loja_id: int) -> bool:
    config = _configuracao(loja_id)
    return (
        config is not None
        and _cliente_autorizado(db, usuario) is not None
        and await asyncio.to_thread(_checkout_pronto, config[0])
    )


def criar_link(db: Session, usuario: dict, loja_id: int) -> str:
    config = _configuracao(loja_id)
    cliente_id = _cliente_autorizado(db, usuario) if config else None
    if config is None or cliente_id is None:
        raise HTTPException(404, 'Piloto Apple Pay via Stripe indisponível.')
    ativa = db.query(Loja.loja_id).filter(Loja.loja_id == loja_id, Loja.sitloja == 'ATIVA').scalar()
    if not ativa:
        raise HTTPException(404, 'Piloto Apple Pay via Stripe indisponível.')

    url, chave = config
    if not _checkout_pronto(url):
        raise HTTPException(409, 'O piloto aguarda a liberação da conta na Stripe.')
    agora = datetime.now(timezone.utc)
    token = jwt.encode({
        'sub': str(cliente_id), 'aud': DESTINATARIO, 'iss': EMISSOR,
        'iat': agora, 'exp': agora + timedelta(minutes=15), 'checkout': url,
    }, chave, algorithm='HS256')
    return f'{url}#ticket={token}'
