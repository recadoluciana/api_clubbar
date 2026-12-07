"""Cofre de cartões da conta da aplicação Clubbar."""
import httpx
from fastapi import HTTPException

from app.core.config import MERCADO_PAGO_API_BASE_URL, MERCADO_PAGO_CLIENT_ID, MERCADO_PAGO_CLIENT_SECRET, MERCADO_PAGO_PUBLIC_KEY
from app.models.cliente_mercadopago_global import ClienteMercadoPagoGlobal


async def credencial_central():
    if not all((MERCADO_PAGO_CLIENT_ID, MERCADO_PAGO_CLIENT_SECRET, MERCADO_PAGO_PUBLIC_KEY)):
        raise HTTPException(503, 'Cartões Clubbar temporariamente indisponíveis.')
    async with httpx.AsyncClient(timeout=20) as client:
        resposta = await client.post(f'{MERCADO_PAGO_API_BASE_URL}/oauth/token', json={
            'grant_type': 'client_credentials', 'client_id': MERCADO_PAGO_CLIENT_ID,
            'client_secret': MERCADO_PAGO_CLIENT_SECRET,
        })
        if resposta.status_code != 200:
            raise HTTPException(502, 'Não foi possível acessar os cartões Clubbar.')
        token = resposta.json().get('access_token')
        if not token:
            raise HTTPException(502, 'Não foi possível acessar os cartões Clubbar.')
        conta = await client.get(f'{MERCADO_PAGO_API_BASE_URL}/users/me', headers={'Authorization': f'Bearer {token}'})
        if conta.status_code != 200 or not conta.json().get('id'):
            raise HTTPException(502, 'Não foi possível identificar a conta Clubbar.')
    return token, str(conta.json()['id']), MERCADO_PAGO_PUBLIC_KEY


def buscar(db, cliente_id, conta_mp_id):
    return db.query(ClienteMercadoPagoGlobal).filter_by(cliente_id=cliente_id, conta_mp_id=conta_mp_id).first()
