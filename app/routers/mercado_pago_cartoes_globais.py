"""Cartões do comprador no cofre central, sem alterar cartões antigos da loja."""
import re
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.cliente_auth import exigir_cliente_autenticado
from app.core.credential_crypto import criptografar_credencial
from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.cliente import Cliente
from app.models.cliente_mercadopago_global import ClienteMercadoPagoGlobal
from app.models.mercado_pago_dados_cartao import MercadoPagoDadosCartao
from app.services.mercado_pago_cartao_global import buscar, credencial_central
from app.services.mercado_pago_comprador import DadosCartao
from app.services.mercado_pago_service import obter_token_loja
from app.routers.mercado_pago_cartoes import requisitar, resumir_cartao

router = APIRouter(prefix='/pagamentos/mercado-pago/cartoes-globais', tags=['Cartões Clubbar'])


class CartaoIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    dados_cartao: DadosCartao | None = None


class CartaoPerfilOut(BaseModel):
    id: str
    final: str


def _cliente_autenticado(usuario: dict, db: Session) -> Cliente:
    try:
        cliente_id = int(usuario['sub'])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(403, 'Cliente inválido.')
    exigir_cliente_autenticado(usuario, cliente_id)
    cliente = db.query(Cliente).filter_by(cliente_id=cliente_id, sitcliente='ATIVO').first()
    if not cliente:
        raise HTTPException(403, 'Cliente indisponível.')
    return cliente


async def contexto(loja_id, usuario, db):
    cliente = _cliente_autenticado(usuario, db)
    await obter_token_loja(db, loja_id)
    token, conta_id, public_key = await credencial_central()
    return cliente, token, conta_id, public_key


async def _consultar_cartoes(vinculo, token: str) -> list[dict]:
    if vinculo is None:
        return []
    resultado = await requisitar('GET', f'/v1/customers/{vinculo.customer_id}/cards', token)
    if not isinstance(resultado, list):
        raise HTTPException(502, 'Resposta inválida do Mercado Pago.')
    return [resumir_cartao(item) for item in resultado if isinstance(item, dict) and item.get('id')]


async def _vinculo_do_perfil(usuario: dict, db: Session) -> tuple[ClienteMercadoPagoGlobal, str] | None:
    cliente = _cliente_autenticado(usuario, db)
    vinculos = db.query(ClienteMercadoPagoGlobal).filter_by(cliente_id=cliente.cliente_id).all()
    if not vinculos:
        return None
    token, conta_id, _ = await credencial_central()
    vinculo = next((vinculo for vinculo in vinculos if vinculo.conta_mp_id == conta_id), None)
    return (vinculo, token) if vinculo is not None else None


@router.get('/me', response_model=list[CartaoPerfilOut])
async def listar_meus_cartoes(
    usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    contexto_perfil = await _vinculo_do_perfil(usuario, db)
    if contexto_perfil is None:
        return []
    vinculo, token = contexto_perfil
    cartoes = await _consultar_cartoes(vinculo, token)
    return [
        CartaoPerfilOut(
            id=cartao['id'],
            final=cartao['final'] if re.fullmatch(r'[0-9]{4}', cartao['final']) else '',
        )
        for cartao in cartoes
        if re.fullmatch(r'[A-Za-z0-9_-]{1,128}', cartao['id'])
    ]


@router.get('/lojas/{loja_id}')
async def listar(loja_id: int, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    cliente, token, conta_id, public_key = await contexto(loja_id, usuario, db)
    vinculo = buscar(db, cliente.cliente_id, conta_id)
    cards = await _consultar_cartoes(vinculo, token)
    return {'customer_id': vinculo.customer_id if vinculo else None, 'cards': cards, 'public_key': public_key}


@router.post('/lojas/{loja_id}')
async def salvar(loja_id: int, payload: CartaoIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    cliente, token, conta_id, _ = await contexto(loja_id, usuario, db)
    db.query(Cliente).filter_by(cliente_id=cliente.cliente_id).with_for_update().one()
    vinculo = buscar(db, cliente.cliente_id, conta_id)
    if not vinculo:
        busca = await requisitar('GET', '/v1/customers/search', token, params={'email': cliente.emailcliente})
        resultados = busca.get('results') if isinstance(busca, dict) else None
        if not isinstance(resultados, list):
            raise HTTPException(502, 'Não foi possível consultar o cliente Mercado Pago.')
        encontrados = [item for item in resultados if isinstance(item, dict)
                       and str(item.get('email') or '').strip().lower() == cliente.emailcliente.strip().lower() and item.get('id')]
        if len(encontrados) > 1:
            raise HTTPException(409, 'Não foi possível identificar um único cadastro de cartão.')
        if encontrados:
            if cliente.emailconf != 'S':
                raise HTTPException(409, 'Confirme seu e-mail antes de salvar um cartão.')
            customer_id = str(encontrados[0]['id'])
            outro = db.query(ClienteMercadoPagoGlobal).filter_by(conta_mp_id=conta_id, customer_id=customer_id).first()
            if outro and outro.cliente_id != cliente.cliente_id:
                raise HTTPException(409, 'Este cartão já está vinculado a outro cliente.')
        else:
            data = await requisitar('POST', '/v1/customers', token, json={'email': cliente.emailcliente})
            customer_id = str(data.get('id') or '') if isinstance(data, dict) else ''
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', customer_id):
            raise HTTPException(502, 'Cliente Mercado Pago inválido.')
        vinculo = ClienteMercadoPagoGlobal(cliente_id=cliente.cliente_id, conta_mp_id=conta_id, customer_id=customer_id)
        db.add(vinculo)
        db.commit()
    dados_criptografados = (
        criptografar_credencial(payload.dados_cartao.model_dump_json())
        if payload.dados_cartao else None
    )
    result = await requisitar('POST', f'/v1/customers/{vinculo.customer_id}/cards', token, json={'token': payload.token})
    if not isinstance(result, dict) or not result.get('id'):
        raise HTTPException(502, 'Resposta de cartão inválida.')
    if dados_criptografados is not None:
        db.merge(MercadoPagoDadosCartao(
            cliente_id=cliente.cliente_id, conta_mp_id=conta_id,
            customer_id=vinculo.customer_id, cartao_id=str(result['id']),
            dados_criptografados=dados_criptografados,
        ))
        db.commit()
    return {'customer_id': vinculo.customer_id, **resumir_cartao(result)}


@router.delete('/lojas/{loja_id}/{cartao_id}', status_code=204)
async def excluir(loja_id: int, cartao_id: str, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    cliente, token, conta_id, _ = await contexto(loja_id, usuario, db)
    vinculo = buscar(db, cliente.cliente_id, conta_id)
    await _excluir_cartao(vinculo, token, cartao_id, db)


@router.delete('/me/{cartao_id}', status_code=204)
async def excluir_meu_cartao(
    cartao_id: str, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    contexto_perfil = await _vinculo_do_perfil(usuario, db)
    if contexto_perfil is None:
        raise HTTPException(404, 'Cartão não encontrado.')
    vinculo, token = contexto_perfil
    await _excluir_cartao(vinculo, token, cartao_id, db, ignorar_nao_encontrado=True)


async def _excluir_cartao(
    vinculo, token: str, cartao_id: str, db: Session, *, ignorar_nao_encontrado: bool = False,
):
    if not vinculo or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', cartao_id):
        raise HTTPException(404, 'Cartão não encontrado.')
    await requisitar(
        'DELETE', f'/v1/customers/{vinculo.customer_id}/cards/{cartao_id}', token,
        ignorar_nao_encontrado=ignorar_nao_encontrado,
    )
    registro = db.get(
        MercadoPagoDadosCartao, (vinculo.cliente_id, vinculo.conta_mp_id, vinculo.customer_id, cartao_id),
    )
    if registro is not None:
        db.delete(registro)
        db.commit()
