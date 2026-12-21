import os
from enum import StrEnum

from fastapi import HTTPException


class GatewayCheckout(StrEnum):
    MERCADO_PAGO = 'MERCADO_PAGO'
    STRIPE = 'STRIPE'
    ASAAS = 'ASAAS'


def gateway_ativo() -> GatewayCheckout:
    nome = os.getenv('GATEWAY_PAGAMENTOS', '').strip().upper()
    try:
        return GatewayCheckout(nome or GatewayCheckout.MERCADO_PAGO)
    except ValueError as exc:
        raise HTTPException(503, 'O gateway de pagamento do checkout está indisponível.') from exc


def exigir_gateway(gateway: GatewayCheckout) -> None:
    if gateway_ativo() != gateway:
        raise HTTPException(409, 'A forma de pagamento mudou. Volte ao checkout e tente novamente.')
