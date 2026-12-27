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


def _payment(ref, status="approved", detalhe="accredited", valor="10.00"):
    return {
        "id": 123, "external_reference": ref, "transaction_amount": float(valor),
        "currency_id": "BRL", "status": status, "status_detail": detalhe,
        "payment_type_id": "credit_card", "payment_method_id": "visa",
    }


def _checkout_historico(db, piloto):
    checkout = CheckoutMercadoPago(
        lojamercadopago_id=9, carrinho_id=3, cliente_id=2, loja_id=piloto.payload.loja_id,
        preference_id="ORD123", payment_id="PAY123", external_reference=piloto.ref,
        status="PENDING", metodo_solicitado=orders.METODO, valor=Decimal("10.00"),
        vrcashbackusado=0, vrtaxaclubbar=0,
    )
    db.add(checkout)
    db.commit()
    return checkout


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
    post = AsyncMock(return_value=httpx.Response(201, json=_payment(ref)))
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
    piloto.post.return_value = httpx.Response(201, json=_payment(piloto.ref, valor=valor))
    assert piloto.pagar()["status"] == "APPROVED"
    assert piloto.post.await_args.kwargs["json"]["transaction_amount"] == float(valor)
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.loja_id == 1 and checkout.valor == Decimal(valor) and checkout.vrtaxaclubbar == 0
    piloto.venda.assert_awaited_once()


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
def checkout_oauth(db, piloto, monkeypatch):
    monkeypatch.setattr(pagamentos, "exigir_cliente_autenticado", exigir_cliente_autenticado)
    monkeypatch.setattr(pagamentos, "MERCADO_PAGO_PUBLIC_KEY", "publica")
    db.execute(CreateTable(LojaMercadoPago.__table__, include_foreign_key_constraints=[]))
    db.add(LojaMercadoPago(organizacao_id=1, titularfinanceiro_id=8, ambiente="production",
                          statusintegracao="ATIVA", access_token_criptografado="token-ficticio"))
    piloto.loja.vrtaxaprod = Decimal("2.00")
    db.commit()
    return piloto


def test_stripe_ativo_substitui_as_duas_opcoes_antigas_de_apple_pay(db, checkout_oauth, monkeypatch):
    p = checkout_oauth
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
    db, checkout_oauth, monkeypatch,
):
    p = checkout_oauth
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
    assert p.post.await_args.args[0].endswith('/v1/payments')
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.vrtaxaclubbar == Decimal('0.20')
    assert checkout.venda_id == 123
    p.venda.assert_awaited_once()
    configurar_stripe.assert_not_called()


@pytest.mark.parametrize("ambiente", ["production", "development"])
@pytest.mark.parametrize(("loja_id", "comissao", "valor"), [
    (2, "2.00", "10.00"), (8, "2.00", "6.00"), (11, "0.00", "10.00"), (12, "3.00", "10.00"),
])
def test_apple_pay_usando_comissao_de_cada_loja(
    db, checkout_oauth, loja_id, comissao, valor, ambiente, monkeypatch
):
    p = checkout_oauth
    monkeypatch.setattr(pagamentos, "APP_ENV", ambiente)
    db.query(LojaMercadoPago).one().ambiente = ambiente
    p.loja.loja_id = loja_id
    p.loja.vrtaxaprod = Decimal(comissao)
    p.payload.loja_id = loja_id
    p.payload.valor_total_confirmado = Decimal(valor)
    db.query(Carrinho).one().loja_id = loja_id
    db.commit()
    monkeypatch.setattr(pagamentos, "get_carrinho", lambda *_: {"carrinho_id": 3, "itens": [{
        "produto_id": 71, "qtitcarrinho": 1, "vrprecoprod": float(valor),
    }]})
    p.post.return_value = httpx.Response(201, json=_payment(p.ref, valor=valor))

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
    assert p.post.await_args.args[0].endswith("/v1/payments")
    req = p.post.await_args.kwargs
    assert req["headers"]["Authorization"] == "Bearer token"
    assert req["json"]["transaction_amount"] == float(valor)
    taxa = (Decimal(comissao) * Decimal(valor) / 100).quantize(Decimal("0.01"))
    assert req["json"].get("application_fee", 0) == float(taxa)
    assert not {"splits", "marketplace_fee"} & req["json"].keys()
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.loja_id == loja_id and checkout.vrtaxaclubbar == taxa and checkout.venda_id == 123
    assert p.loja.vrtaxaprod == Decimal(comissao)


@pytest.mark.parametrize("caso", ["loja_inativa", "provedor_asaas", "ambiente_invalido"])
def test_apple_pay_recusa_loja_ou_ambiente_incompativel(db, checkout_oauth, monkeypatch, caso):
    p = checkout_oauth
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
def test_apple_pay_preserva_comissao_pix_e_cartao(db, checkout_oauth, metodo):
    p = checkout_oauth
    p.payload.dsmetodopag = metodo
    p.pix.return_value = {"id": 43, "point_of_interaction": {"transaction_data": {"qr_code": "pix"}}}
    p.post.return_value = httpx.Response(201, json={"id": 42, "status": "approved"})
    asyncio.run(pagamentos.pagar_mercado_pago_cliente(p.payload, db, p.usuario))
    assert db.query(CheckoutMercadoPago).one().vrtaxaclubbar == Decimal("0.20")
    if metodo == "PIX":
        assert p.pix.await_args.kwargs["valor_taxa_clubbar"] == Decimal("0.20")
    else:
        assert p.post.await_args.kwargs["json"]["application_fee"] == 0.20


def test_confirmacao_apos_loja_inativa_preserva_isencao_nos_itens(db, checkout_oauth, monkeypatch):
    p = checkout_oauth
    checkout = _checkout_historico(db, p)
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
def test_apple_pay_aprovado_usa_oauth_e_confirma_uma_vez(db, piloto, monkeypatch, com_categoria):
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
    assert piloto.post.await_args.args[0].endswith("/v1/payments")
    req = piloto.post.await_args.kwargs
    assert req["headers"]["Authorization"] == "Bearer token"
    assert UUID(req["headers"]["X-Idempotency-Key"]).version == 5
    assert req["headers"]["X-meli-session-id"] == "dispositivo"
    dados = req["json"]
    assert dados["transaction_amount"] == 10.0
    assert dados["external_reference"] == piloto.ref
    assert dados["token"] == "token-ficticio"
    assert dados["installments"] == 1 and dados["payment_method_id"] == "visa"
    assert dados["payer"]["identification"] == {"type": "CPF", "number": "12345678909"}
    assert dados["payer"]["first_name"] == "Júlia"
    assert dados["payer"]["last_name"] == "de Araújo Silva"
    item = {"id": "71", "title": "Água com gás", "description": "Garrafa de 500 ml",
            "quantity": 2, "unit_price": 5.0}
    if com_categoria:
        item["category_id"] = "bebidas-sem-álcool"
    assert dados["additional_info"]["items"] == [item]
    assert "observação privada" not in str(dados)
    assert not {"application_fee", "marketplace_fee"} & dados.keys()
    checkout = db.query(CheckoutMercadoPago).one()
    assert checkout.preference_id == checkout.payment_id == "123"
    assert checkout.metodo_solicitado == orders.METODO_PAYMENTS and checkout.venda_id == 123
    status = asyncio.run(pagamentos.consultar_status_checkout_mercado_pago("123", db, {}))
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
    item, = dados["additional_info"]["items"]
    assert item["description"] == item["title"] == "Água com gás"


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
    item, = piloto.post.await_args.kwargs["json"]["additional_info"]["items"]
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
    linhas = orders.montar_itens_payments(
        itens, categorias={11: "bebidas-sem-álcool", 21: "sanduíches"},
        cashback=Decimal("1.00"), valor=Decimal("5.00"),
    )
    assert [(i["id"], i["category_id"], i["quantity"], i["unit_price"]) for i in linhas] == [
        ("10", "bebidas-sem-álcool", 2, 0.83),
        ("10", "bebidas-sem-álcool", 1, 0.84),
        ("20", "sanduíches", 1, 2.50),
    ]
    assert sum(Decimal(str(i["unit_price"])) * i["quantity"] for i in linhas) == Decimal("5.00")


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
    db.get(Loja, loja).titularfinanceiro_id = 8
    db.commit()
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


@pytest.mark.parametrize("apple_pay", [False, True])
@pytest.mark.parametrize("cadastro_completo", [False, True])
def test_checkout_envia_dados_do_comprador_e_cabecalho_do_dispositivo(
    db, piloto, monkeypatch, caplog, apple_pay, cadastro_completo,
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
    piloto.payload.payer_email = "outro@example.com" if apple_pay else cliente.emailcliente
    piloto.payload.payer_document = "123.456.789-09"
    piloto.payload.device_id = "  sessao-ficticia-privada  "
    requisicoes = []

    def simular(request):
        requisicoes.append(request)
        retorno = _payment(piloto.ref) if apple_pay else {"id": 42, "status": "approved"}
        return httpx.Response(201, json=retorno)

    http = AsyncClient(transport=httpx.MockTransport(simular))
    monkeypatch.setattr(http, "post", partial(http.request, "POST"))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: http)
    with caplog.at_level(logging.INFO):
        if apple_pay:
            piloto.pagar()
        else:
            asyncio.run(pagamentos.pagar_mercado_pago_cliente(piloto.payload, db, piloto.usuario))

    req, = requisicoes
    assert req.url.path == "/v1/payments"
    assert req.headers["X-meli-session-id"] == "sessao-ficticia-privada"
    dados = json.loads(req.content)
    pagador = dados["payer"]
    assert pagador["email"] == cliente.emailcliente
    assert pagador["identification"] == {"type": "CPF", "number": "12345678909"}
    assert pagador["first_name"] == "Júlia"
    assert pagador["last_name"] == "de Araújo Silva"
    contato = dados["additional_info"].get("payer", {})
    assert dados["additional_info"]["items"][0]["title"] == "Água com gás"
    assert "issuer_id" not in dados
    if cadastro_completo:
        assert contato["phone"] == {"area_code": "11", "number": "999990000"}
        assert contato["address"] == {
            "zip_code": "01000000", "street_name": "Rua de Cobrança", "street_number": 15,
        }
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
    piloto.post.return_value = httpx.Response(201, json=_payment(piloto.ref, "rejected", "cc_rejected_high_risk"))
    with caplog.at_level(logging.INFO):
        assert piloto.pagar()["status"] == "REJECTED"
    with pytest.raises(HTTPException):
        piloto.pagar()
    piloto.post.assert_awaited_once()
    piloto.venda.assert_not_awaited()
    assert "token-ficticio" not in caplog.text
    assert "high_risk" in caplog.text
    assert db.query(CheckoutMercadoPago).one().status == "REJECTED"


@pytest.mark.parametrize("codigo", [400, 402, 422])
def test_recusa_http_sem_id_fecha_tentativa_sem_reenviar_token(db, piloto, caplog, codigo):
    piloto.post.return_value = httpx.Response(codigo, json={
        "error": "bad_request", "message": "token-ficticio teste@example.com",
        "cause": [{"code": "invalid_card_token", "description": "12345678909"}],
    })
    with pytest.raises(HTTPException) as exc:
        piloto.pagar()
    assert exc.value.status_code == 422
    assert db.query(CheckoutMercadoPago).one().status == "REJECTED"
    assert db.query(CheckoutMercadoPago).one().payment_id is None
    with pytest.raises(HTTPException):
        piloto.pagar()
    piloto.post.assert_awaited_once()
    piloto.venda.assert_not_awaited()
    for valor in ("token-ficticio", "teste@example.com", "12345678909"):
        assert valor not in caplog.text


@pytest.mark.parametrize("apple_pay", [False, True])
def test_sem_oauth_ativo_bloqueia_antes_de_criar_checkout(db, checkout_oauth, monkeypatch, apple_pay):
    from app.services import mercado_pago_service

    p = checkout_oauth
    db.query(LojaMercadoPago).one().statusintegracao = "INATIVA"
    db.commit()
    monkeypatch.setattr(mercado_pago_service, "APP_ENV", "production")
    monkeypatch.setattr(pagamentos, "obter_token_mercado_pago_loja", mercado_pago_service.obter_token_loja)
    rota = pagamentos.pagar_apple_pay_orders if apple_pay else pagamentos.pagar_mercado_pago_cliente

    with pytest.raises(HTTPException) as exc:
        asyncio.run(rota(p.payload, db, p.usuario))
    assert exc.value.status_code == 409
    assert exc.value.detail == pagamentos.MENSAGEM_SPLIT_SEM_OAUTH
    assert db.query(CheckoutMercadoPago).count() == 0
    p.post.assert_not_awaited()


@pytest.mark.parametrize("status", [401, 403])
def test_oauth_recusado_pelo_provedor_encerra_checkout(db, checkout_oauth, status):
    p = checkout_oauth
    p.post.return_value = httpx.Response(status, json={"error": "unauthorized"})
    with pytest.raises(HTTPException) as exc:
        p.pagar()
    assert exc.value.status_code == 409
    assert exc.value.detail == pagamentos.MENSAGEM_SPLIT_SEM_OAUTH
    assert db.query(CheckoutMercadoPago).one().status == "REJECTED"
    p.post.assert_awaited_once()
    p.venda.assert_not_awaited()


@pytest.mark.parametrize("diferenca", ["transaction_amount", "external_reference", "currency_id"])
def test_pagamento_aprovado_divergente_nao_libera_venda(db, piloto, diferenca):
    resposta = _payment(piloto.ref)
    resposta[diferenca] = {"transaction_amount": 9.99, "external_reference": "outra", "currency_id": "USD"}[diferenca]
    piloto.post.return_value = httpx.Response(201, json=resposta)
    assert piloto.pagar()["status"] == "PENDING"
    assert db.query(CheckoutMercadoPago).one().venda_id is None
    piloto.venda.assert_not_awaited()


def test_estorno_apple_pay_nao_vai_para_api_legacy():
    from app.routers.entregas import _conta_original_mercado_pago
    pagamento = SimpleNamespace(lojamercadopago_id=1, reference_id="MP-AP-teste")
    with pytest.raises(HTTPException) as exc:
        _conta_original_mercado_pago(None, None, pagamento, "PAY123")
    assert exc.value.status_code == 409
    assert _conta_original_mercado_pago(None, None, pagamento, "123") == 1


@pytest.mark.parametrize("caso", ["valor", "pago", "referencia", "moeda", "currency", "transacao", "detalhe", "status"])
def test_order_historica_nao_entrega_sem_correspondencia_integral(db, piloto, caso):
    checkout = _checkout_historico(db, piloto)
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
    if caso in {"detalhe", "status"}:
        assert orders.interpretar(order, checkout)["status"] == "PENDING"
    else:
        with pytest.raises(HTTPException) as exc:
            orders.interpretar(order, checkout)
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
    piloto.get.return_value = httpx.Response(200, json={"results": [_payment(piloto.ref)]})
    res = asyncio.run(pagamentos.consultar_status_checkout_mercado_pago_por_referencia(piloto.ref, db, {}))
    assert res["status"] == "PAGO" and res["pagamento_id"] == "123"
    assert piloto.get.await_args.args[0].endswith("/v1/payments/search")
    assert piloto.get.await_args.kwargs["params"]["external_reference"] == piloto.ref
    piloto.post.assert_awaited_once()
    piloto.venda.assert_awaited_once()


@pytest.mark.parametrize("loja_id", [1, 2])
def test_webhook_exige_assinatura_e_consulta_order_mesmo_com_evento_duplicado(db, piloto, monkeypatch, loja_id):
    if loja_id == 1:
        _trocar_loja(db, piloto)
    _checkout_historico(db, piloto)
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
