import asyncio
import logging
import re
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services import mercado_pago_service as service


def test_cartao_envia_webhook_do_ambiente():
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = httpx.Response(201, json={'id': 42})
    with patch.object(service.httpx, 'AsyncClient', return_value=client), patch.object(
        service, 'PUBLIC_API_BASE_URL', 'https://api-dev.exemplo.com'
    ):
        asyncio.run(service.criar_pagamento_cartao(
            access_token='token', external_reference='ref', titulo='PRODUTOS',
            valor=Decimal('10'), valor_taxa_clubbar=Decimal('1'),
            card_token='token-cartao', payment_method_id='visa',
            payer_email='teste@exemplo.com', chave_idempotencia='chave',
            nome_loja='Forró do X',
        ))
    assert re.fullmatch(r'Venda - Forró do X - \d{2}/\d{2}/\d{4} \d{2}:\d{2}', client.post.call_args.kwargs['json']['description'])
    assert client.post.call_args.kwargs['json']['notification_url'] == (
        'https://api-dev.exemplo.com/mercado-pago/webhook'
    )


@pytest.mark.parametrize("device_id", [None, "sessao-ficticia-privada"])
def test_recusa_registra_descritor_enviado_e_presenca_do_cabecalho(device_id, caplog):
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.post.return_value = httpx.Response(201, json={
        "id": 42, "status": "rejected", "status_detail": "cc_rejected_high_risk",
        "statement_descriptor": None,
    })
    with patch.object(service.httpx, "AsyncClient", return_value=client), caplog.at_level(logging.INFO):
        retorno = asyncio.run(service.criar_pagamento_cartao(
            access_token="token-ficticio", external_reference="ref", titulo="PRODUTOS",
            valor=Decimal("6"), valor_taxa_clubbar=Decimal("0.12"),
            card_token="cartao-ficticio", payment_method_id="master",
            payer_email="teste@exemplo.com", chave_idempotencia="chave",
            nome_loja="Copo a Copo", loja_id=8, checkout_id=42, device_id=device_id,
        ))

    client.post.assert_awaited_once()
    enviado = client.post.call_args.kwargs
    assert enviado["json"]["statement_descriptor"] == "CLUBBAR"
    assert enviado["headers"].get("X-meli-session-id") == device_id
    assert retorno["statement_descriptor"] is None
    assert "MP_CARTAO loja_id=8 checkout_id=42" in caplog.text
    assert "descritor_enviado=sim descritor_retornado=nao" in caplog.text
    assert f"cabecalho_dispositivo={'presente' if device_id else 'ausente'}" in caplog.text
    assert "sessao-ficticia-privada" not in caplog.text
