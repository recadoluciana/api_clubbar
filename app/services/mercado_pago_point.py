import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from app.core.config import MERCADO_PAGO_API_BASE_URL


ORDER_ID = re.compile(r"ORD[A-Z0-9]{10,100}")
PREFIXO_REFERENCIA = "CBPOINT"
PREFIXO_PEDIDO = f"{PREFIXO_REFERENCIA}-"
PREFIXO_PIX = f"{PREFIXO_PEDIDO}PIX-"
PAGAMENTO = "POINT"
PRAZO_ORDEM_MINUTOS = 5
CAMINHO_ORDENS = "/v1/orders"
CAMINHO_IMPRESSOES = "/terminals/v1/actions"
ERROS_FILA_OCUPADA = {"already_queued_order_on_terminal", "already_queued_order_for_terminal"}


class OrdemPointRecusada(HTTPException):
    """O Mercado Pago confirmou que a solicitação não foi aceita."""


class FilaPointOcupada(HTTPException):
    """O terminal ainda tem uma ordem ou impressão em espera."""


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
    if (
        metodo == "POST" and caminho in {CAMINHO_ORDENS, CAMINHO_IMPRESSOES}
        and resposta.status_code == 409 and isinstance(dados, dict)
    ):
        codigos = [dados.get("error"), dados.get("code")]
        codigos.extend(
            erro.get("code") for erro in (dados.get("errors") or [])
            if isinstance(erro, dict)
        )
        if any(isinstance(codigo, str) and codigo in ERROS_FILA_OCUPADA for codigo in codigos):
            raise FilaPointOcupada(409, "O terminal Point está com uma ordem em espera.")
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
        token, "POST", CAMINHO_ORDENS,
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
    return await _requisicao(token, "GET", f"{CAMINHO_ORDENS}/{order_id}")


async def enviar_impressao(
    token: str, *, terminal_id: str, referencia: str, subtipo: str, conteudo: str,
) -> str:
    dados = await _requisicao(
        token, "POST", CAMINHO_IMPRESSOES,
        headers={"X-Idempotency-Key": referencia},
        json={
            "type": "print",
            "external_reference": referencia,
            "config": {"point": {"terminal_id": terminal_id, "subtype": subtipo}},
            "content": conteudo,
        },
    )
    acao_id = dados.get("id")
    if not isinstance(acao_id, str) or not acao_id or len(acao_id) > 120:
        raise HTTPException(503, "O Mercado Pago não confirmou a solicitação de impressão.")
    return acao_id


async def consultar_impressao(token: str, *, acao_id: str, terminal_id: str) -> tuple[str, str | None]:
    dados = await _requisicao(token, "GET", f"{CAMINHO_IMPRESSOES}/{quote(acao_id, safe='')}")
    terminal = ((dados.get("config") or {}).get("point") or {}).get("terminal_id")
    status = dados.get("status")
    if (
        dados.get("id") != acao_id or dados.get("type") != "print" or terminal != terminal_id
        or not isinstance(status, str) or not status
    ):
        raise HTTPException(503, "O Mercado Pago não confirmou o estado da impressão.")
    referencia = dados.get("external_reference")
    return status, referencia if isinstance(referencia, str) else None


async def recuperar_order(token: str, referencia: str, criada_em: datetime) -> dict | None:
    inicio = criada_em.replace(tzinfo=timezone.utc) - timedelta(minutes=10)
    agora = datetime.now(timezone.utc)
    fim = min(agora, inicio + timedelta(days=1))
    dados = await _requisicao(token, "GET", CAMINHO_ORDENS, params={
        "external_reference": referencia,
        "begin_date": inicio.isoformat(timespec="seconds"),
        "end_date": fim.isoformat(timespec="seconds"),
    })
    resultados = dados.get("data", dados.get("results"))
    if not isinstance(resultados, list) or any(not isinstance(ordem, dict) for ordem in resultados):
        raise HTTPException(503, "O Mercado Pago não confirmou o resultado da busca da ordem.")
    try:
        total = int((dados.get("paging") or {}).get("total", len(resultados)))
    except (AttributeError, TypeError, ValueError):
        raise HTTPException(503, "O Mercado Pago não confirmou a paginação da busca da ordem.") from None
    if total > len(resultados):
        raise HTTPException(503, "O resultado da busca da ordem está incompleto. É necessária a conciliação.")
    ordens = [
        ordem for ordem in resultados
        if ordem.get("external_reference") == referencia
    ]
    if len(ordens) > 1:
        raise HTTPException(409, "Mais de uma ordem Point encontrada. É necessária a conciliação.")
    if not ordens:
        return None
    ordem_id = ordens[0].get("id")
    if not isinstance(ordem_id, str):
        raise HTTPException(503, "O Mercado Pago não retornou o identificador da ordem.")
    return await consultar_order(token, ordem_id)
