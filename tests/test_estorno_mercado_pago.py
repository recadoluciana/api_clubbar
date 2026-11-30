import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException

from app.services import mercado_pago_service as service


def _cliente(monkeypatch, resposta):
    cliente = MagicMock()
    cliente.__aenter__ = AsyncMock(return_value=cliente)
    cliente.__aexit__ = AsyncMock(return_value=False)
    cliente.post = AsyncMock(return_value=resposta)
    monkeypatch.setattr(service.httpx, 'AsyncClient', lambda **kwargs: cliente)
    return cliente


def test_estorno_integral_sem_corpo_e_com_chave_idempotente(monkeypatch):
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': 42, 'payment_id': 123, 'amount': 2.34, 'status': 'approved'}))
    resultado = asyncio.run(service.estornar_pagamento_mercado_pago(access_token='segredo', payment_id='123', venda_id=7))
    assert resultado['id'] == 42
    chamada = cliente.post.call_args
    assert chamada.args[0].endswith('/v1/payments/123/refunds')
    assert 'json' not in chamada.kwargs and 'content' not in chamada.kwargs
    assert chamada.kwargs['headers']['X-Idempotency-Key']


def test_estorno_parcial_usa_valor_e_chave_estavel_por_item(monkeypatch):
    from decimal import Decimal
    cliente = _cliente(monkeypatch, httpx.Response(201, json={'id': 42, 'payment_id': 123, 'amount': 2.34, 'status': 'approved'}))
    for item in (8, 8, 9):
        asyncio.run(service.estornar_pagamento_mercado_pago(
            access_token='segredo', payment_id='123', venda_id=7,
            valor=Decimal('2.34'), itvenda_id=item,
        ))
    chamadas = cliente.post.call_args_list
    assert all(chamada.kwargs['json'] == {'amount': 2.34} for chamada in chamadas)
    chaves = [chamada.kwargs['headers']['X-Idempotency-Key'] for chamada in chamadas]
    assert chaves[0] == chaves[1]
    assert chaves[0] != chaves[2]


def test_consulta_reembolso_especifico(monkeypatch):
    cliente = _cliente(monkeypatch, httpx.Response(200))
    cliente.get = AsyncMock(return_value=httpx.Response(200, json={
        'id': 42, 'payment_id': 123, 'status': 'approved', 'amount': 2.34,
    }))
    resultado = asyncio.run(service.consultar_reembolso_mercado_pago(
        access_token='segredo', payment_id='123', refund_id='42',
    ))
    assert resultado['id'] == 42
    assert cliente.get.call_args.args[0].endswith('/v1/payments/123/refunds/42')


def test_consulta_reembolso_recusa_identificador_invalido(monkeypatch):
    with pytest.raises(HTTPException):
        asyncio.run(service.consultar_reembolso_mercado_pago(
            access_token='segredo', payment_id='../123', refund_id='42',
        ))


def test_pix_em_processamento_preserva_identificador_para_consulta(monkeypatch):
    from decimal import Decimal
    cliente = _cliente(monkeypatch, httpx.Response(201, json={
        'id': 42, 'payment_id': 123, 'amount': 2.34, 'status': 'in_process',
    }))
    resultado = asyncio.run(service.estornar_pagamento_mercado_pago(
        access_token='segredo', payment_id='123', venda_id=7,
        valor=Decimal('2.34'), itvenda_id=8,
    ))
    assert resultado['status'] == 'in_process'
    assert cliente.post.call_args.kwargs['headers']['X-Render-In-Process-Refunds'] == 'true'


def test_recusa_registra_diagnostico_sem_credencial(monkeypatch, caplog):
    resposta = httpx.Response(400, json={'error': 'bad_request', 'message': 'insufficient funds', 'cause': [{'code': 123}]}, headers={'x-request-id': 'req-123'})
    _cliente(monkeypatch, resposta)
    with pytest.raises(HTTPException) as erro:
        asyncio.run(service.estornar_pagamento_mercado_pago(access_token='segredo', payment_id='123', venda_id=7))
    assert erro.value.status_code == 409
    assert 'insufficient funds' in caplog.text
    assert 'req-123' in caplog.text
    assert 'segredo' not in caplog.text


def test_recusa_saldo_exibe_motivo_e_registra_descricao(monkeypatch, caplog):
    resposta = httpx.Response(400, json={'message': "Collector hasn't enough available money", 'cause': [{'code': 2031, 'description': "Collector hasn't enough available money"}]})
    _cliente(monkeypatch, resposta)
    with pytest.raises(HTTPException) as erro:
        asyncio.run(service.estornar_pagamento_mercado_pago(access_token='segredo', payment_id='123', venda_id=7))
    assert 'saldo insuficiente' in erro.value.detail
    assert "Collector hasn't enough available money" in caplog.text
