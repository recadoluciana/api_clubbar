"""Rotas restritas para avaliar cartões salvos em uma única loja de teste."""
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.cliente_auth import exigir_cliente_autenticado
from app.core.security import get_usuario_logado
from app.database import get_db
from app.services import mercado_pago_cartoes_teste as cartoes
from app.services.mercado_pago_service import obter_token_loja

router = APIRouter(prefix='/pagamentos/mercado-pago/cartoes-teste', tags=['Cartões de teste'])


class CartaoTesteIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)


async def _contexto(loja_id: int, usuario: dict, db: Session):
    cartoes._validar_sandbox()
    loja_permitida = os.getenv('MERCADO_PAGO_CARTOES_TESTE_LOJA_ID', '')
    cliente_permitido = os.getenv('MERCADO_PAGO_CARTOES_TESTE_CLIENTE_ID', '')
    email = os.getenv('MERCADO_PAGO_CARTOES_TESTE_PAYER_EMAIL', '').strip().lower()
    if not loja_permitida.isdigit() or int(loja_permitida) != loja_id or not cliente_permitido.isdigit():
        raise HTTPException(403, 'Loja ou cliente de teste não configurado.')
    exigir_cliente_autenticado(usuario, int(cliente_permitido))
    cartoes._validar_sandbox(email)
    token, _ = await obter_token_loja(db, loja_id)
    await cartoes._verificar_vendedor_teste(token)
    return token, email


@router.get('/lojas/{loja_id}')
async def listar(loja_id: int, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    token, email = await _contexto(loja_id, usuario, db)
    _, conta = await obter_token_loja(db, loja_id)
    public_key = getattr(conta, 'public_key', None)
    if not public_key or not public_key.startswith('TEST-'):
        raise HTTPException(403, 'Chave pública de teste da loja indisponível.')
    cliente = await cartoes.buscar_cliente_teste(token_vendedor=token, email=email)
    if not cliente:
        return {'customer_id': None, 'cards': [], 'public_key': public_key}
    return {'customer_id': cliente, 'cards': await cartoes.listar_cartoes_teste(token_vendedor=token, cliente_id=cliente), 'public_key': public_key}


@router.post('/lojas/{loja_id}')
async def salvar(loja_id: int, payload: CartaoTesteIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    token, email = await _contexto(loja_id, usuario, db)
    cliente = await cartoes.buscar_cliente_teste(token_vendedor=token, email=email)
    if not cliente:
        cliente = await cartoes.criar_cliente_teste(token_vendedor=token, email=email)
    return await cartoes.salvar_cartao_teste(token_vendedor=token, cliente_id=cliente, card_token=payload.token)


@router.delete('/lojas/{loja_id}/{cartao_id}', status_code=204)
async def excluir(loja_id: int, cartao_id: str, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    token, email = await _contexto(loja_id, usuario, db)
    cliente = await cartoes.buscar_cliente_teste(token_vendedor=token, email=email)
    if not cliente:
        raise HTTPException(404, 'Cartão de teste não encontrado.')
    await cartoes.excluir_cartao_teste(token_vendedor=token, cliente_id=cliente, cartao_id=cartao_id)
