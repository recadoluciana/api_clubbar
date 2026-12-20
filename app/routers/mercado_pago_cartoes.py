"""Cartões tokenizados pelo Mercado Pago, isolados por comprador e vendedor."""
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.cliente_auth import exigir_cliente_autenticado
from app.core.config import MERCADO_PAGO_API_BASE_URL
from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.cliente import Cliente
from app.services.cliente_mercadopago_service import buscar_vinculo, registrar_vinculo
from app.services.mercado_pago_service import obter_token_loja
from app.services import mercado_pago_cartao_central_experimento as central_experimento

router = APIRouter(prefix='/pagamentos/mercado-pago/cartoes', tags=['Cartões'])


class CartaoIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)


async def contexto(loja_id: int, usuario: dict, db: Session):
    try:
        cliente_id = int(usuario['sub'])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(403, 'Cliente inválido.')
    exigir_cliente_autenticado(usuario, cliente_id)
    cliente = db.query(Cliente).filter_by(cliente_id=cliente_id, sitcliente='ATIVO').first()
    if not cliente:
        raise HTTPException(403, 'Cliente indisponível.')
    if central_experimento.elegivel(loja_id, cliente_id):
        token, conta = await central_experimento.contexto_central(db)
    else:
        token, conta = await obter_token_loja(db, loja_id)
    if not conta.public_key:
        raise HTTPException(409, 'Chave pública do vendedor indisponível.')
    return cliente, token, conta


async def requisitar(method: str, path: str, token: str, *, ignorar_nao_encontrado: bool = False, **kwargs):
    async with httpx.AsyncClient(timeout=25) as client:
        response = await client.request(method, MERCADO_PAGO_API_BASE_URL + path,
                                        headers={'Authorization': f'Bearer {token}'}, **kwargs)
    if ignorar_nao_encontrado and response.status_code == 404:
        return None
    if response.is_error:
        raise HTTPException(502, 'Não foi possível processar o cartão no Mercado Pago.')
    return response.json() if response.content else None


def resumir_cartao(cartao: dict) -> dict:
    metodo = cartao.get('payment_method')
    emissor = cartao.get('issuer')
    emissor_id = str(emissor.get('id') or '').strip() if isinstance(emissor, dict) else ''
    resumo = {
        'id': str(cartao['id']),
        'final': str(cartao.get('last_four_digits') or ''),
        'bandeira': metodo.get('id') if isinstance(metodo, dict) else None,
    }
    if re.fullmatch(r'[1-9][0-9]*', emissor_id):
        resumo['issuer_id'] = emissor_id
    return resumo


@router.get('/lojas/{loja_id}')
async def listar(loja_id: int, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    cliente, token, conta = await contexto(loja_id, usuario, db)
    vinculo = buscar_vinculo(db, cliente.cliente_id, conta.lojamercadopago_id)
    cards = []
    if vinculo:
        result = await requisitar('GET', f'/v1/customers/{vinculo.customer_id}/cards', token)
        if not isinstance(result, list):
            raise HTTPException(502, 'Resposta inválida do Mercado Pago.')
        for card in result:
            if isinstance(card, dict) and card.get('id'):
                cards.append(resumir_cartao(card))
    return {'customer_id': vinculo.customer_id if vinculo else None, 'cards': cards, 'public_key': conta.public_key}


@router.post('/lojas/{loja_id}')
async def salvar(loja_id: int, payload: CartaoIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    cliente, token, conta = await contexto(loja_id, usuario, db)
    # Serializa a criação para evitar customer duplicado em pedidos simultâneos.
    db.query(Cliente).filter_by(cliente_id=cliente.cliente_id).with_for_update().one()
    vinculo = buscar_vinculo(db, cliente.cliente_id, conta.lojamercadopago_id)
    if not vinculo:
        if cliente.emailconf != 'S':
            raise HTTPException(409, 'Confirme seu e-mail antes de salvar um cartão.')
        data = await requisitar('POST', '/v1/customers', token, json={'email': cliente.emailcliente})
        if not isinstance(data, dict) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', str(data.get('id') or '')):
            raise HTTPException(502, 'Cliente Mercado Pago inválido.')
        vinculo = registrar_vinculo(db, cliente.cliente_id, conta.lojamercadopago_id, str(data['id']))
        db.commit()
    result = await requisitar('POST', f'/v1/customers/{vinculo.customer_id}/cards', token, json={'token': payload.token})
    if not isinstance(result, dict) or not result.get('id'):
        raise HTTPException(502, 'Resposta de cartão inválida.')
    return {'customer_id': vinculo.customer_id, **resumir_cartao(result)}


@router.delete('/lojas/{loja_id}/{cartao_id}', status_code=204)
async def excluir(loja_id: int, cartao_id: str, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    cliente, token, conta = await contexto(loja_id, usuario, db)
    vinculo = buscar_vinculo(db, cliente.cliente_id, conta.lojamercadopago_id)
    if not vinculo or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', cartao_id):
        raise HTTPException(404, 'Cartão não encontrado.')
    await requisitar('DELETE', f'/v1/customers/{vinculo.customer_id}/cards/{cartao_id}', token)
