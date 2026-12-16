import hashlib
import hmac
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.routers import mercado_pago_webhook as webhook


def _request(query, manifest, secret, request_id=None):
    signature = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    headers = [(b'x-signature', f'ts=123,v1={signature}'.encode())]
    if request_id is not None:
        headers.append((b'x-request-id', request_id.encode()))
    return Request({'type': 'http', 'method': 'POST', 'path': '/mercado-pago/webhook',
                    'query_string': query.encode(), 'headers': headers})


def test_assinatura_usa_data_id_da_url(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'segredo')
    request = _request('data.id=123', 'id:123;request-id:abc;ts:123;', 'segredo', 'abc')
    assert webhook._assinatura_valida(request, '123')


def test_assinatura_sem_request_id_omite_campo(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'segredo')
    request = _request('data.id=123', 'id:123;ts:123;', 'segredo')
    assert webhook._assinatura_valida(request, '123')


def test_assinatura_rejeita_segredo_incorreto(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'outro')
    request = _request('data.id=123', 'id:123;request-id:abc;ts:123;', 'segredo', 'abc')
    assert not webhook._assinatura_valida(request, '123')


def test_assinatura_aceita_chaves_distintas_e_rejeita_outras(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'aplicacao-existente')
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET_APPLE_PAY_DEV', 'aplicacao-apple')
    manifest = 'id:123;request-id:abc;ts:123;'
    for chave in ('aplicacao-existente', 'aplicacao-apple'):
        assert webhook._assinatura_valida(_request('data.id=123', manifest, chave, 'abc'), '123')
    assert not webhook._assinatura_valida(_request('data.id=123', manifest, 'outra', 'abc'), '123')


@pytest.mark.parametrize('mascara', ['•' * 64, '*' * 64, '●' * 64])
def test_mascara_nao_e_segredo_nem_desliga_validacao(monkeypatch, mascara):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', '')
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET_APPLE_PAY_DEV', mascara)
    manifest = 'id:123;ts:123;'
    falsa = _request('data.id=123', manifest, mascara)
    assert not webhook._assinatura_valida(falsa, '123')
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'chave-correta')
    assert not webhook._assinatura_valida(falsa, '123')
    assert webhook._assinatura_valida(_request('data.id=123', manifest, 'chave-correta'), '123')


def test_assinatura_malformada_nao_causa_erro_interno(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'segredo')
    request = Request({'type': 'http', 'query_string': b'data.id=123',
                       'headers': [(b'x-signature', b'ts=123,v1=\xff')]})
    assert not webhook._assinatura_valida(request, '123')


def test_rota_rejeita_id_do_corpo_diferente_do_assinado(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'segredo')
    request = _request('data.id=123&type=payment', 'id:123;request-id:abc;ts:123;', 'segredo', 'abc')
    payload = json.dumps({'type': 'payment', 'user_id': '1', 'data': {'id': '456'}}).encode()

    async def receive():
        return {'type': 'http.request', 'body': payload, 'more_body': False}

    request._receive = receive
    with pytest.raises(HTTPException) as error:
        asyncio.run(webhook.receber_webhook_mercado_pago(request))
    assert error.value.status_code == 400


def test_assinatura_invalida_registra_apenas_diagnostico(monkeypatch, caplog):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'outro')
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_CLIENT_ID', 'app-correta')
    request = _request('data.id=123&type=payment', 'id:123;request-id:abc;ts:123;', 'segredo', 'abc')
    payload = json.dumps({'type': 'payment', 'user_id': '1', 'data': {'id': '123'},
                          'application_id': 'app-correta', 'live_mode': True}).encode()

    async def receive():
        return {'type': 'http.request', 'body': payload, 'more_body': False}

    request._receive = receive
    with pytest.raises(HTTPException) as error:
        asyncio.run(webhook.receber_webhook_mercado_pago(request))
    assert error.value.status_code == 401
    assert 'modo=producao, aplicacao=corresponde' in caplog.text
    assert 'segredo' not in caplog.text
    assert 'abc' not in caplog.text


def test_webhook_conta_do_titular_consulta_pagamento_pelo_historico(monkeypatch):
    monkeypatch.setattr(webhook, 'MERCADO_PAGO_WEBHOOK_SECRET', 'segredo')
    config = SimpleNamespace(loja_id=None, lojamercadopago_id=4)
    checkout = SimpleNamespace(status='PENDING', venda_id=None, payment_id=None,
                               external_reference='ref')
    db = MagicMock()
    consultas = [MagicMock(), MagicMock(), MagicMock()]
    db.query.side_effect = consultas
    consultas[0].filter.return_value.all.return_value = [config]
    consultas[1].filter.return_value.first.return_value = (1,)
    consultas[2].filter.return_value.with_for_update.return_value.first.return_value = checkout
    monkeypatch.setattr(webhook, 'SessionLocal', lambda: db)
    token = AsyncMock(return_value=('token', config))
    busca = AsyncMock(return_value={'external_reference': 'ref', 'status': 'rejected'})
    monkeypatch.setattr(webhook, 'obter_token_loja', token)
    monkeypatch.setattr(webhook, 'buscar_pagamento_por_id', busca)
    monkeypatch.setattr(webhook, 'cancelar_uso_pendente', lambda *args: None)
    monkeypatch.setattr(webhook, 'liberar_reserva', lambda *args, **kwargs: None)
    request = _request('data.id=123&type=payment', 'id:123;request-id:abc;ts:123;', 'segredo', 'abc')
    payload = json.dumps({'type': 'payment', 'user_id': '1', 'data': {'id': '123'}}).encode()

    async def receive():
        return {'type': 'http.request', 'body': payload, 'more_body': False}

    request._receive = receive
    result = asyncio.run(webhook.receber_webhook_mercado_pago(request))
    assert result == {'ok': True, 'status': 'REJECTED'}
    token.assert_awaited_once_with(db, 1, 4)
    busca.assert_awaited_once_with(access_token='token', payment_id='123')
    assert checkout.payment_id == '123'
    db.commit.assert_called_once()
