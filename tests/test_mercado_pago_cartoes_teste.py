import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.services import mercado_pago_cartoes_teste as service
from app.services import mercado_pago_service as pagamentos


def _cliente(monkeypatch, resposta):
    cliente = MagicMock()
    cliente.__aenter__ = AsyncMock(return_value=cliente)
    cliente.__aexit__ = AsyncMock(return_value=False)
    cliente.post = AsyncMock(return_value=resposta)
    monkeypatch.setattr(service.httpx, 'AsyncClient', lambda **kwargs: cliente)
    return cliente


@pytest.mark.parametrize('ambiente,oauth,habilitado', [
    ('production', True, 'true'), ('staging', True, 'true'), ('', True, 'true'),
    ('development', False, 'true'),
    ('development', True, 'false'),
])
def test_bloqueia_ambiente_nao_autorizado(monkeypatch, ambiente, oauth, habilitado):
    monkeypatch.setattr(service, 'APP_ENV', ambiente)
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', oauth)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', habilitado)
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': '1'}))
    with pytest.raises(HTTPException):
        asyncio.run(service.salvar_cartao_teste(token_vendedor='token', cliente_id='1', card_token='token'))
    cliente.post.assert_not_called()


def test_cartao_e_criado_no_contexto_do_vendedor_e_retorna_apenas_metadados(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setattr(service, '_verificar_vendedor_teste', AsyncMock())
    cliente = _cliente(monkeypatch, httpx.Response(201, json={
        'id': 'cartao-1', 'last_four_digits': '1234', 'payment_method': {'id': 'visa'},
        'card_number': 'dados-nao-devem-sair',
    }))
    cartao = asyncio.run(service.salvar_cartao_teste(
        token_vendedor='token-vendedor', cliente_id='cliente-1', card_token='token-unico'))
    assert cartao == {'id': 'cartao-1', 'final': '1234', 'bandeira': 'visa'}
    assert cliente.post.call_args.kwargs['headers']['Authorization'] == 'Bearer token-vendedor'
    assert cliente.post.call_args.kwargs['json'] == {'token': 'token-unico'}


def test_recusa_email_real(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': '1'}))
    with pytest.raises(HTTPException):
        asyncio.run(service.criar_cliente_teste(token_vendedor='token', email='pessoa@exemplo.com'))
    cliente.post.assert_not_called()


def test_lista_somente_metadados_no_contexto_da_loja(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setattr(service, '_verificar_vendedor_teste', AsyncMock())
    cliente = _cliente(monkeypatch, httpx.Response(200))
    cliente.get = AsyncMock(return_value=httpx.Response(200, json=[
        {'id': 'c1', 'last_four_digits': '1234', 'payment_method': {'id': 'visa'},
         'card_number': 'nao-retornar', 'security_code': 'nao-retornar'},
    ]))
    resultado = asyncio.run(service.listar_cartoes_teste(token_vendedor='vendedor', cliente_id='comprador'))
    assert resultado == [{'id': 'c1', 'final': '1234', 'bandeira': 'visa'}]
    assert cliente.get.call_args.kwargs['headers']['Authorization'] == 'Bearer vendedor'


def test_pagamento_de_teste_preserva_conta_do_vendedor_e_comissao(monkeypatch):
    """Simula o token do cartão salvo; não comprova aceitação pelo Mercado Pago."""
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': 42}))
    asyncio.run(pagamentos.criar_pagamento_cartao(
        access_token='token-vendedor-teste', external_reference='teste', titulo='produto',
        valor=Decimal('10'), valor_taxa_clubbar=Decimal('1'), card_token='novo-token-simulado',
        payment_method_id='visa', payer_email='test_user_1@testuser.com', chave_idempotencia='unica',
    ))
    chamada = cliente.post.call_args
    assert chamada.kwargs['headers']['Authorization'] == 'Bearer token-vendedor-teste'
    assert chamada.kwargs['json']['application_fee'] == 1
    assert chamada.kwargs['json']['token'] == 'novo-token-simulado'


def test_credencial_de_outro_vendedor_nao_pode_salvar(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_SELLER_ID', '123')
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': 'card'}))
    cliente.get = AsyncMock(return_value=httpx.Response(200, json={'id': 456}))
    with pytest.raises(HTTPException):
        asyncio.run(service.salvar_cartao_teste(token_vendedor='outro', cliente_id='123', card_token='token'))
    cliente.post.assert_not_called()


def test_mesmo_id_sem_marcacao_de_conta_teste_e_bloqueado(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_SELLER_ID', '123')
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': 'card'}))
    cliente.get = AsyncMock(return_value=httpx.Response(200, json={'id': 123, 'tags': []}))
    with pytest.raises(HTTPException):
        asyncio.run(service.salvar_cartao_teste(token_vendedor='real', cliente_id='123', card_token='token'))
    cliente.post.assert_not_called()


def test_busca_cliente_por_email_de_teste_no_vendedor(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setattr(service, '_verificar_vendedor_teste', AsyncMock())
    cliente = _cliente(monkeypatch, httpx.Response(200))
    cliente.get = AsyncMock(return_value=httpx.Response(200, json={'results': [
        {'id': 'cliente-1', 'email': 'test_user_1@testuser.com'},
    ]}))
    resultado = asyncio.run(service.buscar_cliente_teste(
        token_vendedor='vendedor', email='test_user_1@testuser.com'))
    assert resultado == 'cliente-1'
    assert cliente.get.call_args.kwargs['headers']['Authorization'] == 'Bearer vendedor'


def test_excluir_cartao_so_com_ids_validos(monkeypatch):
    monkeypatch.setattr(service, 'APP_ENV', 'development')
    monkeypatch.setattr(service, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setattr(service, '_verificar_vendedor_teste', AsyncMock())
    cliente = _cliente(monkeypatch, httpx.Response(200))
    cliente.delete = AsyncMock(return_value=httpx.Response(200))
    with pytest.raises(HTTPException):
        asyncio.run(service.excluir_cartao_teste(token_vendedor='vendedor', cliente_id='../1', cartao_id='2'))
    cliente.delete.assert_not_called()
    asyncio.run(service.excluir_cartao_teste(token_vendedor='vendedor', cliente_id='1', cartao_id='2'))
    assert cliente.delete.call_args.kwargs['headers']['Authorization'] == 'Bearer vendedor'
