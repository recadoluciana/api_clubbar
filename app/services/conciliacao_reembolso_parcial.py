"""Validação de um reembolso individual retornado pelo Mercado Pago."""
from decimal import Decimal, InvalidOperation


def reembolso_individual_confirmado(
    reembolso: dict, *, identificador: str, pagamento_id: str, valor: Decimal,
) -> bool:
    """Exige correspondência exata; o total estornado da venda não identifica o item."""
    if not isinstance(reembolso, dict) or not identificador or not pagamento_id:
        return False
    if str(reembolso.get('id') or '') != str(identificador):
        return False
    if str(reembolso.get('payment_id') or '') != str(pagamento_id):
        return False
    if str(reembolso.get('status') or '').lower() != 'approved':
        return False
    try:
        recebido = Decimal(str(reembolso['amount']))
        esperado = Decimal(str(valor))
        return recebido.is_finite() and esperado.is_finite() and esperado > 0 and recebido == esperado
    except (KeyError, ValueError, InvalidOperation):
        return False
