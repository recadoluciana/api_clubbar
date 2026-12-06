"""Operações isoladas para experimentar cartões por vendedor em sandbox.

Este módulo não expõe rotas nem armazena dados de cartão no Clubbar.
"""
import os
import re

import httpx
from fastapi import HTTPException

from app.core.config import APP_ENV, MERCADO_PAGO_API_BASE_URL, MERCADO_PAGO_OAUTH_TEST_TOKEN
from app.services.mercado_pago_diagnostico import registrar_erro_mercado_pago


def _validar_sandbox(email: str | None = None) -> None:
    habilitado = os.getenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', '').lower() == 'true'
    real_habilitado = os.getenv('MERCADO_PAGO_CARTOES_TESTE_REAL_ENABLED', '').lower() == 'true'
    if APP_ENV not in {'development', 'test', 'testing'} or not habilitado or (not MERCADO_PAGO_OAUTH_TEST_TOKEN and not real_habilitado):
        raise HTTPException(403, 'Cartões de teste indisponíveis neste ambiente.')
    if email is not None and MERCADO_PAGO_OAUTH_TEST_TOKEN and not re.fullmatch(r'test_(?:user|payer)_[a-z0-9_]+@testuser\.com', email):
        raise HTTPException(422, 'Use uma conta compradora de teste do Mercado Pago.')
    if email is not None and (not email or '@' not in email):
        raise HTTPException(422, 'E-mail do comprador não configurado.')


async def _verificar_vendedor_teste(token_vendedor: str) -> None:
    esperado = os.getenv('MERCADO_PAGO_CARTOES_TESTE_SELLER_ID', '').strip()
    if not esperado.isdigit():
        raise HTTPException(403, 'Vendedor de teste não configurado.')
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.get(
            f'{MERCADO_PAGO_API_BASE_URL}/users/me',
            headers={'Authorization': f'Bearer {token_vendedor}'},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('teste_validar_vendedor', resposta)
        raise HTTPException(403, 'Não foi possível validar o vendedor de teste.')
    dados = resposta.json()
    if (not isinstance(dados, dict) or str(dados.get('id') or '') != esperado
            or (MERCADO_PAGO_OAUTH_TEST_TOKEN and 'test_user' not in (dados.get('tags') or []))
            or (not MERCADO_PAGO_OAUTH_TEST_TOKEN and 'test_user' in (dados.get('tags') or []))):
        raise HTTPException(403, 'A credencial não pertence ao vendedor de teste configurado.')


async def criar_cliente_teste(*, token_vendedor: str, email: str) -> str:
    _validar_sandbox(email)
    await _verificar_vendedor_teste(token_vendedor)
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.post(
            f'{MERCADO_PAGO_API_BASE_URL}/v1/customers',
            headers={'Authorization': f'Bearer {token_vendedor}'},
            json={'email': email},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('teste_criar_cliente_cartao', resposta)
        raise HTTPException(502, 'Não foi possível criar o cliente de teste.')
    dados = resposta.json()
    if not isinstance(dados, dict) or not dados.get('id'):
        raise HTTPException(502, 'Resposta inválida ao criar cliente de teste.')
    return str(dados['id'])


async def buscar_cliente_teste(*, token_vendedor: str, email: str) -> str | None:
    _validar_sandbox(email)
    await _verificar_vendedor_teste(token_vendedor)
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.get(
            f'{MERCADO_PAGO_API_BASE_URL}/v1/customers/search',
            headers={'Authorization': f'Bearer {token_vendedor}'},
            params={'email': email},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('teste_buscar_cliente_cartao', resposta)
        raise HTTPException(502, 'Não foi possível consultar o cliente de teste.')
    dados = resposta.json()
    resultados = dados.get('results') if isinstance(dados, dict) else None
    if not isinstance(resultados, list):
        raise HTTPException(502, 'Resposta inválida ao consultar cliente de teste.')
    encontrados = [item for item in resultados if isinstance(item, dict)
                   and str(item.get('email') or '').lower() == email and item.get('id')]
    if len(encontrados) > 1:
        raise HTTPException(409, 'Mais de um cliente de teste possui este e-mail.')
    return str(encontrados[0]['id']) if encontrados else None


async def salvar_cartao_teste(*, token_vendedor: str, cliente_id: str, card_token: str) -> dict:
    _validar_sandbox()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', cliente_id) or not card_token:
        raise HTTPException(422, 'Dados de cartão de teste inválidos.')
    await _verificar_vendedor_teste(token_vendedor)
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.post(
            f'{MERCADO_PAGO_API_BASE_URL}/v1/customers/{cliente_id}/cards',
            headers={'Authorization': f'Bearer {token_vendedor}'},
            json={'token': card_token},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('teste_salvar_cartao', resposta)
        raise HTTPException(502, 'Não foi possível salvar o cartão de teste.')
    dados = resposta.json()
    if not isinstance(dados, dict) or not dados.get('id'):
        raise HTTPException(502, 'Resposta inválida ao salvar cartão de teste.')
    metodo = dados.get('payment_method')
    return {'id': str(dados['id']), 'final': str(dados.get('last_four_digits') or ''),
            'bandeira': metodo.get('id') if isinstance(metodo, dict) else None}


async def listar_cartoes_teste(*, token_vendedor: str, cliente_id: str) -> list[dict]:
    _validar_sandbox()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', cliente_id):
        raise HTTPException(422, 'Cliente de teste inválido.')
    await _verificar_vendedor_teste(token_vendedor)
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.get(
            f'{MERCADO_PAGO_API_BASE_URL}/v1/customers/{cliente_id}/cards',
            headers={'Authorization': f'Bearer {token_vendedor}'},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('teste_listar_cartoes', resposta)
        raise HTTPException(502, 'Não foi possível consultar os cartões de teste.')
    dados = resposta.json()
    if not isinstance(dados, list):
        raise HTTPException(502, 'Resposta inválida ao consultar cartões de teste.')
    resultado = []
    for cartao in dados:
        if not isinstance(cartao, dict) or not cartao.get('id'):
            continue
        metodo = cartao.get('payment_method')
        resultado.append({'id': str(cartao['id']), 'final': str(cartao.get('last_four_digits') or ''),
                          'bandeira': metodo.get('id') if isinstance(metodo, dict) else None})
    return resultado


async def excluir_cartao_teste(*, token_vendedor: str, cliente_id: str, cartao_id: str) -> None:
    _validar_sandbox()
    if not all(re.fullmatch(r'[A-Za-z0-9_-]{1,128}', valor) for valor in (cliente_id, cartao_id)):
        raise HTTPException(422, 'Dados de cartão de teste inválidos.')
    await _verificar_vendedor_teste(token_vendedor)
    async with httpx.AsyncClient(timeout=20) as cliente:
        resposta = await cliente.delete(
            f'{MERCADO_PAGO_API_BASE_URL}/v1/customers/{cliente_id}/cards/{cartao_id}',
            headers={'Authorization': f'Bearer {token_vendedor}'},
        )
    if resposta.is_error:
        registrar_erro_mercado_pago('teste_excluir_cartao', resposta)
        raise HTTPException(502, 'Não foi possível remover o cartão de teste.')
