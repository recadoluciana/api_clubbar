from decimal import Decimal
import pytest

from app.services.conciliacao_reembolso_parcial import reembolso_individual_confirmado


@pytest.mark.parametrize(('campo', 'valor'), [
    ('id', 44), ('payment_id', 55), ('status', 'pending'),
    ('amount', '2.39'), ('amount', None),
])
def test_nao_confirma_reembolso_de_outro_item_ou_pendente(campo, valor):
    reembolso = {'id': 42, 'payment_id': 123, 'status': 'approved', 'amount': '2.40'}
    reembolso[campo] = valor
    assert not reembolso_individual_confirmado(reembolso, identificador='42', pagamento_id='123', valor=Decimal('2.40'))


def test_confirma_apenas_reembolso_do_pagamento_e_valor_esperados():
    reembolso = {'id': 42, 'payment_id': 123, 'status': 'approved', 'amount': '2.40'}
    assert reembolso_individual_confirmado(reembolso, identificador='42', pagamento_id='123', valor=Decimal('2.40'))
