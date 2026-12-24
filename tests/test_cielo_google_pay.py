import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.routers import cielo_google_pay as router
from app.services import cielo_google_pay as cielo, venda_gateway_service


@pytest.fixture
def configuracao(monkeypatch):
    merchant, seller = str(uuid4()), str(uuid4())
    monkeypatch.setattr(cielo, 'APP_ENV', 'development')
    monkeypatch.setenv('RAILWAY_ENVIRONMENT_NAME', 'desenvolvimento')
    monkeypatch.setenv('CIELO_GOOGLE_PAY_SANDBOX', '1')
    monkeypatch.setenv('CIELO_SANDBOX_MERCHANT_ID', merchant)
    monkeypatch.setenv('CIELO_SANDBOX_MERCHANT_KEY', 'chave-ficticia')
    monkeypatch.setenv('CIELO_SANDBOX_SELLERS', json.dumps({'8': seller}))
    monkeypatch.setenv('CIELO_SANDBOX_CLIENTES', '12')
    return cielo.configuracao()


def test_credenciais_sandbox_nao_habilitam_producao(configuracao, monkeypatch):
    assert configuracao is not None
    monkeypatch.setattr(cielo, 'APP_ENV', 'production')
    assert cielo.configuracao() is None
    monkeypatch.setattr(cielo, 'APP_ENV', 'development')
    monkeypatch.setenv('RAILWAY_ENVIRONMENT_NAME', 'production')
    assert cielo.configuracao() is None


def test_monta_google_pay_com_split_para_a_loja(configuracao):
    token = cielo.TokenCarteira.ler('{"signedMessage":"mensagem-de-teste","signature":"assinatura-de-teste"}')
    pedido = cielo.montar_transacao(pedido='ABC', valor=600, seller=configuracao.lojas[8],
                                  percentual=Decimal('2.00'), token=token)
    assert pedido['Payment'] == {
        'Type': 'CreditCard', 'Provider': 'Cielo30', 'Amount': 600, 'Installments': 1,
        'Currency': 'BRL', 'Capture': True, 'DoSplit': True,
        'Wallet': {'Type': 'AndroidPay', 'WalletKey': 'mensagem-de-teste',
                   'AdditionalData': {'Signature': 'assinatura-de-teste'}},
        'SplitPayments': [{'SubordinateMerchantId': configuracao.lojas[8], 'Amount': 600,
                           'Fares': {'Mdr': 2.0, 'Fee': 0}}],
    }
    assert 'apisandbox.braspag.com.br' in cielo.TRANSACOES
    assert 'apiquerysandbox.braspag.com.br' in cielo.CONSULTAS


@pytest.fixture
def confirmacao(configuracao, monkeypatch):
    checkout = SimpleNamespace(pedido=uuid4().hex, carrinho_id=9, loja_id=8, cliente_id=12,
                               venda_id=None, merchant_id=configuracao.merchant_id,
                               seller_id=configuracao.lojas[8], payment_id=None,
                               percentual=Decimal('2.00'), valor_centavos=600, status='PENDENTE')
    resultado = {'MerchantOrderId': checkout.pedido, 'Payment': {
        'Status': 2, 'PaymentId': str(uuid4()), 'Amount': 600,
        'SplitPayments': [{
            'Amount': 600, 'SubordinateMerchantId': checkout.seller_id, 'Fares': {'Mdr': 2, 'Fee': 0},
            'Splits': [{'MerchantId': checkout.seller_id, 'Amount': 588},
                       {'MerchantId': checkout.merchant_id, 'Amount': 12}],
        }],
    }}
    consultar = AsyncMock(return_value=resultado)
    gerar_ficha = AsyncMock(return_value={'venda_id': 42})
    monkeypatch.setattr(cielo, 'consultar', consultar)
    monkeypatch.setattr(venda_gateway_service, 'criar_venda_paga_por_carrinho_gateway', gerar_ficha)
    db = Mock()
    return checkout, resultado, db, gerar_ficha


def test_venda_so_e_criada_uma_vez(configuracao, confirmacao):
    checkout, _, db, gerar_ficha = confirmacao
    resultado = asyncio.run(router._confirmar(db, configuracao, checkout))
    assert resultado == {'pedido': checkout.pedido, 'status': 'PAGO', 'venda_id': 42, 'split_confirmado': True}
    assert asyncio.run(router._confirmar(db, configuracao, checkout)) == resultado
    gerar_ficha.assert_awaited_once()
    assert gerar_ficha.call_args.kwargs['gateway'] == 'CIELO_SANDBOX'


@pytest.mark.parametrize('alteracao', ['sem_split', 'outro_seller', 'valor_divergente', 'sem_repasses'])
def test_split_divergente_ou_ausente_nao_libera_ficha(configuracao, confirmacao, alteracao):
    checkout, resultado, db, gerar_ficha = confirmacao
    pagamento = resultado['Payment']
    if alteracao == 'sem_split':
        pagamento.pop('SplitPayments')
    elif alteracao == 'outro_seller':
        pagamento['SplitPayments'][0]['SubordinateMerchantId'] = str(uuid4())
    elif alteracao == 'sem_repasses':
        pagamento['SplitPayments'][0].pop('Splits')
    else:
        pagamento['Amount'] = 599
    with pytest.raises(HTTPException, match='409'):
        asyncio.run(router._confirmar(db, configuracao, checkout))
    gerar_ficha.assert_not_awaited()
    assert checkout.status == 'PENDENTE'


@pytest.mark.parametrize('status_cielo,status_clubbar', [(1, 'PENDENTE'), (3, 'RECUSADO'), (12, 'PENDENTE')])
def test_so_pagamento_capturado_emite_ficha(configuracao, confirmacao, status_cielo, status_clubbar):
    checkout, resultado, db, gerar_ficha = confirmacao
    resultado['Payment']['Status'] = status_cielo
    resposta = asyncio.run(router._confirmar(db, configuracao, checkout))
    assert resposta['status'] == status_clubbar
    assert resposta['venda_id'] is None
    gerar_ficha.assert_not_awaited()
