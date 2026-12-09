"""Experimento restrito à API Railway de desenvolvimento; desativado por padrão."""
import os

import httpx
from fastapi import HTTPException

from app.core.config import MERCADO_PAGO_API_BASE_URL, MERCADO_PAGO_CLIENT_ID, MERCADO_PAGO_CLIENT_SECRET, MERCADO_PAGO_PUBLIC_KEY
from app.models.lojamercadopago import LojaMercadoPago


def elegivel(loja_id: int, cliente_id: int) -> bool:
    return (
        os.getenv('APP_ENV', '').lower() == 'development'
        and os.getenv('RAILWAY_ENVIRONMENT_NAME', '').lower() == 'desenvolvimento'
        and os.getenv('MERCADO_PAGO_CARTAO_CENTRAL_EXPERIMENTO', '').lower() == 'true'
        and os.getenv('MERCADO_PAGO_CARTOES_TESTE_LOJA_ID', '') == str(loja_id)
        and os.getenv('MERCADO_PAGO_CARTOES_TESTE_CLIENTE_ID', '') == str(cliente_id)
    )


async def contexto_central(db):
    conta_id = os.getenv('MERCADO_PAGO_CARTAO_CENTRAL_CONTA_ID', '')
    if not conta_id.isdigit() or not MERCADO_PAGO_PUBLIC_KEY:
        raise HTTPException(409, 'Conta central do experimento não configurada.')
    conta = db.query(LojaMercadoPago).filter_by(lojamercadopago_id=int(conta_id), ambiente='development').first()
    if not conta or not conta.mercadopago_user_id or conta.public_key != MERCADO_PAGO_PUBLIC_KEY:
        raise HTTPException(409, 'Conta central do experimento não corresponde à aplicação.')
    async with httpx.AsyncClient(timeout=20) as client:
        token_response = await client.post(f'{MERCADO_PAGO_API_BASE_URL}/oauth/token', json={
            'grant_type': 'client_credentials', 'client_id': MERCADO_PAGO_CLIENT_ID,
            'client_secret': MERCADO_PAGO_CLIENT_SECRET,
        })
        if token_response.status_code != 200:
            raise HTTPException(502, 'Não foi possível autenticar a conta central.')
        token = token_response.json().get('access_token')
        if not token:
            raise HTTPException(502, 'Credencial central indisponível.')
        me = await client.get(f'{MERCADO_PAGO_API_BASE_URL}/users/me', headers={'Authorization': f'Bearer {token}'})
        if me.status_code != 200 or str(me.json().get('id')) != str(conta.mercadopago_user_id):
            raise HTTPException(409, 'A credencial não pertence à conta central configurada.')
    return token, conta
