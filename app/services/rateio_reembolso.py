"""Rateio determinístico em centavos para reembolsos por item."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP


def mensagem_saldo_insuficiente(valor_necessario: Decimal) -> str:
    valor = f'{valor_necessario:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return (f'Saldo de cashback insuficiente. Para cancelar este produto, '
            f'é necessário ter R$ {valor} de cashback disponível.')


def ratear_cashback_por_item(itens: list[tuple[int, Decimal]], cashback: Decimal) -> dict[int, Decimal]:
    """Distribui o cashback da venda proporcionalmente ao preço pago por item.

    O desempate por identificador mantém o mesmo resultado independentemente
    da ordem em que os produtos forem cancelados.
    """
    centavo = Decimal('0.01')
    valores = {identificador: Decimal(str(valor)).quantize(centavo, rounding=ROUND_HALF_UP)
               for identificador, valor in itens}
    if len(valores) != len(itens) or any(valor < 0 for valor in valores.values()):
        raise ValueError('Itens ou valores inválidos para rateio')
    total = sum(valores.values(), Decimal('0'))
    cashback = Decimal(str(cashback)).quantize(centavo, rounding=ROUND_HALF_UP)
    if cashback < 0 or cashback > total:
        raise ValueError('Cashback incompatível com o valor dos itens')
    if total == 0:
        return {identificador: Decimal('0.00') for identificador in valores}
    exatos = {identificador: cashback * valor / total for identificador, valor in valores.items()}
    partes = {identificador: valor.quantize(centavo, rounding=ROUND_DOWN)
              for identificador, valor in exatos.items()}
    centavos_restantes = int((cashback - sum(partes.values(), Decimal('0'))) / centavo)
    ordem = sorted(valores, key=lambda identificador: (-(exatos[identificador] - partes[identificador]), identificador))
    for identificador in ordem[:centavos_restantes]:
        partes[identificador] += centavo
    return partes


def calcular_reembolsos_por_item(
    itens: list[tuple[int, Decimal]], *, cashback_usado: Decimal, valor_pago: Decimal,
) -> dict[int, tuple[Decimal, Decimal]]:
    """Calcula valores por item somente se os totais históricos forem coerentes."""
    centavo = Decimal('0.01')
    valores = {identificador: Decimal(str(valor)).quantize(centavo, rounding=ROUND_HALF_UP)
               for identificador, valor in itens}
    partes = ratear_cashback_por_item(itens, cashback_usado)
    pago = Decimal(str(valor_pago)).quantize(centavo, rounding=ROUND_HALF_UP)
    if pago < 0 or sum(valores.values(), Decimal('0')) - sum(partes.values(), Decimal('0')) != pago:
        raise ValueError('Pagamento e valores dos itens não conferem')
    return {identificador: (valor - partes[identificador], partes[identificador])
            for identificador, valor in valores.items()}


def validar_saldo_para_reverter_cashback_gerado(
    *, valor_a_reverter: Decimal, saldo_disponivel: Decimal,
    credito_ainda_pendente: Decimal,
) -> None:
    """Bloqueia o cancelamento se o saldo não cobre o cashback já liberado."""
    valores = [Decimal(str(valor)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
               for valor in (valor_a_reverter, saldo_disponivel, credito_ainda_pendente)]
    if any(not valor.is_finite() or valor < 0 for valor in valores):
        raise ValueError('Valores de cashback inválidos')
    reverter, disponivel, pendente = valores
    necessario = max(Decimal('0'), reverter - pendente)
    if necessario > disponivel:
        raise ValueError(mensagem_saldo_insuficiente(necessario))
