from decimal import Decimal
import pytest

from app.services.rateio_reembolso import calcular_reembolsos_por_item, ratear_cashback_por_item, validar_saldo_para_reverter_cashback_gerado


def test_rateio_proporcional_nao_depende_da_ordem_e_preserva_centavos():
    itens = [(3, Decimal('2.33')), (1, Decimal('2.34')), (2, Decimal('2.33'))]
    resultado = ratear_cashback_por_item(itens, Decimal('1.00'))
    assert sum(resultado.values()) == Decimal('1.00')
    assert resultado == ratear_cashback_por_item(list(reversed(itens)), Decimal('1.00'))
    assert resultado == {1: Decimal('0.34'), 2: Decimal('0.33'), 3: Decimal('0.33')}


@pytest.mark.parametrize('cashback', [Decimal('-0.01'), Decimal('7.01')])
def test_nao_rateia_valores_invalidos(cashback):
    with pytest.raises(ValueError):
        ratear_cashback_por_item([(1, Decimal('7.00'))], cashback)


def test_reembolso_por_item_separa_o_valor_pago_do_cashback():
    itens = [(1, Decimal('7.00')), (2, Decimal('3.00'))]
    assert calcular_reembolsos_por_item(itens, cashback_usado=Decimal('2.00'), valor_pago=Decimal('8.00')) == {
        1: (Decimal('5.60'), Decimal('1.40')),
        2: (Decimal('2.40'), Decimal('0.60')),
    }


def test_totais_historicos_incoerentes_impedem_reembolso():
    with pytest.raises(ValueError):
        calcular_reembolsos_por_item([(1, Decimal('7.00'))], cashback_usado=Decimal('1.00'), valor_pago=Decimal('7.00'))


def test_bloqueia_quando_saldo_nao_cobre_cashback_gerado():
    with pytest.raises(ValueError, match='insuficiente'):
        validar_saldo_para_reverter_cashback_gerado(
            valor_a_reverter=Decimal('1.00'), saldo_disponivel=Decimal('0.49'),
            credito_ainda_pendente=Decimal('0.50'),
        )


def test_permite_quando_saldo_e_credito_pendente_cobrem_reversao():
    validar_saldo_para_reverter_cashback_gerado(
        valor_a_reverter=Decimal('1.00'), saldo_disponivel=Decimal('0.50'),
        credito_ainda_pendente=Decimal('0.50'),
    )
