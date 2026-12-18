import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from app.models.cliente import Cliente

from app.routers import pagamentos
from app.schemas.pagamentos import PagarNovoIn
from app.services import mercado_pago_service


@pytest.mark.parametrize('identificador_cofre', [None, 'cliente-no-cofre'])
def test_pagador_do_cartao_pode_ser_diferente_do_perfil(identificador_cofre):
    cliente = Cliente(
        emailcliente='conta@example.com', nrcpfcliente='12345678909',
        nmcliente='Cliente Clubbar', nrtelcliente='11912345678',
    )
    provider = AsyncMock()
    provider.__aenter__.return_value = provider
    provider.post.return_value = httpx.Response(201, json={'id': 42})
    with patch.object(mercado_pago_service.httpx, 'AsyncClient', return_value=provider):
        asyncio.run(mercado_pago_service.criar_pagamento_cartao(
            access_token='token-loja', external_reference='teste', titulo='PRODUTOS',
            valor=Decimal('10'), valor_taxa_clubbar=Decimal('0.20'),
            card_token='token-cartao', payment_method_id='master',
            chave_idempotencia='idempotencia', comprador=cliente,
            payer_email='titular@example.com', payer_document='98765432100',
            customer_id_teste=identificador_cofre,
        ))
    payload = provider.post.call_args.kwargs['json']
    assert payload['payer']['email'] == 'titular@example.com'
    assert payload['payer']['identification'] == {'type': 'CPF', 'number': '98765432100'}
    assert payload['payer'].get('id') == identificador_cofre
    assert 'first_name' not in payload['payer']
    assert 'payer' not in payload.get('additional_info', {})
    assert payload['application_fee'] == 0.20
    assert cliente.emailcliente == 'conta@example.com'
    assert cliente.nrcpfcliente == '12345678909'


def test_cartao_salvo_mantem_comissao_e_credencial_da_loja():
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = httpx.Response(201, json={'id': 42})
    with patch.object(mercado_pago_service.httpx, 'AsyncClient', return_value=client):
        asyncio.run(mercado_pago_service.criar_pagamento_cartao(
            access_token='token-loja', external_reference='teste', titulo='PRODUTOS',
            valor=Decimal('10'), valor_taxa_clubbar=Decimal('1'),
            card_token='token-cartao', payment_method_id='master',
            payer_email='teste@example.test', chave_idempotencia='idempotencia',
            customer_id_teste='cliente-mp',
        ))
    chamada = client.post.call_args.kwargs
    assert chamada['headers']['Authorization'] == 'Bearer token-loja'
    assert chamada['json']['application_fee'] == 1
    assert chamada['json']['payer']['id'] == 'cliente-mp'
    assert chamada['json']['payer']['type'] == 'customer'


def test_pedido_teste_em_producao_nao_chega_ao_carrinho(monkeypatch):
    monkeypatch.setattr(pagamentos.mercado_pago_cartoes_teste.cartoes, 'APP_ENV', 'production')
    payload = PagarNovoIn(cliente_id=42, loja_id=7, organizacao_id=1,
                          dsmetodopag='CREDIT_CARD', card_token='x',
                          payment_method_id='master', usar_cartao_salvo_teste=True)
    with pytest.raises(HTTPException) as erro:
        asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, None, {'role': 'cliente', 'sub': '42'}))
    assert erro.value.status_code == 403


def test_cartao_global_nao_pode_ser_combinado_com_cartao_de_loja():
    payload = PagarNovoIn(cliente_id=42, loja_id=7, organizacao_id=1,
                          dsmetodopag='CREDIT_CARD', card_token='x',
                          payment_method_id='master', usar_cartao_salvo=True,
                          usar_cartao_global=True)
    with pytest.raises(HTTPException) as erro:
        asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, None, {'role': 'cliente', 'sub': '42'}))
    assert erro.value.status_code == 422


def test_cartao_global_nao_pode_ser_usado_com_pix():
    payload = PagarNovoIn(cliente_id=42, loja_id=7, organizacao_id=1,
                          dsmetodopag='PIX', usar_cartao_global=True)
    with pytest.raises(HTTPException) as erro:
        asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, None, {'role': 'cliente', 'sub': '42'}))
    assert erro.value.status_code == 422
