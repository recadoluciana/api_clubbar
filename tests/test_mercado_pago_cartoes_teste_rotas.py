import asyncio
from unittest.mock import AsyncMock
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.routers import mercado_pago_cartoes_teste as rotas


def preparar(monkeypatch):
    monkeypatch.setattr(rotas.cartoes, 'APP_ENV', 'development')
    monkeypatch.setattr(rotas.cartoes, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', True)
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_ENABLED', 'true')
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_LOJA_ID', '7')
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_CLIENTE_ID', '42')
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_PAYER_EMAIL', 'test_payer_123@testuser.com')
    monkeypatch.setattr(rotas, 'obter_token_loja', AsyncMock(return_value=('seller-token', SimpleNamespace(public_key='seller-key'))))
    monkeypatch.setattr(rotas.cartoes, '_verificar_vendedor_teste', AsyncMock())


def test_cliente_ou_loja_diferente_sao_bloqueados(monkeypatch):
    preparar(monkeypatch)
    for loja, usuario in [(8, {'role': 'cliente', 'sub': '42'}), (7, {'role': 'cliente', 'sub': '43'}), (7, {'role': 'admin', 'sub': '42'})]:
        with pytest.raises(HTTPException) as erro:
            asyncio.run(rotas._contexto(loja, usuario, None))
        assert erro.value.status_code == 403
    rotas.obter_token_loja.assert_not_called()


def test_listagem_resolve_comprador_pelo_email_configurado(monkeypatch):
    preparar(monkeypatch)
    monkeypatch.setattr(rotas.cartoes, 'buscar_cliente_teste', AsyncMock(return_value='customer-1'))
    monkeypatch.setattr(rotas.cartoes, 'listar_cartoes_teste', AsyncMock(return_value=[{'id': 'card-1', 'final': '1234', 'bandeira': 'visa'}]))
    result = asyncio.run(rotas.listar(7, {'role': 'cliente', 'sub': '42'}, None))
    assert result['cards'][0]['final'] == '1234'
    assert result['public_key'] == 'seller-key'
    rotas.cartoes.buscar_cliente_teste.assert_awaited_once_with(token_vendedor='seller-token', email='test_payer_123@testuser.com')


def test_ambiente_producao_bloqueado_antes_de_obter_token(monkeypatch):
    preparar(monkeypatch)
    monkeypatch.setattr(rotas.cartoes, 'APP_ENV', 'production')
    with pytest.raises(HTTPException):
        asyncio.run(rotas.listar(7, {'role': 'cliente', 'sub': '42'}, None))
    rotas.obter_token_loja.assert_not_called()


def test_conta_real_exige_habilitacao_explicita_em_desenvolvimento(monkeypatch):
    preparar(monkeypatch)
    monkeypatch.setattr(rotas.cartoes, 'MERCADO_PAGO_OAUTH_TEST_TOKEN', False)
    monkeypatch.delenv('MERCADO_PAGO_CARTOES_TESTE_REAL_ENABLED', raising=False)
    with pytest.raises(HTTPException):
        asyncio.run(rotas._contexto(7, {'role': 'cliente', 'sub': '42'}, None))
    rotas.obter_token_loja.assert_not_called()
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_REAL_ENABLED', 'true')
    monkeypatch.setenv('MERCADO_PAGO_CARTOES_TESTE_PAYER_EMAIL', 'comprador@example.com')
    token, email = asyncio.run(rotas._contexto(7, {'role': 'cliente', 'sub': '42'}, None))
    assert (token, email) == ('seller-token', 'comprador@example.com')
