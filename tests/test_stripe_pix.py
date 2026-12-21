import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.models.cliente import Cliente
from app.routers import pagamentos
from app.schemas.pagamentos import PagarNovoIn
from app.services import stripe_pix


@pytest.mark.parametrize(('loja_id', 'metodo', 'config', 'gateway', 'destino'), [
    (2, 'PIX', '2', 'STRIPE', 'STRIPE'),
    (2, 'PIX', '2', 'MERCADO_PAGO', 'MERCADO_PAGO'),
    (2, 'CREDIT_CARD', '2', 'MERCADO_PAGO', 'MERCADO_PAGO'),
    (1, 'PIX', '2', 'STRIPE', None),
    (2, 'CREDIT_CARD', '2', 'STRIPE', None),
    (2, 'PIX', '', 'STRIPE', None),
])
def test_pagamento_de_produto_usa_somente_o_gateway_selecionado(
    monkeypatch, loja_id, metodo, config, gateway, destino,
):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', gateway)
    monkeypatch.setenv('STRIPE_CONNECT_PIX_LOJA_ID', config)
    iniciar_stripe = AsyncMock()
    iniciar_mp = AsyncMock()
    monkeypatch.setattr(stripe_pix, 'iniciar', iniciar_stripe)
    monkeypatch.setattr(pagamentos, '_pagar_produtos_mp', iniciar_mp)
    payload = PagarNovoIn(cliente_id=4, organizacao_id=3, loja_id=loja_id, dsmetodopag=metodo)

    pagamento = pagamentos.pagar_mercado_pago_cliente(payload, Mock(), {'role': 'cliente', 'sub': '4'})
    if destino is None:
        with pytest.raises(HTTPException) as erro:
            asyncio.run(pagamento)
        assert erro.value.status_code == 409
    else:
        asyncio.run(pagamento)

    assert iniciar_stripe.await_count == int(destino == 'STRIPE')
    assert iniciar_mp.await_count == int(destino == 'MERCADO_PAGO')


def test_reserva_fichas_antes_do_qr_e_usa_percentual_da_loja(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    monkeypatch.setenv('STRIPE_CONNECT_PIX_LOJA_ID', '2')
    cfg = SimpleNamespace(pagamentos=True, producao=False, destino_cliente='https://app.exemplo.com')
    loja = SimpleNamespace(loja_id=2, organizacao_id=3, sitloja='ATIVA', vrtaxaprod=Decimal('3.25'))
    cliente = SimpleNamespace(nmcliente='Cliente Exemplo', emailcliente='cliente@example.com', nrcpfcliente='52998224725')
    carrinho = SimpleNamespace(sitcarrinho='ABERTO', cliente_id=4, loja_id=2)
    vinculo = SimpleNamespace(conta='acct_exemplo', titularfinanceiro_id=12)
    db = Mock()
    db.get.side_effect = lambda modelo, _: cliente if modelo is Cliente else loja
    db.query.return_value.filter_by.return_value.with_for_update.return_value.one_or_none.return_value = None
    monkeypatch.setattr(stripe_pix.stripe, 'config', lambda: cfg)
    monkeypatch.setattr(stripe_pix.stripe, 'vinculo', lambda *_: vinculo)
    monkeypatch.setattr(stripe_pix.stripe, 'titular_ativo', lambda *_: True)
    monkeypatch.setattr(stripe_pix.stripe, 'garantir_sem_captura_stripe', Mock())
    monkeypatch.setattr(stripe_pix.checkout_stripe, '_carrinho_travado', lambda *_: carrinho)
    monkeypatch.setattr(stripe_pix.checkout_stripe, '_resumo', lambda *_: (7, Decimal('24.90'), 'itens', []))
    monkeypatch.setattr(stripe_pix.checkout_stripe, '_verificar_pagamentos_pendentes', Mock())
    preparar = Mock()
    monkeypatch.setattr(stripe_pix.stripe_venda, 'preparar_venda', preparar)
    intent = {}

    async def stripe_api(_cfg, metodo, caminho, **parametros):
        if caminho == '/v1/accounts/acct_exemplo':
            return {'country': 'BR', 'charges_enabled': True, 'payouts_enabled': True,
                    'type': 'standard', 'capabilities': {'pix_payments': 'active'}}
        assert parametros['conta'] == vinculo.conta
        if metodo == 'GET':
            return intent
        dados = parametros['dados']
        if caminho == '/v1/payment_intents':
            assert dados['amount'] == 2490
            assert dados['application_fee_amount'] == 81
            assert dados['allowed_payment_method_types[]'] == 'pix'
            assert dados['capture_method'] == 'automatic'
            intent.update(id='pi_exemplo', currency='brl', livemode=False, capture_method='automatic',
                          amount=2490, application_fee_amount=81, payment_method_types=['pix'],
                          metadata={'clubbar_checkout': dados['metadata[clubbar_checkout]']},
                          status='requires_payment_method')
            return intent
        assert caminho == '/v1/payment_intents/pi_exemplo/confirm'
        preparar.assert_called_once()
        assert preparar.call_args.kwargs['metodo'] == 'PIX'
        assert db.commit.call_count == 2
        assert dados['payment_method_data[type]'] == 'pix'
        expiracao = datetime.now(timezone.utc) + timedelta(minutes=25)
        return {**intent, 'status': 'requires_action', 'next_action': {
            'pix_display_qr_code': {'data': 'qr-simulado', 'expires_at': int(expiracao.timestamp())},
        }}

    monkeypatch.setattr(stripe_pix.stripe, 'api', stripe_api)
    payload = PagarNovoIn(cliente_id=4, organizacao_id=3, loja_id=2)
    resultado = asyncio.run(stripe_pix.iniciar(db, payload, {'role': 'cliente', 'sub': '4'}))

    assert resultado['status'] == 'PENDENTE'
    assert resultado['pix_copia_cola'] == 'qr-simulado'
    assert resultado['valor_total'] == 24.90
    assert stripe_pix.referencia(resultado['pagamento_id'])


def test_pix_recebido_so_libera_a_venda_uma_vez(monkeypatch):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'MERCADO_PAGO')
    checkout = SimpleNamespace(
        referencia='a' * 32, conta='acct_exemplo', status=stripe_pix.PENDENTE,
        valor=Decimal('20.00'), venda_id=7, expira_em=stripe_pix._agora() + timedelta(minutes=1),
    )
    confirmar = Mock()
    enviar = AsyncMock()
    monkeypatch.setattr(stripe_pix.stripe_venda, 'confirmar_venda', confirmar)
    monkeypatch.setattr(stripe_pix, 'run_in_threadpool', enviar)
    monkeypatch.setattr(pagamentos, '_valor_cashback_gerado', lambda *_: 0.0)
    intent = {
        'status': 'succeeded', 'amount_received': 2000,
        'latest_charge': {'captured': True, 'amount_refunded': 0, 'payment_method_details': {'type': 'pix'}},
    }
    db = Mock()

    for _ in range(2):
        assert asyncio.run(stripe_pix._atualizar(db, Mock(), checkout, intent))['status'] == 'PAGO'
    confirmar.assert_called_once_with(db, checkout)
    db.commit.assert_called_once()
    enviar.assert_awaited_once()


def test_pix_expirado_libera_a_reserva_so_apos_cancelamento_confirmado(monkeypatch):
    checkout = SimpleNamespace(
        referencia='a' * 32, conta='acct_exemplo', intent_id='pi_exemplo',
        status=stripe_pix.PENDENTE, expira_em=stripe_pix._agora() - timedelta(seconds=1),
    )
    cancelar = Mock()
    monkeypatch.setattr(stripe_pix.stripe_venda, 'cancelar_venda', cancelar)
    monkeypatch.setattr(stripe_pix, '_chamar_stripe', AsyncMock(return_value={'status': 'canceled'}))
    consultar = AsyncMock(side_effect=[{'status': 'processing'}, {'status': 'canceled'}])
    monkeypatch.setattr(stripe_pix, '_consultar_intent', consultar)
    db = Mock()

    assert asyncio.run(stripe_pix._atualizar(db, Mock(), checkout, {'status': 'requires_action'}))['status'] == 'PENDENTE'
    cancelar.assert_not_called()
    assert asyncio.run(stripe_pix._atualizar(db, Mock(), checkout, {'status': 'requires_action'}))['status'] == 'EXPIRADO'
    cancelar.assert_called_once_with(db, checkout)


def test_consulta_pix_exige_o_cliente_dono_do_checkout(monkeypatch):
    cfg = SimpleNamespace(pagamentos=True, producao=False)
    monkeypatch.setattr(stripe_pix.stripe, 'config', lambda: cfg)
    db = Mock()
    db.get.return_value = SimpleNamespace(metodo='PIX', producao=False, cliente_id=4)
    processar = AsyncMock()
    monkeypatch.setattr(stripe_pix, 'processar', processar)

    with pytest.raises(HTTPException) as erro:
        asyncio.run(stripe_pix.consultar(db, 'a' * 32, {'role': 'cliente', 'sub': '5'}))
    assert erro.value.status_code == 403
    processar.assert_not_awaited()
