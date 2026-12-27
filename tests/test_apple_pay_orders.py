import asyncio
import json
import logging
from decimal import Decimal
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.schema import CreateTable

from tests.test_cashback_mercado_pago import db
from app.core.cliente_auth import exigir_cliente_autenticado
from app.models.cardapio import Cardapio, CardapioItem, CardapioVersao, CardapioVersaoCategoria
from app.models.categoria import Categoria
from app.models.carrinho import Carrinho
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.cliente import Cliente
from app.models.evento import Evento
from app.models.loja import Loja
from app.models.lojamercadopago import LojaMercadoPago
from app.models.pagvenda import PagVenda
from app.models.produto import Produto
from app.routers import pagamentos, mercado_pago_webhook as webhook
from app.schemas.pagamentos import PagarNovoIn
from app.services import apple_pay_orders as orders, venda_gateway_service
from app.services.venda_gateway_service import criar_venda_paga_por_carrinho_gateway
from tests.test_mercado_pago_assinatura import _request


def _order(ref, status="processed", detalhe="accredited"):
    return {
        "id": "ORD123", "type": "online", "external_reference": ref,
        "total_amount": "10.00", "currency_id": "BRL", "status": status, "status_detail": detalhe,
        "transactions": {"payments": [{
            "id": "PAY123", "amount": "10.00", "status": status, "status_detail": detalhe,
            "payment_method": {"type": "credit_card", "id": "visa"},
        }]},
    }


@pytest.fixture
def piloto(db, monkeypatch):
    pix = AsyncMock()
    monkeypatch.setattr(pagamentos, "exigir_cliente_autenticado", lambda *_: None)
    monkeypatch.setattr(pagamentos, "criar_pagamento_pix_mercado_pago", pix)
    monkeypatch.setattr(pagamentos, "obter_token_mercado_pago_loja",
                        AsyncMock(return_value=("token", SimpleNamespace(lojamercadopago_id=9, titularfinanceiro_id=8))))
    monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: {"carrinho_id": 3, "itens": [{
        "produto_id": 71, "qtitcarrinho": 2, "vrprecoprod": 5,
        "nmproduto": "Ignorar nome do carrinho", "dsobsitcar": "observação privada",
    }]})
    monkeypatch.setattr(pagamentos, "APP_ENV", "production")
    usuario = {"role": "cliente", "sub": "2"}
    Produto.__table__.create(db.connection())
    db.add(Produto(produto_id=71, organizacao_id=1, nmproduto="Água com gás",
                   dsproduto="Garrafa de 500 ml", sitproduto="ATIVO"))
    monkeypatch.setattr(pagamentos, "_notificar_confirmacao_mercado_pago", Mock())
    loja = Loja(loja_id=2, organizacao_id=1, nmloja="Forró do X", cpfcnpjloja="12345678902",
                provedor_pagamento="MERCADO_PAGO", vrtaxaprod=0, titularfinanceiro_id=8)
    db.add(loja)
    db.query(Carrinho).one().loja_id = 2
    cliente = db.query(Cliente).one()
    cliente.nrcpfcliente = "12345678909"
    cliente.nmcliente = "  Júlia   de  Araújo Silva  "
    db.commit()
    payload = PagarNovoIn(cliente_id=2, organizacao_id=1, loja_id=2, dsmetodopag="CREDIT_CARD",
                          card_token="token-ficticio", payment_method_id="visa", device_id="dispositivo",
                          valor_total_confirmado=Decimal("10.00"))
    ref = orders.referencia_token(payload.card_token)
    venda = AsyncMock(return_value={"venda_id": 123})
    monkeypatch.setattr(venda_gateway_service, "criar_venda_paga_por_carrinho_gateway", venda)
    post = AsyncMock(return_value=httpx.Response(201, json=_order(ref)))
    get = AsyncMock(return_value=httpx.Response(200, json=_order(ref)))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    return SimpleNamespace(post=post, get=get, venda=venda, payload=payload, loja=loja, ref=ref,
                           pix=pix, usuario=usuario,
                           pagar=lambda: asyncio.run(pagamentos.pagar_apple_pay_orders(payload, db, usuario)))


def _trocar_loja(db, piloto):
    loja = db.get(Loja, 1)
    loja.vrtaxaprod = 0
    loja.titularfinanceiro_id = 8
    db.query(Carrinho).one().loja_id = 1
    piloto.payload.loja_id = 1
    db.commit()


@pytest.mark.parametrize("valor", ["5.00", "6.00", "19.90", "125.80"])
def test_produtos_em_outra_loja_sem_comissao(db, piloto, monkeypatch, valor):
    _trocar_loja(db, piloto)
    piloto.payload.valor_total_confirmado = Decimal(valor)
    monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: {"carrinho_id": 3, "itens": [
        {"produto_id": 71, "qtitcarrinho": 1, "vrprecoprod": float(valor)},
    ]})
    order = _order(piloto.ref)
    order["total_amount"] = order["transactions"]["payments"][0]["amount"] = valor
    piloto.post.return_value = httpx.Response(201, json=order)
    assert piloto.pagar()["status"] == "APPROVED"
    assert piloto.post.await_args.kwargs["json"]["total_amount"] == valor
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.loja_id == 1 and checkout.valor == Decimal(valor) and checkout.vrtaxaclubbar == 0
    piloto.venda.assert_awaited_once()


@pytest.mark.parametrize("carrinho_id, valor, endpoint", [
    (3, "10.00", "payments"),
    (4, "10.00", "orders"),
    (3, "6.00", None),
])
def test_piloto_payments_limita_a_compra_e_envia_comissao(db, piloto, monkeypatch, carrinho_id, valor, endpoint):
    piloto.loja.vrtaxaprod = Decimal("2.00")
    db.commit()
    monkeypatch.setenv("MERCADO_PAGO_APPLE_PAY_PILOTO_PAYMENTS", json.dumps({
        "loja_id": 2, "cliente_id": 2, "carrinho_id": carrinho_id,
        "produto_id": 71, "vendedor_id": "456", "valor": valor, "expira_em": 4_000_000_000,
    }))
    monkeypatch.setattr(pagamentos, "obter_token_mercado_pago_loja", AsyncMock(return_value=(
        "token", SimpleNamespace(lojamercadopago_id=9, titularfinanceiro_id=8, mercadopago_user_id="456"),
    )))
    if endpoint == "orders":
        assert piloto.pagar()["status"] == "APPROVED"
        assert piloto.post.await_args.args[0].endswith("/v1/orders")
        assert "application_fee" not in piloto.post.await_args.kwargs["json"]
        return

    # O piloto só aceita uma unidade do produto aprovado.
    monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: {"carrinho_id": 3, "itens": [
        {"produto_id": 71, "qtitcarrinho": 1, "vrprecoprod": 10},
    ]})
    if endpoint is None:
        with pytest.raises(HTTPException, match="compra de teste autorizada"):
            piloto.pagar()
        piloto.post.assert_not_awaited()
        return
    piloto.post.return_value = httpx.Response(201, json={"id": 123, "status": "approved"})

    assert piloto.pagar()["status"] == "APPROVED"
    assert piloto.post.await_args.args[0].endswith("/v1/payments")
    corpo = piloto.post.await_args.kwargs["json"]
    assert corpo["token"] == piloto.payload.card_token
    assert corpo["application_fee"] == 0.20
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.metodo_solicitado == "CREDIT_CARD"
    assert checkout.external_reference == "MP-AP-PAYMENTS-PILOTO-3"
    with pytest.raises(HTTPException):
        piloto.pagar()
    piloto.post.assert_awaited_once()


def test_provedor_exige_chave_e_revalida_elegibilidade_antes_de_cobrar(db, piloto, monkeypatch):
    db.execute(CreateTable(LojaMercadoPago.__table__, include_foreign_key_constraints=[]))
    db.add(LojaMercadoPago(organizacao_id=1, titularfinanceiro_id=8, ambiente="production",
                          statusintegracao="ATIVA", access_token_criptografado="token-ficticio"))
    db.commit()

    def habilitado():
        return asyncio.run(pagamentos.consultar_provedor_pagamento_loja(2, piloto.usuario, db))["apple_pay_produtos"]

    monkeypatch.setattr(pagamentos, "MERCADO_PAGO_PUBLIC_KEY", "")
    assert not habilitado()
    monkeypatch.setattr(pagamentos, "MERCADO_PAGO_PUBLIC_KEY", "publica")
    assert habilitado()
    piloto.loja.sitloja = "INATIVA"
    db.commit()
    with pytest.raises(HTTPException) as exc:
        piloto.pagar()
    assert exc.value.status_code == 409
    piloto.post.assert_not_awaited()


@pytest.fixture
def checkout_sem_split(db, piloto, monkeypatch):
    monkeypatch.setattr(pagamentos, "exigir_cliente_autenticado", exigir_cliente_autenticado)
    monkeypatch.setattr(pagamentos, "MERCADO_PAGO_PUBLIC_KEY", "publica")
    db.execute(CreateTable(LojaMercadoPago.__table__, include_foreign_key_constraints=[]))
    db.add(LojaMercadoPago(organizacao_id=1, titularfinanceiro_id=8, ambiente="production",
                          statusintegracao="ATIVA", access_token_criptografado="token-ficticio"))
    piloto.loja.vrtaxaprod = Decimal("2.00")
    db.commit()
    return piloto


def test_stripe_ativo_substitui_as_duas_opcoes_antigas_de_apple_pay(db, checkout_sem_split, monkeypatch):
    p = checkout_sem_split
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    monkeypatch.setattr(pagamentos.stripe_apple_pay, 'disponivel', lambda _, loja, __: loja.loja_id == 2)
    piloto_antigo = AsyncMock(return_value=True)
    monkeypatch.setattr(pagamentos.stripe_apple_pay_piloto, 'disponivel', piloto_antigo)

    config = asyncio.run(pagamentos.consultar_provedor_pagamento_loja(2, p.usuario, db))
    assert config['stripe_apple_pay'] is True
    assert config['apple_pay_produtos'] is False
    assert config['stripe_apple_pay_piloto'] is False
    assert config['provedor_pagamento'] == 'STRIPE'
    assert config['mercado_pago_pronto'] is False
    piloto_antigo.assert_not_awaited()

    with pytest.raises(HTTPException, match='A forma de pagamento mudou') as erro:
        p.pagar()
    assert erro.value.status_code == 409
    p.post.assert_not_awaited()


def test_mercado_pago_assume_apple_pay_quando_novas_compras_stripe_estao_desativadas(
    db, checkout_sem_split, monkeypatch,
):
    p = checkout_sem_split
    monkeypatch.delenv('GATEWAY_PAGAMENTOS', raising=False)
    monkeypatch.setenv('STRIPE_CONNECT_CHECKOUT_LOJA_PILOTO', '2')
    monkeypatch.setenv('STRIPE_APPLE_PAY_PILOTO_LOJA_ID', '2')
    configurar_stripe = Mock(side_effect=AssertionError('Stripe não deve receber novas compras'))
    monkeypatch.setattr(pagamentos.stripe_apple_pay.stripe, 'config', configurar_stripe)

    config = asyncio.run(pagamentos.consultar_provedor_pagamento_loja(2, p.usuario, db))
    assert config['apple_pay_produtos'] is True
    assert config['stripe_apple_pay'] is False
    assert config['stripe_apple_pay_piloto'] is False
    assert config['stripe_apple_pay_embutido'] is False

    assert p.pagar()['status'] == 'APPROVED'
    assert p.post.await_args.args[0].endswith('/v1/orders')
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.vrtaxaclubbar == 0
    assert checkout.venda_id == 123
    p.venda.assert_awaited_once()
    configurar_stripe.assert_not_called()


@pytest.mark.parametrize("ambiente", ["production", "development"])
@pytest.mark.parametrize(("loja_id", "comissao"), [(2, "2.00"), (9, "2.00"), (11, "0.00"), (12, "3.00")])
def test_apple_pay_sem_split_para_clientes_de_lojas_elegiveis(
    db, checkout_sem_split, loja_id, comissao, ambiente, monkeypatch
):
    p = checkout_sem_split
    monkeypatch.setenv("APPLE_PAY_SEM_SPLIT_CLIENTE_ID", "999")
    monkeypatch.setattr(pagamentos, "APP_ENV", ambiente)
    db.query(LojaMercadoPago).one().ambiente = ambiente
    p.loja.loja_id = loja_id
    p.loja.vrtaxaprod = Decimal(comissao)
    p.payload.loja_id = loja_id
    db.query(Carrinho).one().loja_id = loja_id
    db.commit()

    def habilitado(usuario):
        return asyncio.run(pagamentos.consultar_provedor_pagamento_loja(loja_id, usuario, db))["apple_pay_produtos"]

    assert habilitado(p.usuario)
    assert habilitado({"role": "cliente", "sub": "3"})
    assert not habilitado({"role": "operador", "sub": "2"})
    for outro in ({"role": "cliente", "sub": "3"}, {"role": "operador", "sub": "2"}):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(pagamentos.pagar_apple_pay_orders(p.payload, db, outro))
        assert exc.value.status_code == 403
    p.post.assert_not_awaited()
    resultado = asyncio.run(pagamentos.pagar_apple_pay_orders(p.payload, db, p.usuario))
    assert resultado["status"] == "APPROVED"
    p.post.assert_awaited_once()
    assert p.post.await_args.args[0].endswith("/v1/orders")
    req = p.post.await_args.kwargs
    assert req["headers"]["Authorization"] == "Bearer token"
    assert req["json"]["total_amount"] == "10.00"
    assert not {"splits", "marketplace_fee", "application_fee"} & req["json"].keys()
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.loja_id == loja_id and checkout.vrtaxaclubbar == 0 and checkout.venda_id == 123
    assert p.loja.vrtaxaprod == Decimal(comissao)


@pytest.mark.parametrize("caso", ["loja_inativa", "provedor_asaas", "ambiente_invalido"])
def test_apple_pay_recusa_loja_ou_ambiente_incompativel(db, checkout_sem_split, monkeypatch, caso):
    p = checkout_sem_split
    if caso == "ambiente_invalido":
        monkeypatch.setattr(pagamentos, "APP_ENV", "test")
    elif caso == "loja_inativa":
        p.loja.sitloja = "INATIVA"
    else:
        p.loja.provedor_pagamento = "ASAAS"
    db.commit()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(pagamentos.pagar_apple_pay_orders(p.payload, db, p.usuario))
    assert exc.value.status_code == 409
    p.post.assert_not_awaited()
    assert db.query(CheckoutMercadoPago).count() == 0


@pytest.mark.parametrize("metodo", ["PIX", "CREDIT_CARD"])
def test_apple_pay_preserva_comissao_pix_e_cartao(db, checkout_sem_split, metodo):
    p = checkout_sem_split
    p.payload.dsmetodopag = metodo
    p.pix.return_value = {"id": 43, "point_of_interaction": {"transaction_data": {"qr_code": "pix"}}}
    p.post.return_value = httpx.Response(201, json={"id": 42, "status": "approved"})
    asyncio.run(pagamentos.pagar_mercado_pago_cliente(p.payload, db, p.usuario))
    assert db.query(CheckoutMercadoPago).one().vrtaxaclubbar == Decimal("0.20")
    if metodo == "PIX":
        assert p.pix.await_args.kwargs["valor_taxa_clubbar"] == Decimal("0.20")
    else:
        assert p.post.await_args.kwargs["json"]["application_fee"] == 0.20


def test_confirmacao_apos_loja_inativa_preserva_isencao_nos_itens(db, checkout_sem_split, monkeypatch):
    p = checkout_sem_split
    p.post.return_value = httpx.Response(201, json=_order(p.ref, "processing", "pending_review"))
    asyncio.run(pagamentos.pagar_apple_pay_orders(p.payload, db, p.usuario))
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.venda_id is None and checkout.vrtaxaclubbar == 0
    p.loja.sitloja = "INATIVA"

    db.execute(CreateTable(PagVenda.__table__, include_foreign_key_constraints=[]))
    db.add(PagVenda(pagvenda_id=42, venda_id=123, dsmetodopag="CREDITO", vrpagvenda=10))
    db.commit()
    gravar = AsyncMock(return_value={"venda_id": 123, "pagvenda_id": 42})
    monkeypatch.setattr(venda_gateway_service, "criar_venda_paga_por_carrinho_gateway",
                        criar_venda_paga_por_carrinho_gateway)
    monkeypatch.setattr(venda_gateway_service, "criar_ou_obter_venda_idempotente", gravar)
    monkeypatch.setattr(venda_gateway_service, "get_carrinho", lambda *_, **__: {"itens": [
        {"produto_id": 71, "qtitcarrinho": 2, "vrprecoprod": 5, "pctaxaitvenda": 2},
    ]})
    monkeypatch.setattr(venda_gateway_service, "set_venda_como_paga", Mock())
    monkeypatch.setattr(venda_gateway_service, "confirmar_uso", Mock())
    monkeypatch.setattr(venda_gateway_service, "gerar_cashback_venda", Mock(return_value=None))
    asyncio.run(pagamentos._aplicar_order_apple_pay(db, checkout, _order(p.ref), origem="WEBHOOK"))
    item, = gravar.await_args.kwargs["carrinho"]["itens"]
    assert item["pctaxaitvenda"] == item["vrtaxaitvenda"] == 0
    assert item["subtotal"] == 10 and checkout.venda_id == 123


@pytest.mark.parametrize("com_categoria", [False, True])
def test_order_aprovada_usa_oauth_e_confirma_uma_vez(db, piloto, monkeypatch, com_categoria):
    if com_categoria:
        for modelo in (Evento, Cardapio, CardapioVersao, Categoria, CardapioVersaoCategoria, CardapioItem):
            db.execute(CreateTable(modelo.__table__, include_foreign_key_constraints=[]))
        db.add(Categoria(categoria_id=15, organizacao_id=1, nmcategoria="Bebidas sem álcool"))
        db.add(CardapioVersaoCategoria(cardapioversaocategoria_id=16, cardapioversao_id=9, categoria_id=15))
        db.add(CardapioItem(cardapioitem_id=21, cardapioversao_id=9, cardapioversaocategoria_id=16,
                           produto_id=71, vrpreco=5))
        db.commit()
        carrinho = pagamentos.get_carrinho()
        carrinho["itens"][0]["cardapioitem_id"] = 21
        monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: carrinho)
    assert piloto.pagar()["status"] == "APPROVED"
    piloto.post.assert_awaited_once()
    assert piloto.post.await_args.args[0].endswith("/v1/orders")
    req = piloto.post.await_args.kwargs
    assert req["headers"]["Authorization"] == "Bearer token"
    assert UUID(req["headers"]["X-Idempotency-Key"]).version == 4
    assert req["headers"]["X-meli-session-id"] == "dispositivo"
    dados = req["json"]
    assert dados["total_amount"] == "10.00"
    assert set(dados) == {
        "type", "processing_mode", "total_amount", "external_reference",
        "payer", "transactions", "items", "description",
    }
    assert dados["description"] == "Água com gás"
    assert dados["external_reference"] == piloto.ref
    assert dados["type"] == "online" and dados["processing_mode"] == "automatic"
    assert dados["payer"]["identification"] == {"type": "CPF", "number": "12345678909"}
    assert dados["payer"]["first_name"] == "Júlia"
    assert dados["payer"]["last_name"] == "de Araújo Silva"
    item = {"external_code": "71", "title": "Água com gás", "description": "Garrafa de 500 ml",
            "quantity": 2, "unit_price": "5.00"}
    if com_categoria:
        item["category_id"] = "bebidas-sem-álcool"
    assert dados["items"] == [item]
    assert "observação privada" not in str(dados)
    assert not {"application_fee", "marketplace_fee", "notification_url"} & dados.keys()
    assert dados["transactions"]["payments"] == [{"amount": "10.00", "payment_method": {
        "id": "visa", "type": "credit_card", "token": "token-ficticio", "installments": 1}}]
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.preference_id == "ORD123" and checkout.payment_id == "PAY123"
    assert checkout.metodo_solicitado == orders.METODO and checkout.venda_id == 123
    status = asyncio.run(pagamentos.consultar_status_checkout_mercado_pago("ORD123", db, {}))
    assert status["status"] == "PAGO"
    piloto.venda.assert_awaited_once()
    piloto.get.assert_not_awaited()


@pytest.mark.parametrize("descricao", [None, "", "  \n\t "])
def test_nome_unico_e_produto_sem_descricao(db, piloto, descricao):
    db.query(Cliente).one().nmcliente = "José"
    produto = db.query(Produto).one()
    produto.nmproduto = "  Água   com gás  "
    produto.dsproduto = descricao
    db.commit()
    piloto.pagar()
    dados = piloto.post.await_args.kwargs["json"]
    assert dados["payer"]["first_name"] == "José"
    assert "last_name" not in dados["payer"]
    assert dados["description"] == "Água com gás"
    assert dados["items"][0]["description"] == dados["items"][0]["title"] == "Água com gás"


@pytest.mark.parametrize("foto, esperada", [
    ("/uploads/produtos/agua.png", "https://api.example.com/uploads/produtos/agua.png"),
    ("https://img.example.com/agua.png", "https://img.example.com/agua.png"),
    (None, None),
    ("   ", None),
    ("https://[", None),
])
def test_apple_pay_envia_a_url_publica_da_foto_cadastrada(db, piloto, monkeypatch, foto, esperada):
    monkeypatch.setenv("PUBLIC_API_BASE_URL", "https://api.example.com")
    db.query(Produto).one().urlfotoproduto = foto
    db.commit()

    assert piloto.pagar()["status"] == "APPROVED"
    item, = piloto.post.await_args.kwargs["json"]["items"]
    if esperada is None:
        assert "picture_url" not in item
    else:
        assert item["picture_url"] == esperada


def test_cashback_preserva_centavos_e_quantidades():
    itens = [
        {"produto_id": 10, "cardapioitem_id": 11, "nmproduto": "Água", "vrunitario": 1, "qtitcarrinho": 3},
        {"produto_id": 20, "cardapioitem_id": 21, "nmproduto": "Sanduíche", "vrunitario": 3, "qtitcarrinho": 1},
        {"produto_id": 30, "nmproduto": "Brinde", "vrunitario": 0, "qtitcarrinho": 1},
    ]
    linhas = orders.montar_itens(
        itens, categorias={11: "bebidas-sem-álcool", 21: "sanduíches"},
        cashback=Decimal("1.00"), valor=Decimal("5.00"),
    )
    assert [(i["external_code"], i["category_id"], i["quantity"], i["unit_price"]) for i in linhas] == [
        ("10", "bebidas-sem-álcool", 2, "0.83"),
        ("10", "bebidas-sem-álcool", 1, "0.84"),
        ("20", "sanduíches", 1, "2.50"),
    ]
    assert sum(Decimal(i["unit_price"]) * i["quantity"] for i in linhas) == Decimal("5.00")


def test_descricao_da_order_lista_os_titulos_sem_repetir_linhas(db, piloto):
    linhas = [
        {"external_code": "71", "title": "Água sem gás", "quantity": 1, "unit_price": "3.99"},
        {"external_code": "71", "title": "Água sem gás", "quantity": 1, "unit_price": "4.00"},
        {"external_code": "72", "title": "Suco", "quantity": 1, "unit_price": "12.00"},
    ]
    checkout = SimpleNamespace(
        valor=Decimal("19.99"), external_reference=piloto.ref,
        loja_id=2, checkout_mercadopago_id=1,
    )
    asyncio.run(orders.criar(
        access_token="token", checkout=checkout, cliente=db.query(Cliente).one(),
        payload=piloto.payload, itens=linhas,
    ))
    dados = piloto.post.await_args.kwargs["json"]
    assert dados["description"] == "Água sem gás, Suco"
    assert dados["items"] == linhas


def test_order_antiga_de_cinco_reais_continua_conciliavel():
    order = _order('ref-antiga')
    order['total_amount'] = '5.00'
    order['transactions']['payments'][0]['amount'] = '5.00'
    checkout = SimpleNamespace(metodo_solicitado=orders.METODO, loja_id=2,
        valor=Decimal('5.00'), vrtaxaclubbar=0, preference_id='ORD123',
        external_reference='ref-antiga', payment_id=None, checkout_mercadopago_id=1)
    resultado = orders.interpretar(order, checkout)
    assert resultado['status'] == 'APPROVED'
    assert resultado['value'] == Decimal('5.00')


def test_total_dos_itens_divergente_bloqueia_antes_de_cobrar(db, piloto, monkeypatch):
    monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: {"carrinho_id": 3, "itens": [
        {"produto_id": 71, "qtitcarrinho": 1, "vrprecoprod": 4.99},
    ]})
    monkeypatch.setattr(pagamentos, "_montar_itens_asaas", lambda items: ([], 5, 0))
    with pytest.raises(HTTPException) as exc:
        piloto.pagar()
    assert exc.value.status_code == 409
    assert db.query(CheckoutMercadoPago).count() == 0
    piloto.post.assert_not_awaited()


@pytest.mark.parametrize("caso", ["ambiente_invalido", "outra_loja", "outro_provedor", "total", "recalculado", "salvo", "pix",
                                  "parcelas", "sem_total", "loja_inativa", "outro_titular"])
def test_compra_incompativel_falha_sem_cobrar(db, piloto, monkeypatch, caso):
    if caso == "ambiente_invalido":
        monkeypatch.setattr(pagamentos, "APP_ENV", "test")
    elif caso == "outra_loja":
        db.get(Loja, 1).vrtaxaprod = 0
        db.commit()
        piloto.payload.loja_id = 1
    elif caso == "sem_total":
        piloto.payload.valor_total_confirmado = None
    elif caso == "loja_inativa":
        piloto.loja.sitloja = "INATIVA"
        db.commit()
    elif caso == "outro_titular":
        piloto.loja.titularfinanceiro_id = 7
        db.commit()
    elif caso == "outro_provedor":
        piloto.loja.provedor_pagamento = "ASAAS"
        db.commit()
    elif caso == "total":
        piloto.payload.valor_total_confirmado = Decimal("5")
    elif caso == "recalculado":
        monkeypatch.setattr(pagamentos, "_montar_itens_asaas", lambda items: ([], 6, 0))
    elif caso == "salvo":
        piloto.payload.usar_cartao_global = True
    elif caso == "pix":
        piloto.payload.dsmetodopag = "PIX"
    else:
        piloto.payload.installments = 2
    with pytest.raises(HTTPException) as exc:
        piloto.pagar()
    assert exc.value.status_code in (409, 422)
    piloto.post.assert_not_awaited()
    piloto.pix.assert_not_awaited()
    assert db.query(CheckoutMercadoPago).count() == 0


@pytest.mark.parametrize("loja", [1, 2])
def test_cartao_comum_permanece_em_payments(db, piloto, loja, monkeypatch):
    for modelo in (Evento, Cardapio, CardapioVersao, Categoria, CardapioVersaoCategoria, CardapioItem):
        db.execute(CreateTable(modelo.__table__, include_foreign_key_constraints=[]))
    db.add(Categoria(categoria_id=15, organizacao_id=1, nmcategoria="Bebidas sem álcool"))
    db.add(CardapioVersaoCategoria(cardapioversaocategoria_id=16, cardapioversao_id=9, categoria_id=15))
    db.add(CardapioItem(cardapioitem_id=21, cardapioversao_id=9, cardapioversaocategoria_id=16,
                       produto_id=71, vrpreco=5))
    db.query(Produto).one().urlfotoproduto = "/uploads/produtos/agua.png"
    db.commit()
    monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: {"carrinho_id": 3, "itens": [{
        "produto_id": 71, "cardapioitem_id": 21, "qtitcarrinho": 2, "vrprecoprod": 5,
        "nmproduto": "Ignorar nome do carrinho", "dsobsitcar": "observação privada",
    }]})
    piloto.payload.loja_id = loja
    piloto.payload.issuer_id = "123"
    piloto.post.return_value = httpx.Response(201, json={"id": 42, "status": "approved"})
    asyncio.run(pagamentos.pagar_mercado_pago_cliente(piloto.payload, db, {}))
    assert piloto.post.await_args.args[0].endswith("/v1/payments")
    assert piloto.post.await_args.kwargs["json"].get("application_fee") == (0.50 if loja == 1 else None)
    dados = piloto.post.await_args.kwargs["json"]
    assert "items" not in dados
    assert dados["additional_info"]["items"] == [{
        "id": "71", "title": "Água com gás", "description": "Garrafa de 500 ml",
        "category_id": "bebidas-sem-álcool", "quantity": 2, "unit_price": 5.0,
    }]
    assert dados["statement_descriptor"] == "CLUBBAR"
    assert dados["issuer_id"] == "123"
    assert dados["payer"]["first_name"] == "Júlia"
    assert dados["payer"]["last_name"] == "de Araújo Silva"


@pytest.mark.parametrize("usar_orders", [False, True])
@pytest.mark.parametrize("cadastro_completo", [False, True])
def test_checkout_envia_dados_do_comprador_e_cabecalho_do_dispositivo(
    db, piloto, monkeypatch, caplog, usar_orders, cadastro_completo,
):
    cliente = db.query(Cliente).one()
    cliente.nrtelcliente = "+5511999990000" if cadastro_completo else "0000"
    cliente.endcliente = "Rua de Cobrança"
    cliente.nrendcliente = "15"
    cliente.cepcliente = "01000-000" if cadastro_completo else None
    cliente.bairrocliente = "Centro"
    cliente.ufcliente = "sp"
    cliente.cidadecliente = "São Paulo"
    cliente.complcliente = "apto. 3"
    db.commit()
    piloto.payload.payer_email = "outro@example.com" if usar_orders else cliente.emailcliente
    piloto.payload.payer_document = "123.456.789-09"
    piloto.payload.device_id = "  sessao-ficticia-privada  "
    requisicoes = []

    def simular(request):
        requisicoes.append(request)
        retorno = _order(piloto.ref) if usar_orders else {"id": 42, "status": "approved"}
        return httpx.Response(201, json=retorno)

    http = AsyncClient(transport=httpx.MockTransport(simular))
    monkeypatch.setattr(http, "post", partial(http.request, "POST"))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: http)
    with caplog.at_level(logging.INFO):
        if usar_orders:
            piloto.pagar()
        else:
            asyncio.run(pagamentos.pagar_mercado_pago_cliente(piloto.payload, db, piloto.usuario))

    req, = requisicoes
    assert req.url.path == ("/v1/orders" if usar_orders else "/v1/payments")
    assert req.headers["X-meli-session-id"] == "sessao-ficticia-privada"
    dados = json.loads(req.content)
    pagador = dados["payer"]
    assert pagador["email"] == cliente.emailcliente
    assert pagador["identification"] == {"type": "CPF", "number": "12345678909"}
    assert pagador["first_name"] == "Júlia"
    assert pagador["last_name"] == "de Araújo Silva"
    contato = pagador if usar_orders else dados.get("additional_info", {}).get("payer", {})
    if not usar_orders:
        assert dados["additional_info"]["items"][0]["title"] == "Água com gás"
        assert "issuer_id" not in dados
    if cadastro_completo:
        assert contato["phone"] == {"area_code": "11", "number": "999990000"}
        esperado = {"zip_code": "01000000", "street_name": "Rua de Cobrança"}
        if usar_orders:
            esperado.update(street_number="15", neighborhood="Centro", state="SP",
                            city="São Paulo", complement="apto. 3")
        else:
            esperado["street_number"] = 15
        assert contato["address"] == esperado
    else:
        assert not {"phone", "address"} & contato.keys()
    assert "cabecalho_dispositivo=presente" in caplog.text
    for privado in ("sessao-ficticia-privada", "999990000", "Rua de Cobrança", "12345678909", cliente.emailcliente):
        assert privado not in caplog.text


def test_apple_pay_nao_usa_cpf_diferente_do_cadastro(db, piloto):
    piloto.payload.payer_document = "98765432100"
    with pytest.raises(HTTPException) as erro:
        piloto.pagar()
    assert erro.value.status_code == 422
    assert "CPF informado" in erro.value.detail
    piloto.post.assert_not_awaited()
    assert db.query(CheckoutMercadoPago).count() == 0


@pytest.mark.parametrize("salvo", [False, True])
@pytest.mark.parametrize("cpf_cadastrado", [None, "12345678909"])
def test_pagamento_cartao_envia_dados_do_titular_sem_alterar_perfil(
    db, piloto, monkeypatch, salvo, cpf_cadastrado,
):
    from app.services import mercado_pago_cartao_global as cofre
    from app.services.mercado_pago_comprador import DadosCartao

    dados_titular = DadosCartao(email="titular@example.com", cpf="98765432100")
    cliente = db.query(Cliente).one()
    cliente.nrcpfcliente = cpf_cadastrado
    db.commit()
    perfil = (cliente.emailcliente, cliente.nrcpfcliente)
    piloto.post.return_value = httpx.Response(201, json={"id": 42, "status": "approved"})
    if salvo:
        piloto.payload.usar_cartao_global = True
        piloto.payload.cartao_salvo_id = "cartao-salvo"
        vinculo = SimpleNamespace(customer_id="cliente-no-cofre")
        monkeypatch.setattr(cofre, "credencial_central", AsyncMock(return_value=("token", "central", "chave")))
        monkeypatch.setattr(cofre, "buscar", Mock(return_value=vinculo))
        buscar_dados = Mock(return_value=dados_titular)
        monkeypatch.setattr(cofre, "dados_do_cartao", buscar_dados)
    else:
        piloto.payload.payer_email = dados_titular.email
        piloto.payload.payer_document = dados_titular.cpf

    asyncio.run(pagamentos.pagar_mercado_pago_cliente(piloto.payload, db, piloto.usuario))
    pagador = piloto.post.await_args.kwargs["json"]["payer"]
    assert pagador["email"] == dados_titular.email
    assert pagador["identification"] == {"type": "CPF", "number": dados_titular.cpf}
    assert "first_name" not in pagador
    if salvo:
        buscar_dados.assert_called_once_with(db, vinculo, "cartao-salvo")
        assert pagador["id"] == vinculo.customer_id
    assert (cliente.emailcliente, cliente.nrcpfcliente) == perfil


def test_apple_pay_omite_cabecalho_invalido_sem_registrar_o_valor(db, piloto, caplog):
    piloto.payload.device_id = "sessao\r\ninvalida"
    with caplog.at_level(logging.INFO):
        piloto.pagar()
    assert "X-meli-session-id" not in piloto.post.await_args.kwargs["headers"]
    assert "cabecalho_dispositivo=ausente" in caplog.text
    assert "sessao" not in caplog.text


def test_recusa_e_reenvio_da_mesma_autorizacao(db, piloto, caplog):
    piloto.post.return_value = httpx.Response(402, json=_order(piloto.ref, "failed", "high_risk"))
    assert piloto.pagar()["status"] == "REJECTED"
    with pytest.raises(HTTPException):
        piloto.pagar()
    piloto.post.assert_awaited_once()
    piloto.venda.assert_not_awaited()
    assert "token-ficticio" not in caplog.text
    assert "high_risk" in caplog.text
    assert db.query(CheckoutMercadoPago).one().status == "REJECTED"


def test_campo_nao_suportado_nao_cobra_novamente_nem_expoe_dados(db, piloto, caplog):
    piloto.post.return_value = httpx.Response(400, json={"errors": [{
        "code": "unsupported_properties", "message": "Unsupported properties: currency_id",
        "details": ["token-ficticio", "teste@example.com", "12345678909",
                    "payer.first_name Júlia", "payer.last_name Araújo", "items.title Água"],
    }]})
    with pytest.raises(HTTPException) as exc:
        piloto.pagar()
    assert exc.value.status_code == 422
    assert "currency_id" not in piloto.post.await_args.kwargs["json"]
    assert "currency_id" in caplog.text
    assert all(v in caplog.text for v in ("first_name", "last_name", "items", "title"))
    assert not any(v in caplog.text for v in ("token-ficticio", "teste@example.com", "12345678909", "Júlia", "Araújo", "Água"))
    assert db.query(CheckoutMercadoPago).one().status == "REJECTED"
    piloto.post.assert_awaited_once()
    piloto.venda.assert_not_awaited()


def test_recusa_sem_identificador_e_definitiva(db, piloto):
    piloto.post.return_value = httpx.Response(402, json={"errors": [{"code": "failed"}]})
    assert piloto.pagar()["status"] == "REJECTED"
    assert db.query(CheckoutMercadoPago).one().payment_id is None
    piloto.venda.assert_not_awaited()


@pytest.mark.parametrize("metodo, bandeira, chave_causa", [
    ("visa", "visa", "cause"), ("dado-inesperado", "desconhecida", "details"),
])
def test_order_422_sem_id_fecha_tentativa_sem_reenviar_token(db, piloto, caplog, metodo, bandeira, chave_causa):
    piloto.payload.payment_method_id = metodo
    request_id = "ea28afa8-4071-453a-95f6-c14fc12345f2"
    piloto.post.return_value = httpx.Response(422, json={
        "error": "unprocessable_content",
        "message": "The following transactions failed: cartão 4111111111111111",
        "status": 422,
        "code": "4111111111111111",
        chave_causa: [{
            "code": "invalid_card_token",
            "field": "transactions.payments[0].payment_method.token",
            "message": "Invalid card token: token-ficticio teste@example.com 12345678909",
        }],
    }, headers={"x-request-id": request_id})

    assert piloto.pagar()["status"] == "REJECTED"
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.status == "REJECTED"
    assert checkout.payment_id is None and checkout.venda_id is None
    with pytest.raises(HTTPException) as exc:
        piloto.pagar()
    assert exc.value.status_code == 409
    piloto.post.assert_awaited_once()
    piloto.venda.assert_not_awaited()
    diagnostico = next(mensagem for mensagem in caplog.messages if "MP_APPLE_PAY_422" in mensagem)
    assert f"bandeira={bandeira}" in diagnostico
    assert f"request_id={request_id}" in diagnostico
    assert "invalid_card_token" in diagnostico
    assert "payment_method.token" in diagnostico
    assert json.loads(diagnostico.split(" resposta=", 1)[1]) == {
        "message": "the following transactions failed",
        "error": "unprocessable_content",
        "status": 422,
        "cause": [{
            "code": "invalid_card_token",
            "message": "invalid card token",
            "fields": ["payment_method.token"],
        }],
    }
    assert not any(valor in caplog.text for valor in (
        "token-ficticio", "teste@example.com", "12345678909", "dado-inesperado", "4111111111111111",
    ))


def test_order_422_omite_texto_livre_e_request_id_que_repete_token(db, piloto, caplog):
    token = "0642dd7e-844e-43e8-a5a7-974cb5a0443b"
    piloto.payload.card_token = token
    piloto.post.return_value = httpx.Response(422, json={
        "error": "SEGREDO_RETornado",
        "message": "NOME_SOBRENOME",
        "status": "123.456.789-09",
        "cause": {"code": "987", "description": token, "field": "payer.phone.number"},
    }, headers={"x-request-id": token})

    assert piloto.pagar()["status"] == "REJECTED"
    diagnostico = next(mensagem for mensagem in caplog.messages if "MP_APPLE_PAY_422" in mensagem)
    assert "request_id=indisponivel" in diagnostico
    assert json.loads(diagnostico.split(" resposta=", 1)[1]) == {
        "message": "[omitido]",
        "error": "[omitido]",
        "status": "[omitido]",
        "cause": [{"code": "[omitido]", "message": "[omitido]", "fields": ["payer.phone.number"]}],
    }
    assert not any(valor in caplog.text for valor in (
        token, "SEGREDO_RETornado", "NOME_SOBRENOME", "123.456.789-09", "987",
    ))


def test_order_422_com_id_preserva_a_ordem_do_mercado_pago(db, piloto):
    piloto.post.return_value = httpx.Response(422, json={
        "data": _order(piloto.ref, "failed", "invalid_card_token"),
    })
    assert piloto.pagar()["status"] == "REJECTED"
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.preference_id == "ORD123" and checkout.payment_id == "PAY123"
    piloto.post.assert_awaited_once()
    piloto.venda.assert_not_awaited()


def test_estorno_apple_pay_nao_vai_para_api_legacy():
    from app.routers.entregas import _conta_original_mercado_pago
    pagamento = SimpleNamespace(lojamercadopago_id=1, reference_id="MP-AP-teste")
    with pytest.raises(HTTPException) as exc:
        _conta_original_mercado_pago(None, None, pagamento, "PAY123")
    assert exc.value.status_code == 409
    assert _conta_original_mercado_pago(None, None, pagamento, "123") == 1


@pytest.mark.parametrize("caso", ["valor", "pago", "referencia", "moeda", "currency", "transacao", "detalhe", "status"])
def test_nao_entrega_sem_correspondencia_integral(db, piloto, caso):
    order = _order(piloto.ref)
    if caso == "valor":
        order["transactions"]["payments"][0]["amount"] = "4.99"
    elif caso == "pago":
        order["total_paid_amount"] = "4.99"
    elif caso == "referencia":
        order["external_reference"] = "outra"
    elif caso == "moeda":
        order["currency_id"] = "USD"
    elif caso == "currency":
        order["currency"] = "USD"
    elif caso == "transacao":
        order["transactions"]["payments"].append({})
    elif caso == "detalhe":
        order["transactions"]["payments"][0]["status_detail"] = "waiting_capture"
    else:
        order["status"] = "processing"
    piloto.post.return_value = httpx.Response(201, json=order)
    if caso in {"detalhe", "status"}:
        assert piloto.pagar()["status"] == "PENDING"
    else:
        with pytest.raises(HTTPException) as exc:
            piloto.pagar()
        assert exc.value.status_code == 502
    piloto.venda.assert_not_awaited()
    assert db.query(CheckoutMercadoPago).one().venda_id is None


def test_timeout_bloqueia_outra_cobranca_e_recupera_por_referencia(db, piloto):
    piloto.post.side_effect = httpx.ReadTimeout("timeout")
    assert piloto.pagar()["status"] == "PENDING"
    piloto.payload.card_token = "outro-token"
    with pytest.raises(HTTPException):
        piloto.pagar()
    with pytest.raises(HTTPException):
        asyncio.run(pagamentos.pagar_mercado_pago_cliente(piloto.payload, db, {}))
    piloto.get.side_effect = [httpx.Response(200, json={"data": [_order(piloto.ref)]}),
                              httpx.Response(200, json=_order(piloto.ref))]
    res = asyncio.run(pagamentos.consultar_status_checkout_mercado_pago_por_referencia(piloto.ref, db, {}))
    assert res["status"] == "PAGO" and res["pagamento_id"] == "ORD123"
    assert piloto.get.await_args.args[0].endswith("/v1/orders/ORD123")
    piloto.post.assert_awaited_once()
    piloto.venda.assert_awaited_once()


@pytest.mark.parametrize("loja_id", [1, 2])
def test_webhook_exige_assinatura_e_consulta_order_mesmo_com_evento_duplicado(db, piloto, monkeypatch, loja_id):
    if loja_id == 1:
        _trocar_loja(db, piloto)
    piloto.post.return_value = httpx.Response(201, json=_order(piloto.ref, "processing", "pending_review"))
    assert piloto.pagar()["status"] == "PENDING"
    monkeypatch.setattr(webhook, "MERCADO_PAGO_WEBHOOK_SECRET", "segredo")
    monkeypatch.setattr(webhook, "SessionLocal", lambda: db)
    monkeypatch.setattr(webhook, "obter_token_loja", AsyncMock(return_value=("oauth", SimpleNamespace(mercadopago_user_id=8))))
    def evento(chave, recebedor="8"):
        request = _request("type=order&data.id=ORD123", "id:ord123;ts:123;", chave)
        request.json = AsyncMock(return_value={"type": "order", "user_id": recebedor, "data": {
            "external_reference": piloto.ref, "id": "ORD123", "status": "processed"}})
        return asyncio.run(webhook.receber_webhook_mercado_pago(request))
    with pytest.raises(HTTPException) as exc:
        evento("errada")
    assert exc.value.status_code == 401
    assert evento("segredo", "7")["ignorado"] is True
    piloto.get.assert_not_awaited()
    assert evento("segredo")["status"] == "PAGO"
    assert evento("segredo")["status"] == "PAGO"
    assert webhook.obter_token_loja.await_args.args[1:] == (loja_id, 9)
    piloto.venda.assert_awaited_once()
