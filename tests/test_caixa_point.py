import json
from contextlib import nullcontext
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import BigInteger, create_engine, inspect
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra os modelos usados na API.
from app.database import Base
from app.models.beneficio_produto import (
    BeneficioProdutoCampanha, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem, BeneficioProdutoResgate,
)
from app.models.caixa_point import (
    CaixaEstoque, CaixaImpressaoPoint, CaixaPagamentoPoint, CaixaTerminalPoint, CaixaTerminalPointHistorico,
)
from app.models.carrinho import Carrinho
from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioVersao
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.cliente import Cliente
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.lojamercadopago import LojaMercadoPago
from app.models.pagvenda import PagVenda
from app.models.produto import Produto
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.venda import Venda
from app.routers import caixa, mercado_pago_webhook as webhook
from app.services import caixa_point_service as caixa_point, mercado_pago_point as point
from app.services import caixa_impressao_point as impressao
from app.services.extrato_mercado_pago_point import caixas_point_da_conta, pagamentos_presenciais_sem_checkout
from app.services.ingresso_qrcode_service import dados_qr_produto, gerar_qr_png


@compiles(BigInteger, "sqlite")
def _bigint_sqlite(_tipo, _compiler, **_kwargs):
    return "INTEGER"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_terminal_desassocia_e_preserva_o_historico_ao_mudar_de_loja(monkeypatch):
    engine = create_engine("sqlite://")
    modelos = (Loja, LojaMercadoPago, CheckoutMercadoPago, CaixaPagamentoPoint, CaixaEstoque,
               CaixaTerminalPoint, CaixaTerminalPointHistorico)
    Base.metadata.create_all(engine, tables=[modelo.__table__ for modelo in modelos])
    usuario = {"role": "usuario", "dscargo": "ADMIN", "organizacao_id": 1}
    terminal = {"id": "POINT_TESTE", "operating_mode": "PDV", "store_id": "50", "pos_id": "51"}
    encerramento = datetime(2026, 12, 27, 11, 0)
    with Session(engine) as db:
        conta = LojaMercadoPago(lojamercadopago_id=3, organizacao_id=1, mercadopago_user_id="777",
                              ambiente="production", statusintegracao="ATIVA")
        checkout = CheckoutMercadoPago(
            checkout_mercadopago_id=11, loja_id=10, cliente_id=1, lojamercadopago_id=3,
            preference_id="point-11", external_reference="point-11", status="PENDENTE", valor=35,
        )
        db.add_all([
            conta, checkout,
            Loja(loja_id=10, organizacao_id=1, nmloja="Loja A", cpfcnpjloja="a"),
            Loja(loja_id=12, organizacao_id=1, nmloja="Loja B", cpfcnpjloja="b"),
            CaixaTerminalPoint(loja_id=10, lojamercadopago_id=3, terminal_id=terminal["id"],
                               mp_store_id="50", mp_pos_id="51"),
            CaixaPagamentoPoint(checkout_id=11, usuario_id=5, terminal_id=terminal["id"],
                                itens=[], ultimo_envio=encerramento),
            CaixaEstoque(loja_id=10, produto_id=5, saldo=7, reservado=0),
        ])
        db.commit()
        credencial = AsyncMock(return_value=("token-ficticio", conta))
        monkeypatch.setattr(caixa_point, "credencial_point", credencial)
        monkeypatch.setattr(point, "listar_terminais", AsyncMock(return_value=[terminal]))
        monkeypatch.setattr(caixa_point, "_agora_utc", lambda: encerramento)
        assert caixa.obter_terminal(10, usuario, db) == {"terminal_id": terminal["id"]}
        with pytest.raises(HTTPException, match="resultado da cobrança"):
            caixa.desassociar_terminal(10, terminal["id"], usuario, db)
        db.rollback()
        checkout.status = "PAGO"
        db.commit()
        with pytest.raises(HTTPException, match="terminal da loja mudou"):
            caixa.desassociar_terminal(10, "OUTRO_TERMINAL", usuario, db)
        db.rollback()
        with pytest.raises(HTTPException) as erro:
            caixa.desassociar_terminal(10, terminal["id"], dict(usuario, loja_id=12), db)
        assert erro.value.status_code == 403

        for _ in range(2):
            assert caixa.desassociar_terminal(10, terminal["id"], usuario, db) == {"terminal_id": None}
        db.rollback()
        assert caixa.obter_terminal(10, usuario, db) == {"terminal_id": None}
        assert db.get(CaixaEstoque, (10, 5)).saldo == 7
        assert db.get(CheckoutMercadoPago, 11).status == "PAGO"
        credencial.assert_not_awaited()
        anterior = db.query(CaixaTerminalPointHistorico).one()
        assert (anterior.loja_id, anterior.dtinicio, anterior.dtfim) == (10, None, encerramento)

        monkeypatch.setattr(caixa_point, "_agora_utc", lambda: encerramento + timedelta(hours=1))
        novo = caixa.CaixaTerminalIn(terminal_id=terminal["id"])
        for _ in range(2):
            assert await caixa.configurar_terminal(12, novo, usuario, db) == {"terminal_id": terminal["id"]}
        assert db.query(CaixaTerminalPointHistorico).count() == 2
        vinculos = caixas_point_da_conta(db, conta)
        pagamentos = [
            {"id": numero, "collector_id": 777, "store_id": "50", "pos_id": "51",
             "date_created": data, "status": "approved", "point_of_interaction": {"type": "INSTORE"}}
            for numero, data in enumerate([
                "2026-12-27T10:59:00Z", "2026-12-27T11:30:00Z", "2026-12-27T12:01:00Z",
            ], start=1)
        ]
        linhas = pagamentos_presenciais_sem_checkout(db, pagamentos, conta, vinculos, {10, 12})
        assert [(linha.pagamento["id"], linha.loja_id) for linha in linhas] == [(1, 10), (3, 12)]
    engine.dispose()


def _ordem(status):
    return {
        "id": "ORD00001111222233334444555566",
        "type": "point",
        "external_reference": "CBPOINTfixture",
        "config": {"point": {"terminal_id": "NEWLAND_N950__TEST001"}},
        "status": status,
        "status_detail": "accredited" if status == "processed" else status,
        "transactions": {"payments": [{
            "id": "PAYTESTE",
            "status": status,
            "status_detail": "accredited" if status == "processed" else status,
            "paid_amount": "30.00",
            "payment_method": {"type": "credit_card"},
        }]},
    }


def test_fila_de_impressao_e_criada_no_startup_da_api(monkeypatch, request):
    engine = create_engine("sqlite://")
    request.addfinalizer(engine.dispose)
    CaixaPagamentoPoint.__table__.create(engine)
    thread = Mock()
    monkeypatch.setattr(impressao, "engine", engine)
    monkeypatch.setattr(impressao, "_thread", None)
    monkeypatch.setattr(impressao, "threading", SimpleNamespace(Thread=Mock(return_value=thread)))
    impressao.iniciar()
    assert inspect(engine).has_table(CaixaImpressaoPoint.__tablename__)
    thread.start.assert_called_once_with()


@pytest.mark.anyio
@pytest.mark.parametrize("loja_id, status_final, trocar_vinculo, status_ficha_alternativa", [
    (10, "processed", False, "processed"),
    (20, "processed", False, "expired"),
    (20, "failed", False, "processed"),
    (20, "processed", True, "processed"),
])
async def test_fichas_unitarias_da_point(
    monkeypatch, request, loja_id, status_final, trocar_vinculo, status_ficha_alternativa,
):
    engine = create_engine("sqlite://")
    request.addfinalizer(engine.dispose)
    modelos = (
        Loja, Carrinho, ItCarrinho, CheckoutMercadoPago, CaixaEstoque, CaixaPagamentoPoint,
        CaixaTerminalPoint, Venda, PagVenda, ItVenda, BeneficioProdutoCampanha,
        BeneficioProdutoResgate, CaixaImpressaoPoint,
    )
    Base.metadata.create_all(engine, tables=[modelo.__table__ for modelo in modelos])
    terminal_id = f"NEWLAND_N950__TEST{loja_id}"
    outra_loja_id = 20 if loja_id == 10 else 10
    requisicoes = []
    acoes = {}
    consultas = {}
    finalizadas = {}
    cliente_real = httpx.AsyncClient

    def responder(requisicao):
        if requisicao.method == "GET":
            acao_id = requisicao.url.path.removeprefix("/terminals/v1/actions/")
            assert acao_id in acoes and acao_id not in finalizadas
            primeira_consulta = acao_id not in consultas
            consultas[acao_id] = True
            desfechos = {"ACAO-3": "expired", "ACAO-4": status_ficha_alternativa}
            status = "on_terminal" if primeira_consulta else desfechos.get(acao_id, "processed")
            if not primeira_consulta:
                finalizadas[acao_id] = status
            return httpx.Response(200, json={
                "id": acao_id, "type": "print", "status": status,
                "external_reference": json.loads(acoes[acao_id].content)["external_reference"],
                "config": {"point": {"terminal_id": terminal_id}},
            })
        assert requisicao.method == "POST"
        assert requisicao.url.path == "/terminals/v1/actions"
        assert not set(acoes).difference(finalizadas), "A Point ainda tem uma impressão em andamento"
        requisicoes.append(requisicao)
        if len(requisicoes) == 1:
            raise httpx.ReadTimeout("Resposta simulada perdida", request=requisicao)
        if len(requisicoes) == 2:
            return httpx.Response(409, json={"errors": [{"code": "already_queued_order_on_terminal"}]})
        acao_id = f"ACAO-{len(requisicoes)}"
        acoes[acao_id] = requisicao
        return httpx.Response(201, json={"id": acao_id, "status": "created"})

    monkeypatch.setattr(point.httpx, "AsyncClient", lambda **kw: cliente_real(
        **kw, transport=httpx.MockTransport(responder),
    ))
    monkeypatch.setattr(impressao, "SessionLocal", nullcontext)
    credencial = AsyncMock(return_value=("token-teste", None))
    monkeypatch.setattr(impressao, "obter_token_loja", credencial)

    with Session(engine) as db:
        checkout = CheckoutMercadoPago(
            checkout_mercadopago_id=1, loja_id=loja_id, carrinho_id=5, cliente_id=4, lojamercadopago_id=2,
            external_reference="CBPOINTfixture", preference_id="CBPOINTfixture", metodo_solicitado=point.PAGAMENTO,
            status="ENVIANDO", valor=Decimal("50.00"),
        )
        terminal = CaixaTerminalPoint(loja_id=loja_id, lojamercadopago_id=2, terminal_id=terminal_id,
                                      mp_store_id="50", mp_pos_id="51")
        db.add_all([
            checkout, terminal,
            Loja(loja_id=10, organizacao_id=3, nmloja="Oh! Madalena", cpfcnpjloja="123"),
            Loja(loja_id=20, organizacao_id=3, nmloja="Outra loja", cpfcnpjloja="456"),
            CaixaTerminalPoint(loja_id=outra_loja_id, lojamercadopago_id=2,
                               terminal_id=f"NEWLAND_N950__TEST{outra_loja_id}", mp_store_id="60", mp_pos_id="61"),
            Carrinho(carrinho_id=5, organizacao_id=3, loja_id=loja_id, cliente_id=4),
            CaixaPagamentoPoint(checkout_id=1, usuario_id=7, terminal_id=terminal_id,
                                ultimo_envio=caixa_point._agora_utc(), itens=[
                                    {"produto_id": 9, "qtitcarrinho": 2, "vrunitario": 15, "nmproduto": "Heineken lata"},
                                    {"produto_id": 10, "qtitcarrinho": 1, "vrunitario": 20, "nmproduto": "Michelob long neck"},
                                ]),
            CaixaEstoque(loja_id=loja_id, produto_id=9, saldo=10, reservado=2),
            CaixaEstoque(loja_id=loja_id, produto_id=10, saldo=10, reservado=1),
        ])
        db.commit()

        ordem_pendente = _ordem("at_terminal")
        ordem_pendente["config"]["point"]["terminal_id"] = terminal_id
        await caixa_point.aplicar_order(db, checkout, ordem_pendente, origem="ENVIO")
        assert db.query(CaixaImpressaoPoint).count() == 0
        ordem = _ordem(status_final)
        ordem["config"]["point"]["terminal_id"] = terminal_id
        ordem["transactions"]["payments"][0]["paid_amount"] = "50.00"
        for origem in ("WEBHOOK", "CONSULTA"):
            resultado = await caixa_point.aplicar_order(db, checkout, ordem, origem=origem)
        esperado = status_final == "processed"
        tarefas = db.query(CaixaImpressaoPoint).order_by(CaixaImpressaoPoint.itvenda_id).all()
        assert len(tarefas) == (3 if esperado else 0)
        assert not requisicoes
        if not esperado:
            return
        assert resultado["status"] == "PAGO"
        assert [t.nome_produto for t in tarefas] == ["Heineken lata", "Heineken lata", "Michelob long neck"]
        assert len({db.get(ItVenda, t.itvenda_id).qrtokenitvenda for t in tarefas}) == 3
        agora = checkout.dtconfirmacao
        if trocar_vinculo:
            terminal.terminal_id = "OUTRA_POINT"
            db.commit()
        while await impressao._processar_uma(db, agora):
            db.commit()
        if trocar_vinculo:
            assert not requisicoes
            credencial.assert_not_awaited()
            assert all(t.tentar_em is None and t.acao_id is None for t in tarefas)
            return
        assert len(requisicoes) == 3
        assert all(t.tentar_em is not None for t in tarefas)
        for segundos in range(8, 120, 4):
            while await impressao._processar_uma(db, agora + timedelta(seconds=segundos)):
                db.commit()
        assert len(requisicoes) == 6
        assert finalizadas["ACAO-3"] == "expired"
        assert finalizadas["ACAO-4"] == status_ficha_alternativa
        assert all(finalizadas[t.acao_id] == "processed" for t in tarefas if t.acao_id != "ACAO-4")
        assert all(chamada.args[1:] == (loja_id, 2) for chamada in credencial.await_args_list)
        assert requisicoes[2].headers["x-idempotency-key"] != requisicoes[3].headers["x-idempotency-key"]
        for tentativa in requisicoes[:2]:
            reenvios = [r for r in requisicoes[4:] if r.content == tentativa.content]
            assert len(reenvios) == 1
            assert reenvios[0].headers["x-idempotency-key"] == tentativa.headers["x-idempotency-key"]

        primeira = json.loads(acoes["ACAO-3"].content)
        reenvio = json.loads(acoes["ACAO-4"].content)
        assert primeira["config"] == reenvio["config"]
        assert primeira["content"] == reenvio["content"]
        for tarefa in tarefas:
            requisicao = acoes[tarefa.acao_id]
            body = json.loads(requisicao.content)
            assert body["type"] == "print"
            assert body["config"]["point"] == {"terminal_id": terminal_id, "subtype": "custom"}
            assert body["external_reference"] == requisicao.headers["x-idempotency-key"]
            token = db.get(ItVenda, tarefa.itvenda_id).qrtokenitvenda
            assert 100 <= len(body["content"]) <= 4096
            assert "{w}Clubbar{/w}" in body["content"]
            assert f"Venda #{checkout.venda_id}" in body["content"]
            assert tarefa.nome_produto in body["content"]
            assert f"{{qr}}{dados_qr_produto(token)}{{/qr}}" in body["content"]

            with (
                Image.open(BytesIO(gerar_qr_png(dados_qr_produto(token)))) as qr,
                Image.open(BytesIO(impressao.gerar_ficha_png(tarefa.nome_produto, checkout.venda_id, token))) as papel,
            ):
                assert papel.width == 384
                assert papel.crop((0, 0, papel.width, 75)).getextrema() == (0, 255)
                x = (papel.width - qr.width) // 2
                y = papel.height - qr.height - 32
                assert papel.crop((x, y, x + qr.width, y + qr.height)).tobytes() == qr.convert("1").tobytes()
        assert len({r.headers["x-idempotency-key"] for r in requisicoes}) == 4
        assert all(t.acao_id and t.tentar_em is None for t in tarefas)


def test_cashier_carrega_catalogo_sem_migracao_da_point(monkeypatch):
    loja = SimpleNamespace(
        loja_id=1, organizacao_id=3, nmloja="Loja de teste", vrtaxaprod=0, vrtaxaing=0,
    )
    cliente = SimpleNamespace(cliente_id=4, nmcliente="Cliente de teste")
    monkeypatch.setattr(caixa, "_contexto_caixa", lambda *_: (loja, cliente))
    monkeypatch.setattr(caixa, "cardapio_publicado", lambda *_: {
        "categorias": [{"itens": [{
            "produto_id": 9, "cardapioitem_id": 5, "sitproduto": "ATIVO",
            "nmproduto": "Água", "vrprecofinal": 6,
        }]}],
    })
    engine = create_engine("sqlite://")
    with Session(engine) as db:
        usuario = {"role": "usuario", "dscargo": "CASHIER", "sub": "7"}
        contexto = caixa.contexto(usuario, db)
        assert contexto["point_habilitada"] is False
        assert contexto["estoque_disponivel"] is False
        assert caixa.ultimo_point(usuario, db) == {}
        assert caixa.produtos_caixa(usuario, db) == [{
            "produto_id": 9, "cardapioitem_id": 5, "nome": "Água",
            "preco": 6, "saldo": None, "reservado": 0,
        }]
    engine.dispose()


def test_resumo_do_caixa_preserva_itens_e_calcula_tempo_da_cobranca(monkeypatch):
    agora = datetime(2026, 12, 26, 21, 0)
    monkeypatch.setattr(caixa_point, "_agora_utc", lambda: agora)
    checkout = SimpleNamespace(
        checkout_mercadopago_id=1, dtcriacao=agora - timedelta(seconds=138),
        status="PAGAR_NO_TERMINAL", venda_id=None, valor=Decimal("35.00"),
        external_reference="CBPOINT-PIX-fixture",
    )
    tentativa = SimpleNamespace(itens=[
        {"nmproduto": "Heineken lata", "qtitcarrinho": 1, "vrunitario": 15, "dsobsitcar": "Interno"},
        {"nmproduto": "Michelob long neck", "qtitcarrinho": 2, "vrunitario": 10},
    ])
    pendente = caixa_point.resumo_para_caixa(checkout, tentativa)
    assert pendente["segundos_restantes"] == 162
    assert pendente["itens"] == [
        {"nome": "Heineken lata", "quantidade": 1, "subtotal": Decimal("15.00")},
        {"nome": "Michelob long neck", "quantidade": 2, "subtotal": Decimal("20.00")},
    ]
    checkout.dtcriacao = agora - timedelta(minutes=6)
    atrasado = caixa_point.resumo_para_caixa(checkout, tentativa)
    assert (atrasado["segundos_restantes"], atrasado["status"]) == (0, "PAGAR_NO_TERMINAL")
    checkout.status = "PAGO"
    checkout.venda_id = 34
    pago = caixa_point.resumo_para_caixa(checkout, tentativa)
    assert pago["segundos_restantes"] is None
    assert pago["venda_id"] == 34
    assert pago["itens"] == pendente["itens"]


@pytest.mark.anyio
@pytest.mark.parametrize("tipo,preco,quantidades,cancelar", [
    (None, 15, (1, 1), False),
    ("PACOTE", 36, (3, 1), False),
    ("COMPRE_GANHE", 15, (1, 2), False),
    ("COMPRE_GANHE", 15, (1, 2), True),
    ("PERCENTUAL", 12, (1, 1), False),
    ("VALOR", 15, (1, 1), False),
    ("GRUPO", 13, (1, 1), False),
])
async def test_cashier_cobra_itens_do_cardapio_sem_usar_carrinho_aberto(monkeypatch, tipo, preco, quantidades, cancelar):
    engine = create_engine("sqlite://")
    modelos = (
        Loja, LojaMercadoPago, Cliente, Produto, Carrinho, ItCarrinho, CheckoutMercadoPago,
        CaixaTerminalPoint, CaixaEstoque, CaixaPagamentoPoint, Venda, PagVenda, ItVenda,
        BeneficioProdutoCampanha, BeneficioProdutoResgate, CaixaImpressaoPoint, ReservaCompreGanhe,
    )
    tabelas_cardapio = (
        "evento", "cardapio", "cardapioversao", "cardapioitem", "beneficioprodutogrupo",
        "beneficioprodutogrupoitem", "cardapioloja", "cardapioprecoloja", "cardapioversaoprecoloja",
        "cashback_saldo", "cashback_movimento",
    )
    Base.metadata.create_all(engine, tables=[
        *(modelo.__table__ for modelo in modelos),
        *(Base.metadata.tables[nome] for nome in tabelas_cardapio),
    ])
    catalogo = {"cardapio_id": 11, "categorias": [{
        "categoria_id": 8, "nmcategoria": "Cervejas", "dsicone": "sports_bar",
        "itens": [
            dict(produto_id=9, cardapioitem_id=19, sitproduto="ATIVO", nmproduto="Heineken",
                 vrpreco=18, vrprecofinal=15, dsproduto="Lata", urlfotoproduto="/media/heineken.png"),
            dict(produto_id=10, cardapioitem_id=20, sitproduto="ATIVO", nmproduto="Michelob",
                 vrpreco=20, vrprecofinal=20),
            dict(produto_id=12, cardapioitem_id=22, sitproduto="ATIVO", nmproduto="Água cortesia",
                 vrpreco=0, vrprecofinal=0),
        ],
    }]}
    monkeypatch.setattr(caixa, "cardapio_publicado", lambda *_: catalogo)
    monkeypatch.setattr(caixa_point, "cardapio_publicado", lambda *_: catalogo)
    monkeypatch.setattr(caixa_point, "get_carrinho", Mock(side_effect=AssertionError("Carrinho legado")))
    monkeypatch.setattr(caixa_point, "point_habilitada", lambda: True)
    monkeypatch.setenv("GATEWAY_PAGAMENTOS", "mercado_pago")
    monkeypatch.setattr(caixa_point, "credencial_point", AsyncMock(
        return_value=("token-simulado", SimpleNamespace(lojamercadopago_id=2)),
    ))
    envio = AsyncMock(side_effect=lambda _, **kwargs: {
        **_ordem("at_terminal"), "external_reference": kwargs["referencia"],
    })
    monkeypatch.setattr(point, "criar_order", envio)
    monkeypatch.setattr(impressao, "notificar_fichas_disponiveis", Mock())
    with Session(engine) as db:
        db.add_all([
            Loja(loja_id=1, organizacao_id=3, nmloja="Loja de teste", cpfcnpjloja="123"),
            Cliente(cliente_id=4, cliente_padrao="S", nmcliente="Caixa",
                    emailcliente="caixa@example.com", senhahashcli="teste"),
            Produto(produto_id=9, organizacao_id=3, nmproduto="Heineken"),
            Produto(produto_id=10, organizacao_id=3, nmproduto="Michelob"),
            Produto(produto_id=12, organizacao_id=3, nmproduto="Água cortesia"),
            Carrinho(carrinho_id=5, organizacao_id=3, loja_id=1, cliente_id=4, usuario_id=7),
            CaixaTerminalPoint(loja_id=1, lojamercadopago_id=2, terminal_id="NEWLAND_N950__TEST001",
                               mp_store_id="loja-mp", mp_pos_id="caixa-mp"),
            CaixaEstoque(loja_id=1, produto_id=9, saldo=4, reservado=0),
            CaixaEstoque(loja_id=1, produto_id=10, saldo=4, reservado=0),
        ])
        db.add(BeneficioProdutoCampanha(
            beneficioprodutocampanha_id=31, organizacao_id=3, loja_id=1, produto_id=12,
            tipo="CORTESIA", nmcampanha="Água cortesia", dthrinicio=datetime(2020, 1, 1),
        ))
        if tipo == "GRUPO":
            db.add_all([
                Cardapio(cardapio_id=11, organizacao_id=3, nmcardapio="Cardápio"),
                CardapioLoja(cardapioloja_id=1, cardapio_id=11, loja_id=1),
                CardapioVersao(cardapioversao_id=2, cardapio_id=11, nrversao=1, statusversao="PUBLICADA"),
                CardapioItem(cardapioitem_id=19, cardapioversao_id=2, cardapioversaocategoria_id=8,
                             produto_id=9, vrpreco=18),
                BeneficioProdutoGrupo(grupo_id=1, organizacao_id=3, loja_id=1, cardapio_id=11,
                                      nome="Happy hour", inicio=datetime(2020, 1, 1)),
                BeneficioProdutoGrupoItem(grupoitem_id=33, grupo_id=1, produto_id=9, preco_promocional=13),
            ])
        elif tipo:
            campos = {
                "PACOTE": {"qtitenspacote": 3, "vrpacote": 36},
                "COMPRE_GANHE": {"produto_brinde_id": 10},
                "PERCENTUAL": {"percentual_desconto": 20},
                "VALOR": {"valor_desconto": 3},
            }
            db.add(BeneficioProdutoCampanha(
                beneficioprodutocampanha_id=30, organizacao_id=3, loja_id=1, produto_id=9,
                tipo=tipo, nmcampanha="Promoção da loja", dthrinicio=datetime(2020, 1, 1),
                qtlimite=1, **campos[tipo],
            ))
        db.commit()
        usuario = {"role": "usuario", "dscargo": "CASHIER", "sub": "7", "loja_id": 1, "organizacao_id": 3}
        tela = caixa.cardapio_caixa(usuario, db)
        bebidas = tela["categorias"][0]
        assert (bebidas["id"], bebidas["nome"], bebidas["icone"]) == (8, "Cervejas", "sports_bar")
        assert bebidas["itens"][0]["foto"] == "/media/heineken.png"
        assert [item["nome"] for item in bebidas["itens"]] == ["Heineken", "Michelob"]
        assert [oferta["tipo"] for oferta in tela["ofertas"]] == ([tipo] if tipo else [])
        if tipo:
            assert tela["ofertas"][0]["itens"][0]["preco"] == preco
        assert db.query(Carrinho).count() == 1

        selecao = caixa.CaixaSelecaoIn(id=uuid4(), itens=[
            caixa.CaixaSelecaoItemIn(
                cardapioitem_id=19, quantidade=1,
                campanha_id=30 if tipo and tipo != "GRUPO" else None,
                grupoitem_id=33 if tipo == "GRUPO" else None,
            ),
            caixa.CaixaSelecaoItemIn(cardapioitem_id=20, quantidade=1),
        ])
        total = preco + 20
        with pytest.raises(HTTPException, match="total do pedido mudou"):
            await caixa.checkout_point(caixa.CaixaCobrancaIn(valor=total + 1, selecao=selecao), usuario, db)
        db.rollback()
        envio.assert_not_awaited()
        assert db.query(CheckoutMercadoPago).count() == 0

        cobranca = caixa.CaixaCobrancaIn(valor=total, selecao=selecao)
        pendente = await caixa.checkout_point(cobranca, usuario, db)
        assert pendente["status"] == "PAGAR_NO_TERMINAL"
        assert pendente["venda_id"] is None
        assert sorted(item["subtotal"] for item in pendente["itens"]) == sorted([preco, 20])
        assert [(item.saldo, item.reservado) for item in db.query(CaixaEstoque)] == [(4, q) for q in quantidades]
        checkout = db.get(CheckoutMercadoPago, pendente["id"])
        assert db.get(Carrinho, checkout.carrinho_id).sitcarrinho == "FECHADO"
        assert db.get(Carrinho, 5).sitcarrinho == "ABERTO"
        assert db.query(ItCarrinho).count() == 0
        assert db.query(Venda).count() == int(tipo is not None)
        if tipo:
            assert db.get(Venda, checkout.venda_id).sitvenda == "PENDENTE"
            if tipo != "GRUPO":
                assert caixa.cardapio_caixa(usuario, db)["ofertas"] == []

        ordem = _ordem("canceled" if cancelar else "processed")
        ordem.update(external_reference=checkout.external_reference, total_paid_amount=f"{total:.2f}")
        ordem["transactions"]["payments"][0]["paid_amount"] = f"{total:.2f}"
        await caixa_point.aplicar_order(db, checkout, ordem, origem="TESTE")
        status = "CANCELADO" if cancelar else "PAGO"
        repetido = await caixa.checkout_point(cobranca, usuario, db)
        assert repetido["status"] == status
        assert (await caixa.reenviar_point(pendente["id"], usuario, db))["status"] == status
        envio.assert_awaited_once()
        venda = db.query(Venda).one()
        assert (venda.cliente_id, venda.loja_id, venda.totalvenda) == (4, 1, total)
        assert db.query(ItVenda).count() == sum(quantidades)
        assert db.query(CaixaImpressaoPoint).count() == (0 if cancelar else sum(quantidades))
        assert [(item.saldo, item.reservado) for item in db.query(CaixaEstoque)] == [
            (4 if cancelar else 4 - q, 0) for q in quantidades
        ]
        if tipo == "COMPRE_GANHE":
            assert db.query(ReservaCompreGanhe).one().situacao == ("LIBERADA" if cancelar else "CONSUMIDA")
    engine.dispose()


@pytest.fixture
def caixa_local(monkeypatch):
    engine = create_engine("sqlite://")
    CaixaEstoque.__table__.create(engine)
    with Session(engine) as db:
        db.add(CaixaEstoque(loja_id=1, produto_id=9, saldo=6, reservado=2))
        db.commit()
        checkout = SimpleNamespace(
            checkout_mercadopago_id=1, loja_id=1, carrinho_id=5, cliente_id=4,
            external_reference="CBPOINTfixture", preference_id="CBPOINTfixture",
            status="ENVIANDO", valor=Decimal("30.00"), venda_id=None,
            lojamercadopago_id=2, payment_id=None,
        )
        tentativa = SimpleNamespace(
            usuario_id=7, terminal_id="NEWLAND_N950__TEST001",
            itens=[{"produto_id": 9, "qtitcarrinho": 2}],
        )
        loja = SimpleNamespace(loja_id=1, organizacao_id=3)
        monkeypatch.setattr(caixa_point, "_travar_pedido", lambda *_: (loja, checkout, tentativa))
        monkeypatch.setattr(impressao, "enfileirar_fichas", Mock())
        yield db, checkout, tentativa
    engine.dispose()


@pytest.mark.anyio
async def test_libera_reserva_de_ordem_incerta_so_apos_prazo_e_busca_completa(caixa_local, monkeypatch):
    db, checkout, tentativa = caixa_local
    agora = caixa_point._agora_utc()
    checkout.dtcriacao = agora - timedelta(minutes=6)
    checkout.status = "INCERTO"
    tentativa.ultimo_envio = agora - timedelta(minutes=4)
    monkeypatch.setattr(caixa_point, "_agora_utc", lambda: agora)
    cliente_real = httpx.AsyncClient
    total = "0"

    def responder(req):
        assert req.method == "GET" and req.url.path == "/v1/orders"
        assert req.url.params["external_reference"] == checkout.external_reference
        return httpx.Response(200, json={"data": [], "paging": {"total": total}})

    monkeypatch.setattr(point.httpx, "AsyncClient", lambda **kw: cliente_real(
        **kw, transport=httpx.MockTransport(responder),
    ))
    linha = db.get(CaixaEstoque, (1, 9))
    assert (await caixa_point.consultar(db, checkout, "token"))["status"] == "INCERTO"
    assert (linha.saldo, linha.reservado) == (6, 2)

    agora += timedelta(minutes=2)
    total = "1"
    with pytest.raises(HTTPException, match="incompleto"):
        await caixa_point.consultar(db, checkout, "token")
    assert (linha.saldo, linha.reservado) == (6, 2)

    total = "0"
    for _ in range(2):
        assert (await caixa_point.consultar(db, checkout, "token"))["status"] == "EXPIRADO"
    assert (linha.saldo, linha.reservado) == (6, 0)
    assert checkout.venda_id is None


@pytest.mark.anyio
async def test_recupera_ordem_existente_na_busca_em_vez_de_liberar_reserva(caixa_local, monkeypatch):
    db, checkout, tentativa = caixa_local
    agora = caixa_point._agora_utc()
    checkout.dtcriacao = tentativa.ultimo_envio = agora - timedelta(minutes=10)
    checkout.status = "INCERTO"
    ordem = _ordem("at_terminal")
    cliente_real = httpx.AsyncClient
    caminhos = []

    def responder(req):
        assert req.method == "GET"
        caminhos.append(req.url.path)
        if req.url.path == "/v1/orders":
            return httpx.Response(200, json={
                "data": [{"id": ordem["id"], "external_reference": checkout.external_reference}],
                "paging": {"total": "1"},
            })
        return httpx.Response(200, json=ordem)

    monkeypatch.setattr(point.httpx, "AsyncClient", lambda **kw: cliente_real(
        **kw, transport=httpx.MockTransport(responder),
    ))
    assert (await caixa_point.consultar(db, checkout, "token"))["status"] == "PAGAR_NO_TERMINAL"
    assert caminhos == ["/v1/orders", f"/v1/orders/{ordem['id']}"]
    linha = db.get(CaixaEstoque, (1, 9))
    assert (linha.saldo, linha.reservado) == (6, 2)


@pytest.mark.anyio
@pytest.mark.parametrize("inicial", [True, False])
async def test_fila_ocupada_libera_apenas_a_primeira_tentativa(caixa_local, monkeypatch, inicial):
    db, checkout, tentativa = caixa_local
    checkout.dtcriacao = tentativa.ultimo_envio = caixa_point._agora_utc() - timedelta(seconds=10)
    if not inicial:
        checkout.status = "INCERTO"
    cliente_real = httpx.AsyncClient

    def responder(req):
        assert req.method == "POST" and req.url.path == "/v1/orders"
        assert req.headers["x-idempotency-key"] == checkout.external_reference
        return httpx.Response(409, json={"errors": [{"code": "already_queued_order_on_terminal"}]})

    monkeypatch.setattr(point.httpx, "AsyncClient", lambda **kw: cliente_real(
        **kw, transport=httpx.MockTransport(responder),
    ))
    if inicial:
        with pytest.raises(point.FilaPointOcupada, match="ordem em espera"):
            await caixa_point.despachar(db, checkout, tentativa, "token", inicial=True)
        assert checkout.status == "CANCELADO"
    else:
        assert (await caixa_point.despachar(db, checkout, tentativa, "token", inicial=False))["status"] == "INCERTO"
    linha = db.get(CaixaEstoque, (1, 9))
    assert (linha.saldo, linha.reservado) == (6, 0 if inicial else 2)
    assert checkout.venda_id is None


@pytest.mark.anyio
async def test_baixa_so_na_aprovacao_e_uma_vez(caixa_local, monkeypatch):
    db, checkout, tentativa = caixa_local
    criar_venda = AsyncMock(return_value={"venda_id": 34, "pagvenda_id": 38})
    confirmar = Mock()
    pagamento = SimpleNamespace()
    obter = db.get

    def notificar_fichas():
        assert not db.in_transaction()
        impressao.enfileirar_fichas.assert_called_once_with(db, checkout, tentativa)

    notificar = Mock(side_effect=notificar_fichas)
    monkeypatch.setattr(caixa_point, "criar_ou_obter_venda_idempotente", criar_venda)
    monkeypatch.setattr(caixa_point, "set_venda_como_paga", confirmar)
    monkeypatch.setattr(impressao, "notificar_fichas_disponiveis", notificar)
    monkeypatch.setattr(db, "get", lambda modelo, id: pagamento if modelo is caixa_point.PagVenda else obter(modelo, id))

    assert (await caixa_point.aplicar_order(db, checkout, _ordem("at_terminal"), origem="ENVIO"))["status"] == "PAGAR_NO_TERMINAL"
    linha = db.get(CaixaEstoque, (1, 9))
    assert (linha.saldo, linha.reservado) == (6, 2)
    criar_venda.assert_not_called()
    notificar.assert_not_called()
    confirmada = _ordem("processed")
    for origem in ("WEBHOOK", "CONSULTA", "WEBHOOK"):
        assert (await caixa_point.aplicar_order(db, checkout, confirmada, origem=origem))["status"] == "PAGO"
    assert (linha.saldo, linha.reservado) == (4, 0)
    criar_venda.assert_awaited_once()
    confirmar.assert_called_once()
    notificar.assert_called_once_with()
    assert pagamento.lojamercadopago_id == 2
    assert pagamento.checkout_id == confirmada["id"]


@pytest.mark.parametrize("status", ["failed", "canceled", "expired"])
@pytest.mark.anyio
async def test_falha_libera_reserva_sem_baixar_estoque(caixa_local, status):
    db, checkout, _ = caixa_local
    for origem in ("WEBHOOK", "CONSULTA"):
        await caixa_point.aplicar_order(db, checkout, _ordem(status), origem=origem)
    linha = db.get(CaixaEstoque, (1, 9))
    assert (linha.saldo, linha.reservado) == (6, 0)
    assert checkout.venda_id is None


@pytest.mark.anyio
async def test_ignora_ordem_de_outro_terminal_ou_com_valor_divergente(caixa_local):
    db, checkout, _ = caixa_local
    ordem = _ordem("processed")
    ordem["config"]["point"]["terminal_id"] = "OUTRA_POINT"
    with pytest.raises(HTTPException, match="Identificação"):
        await caixa_point.aplicar_order(db, checkout, ordem, origem="WEBHOOK")
    ordem = _ordem("processed")
    ordem["transactions"]["payments"][0]["paid_amount"] = "1.00"
    with pytest.raises(HTTPException, match="valor integral"):
        await caixa_point.aplicar_order(db, checkout, ordem, origem="WEBHOOK")
    linha = db.get(CaixaEstoque, (1, 9))
    assert (linha.saldo, linha.reservado) == (6, 2)
    assert checkout.venda_id is None


@pytest.mark.anyio
@pytest.mark.parametrize("referencia,pix", [("CBPOINT-abc", False), ("CBPOINT-PIX-def", True)])
async def test_envio_e_reenvio_identificam_os_produtos_na_point(monkeypatch, referencia, pix):
    requisicoes = []
    cliente_real = httpx.AsyncClient

    def responder(requisicao):
        requisicoes.append(requisicao)
        return httpx.Response(201, json=_ordem("created"))

    monkeypatch.setattr(point.httpx, "AsyncClient", lambda **kw: cliente_real(
        **kw, transport=httpx.MockTransport(responder),
    ))
    checkout = SimpleNamespace(
        external_reference=referencia, dtcriacao=caixa_point._agora_utc(), valor=Decimal("35.00"),
    )
    tentativa = SimpleNamespace(terminal_id="NEWLAND_N950__TEST001", itens=[
        {"qtitcarrinho": 1, "nmproduto": "Heineken lata", "vrunitario": 15},
        {"qtitcarrinho": 1, "nmproduto": "Michelob long neck", "vrunitario": 20},
    ])
    monkeypatch.setattr(caixa_point, "aplicar_order", AsyncMock())
    for _ in range(2):
        await caixa_point.despachar(Mock(), checkout, tentativa, "token-ficticio", inicial=True)
    primeira, segunda = requisicoes
    assert primeira.url.path == "/v1/orders"
    assert primeira.headers["x-idempotency-key"] == segunda.headers["x-idempotency-key"] == referencia
    assert primeira.content == segunda.content
    body = json.loads(primeira.content)
    assert body["config"]["point"]["terminal_id"] == "NEWLAND_N950__TEST001"
    assert body["config"].get("payment_method") == ({"default_type": "qr"} if pix else None)
    assert body["description"] == "1 x Heineken lata (R$ 15,00) + 1 x Michelob long neck (R$ 20,00)"
    assert body["transactions"]["payments"] == [{"amount": "35.00"}]

    tentativa.itens[0]["nmproduto"] = "A" * 100
    tentativa.itens[1]["nmproduto"] = "B" * 100
    assert len(caixa_point._descricao_do_pedido(checkout, tentativa)) <= 150
    checkout.external_reference = "CBPOINTlegado"
    assert caixa_point._descricao_do_pedido(checkout, tentativa) == "Clubbar Frente de Caixa"


@pytest.mark.anyio
async def test_webhook_pix_da_point_grava_venda_com_itens_uma_vez(monkeypatch):
    engine = create_engine("sqlite://")
    modelos = (Loja, LojaMercadoPago, Carrinho, ItCarrinho, CheckoutMercadoPago, CaixaEstoque, CaixaPagamentoPoint,
               Venda, PagVenda, ItVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate, CaixaImpressaoPoint)
    Base.metadata.create_all(engine, tables=[modelo.__table__ for modelo in modelos])
    referencia = "CBPOINT-PIX-fixture"
    itens = [
        {"produto_id": 9, "qtitcarrinho": 1, "vrunitario": 15, "nmproduto": "Heineken lata"},
        {"produto_id": 10, "qtitcarrinho": 1, "vrunitario": 20, "nmproduto": "Michelob long neck"},
    ]
    ordem = _ordem("processed")
    ordem.update(external_reference=referencia, total_paid_amount="35.00", currency="BRL")
    ordem["transactions"]["payments"][0].update(
        paid_amount="35.00", reference_id="123456789", payment_method={"id": "pix", "type": "qr"},
    )
    with Session(engine) as db:
        db.add_all([
            Loja(loja_id=1, organizacao_id=3, nmloja="Loja de teste", cpfcnpjloja="123"),
            LojaMercadoPago(
                lojamercadopago_id=2, loja_id=1, organizacao_id=3, mercadopago_user_id="10",
                ambiente="development", statusintegracao="ATIVA",
            ),
            Carrinho(carrinho_id=5, organizacao_id=3, loja_id=1, cliente_id=4),
            CheckoutMercadoPago(
                checkout_mercadopago_id=1, loja_id=1, carrinho_id=5, cliente_id=4, lojamercadopago_id=2,
                external_reference=referencia, preference_id=ordem["id"], metodo_solicitado=point.PAGAMENTO,
                status="PAGAR_NO_TERMINAL", valor=Decimal("35.00"),
            ),
            CaixaPagamentoPoint(checkout_id=1, usuario_id=7, terminal_id="NEWLAND_N950__TEST001",
                                itens=itens, ultimo_envio=caixa_point._agora_utc()),
            CaixaEstoque(loja_id=1, produto_id=9, saldo=200, reservado=1),
            CaixaEstoque(loja_id=1, produto_id=10, saldo=200, reservado=1),
        ])
        db.commit()

    conta = SimpleNamespace(loja_id=1, lojamercadopago_id=2, mercadopago_user_id="10")
    monkeypatch.setattr(webhook, "_assinatura_valida", lambda *_: True)
    consulta = AsyncMock(return_value=ordem)
    monkeypatch.setattr(point, "consultar_order", consulta)
    buscar = AsyncMock(return_value={"external_reference": "MP-QR-pix-avulso", "status": "approved"})
    monkeypatch.setattr(webhook, "buscar_pagamento_por_id", buscar)
    monkeypatch.setattr(webhook, "obter_token_loja", AsyncMock(return_value=("token", conta)))
    monkeypatch.setattr(caixa_point, "credencial_point", AsyncMock(return_value=("token", conta)))
    monkeypatch.setattr(webhook, "SessionLocal", lambda: Session(engine))

    # O Pix avulso não pertence a este pedido, mesmo que venha da mesma conta.
    requisicao = SimpleNamespace(json=AsyncMock(return_value={
        "type": "payment", "data": {"id": "123456789"}, "user_id": "10",
    }), query_params={}, headers={})
    assert (await webhook.receber_webhook_mercado_pago(requisicao))["ignorado"]
    consulta.assert_not_awaited()
    buscar.return_value["external_reference"] = referencia
    assert (await webhook.receber_webhook_mercado_pago(requisicao))["status"] == "PAGO"
    requisicao.json.return_value = {
        "type": "order", "data": {"id": ordem["id"], "type": "point", "external_reference": referencia},
        "user_id": "10",
    }
    assert (await webhook.receber_webhook_mercado_pago(requisicao))["status"] == "PAGO"
    consulta.assert_awaited_once_with("token", ordem["id"])
    with Session(engine) as db:
        venda = db.query(Venda).one()
        assert venda.sitvenda == "PAGA"
        assert venda.totalvenda == Decimal("35.00")
        assert [(i.produto_id, i.vrunititvenda, i.qtitvenda) for i in db.query(ItVenda).order_by(ItVenda.produto_id)] == [
            (9, Decimal("15.00"), 1), (10, Decimal("20.00"), 1),
        ]
        pagamento = db.query(PagVenda).one()
        assert (pagamento.dsmetodopag, pagamento.idtransacaopagvenda) == ("PIX", "123456789")
        checkout = db.get(CheckoutMercadoPago, 1)
        assert (checkout.venda_id, checkout.payment_id) == (venda.venda_id, "123456789")
        assert db.get(Carrinho, 5).sitcarrinho == "FECHADO"
        assert [(e.saldo, e.reservado) for e in db.query(CaixaEstoque)] == [(199, 0), (199, 0)]
        assert db.query(CaixaImpressaoPoint).count() == 2
    engine.dispose()


@pytest.mark.anyio
async def test_checkout_desativado_nao_consulta_o_gateway(monkeypatch):
    monkeypatch.delenv("MERCADO_PAGO_POINT_ENABLED", raising=False)
    monkeypatch.setattr(caixa, "_contexto_cashier", lambda *_: (Mock(), Mock()))
    credencial = AsyncMock()
    monkeypatch.setattr(caixa_point, "credencial_point", credencial)
    with pytest.raises(HTTPException, match="desativadas"):
        await caixa.checkout_point(caixa.CaixaCobrancaIn(valor=Decimal("30.00")), {}, Mock())
    credencial.assert_not_called()


@pytest.mark.anyio
async def test_point_respeita_gateway_configurado(monkeypatch):
    monkeypatch.setenv("GATEWAY_PAGAMENTOS", "stripe")
    monkeypatch.setattr(caixa_point, "point_habilitada", lambda: True)
    monkeypatch.setattr(caixa, "_contexto_cashier", lambda *_: (Mock(), Mock()))
    credencial = AsyncMock()
    monkeypatch.setattr(caixa_point, "credencial_point", credencial)
    with pytest.raises(HTTPException, match="forma de pagamento mudou"):
        await caixa.checkout_point(caixa.CaixaCobrancaIn(valor=Decimal("30.00")), {}, Mock())
    credencial.assert_not_called()
