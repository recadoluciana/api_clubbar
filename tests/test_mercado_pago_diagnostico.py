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
def test_operacoes_registram_recusa_de_autorizacao(monkeypatch, caplog, operacao):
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
    assert erro.value.status_code == (409 if operacao == 'cartao' else 502)
    assert 'PA_UNAUTHORIZED_RESULT_FROM_POLICIES' in caplog.text
    assert 'segredo' not in caplog.text and 'pessoa@exemplo.com' not in caplog.text


def test_pagamento_nao_encontrado_preserva_comportamento(monkeypatch, caplog):
    _mock_http(monkeypatch, httpx.Response(404))
    assert asyncio.run(service.buscar_pagamento_por_id(access_token='segredo', payment_id='123')) is None
    assert not caplog.records


@pytest.mark.parametrize('dispositivo, salvo, status, detalhe', [
    ('DISPOSITIVO_SIGILOSO_123', True, 'rejected', 'cc_rejected_high_risk'),
    (None, True, 'approved', 'accredited'),
    ('   ', False, 'in_process', 'pending_contingency'),
    ('DISPOSITIVO_SIGILOSO_123', False, 'rejected', 'DISPOSITIVO_SIGILOSO_123'),
])
def test_diagnostico_corresponde_ao_cabecalho_real_sem_expor_dados(
    monkeypatch, caplog, dispositivo, salvo, status, detalhe,
):
    requisicoes = []

    def responder(request):
        requisicoes.append(request)
        return httpx.Response(201, json={
            'id': 123, 'status': status, 'status_detail': detalhe,
            'card': {'last_four_digits': '4321'}, 'payer': {'email': 'privado@example.org'},
        })

    cliente = httpx.AsyncClient(transport=httpx.MockTransport(responder))
    monkeypatch.setattr(service.httpx, 'AsyncClient', lambda **kwargs: cliente)
    with caplog.at_level(logging.INFO):
        retorno = asyncio.run(service.criar_pagamento_cartao(
            access_token='credencial-privada', external_reference='referencia-privada',
            titulo='PRODUTOS', valor=Decimal('6'), valor_taxa_clubbar=Decimal('0.12'),
            card_token='token-privado', payment_method_id='visa', device_id=dispositivo,
            chave_idempotencia='chave-privada', payer_document='12345678909',
            customer_id_teste='cliente-privado' if salvo else None, loja_id=7, checkout_id=42,
        ))
    assert retorno['status'] == status and retorno['status_detail'] == detalhe
    assert len(requisicoes) == 1
    cabecalho = requisicoes[0].headers.get('X-meli-session-id')
    assert cabecalho == ((dispositivo or '').strip() or None)
    linhas = [m for m in caplog.messages if 'MP_CARTAO' in m]
    assert len(linhas) == 1
    assert 'loja_id=7 checkout_id=42' in linhas[0]
    assert 'cartao_salvo=' + ('sim' if salvo else 'nao') in linhas[0]
    assert 'cabecalho_dispositivo=' + ('presente' if cabecalho else 'ausente') in linhas[0]
    assert f'http=201 status={status}' in linhas[0]
    assert 'status_detail=' + (detalhe if detalhe != dispositivo else 'indisponivel') in linhas[0]
    for sigilo in ('DISPOSITIVO_SIGILOSO', 'privado', 'privada', '12345678909', '4321'):
        assert sigilo not in caplog.text


@pytest.mark.parametrize('falha', ['timeout', 'http', 'json'])
def test_diagnostico_de_falha_sem_identificador_ou_corpo_da_resposta(monkeypatch, caplog, falha):
    segredo = 'DISPOSITIVO_SIGILOSO_123'

    def responder(request):
        if falha == 'timeout':
            raise httpx.ReadTimeout(segredo)
        if falha == 'json':
            return httpx.Response(200, text=segredo)
        return httpx.Response(400, json={'message': segredo, 'cause': [{'code': segredo}]},
                              headers={'x-request-id': segredo})

    cliente = httpx.AsyncClient(transport=httpx.MockTransport(responder))
    monkeypatch.setattr(service.httpx, 'AsyncClient', lambda **kwargs: cliente)
    with caplog.at_level(logging.INFO), pytest.raises(HTTPException) as erro:
        asyncio.run(service.criar_pagamento_cartao(
            access_token='token', external_reference='ref', titulo='PRODUTOS',
            valor=Decimal('6'), valor_taxa_clubbar=Decimal('0.12'),
            card_token='cartao', payment_method_id='visa', device_id=segredo,
            chave_idempotencia='chave', customer_id_teste='cliente', loja_id=7, checkout_id=42,
        ))
    assert erro.value.status_code == (422 if falha == 'http' else 502)
    assert segredo not in caplog.text
    assert caplog.text.count('MP_CARTAO') == 1
    assert 'cabecalho_dispositivo=presente' in caplog.text
    assert {'timeout': 'status=sem_resposta', 'http': 'http=400 status=erro_http',
            'json': 'http=200 status=sem_status'}[falha] in caplog.text


def test_diagnostico_codigo_oito_registra_so_nomes_conhecidos(caplog):
    resposta = httpx.Response(400, json={
        "error": "bad_request",
        "message": (
            "The name of the following parameters is wrong: "
            "[additional_info.payer.address.city, additional_info.payer.address.federal_unit, "
            "additional_info.payer.address.nome_invalido, cliente@example.com, cartao-ficticio]"
        ),
        "cause": [{"code": 8, "description": "Rua fictícia 345"}],
    })

    registrar_erro_mercado_pago("criar_pagamento_cartao", resposta)

    assert "campos_invalidos=['additional_info.payer.address.city', 'additional_info.payer.address.federal_unit']" in caplog.text
    for privado in ("nome_invalido", "cliente@example.com", "cartao-ficticio", "Rua fictícia 345"):
        assert privado not in caplog.text
