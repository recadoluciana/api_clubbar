import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import main  # Registra os modelos usados na API.
from app.models.caixa_point import CaixaEstoque
from app.routers import caixa
from app.services import caixa_point_service as caixa_point, mercado_pago_point as point


@pytest.fixture
def anyio_backend():
    return "asyncio"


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
        yield db, checkout, tentativa
    engine.dispose()


@pytest.mark.anyio
async def test_baixa_so_na_aprovacao_e_uma_vez(caixa_local, monkeypatch):
    db, checkout, _ = caixa_local
    criar_venda = AsyncMock(return_value={"venda_id": 34, "pagvenda_id": 38})
    confirmar = Mock()
    pagamento = SimpleNamespace()
    obter = db.get
    monkeypatch.setattr(caixa_point, "criar_ou_obter_venda_idempotente", criar_venda)
    monkeypatch.setattr(caixa_point, "set_venda_como_paga", confirmar)
    monkeypatch.setattr(db, "get", lambda modelo, id: pagamento if modelo is caixa_point.PagVenda else obter(modelo, id))

    assert (await caixa_point.aplicar_order(db, checkout, _ordem("at_terminal"), origem="ENVIO"))["status"] == "PAGAR_NO_TERMINAL"
    linha = db.get(CaixaEstoque, (1, 9))
    assert (linha.saldo, linha.reservado) == (6, 2)
    criar_venda.assert_not_called()
    confirmada = _ordem("processed")
    for origem in ("WEBHOOK", "CONSULTA", "WEBHOOK"):
        assert (await caixa_point.aplicar_order(db, checkout, confirmada, origem=origem))["status"] == "PAGO"
    assert (linha.saldo, linha.reservado) == (4, 0)
    criar_venda.assert_awaited_once()
    confirmar.assert_called_once()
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
async def test_post_point_com_mesma_chave_sem_rede(monkeypatch):
    requisicoes = []
    cliente_real = httpx.AsyncClient

    def responder(requisicao):
        requisicoes.append(requisicao)
        return httpx.Response(201, json=_ordem("created"))

    monkeypatch.setattr(point.httpx, "AsyncClient", lambda **kw: cliente_real(
        **kw, transport=httpx.MockTransport(responder),
    ))
    for _ in range(2):
        await point.criar_order(
            "token-ficticio", terminal_id="NEWLAND_N950__TEST001",
            referencia="CBPOINTfixture", valor=Decimal("30.00"),
        )
    primeira, segunda = requisicoes
    assert primeira.url.path == "/v1/orders"
    assert primeira.headers["x-idempotency-key"] == segunda.headers["x-idempotency-key"] == "CBPOINTfixture"
    assert json.loads(primeira.content)["config"]["point"]["terminal_id"] == "NEWLAND_N950__TEST001"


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
