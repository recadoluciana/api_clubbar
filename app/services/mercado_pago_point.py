import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from fastapi import HTTPException

from app.core.config import MERCADO_PAGO_API_BASE_URL


ORDER_ID = re.compile(r"ORD[A-Z0-9]{10,100}")
PREFIXO_REFERENCIA = "CBPOINT"
PREFIXO_PEDIDO = f"{PREFIXO_REFERENCIA}-"
PREFIXO_PIX = f"{PREFIXO_PEDIDO}PIX-"
PAGAMENTO = "POINT"
PRAZO_ORDEM_MINUTOS = 5


class OrdemPointRecusada(HTTPException):
    """O Mercado Pago confirmou que a solicitação não foi aceita."""


async def _requisicao(token: str, metodo: str, caminho: str, **opcoes) -> dict:
    headers = {"Authorization": f"Bearer {token}", **opcoes.pop("headers", {})}
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            resposta = await client.request(
                metodo, f"{MERCADO_PAGO_API_BASE_URL}{caminho}", headers=headers, **opcoes,
            )
        dados = resposta.json()
    except (httpx.RequestError, ValueError) as erro:
        raise HTTPException(503, "A Point está sem resposta. Consulte o pagamento antes de tentar novamente.") from erro
    if resposta.is_success and isinstance(dados, dict):
        return dados
    if metodo == "POST" and resposta.status_code in {400, 401, 403, 404, 422}:
        raise OrdemPointRecusada(409, "O Mercado Pago recusou o envio à Point. Confira o terminal e a conta da loja.")
    raise HTTPException(503, "O Mercado Pago não confirmou o estado da cobrança. Consulte novamente.")


async def listar_terminais(token: str) -> list[dict]:
    terminais = []
    offset = 0
    while True:
        dados = await _requisicao(
            token, "GET", "/terminals/v1/list", params={"limit": 50, "offset": offset},
        )
        pagina = (dados.get("data") or {}).get("terminals") or []
        terminais.extend(pagina)
        offset += len(pagina)
        if not pagina or offset >= int((dados.get("paging") or {}).get("total", offset)):
            return terminais


async def criar_order(
    token: str, *, referencia: str, terminal_id: str, valor: Decimal,
    descricao: str = "Clubbar Frente de Caixa",
) -> dict:
    config = {"point": {"terminal_id": terminal_id}}
    if referencia.startswith(PREFIXO_PIX):
        config["payment_method"] = {"default_type": "qr"}
    return await _requisicao(
        token, "POST", "/v1/orders",
        headers={"X-Idempotency-Key": referencia},
        json={
            "type": "point",
            "external_reference": referencia,
            "expiration_time": f"PT{PRAZO_ORDEM_MINUTOS}M",
            "transactions": {"payments": [{"amount": f"{valor:.2f}"}]},
            "config": config,
            "description": descricao,
        },
    )


async def consultar_order(token: str, order_id: str) -> dict:
    if not ORDER_ID.fullmatch(order_id):
        raise HTTPException(409, "Identificador de ordem Point inválido.")
    return await _requisicao(token, "GET", f"/v1/orders/{order_id}")


async def enviar_impressao(token: str, *, terminal_id: str, referencia: str, imagem_base64: str) -> str:
    dados = await _requisicao(
        token, "POST", "/terminals/v1/actions",
        headers={"X-Idempotency-Key": referencia},
        json={
            "type": "print",
            "external_reference": referencia,
            "config": {"point": {"terminal_id": terminal_id, "subtype": "image"}},
            "content": imagem_base64,
        },
    )
    acao_id = dados.get("id")
    if not isinstance(acao_id, str) or not acao_id or len(acao_id) > 120:
        raise HTTPException(503, "O Mercado Pago não confirmou a solicitação de impressão.")
    return acao_id


async def recuperar_order(token: str, referencia: str, criada_em: datetime) -> dict | None:
    inicio = criada_em.replace(tzinfo=timezone.utc) - timedelta(minutes=10)
    agora = datetime.now(timezone.utc)
    fim = min(agora, inicio + timedelta(days=1))
    dados = await _requisicao(token, "GET", "/v1/orders", params={
        "external_reference": referencia,
        "begin_date": inicio.isoformat(timespec="seconds"),
        "end_date": fim.isoformat(timespec="seconds"),
    })
    ordens = [
        ordem for ordem in dados.get("results", [])
        if ordem.get("external_reference") == referencia and ordem.get("type") == "point"
    ]
    if len(ordens) > 1:
        raise HTTPException(409, "Mais de uma ordem Point encontrada. É necessária a conciliação.")
    return await consultar_order(token, ordens[0]["id"]) if ordens else None
