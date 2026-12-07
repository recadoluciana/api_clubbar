import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.routers import pagamentos


@pytest.fixture
def contexto(monkeypatch):
    checkout = SimpleNamespace(
        cliente_id=3, loja_id=1, lojamercadopago_id=7, carrinho_id=5,
        reserva_ingresso_id=None, metodo_solicitado='PIX', venda_id=None,
        status='PENDING', payment_id='123', external_reference='pedido-123',
    )
    db = Mock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = checkout
    monkeypatch.setattr(pagamentos, 'exigir_cliente_autenticado', Mock())
    monkeypatch.setattr(pagamentos, 'obter_token_mercado_pago_loja', AsyncMock(return_value=('token', None)))
    consulta = AsyncMock(return_value={'id': 123, 'external_reference': 'pedido-123', 'status': 'pending'})
    cancelamento = AsyncMock(return_value={'id': 123, 'external_reference': 'pedido-123', 'status': 'cancelled'})
    monkeypatch.setattr(pagamentos, 'buscar_pagamento_mercado_pago_por_id', consulta)
    monkeypatch.setattr(pagamentos, 'cancelar_pagamento_mercado_pago_por_id', cancelamento)
    monkeypatch.setattr(pagamentos, 'cancelar_uso_pendente', Mock())
    monkeypatch.setattr(pagamentos, 'liberar_reserva', Mock())
    return SimpleNamespace(checkout=checkout, db=db, consulta=consulta, cancelamento=cancelamento)


def executar(c):
    return asyncio.run(pagamentos.cancelar_pix_mercado_pago_para_editar(
        preference_id='123', db=c.db, usuario={'cliente_id': 3},
    ))


def test_cancelamento_confirmado_libera_reservas_e_mantem_carrinho(contexto):
    assert executar(contexto)['status'] == 'CANCELADO'
    contexto.cancelamento.assert_awaited_once_with(access_token='token', payment_id='123')
    pagamentos.liberar_reserva.assert_called_once_with(contexto.db, referencia='pedido-123')
    pagamentos.cancelar_uso_pendente.assert_called_once_with(contexto.db, contexto.checkout)
    assert contexto.checkout.status == 'CANCELLED'
    contexto.db.commit.assert_called_once()


@pytest.mark.parametrize('status', ['approved', 'in_mediation', ''])
def test_pagamento_nao_cancelavel_nao_libera_reservas(contexto, status):
    contexto.consulta.return_value['status'] = status
    with pytest.raises(HTTPException):
        executar(contexto)
    contexto.cancelamento.assert_not_awaited()
    pagamentos.liberar_reserva.assert_not_called()
    contexto.db.commit.assert_not_called()


def test_falha_no_provedor_nao_libera_reserva(contexto):
    contexto.cancelamento.side_effect = HTTPException(502, 'Falha')
    with pytest.raises(HTTPException):
        executar(contexto)
    pagamentos.liberar_reserva.assert_not_called()
    contexto.db.commit.assert_not_called()


def test_pix_ja_cancelado_pode_ser_reconciliado(contexto):
    contexto.consulta.return_value['status'] = 'cancelled'
    executar(contexto)
    contexto.cancelamento.assert_not_awaited()
    pagamentos.liberar_reserva.assert_called_once()


def test_resposta_de_outro_pagamento_nao_libera_reserva(contexto):
    contexto.cancelamento.return_value['external_reference'] = 'outro'
    with pytest.raises(HTTPException):
        executar(contexto)
    pagamentos.liberar_reserva.assert_not_called()
    contexto.db.commit.assert_not_called()


def test_outro_cliente_nao_pode_cancelar(contexto, monkeypatch):
    monkeypatch.setattr(pagamentos, 'exigir_cliente_autenticado', Mock(side_effect=HTTPException(403, 'Acesso negado')))
    with pytest.raises(HTTPException) as erro:
        executar(contexto)
    assert erro.value.status_code == 403
    contexto.consulta.assert_not_awaited()
    pagamentos.liberar_reserva.assert_not_called()
