"""Apple Pay para produtos via Orders, com o OAuth da loja do checkout."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import HTTPException

from app.core.config import MERCADO_PAGO_API_BASE_URL
from app.services.mercado_pago_comprador import dados_basicos, dados_contato
from app.services.mercado_pago_diagnostico import (
    cabecalho_sessao_dispositivo,
    registrar_detalhe_apple_pay_422,
    registrar_diagnostico_apple_pay,
    registrar_erro_mercado_pago,
)
from app.services.public_urls import url_api_publica, url_foto_produto
from app.services.rateio_reembolso import ratear_cashback_por_item

logger = logging.getLogger(__name__)
METODO = "APPLE_PAY_ORDERS"
BASE = f"{MERCADO_PAGO_API_BASE_URL}/v1/orders"


@dataclass(frozen=True)
class PilotoPayments:
    vendedor_id: str
    produto_id: int
    valor: Decimal


def piloto_payments(ambiente: str, *, loja_id: int, cliente_id: int, carrinho_id: int) -> PilotoPayments | None:
    bruto = os.getenv("MERCADO_PAGO_APPLE_PAY_PILOTO_PAYMENTS", "")
    if ambiente not in {"prod", "production"} or not bruto:
        return None
    try:
        config = json.loads(bruto)
    except ValueError:
        return None
    if not isinstance(config, dict) or (
        config.get("loja_id"), config.get("cliente_id"), config.get("carrinho_id")
    ) != (loja_id, cliente_id, carrinho_id):
        return None
    try:
        vendedor_id = str(config["vendedor_id"])
        produto_id = int(config["produto_id"])
        valor = Decimal(str(config["valor"]))
        expira_em = int(config["expira_em"])
    except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError):
        raise HTTPException(409, "Configuração da compra de teste inválida.") from None
    if not vendedor_id.isdecimal() or produto_id <= 0 or not valor.is_finite() or valor < Decimal("0.01"):
        raise HTTPException(409, "Configuração da compra de teste inválida.")
    if expira_em <= datetime.now(timezone.utc).timestamp():
        raise HTTPException(409, "A autorização para esta compra de teste expirou.")
    return PilotoPayments(vendedor_id=vendedor_id, produto_id=produto_id, valor=valor)


def loja_elegivel(loja, ambiente: str, usuario: dict) -> bool:
    if (ambiente not in {"production", "prod", "development"} or loja.sitloja != "ATIVA"
            or loja.provedor_pagamento != "MERCADO_PAGO"):
        return False
    cliente = str(usuario.get("sub", ""))
    return usuario.get("role") == "cliente" and cliente.isdecimal() and int(cliente) > 0


def validar_compra(payload) -> None:
    if (payload.valor_total_confirmado is None or payload.valor_total_confirmado <= 0
            or payload.dsmetodopag != "CREDIT_CARD"
            or payload.usar_cartao_salvo or payload.usar_cartao_salvo_teste
            or payload.usar_cartao_global or payload.installments != 1):
        raise HTTPException(422, "Apple Pay indisponível para esta compra.")


def referencia_token(token: str) -> str:
    # O mesmo callback não pode gerar outra cobrança, inclusive após recusa.
    # A coluna external_reference é UNIQUE. Não persistimos o token.
    return "MP-AP-" + hashlib.sha256(token.strip().encode()).hexdigest()[:40]


def _json(resposta: httpx.Response) -> dict:
    try:
        body = resposta.json()
        return body if isinstance(body, dict) else {}
    except ValueError:
        return {}


def _pagador(cliente, documento_informado: str | None) -> dict:
    pagador = dados_basicos(cliente, documento_informado, cpf_obrigatorio=True)
    pagador.update(dados_contato(cliente, orders=True))
    return pagador


def montar_itens(
    itens: list[dict], *, categorias: dict[int, str], cashback: Decimal, valor: Decimal,
) -> list[dict]:
    """Converte as linhas recalculadas pela API em itens pelo valor efetivamente pago."""
    totais = []
    for indice, item in enumerate(itens):
        quantidade = int(item["qtitcarrinho"])
        if quantidade <= 0 or quantidade != item["qtitcarrinho"]:
            raise HTTPException(409, "Quantidade inválida no carrinho.")
        totais.append((indice, Decimal(str(item["vrunitario"])) * quantidade))
    if sum(total for _, total in totais) - cashback != valor:
        raise HTTPException(409, "O total dos produtos diverge do pagamento.")
    descontos = ratear_cashback_por_item(totais, cashback)
    base_url = url_api_publica()
    linhas = []
    for indice, total in totais:
        item = itens[indice]
        quantidade = int(item["qtitcarrinho"])
        produto = {
            "external_code": str(item["produto_id"]),
            "title": " ".join(item["nmproduto"].split())[:256],
        }
        descricao = " ".join((item.get("dsproduto") or "").split())
        produto["description"] = descricao[:256] or produto["title"]
        foto = url_foto_produto(base_url, item.get("urlfotoproduto"))
        if foto:
            produto["picture_url"] = foto
        categoria = categorias.get(item.get("cardapioitem_id"))
        if categoria:
            produto["category_id"] = categoria
        # Se o desconto não divide por igual, as unidades restantes recebem
        # um centavo a mais. Itens totalmente gratuitos ficam fora da cobrança.
        centavos = int((total - descontos[indice]) * 100)
        preco, resto = divmod(centavos, quantidade)
        for unitario, unidades in ((preco, quantidade - resto), (preco + 1, resto)):
            if unidades and unitario:
                linhas.append({**produto, "quantity": unidades,
                               "unit_price": format(Decimal(unitario) / 100, ".2f")})
    if not linhas or len(linhas) > 100:
        raise HTTPException(422, "A quantidade de itens não é compatível com o Apple Pay.")
    return linhas


async def criar(*, access_token: str, checkout, cliente, payload, itens: list[dict]) -> dict | None:
    valor = format(checkout.valor, ".2f")
    titulos = dict.fromkeys(item["title"] for item in itens if item["title"])
    descricao = ", ".join(titulos)[:256].rstrip()
    # O Apple Pay usa BRL no navegador. O POST de Orders online rejeita
    # currency_id no corpo. A moeda recebida continua validada em interpretar().
    dados = {
        "type": "online", "processing_mode": "automatic",
        "total_amount": valor, "external_reference": checkout.external_reference,
        "payer": _pagador(cliente, payload.payer_document),
        "items": itens,
        "transactions": {"payments": [{
            "amount": valor,
            "payment_method": {
                "id": payload.payment_method_id, "type": "credit_card",
                "token": payload.card_token, "installments": 1,
            },
        }]},
    }
    if descricao:
        dados["description"] = descricao
    headers = {"Authorization": f"Bearer {access_token}", "X-Idempotency-Key": str(uuid.uuid4())}
    headers.update(cabecalho_sessao_dispositivo(payload.device_id))
    resposta = None
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resposta = await client.post(BASE, headers=headers, json=dados)
    except httpx.RequestError:
        # Resultado incerto. A única ação segura a seguir é consultar a order.
        logger.warning("Apple Pay Orders sem resposta checkout=%s", checkout.checkout_mercadopago_id)
        return None
    finally:
        registrar_diagnostico_apple_pay(
            loja_id=checkout.loja_id,
            checkout_id=checkout.checkout_mercadopago_id,
            cabecalho_dispositivo="X-meli-session-id" in headers,
            http=resposta.status_code if resposta is not None else None,
        )
    body = _json(resposta)
    if not resposta.is_success:
        if resposta.status_code == 422:
            request_id = resposta.headers.get("x-request-id")
            if request_id in {access_token, payload.card_token.strip(), headers.get("X-meli-session-id")}:
                request_id = None
            registrar_detalhe_apple_pay_422(
                checkout_id=checkout.checkout_mercadopago_id, resposta=body,
                payment_method_id=payload.payment_method_id,
                request_id=request_id,
            )
        else:
            registrar_erro_mercado_pago("apple_pay_orders", resposta)
        erros = body.get("errors")
        for erro in (erros[:20] if isinstance(erros, list) else []):
            if isinstance(erro, dict) and erro.get("code") in (
                "unsupported_properties", "required_properties", "property_value", "property_type"
            ):
                # Somente nomes conhecidos. Nunca gravar o conteúdo do erro ou do cartão.
                campos = sorted(set(re.findall(
                    r"\b(?:currency_id|type|processing_mode|total_amount|external_reference|payer|"
                    r"first_name|last_name|items|title|description|external_code|quantity|unit_price|"
                    r"email|identification|number|transactions|payments|amount|payment_method|id|token|installments)\b",
                    str(erro.get("message", "")) + " " + str(erro.get("details", "")),
                )))
                logger.warning("Apple Pay Orders checkout=%s erro=%s campos=%s",
                               checkout.checkout_mercadopago_id, erro["code"], campos)
        if resposta.status_code in {400, 401, 403, 404}:
            raise HTTPException(422, "O Mercado Pago não aceitou a solicitação do Apple Pay.")
        if resposta.status_code not in {402, 422}:
            return None
        if isinstance(body.get("data"), dict) and body["data"].get("id"):
            body = body["data"]
        # A rejeição sem ordem usa o retorno definitivo que o Client já trata.
        if not body.get("id"):
            raise HTTPException(402, "Pagamento recusado pelo Mercado Pago.")
    return body or None


def id_valido(order_id: str) -> bool:
    return bool(re.fullmatch(r"ORD[A-Za-z0-9_-]{1,110}", order_id))


async def consultar(*, access_token: str, checkout, order_id: str | None = None) -> dict | None:
    headers = {"Authorization": f"Bearer {access_token}"}
    order_id = order_id or checkout.preference_id
    try:
        async with httpx.AsyncClient(timeout=10, headers=headers) as client:
            if order_id == checkout.external_reference:
                # POST sem resposta. A busca requer um intervalo de até 30 dias.
                agora = datetime.now(timezone.utc)
                criacao = checkout.dtcriacao.replace(tzinfo=timezone.utc)
                res = await client.get(BASE, params={
                    "external_reference": checkout.external_reference,
                    "begin_date": (criacao - timedelta(days=1)).isoformat(timespec="seconds"),
                    "end_date": min(agora, criacao + timedelta(days=1)).isoformat(timespec="seconds"),
                })
                if res.status_code != 200:
                    registrar_erro_mercado_pago("buscar_apple_pay_orders", res)
                    return None
                matches = [o for o in (_json(res).get("data") or [])
                           if isinstance(o, dict) and o.get("external_reference") == checkout.external_reference]
                if len(matches) != 1:
                    return None
                order_id = str(matches[0].get("id") or "")
            if not id_valido(order_id):
                return None
            res = await client.get(f"{BASE}/{order_id}")
            if res.status_code != 200:
                registrar_erro_mercado_pago("consultar_apple_pay_orders", res)
                return None
            order = _json(res)
            if order.get("id") != order_id:
                raise HTTPException(502, "Identificador da order divergente.")
            return order
    except httpx.RequestError:
        return None


def interpretar(order: dict, checkout) -> dict:
    """Valida a order e seu único pagamento antes de produzir dados de venda."""
    order_id = str(order.get("id") or "")
    transacoes = order.get("transactions") or {}
    pagamentos = transacoes.get("payments") if isinstance(transacoes, dict) else None
    if (not id_valido(order_id)
            or checkout.metodo_solicitado != METODO or not checkout.loja_id
            or checkout.valor <= 0 or checkout.vrtaxaclubbar != 0
            or checkout.preference_id not in {checkout.external_reference, order_id}
            or order.get("external_reference") != checkout.external_reference
            or order.get("currency_id", "BRL") != "BRL"
            or order.get("currency", "BRL") != "BRL"
            or order.get("type", "online") != "online"
            or order.get("processing_mode", "automatic") != "automatic"
            or not isinstance(pagamentos, list) or len(pagamentos) != 1
            or not isinstance(pagamentos[0], dict)):
        raise HTTPException(502, "Order incompatível com o checkout do Apple Pay.")
    pagamento = pagamentos[0]
    payment_id = str(pagamento.get("id") or "")
    metodo = pagamento.get("payment_method") or {}
    if (not re.fullmatch(r"PAY[A-Za-z0-9_-]{1,110}", payment_id)
            or checkout.payment_id not in (None, payment_id)
            or not isinstance(metodo, dict) or metodo.get("type", "credit_card") != "credit_card"):
        raise HTTPException(502, "Pagamento da order divergente.")
    estados = (order.get("status"), pagamento.get("status"))
    detalhe = str(pagamento.get("status_detail") or "")
    status = "PENDING"
    valores = [order.get("total_amount"), pagamento.get("amount")]
    if (estados == ("processed", "processed") and detalhe == "accredited"
            and order.get("status_detail") == "accredited"):
        valores.extend([order.get("total_paid_amount", checkout.valor), pagamento.get("paid_amount", checkout.valor)])
        status = "APPROVED"
    elif estados in (("failed", "failed"), ("canceled", "canceled"), ("expired", "expired")):
        status = "REJECTED"
    try:
        if any(Decimal(str(v)) != checkout.valor for v in valores):
            raise InvalidOperation
    except InvalidOperation:
        raise HTTPException(502, "Valor da order divergente.")
    registrar = logger.warning if status == "REJECTED" else logger.info
    registrar("Apple Pay Orders checkout=%s order=%s status=%s detalhe=%s",
              checkout.checkout_mercadopago_id, order_id, status,
              detalhe if re.fullmatch(r"[a-z_]{1,64}", detalhe) else "indisponivel")
    return {"id": payment_id, "status": status, "value": checkout.valor,
            "externalReference": checkout.external_reference,
            "payment_method_id": metodo.get("id"), "payment_type_id": "credit_card"}
