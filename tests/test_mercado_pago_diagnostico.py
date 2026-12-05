import asyncio
import logging
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.services import mercado_pago_service as service
from app.services import mercado_pago_oauth_service as oauth
from app.services.mercado_pago_diagnostico import registrar_erro_mercado_pago


def _mock_http(monkeypatch, response):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.post = AsyncMock(return_value=response)
    client.get = AsyncMock(return_value=response)
    client.put = AsyncMock(return_value=response)
    monkeypatch.setattr(service.httpx, 'AsyncClient', lambda **kwargs: client)


@pytest.mark.parametrize('campo', ['error', 'code', 'message'])
def test_log_identifica_erro_de_autorizacao_sem_expor_dados(caplog, campo):
    response = httpx.Response(403, json={campo: 'PA_UNAUTHORIZED_RESULT_FROM_POLICIES',
        'payer': {'email': 'pessoa@exemplo.com'}, 'token': 'APP_USR-segredo',
        'cause': [{'code': 2059, 'description': 'CPF 12345678900'}]},
        headers={'x-request-id': 'req-123'})
    with caplog.at_level(logging.WARNING):
        registrar_erro_mercado_pago('teste', response)
    assert 'PA_UNAUTHORIZED_RESULT_FROM_POLICIES' in caplog.text
    assert '2059' in caplog.text and 'req-123' in caplog.text
    assert 'pessoa@exemplo.com' not in caplog.text
    assert 'APP_USR-segredo' not in caplog.text and '12345678900' not in caplog.text


def test_resposta_invalida_nao_impede_diagnostico(caplog):
    registrar_erro_mercado_pago('teste', httpx.Response(503, text='dados secretos'))
    assert 'http=503' in caplog.text
    assert 'dados secretos' not in caplog.text


@pytest.mark.parametrize('operacao', ['cartao', 'busca', 'cancelamento', 'oauth'])
def test_operacoes_registram_autorizacao_sem_mudar_resposta(monkeypatch, caplog, operacao):
    response = httpx.Response(403, json={'error': 'PA_UNAUTHORIZED_RESULT_FROM_POLICIES',
        'message': 'pessoa@exemplo.com', 'access_token': 'segredo'})
    _mock_http(monkeypatch, response)
    monkeypatch.setattr(oauth, 'validar_configuracao_marketplace', lambda: None)
    chamadas = {
        'cartao': lambda: service.criar_pagamento_cartao(access_token='segredo', external_reference='ref',
            titulo='produto', valor=Decimal('5'), valor_taxa_clubbar=Decimal('0'), card_token='segredo',
            payment_method_id='visa', chave_idempotencia='chave'),
        'busca': lambda: service.buscar_pagamento_por_id(access_token='segredo', payment_id='123'),
        'cancelamento': lambda: service.cancelar_pagamento_por_id(access_token='segredo', payment_id='123'),
        'oauth': lambda: oauth.renovar_tokens(refresh_token='segredo'),
    }
    with pytest.raises(HTTPException) as erro:
        asyncio.run(chamadas[operacao]())
    assert erro.value.status_code == (422 if operacao == 'cartao' else 502)
    assert 'PA_UNAUTHORIZED_RESULT_FROM_POLICIES' in caplog.text
    assert 'segredo' not in caplog.text and 'pessoa@exemplo.com' not in caplog.text


def test_pagamento_nao_encontrado_preserva_comportamento(monkeypatch, caplog):
    _mock_http(monkeypatch, httpx.Response(404))
    assert asyncio.run(service.buscar_pagamento_por_id(access_token='segredo', payment_id='123')) is None
    assert not caplog.records
