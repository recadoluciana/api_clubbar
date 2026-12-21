import asyncio
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import Response
from sqlalchemy.schema import CreateTable

from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate
from app.models.cardapio import CardapioItem
from app.models.carrinho import Carrinho
from app.models.cashback_movimento import CashbackMovimento
from app.models.cashback_saldo import CashbackSaldo
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.itcarrinho import ItCarrinho
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.pagvenda import PagVenda
from app.models.pedidoentrega import PedidoEntrega
from app.models.produto import Produto
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.stripe_connect import CheckoutStripe
from app.models.venda import Venda
from app.routers import stripe_apple_pay
from app.services import stripe_connect
from tests.test_cashback_mercado_pago import db


@pytest.fixture
def checkout_stripe(db, monkeypatch):
    for model in (Venda, PagVenda, CheckoutStripe, ItVenda, ItCarrinho, BeneficioProdutoCampanha,
                  BeneficioProdutoResgate, Produto, CardapioItem, PedidoEntrega, Cidade, Estado):
        db.execute(CreateTable(model.__table__, include_foreign_key_constraints=[]))
    loja = db.get(Loja, 1)
    loja.permiteentrega = 'S'
    loja.titularfinanceiro_id = 1
    db.add_all([
        Estado(estado_id=1, pais_id=1, sgestado='MG', nmestado='Minas Gerais'),
        Cidade(cidade_id=1, estado_id=1, pais_id=1, nmcidade='Três Pontas'),
        Produto(produto_id=3, organizacao_id=1, nmproduto='Produto', sitproduto='ATIVO'),
        Produto(produto_id=4, organizacao_id=1, nmproduto='Brinde', sitproduto='ATIVO'),
        BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=1,
            produto_id=3, produto_brinde_id=4, tipo='COMPRE_GANHE', nmcampanha='Teste',
            dthrinicio=datetime(2020, 1, 1), situacao='ATIVA', qtlimite=1),
        ItCarrinho(carrinho_id=3, produto_id=3, produto_brinde_id=4,
                   beneficioprodutocampanha_id=1, vrunitario=20, qtitcarrinho=1),
    ])
    db.commit()
    cfg = SimpleNamespace(producao=False, origem='https://api.exemplo.com', segredo='teste' * 8)
    conta = SimpleNamespace(conta='acct_exemplo', dominio_id='pmd_exemplo', titularfinanceiro_id=1)
    monkeypatch.setenv('STRIPE_CONNECT_SIGNING_SECRET', 'local')
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'STRIPE')
    monkeypatch.setattr(stripe_apple_pay, '_configurar', lambda: cfg)
    monkeypatch.setattr(stripe_apple_pay, '_conta_loja', lambda *args: conta)
    monkeypatch.setattr(stripe_apple_pay, 'get_carrinho', lambda *args, **kwargs: {
        'carrinho_id': 3, 'itens': [{'produto_id': 3, 'produto_brinde_id': 4,
            'campanha_id': 1, 'qtitcarrinho': 1, 'vrprecoprod': 20}],
    })
    monkeypatch.setattr(stripe_connect, 'conta_stripe', AsyncMock(return_value={
        'country': 'BR', 'type': 'standard', 'charges_enabled': True,
        'payouts_enabled': True, 'capabilities': {'card_payments': 'active'},
    }))
    monkeypatch.setattr('app.routers.pagamentos._enviar_confirmacao_produtos_sem_bloquear', Mock())
    monkeypatch.setattr(stripe_connect, 'api', AsyncMock(return_value={
        'enabled': True, 'livemode': False, 'domain_name': 'api.exemplo.com',
        'apple_pay': {'status': 'active'},
    }))
    cfg.dominio = 'api.exemplo.com'
    payload = stripe_apple_pay.IniciarIn(
        loja_id=1, cliente_id=2, valor_total_confirmado=Decimal('14'), valor_cashback=Decimal('6'),
        entrega={'cep': '37190000', 'endereco': 'Rua de teste', 'numero': '1',
                 'bairro': 'Centro', 'cidade': 'Três Pontas', 'uf': 'MG'},
    )
    asyncio.run(stripe_apple_pay.iniciar(payload, Response(), db, {'role': 'cliente', 'sub': '2'}))
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'MERCADO_PAGO')
    checkout = db.query(CheckoutStripe).one()
    assert checkout.valor == Decimal('14')
    assert checkout.vrtaxaclubbar == Decimal('0.70')
    assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('10')
    checkout.intent_id = 'pi_exemplo'
    db.commit()
    return cfg, checkout


def _autorizacao(checkout, estado):
    return {'id': checkout.intent_id, 'currency': 'brl', 'livemode': False, 'capture_method': 'manual',
            'amount': 1400, 'amount_capturable': 1400, 'amount_received': 1400,
            'application_fee_amount': 70, 'metadata': {'clubbar_checkout': checkout.referencia},
            'status': estado, 'latest_charge': {'payment_method_details': {'card': {'wallet': {'type': 'apple_pay'}}}}}


@pytest.mark.parametrize('estado', ['requires_capture', 'succeeded'])
def test_conciliacao_apenas_libera_fichas_de_captura_existente(db, checkout_stripe, monkeypatch, estado):
    cfg, checkout = checkout_stripe
    intent = _autorizacao(checkout, estado)
    intent['latest_charge'].update(captured=estado == 'succeeded', amount_refunded=0)
    monkeypatch.setattr(stripe_apple_pay, '_consultar_intent', AsyncMock(return_value=intent))
    gateway = AsyncMock()
    monkeypatch.setattr(stripe_connect, 'api', gateway)

    resultado = asyncio.run(stripe_apple_pay._processar(db, cfg, checkout, somente_capturado=True))

    if estado == 'succeeded':
        assert resultado == {'status': 'PAGO'}
        assert db.query(Venda).one().sitvenda == 'PAGA'
        assert db.query(ItVenda).count() == 2
        assert asyncio.run(stripe_apple_pay._processar(db, cfg, checkout, somente_capturado=True)) == {'status': 'PAGO'}
        assert db.query(Venda).count() == 1
        assert db.query(ItVenda).count() == 2
    else:
        assert resultado == {'status': 'PENDENTE'}
        assert db.query(Venda).count() == 0
        assert db.query(ItVenda).count() == 0
    gateway.assert_not_awaited()


@pytest.mark.parametrize('captura_confirmada', [True, False])
def test_stripe_valida_e_reserva_a_compra_antes_da_captura(db, checkout_stripe, monkeypatch, captura_confirmada):
    cfg, checkout = checkout_stripe
    estado = 'requires_capture'

    async def consultar(*_):
        return _autorizacao(checkout, estado)

    async def capturar(_, metodo, caminho, **kwargs):
        nonlocal estado
        assert metodo == 'POST' and caminho.endswith('/capture')
        assert kwargs['dados'] == {'amount_to_capture': 1400, 'application_fee_amount': 70}
        assert db.query(Venda).one().sitvenda == 'PENDENTE'
        assert db.query(ReservaCompreGanhe).one().situacao == 'RESERVADA'
        assert db.query(CashbackMovimento).filter_by(tipomovimento='DEBITO').one().sitcashback == 'PENDENTE'
        assert db.query(PedidoEntrega).count() == 0
        if captura_confirmada:
            estado = 'succeeded'
        else:
            raise httpx.ReadTimeout('Resposta simulada perdida')

    monkeypatch.setattr(stripe_apple_pay, '_consultar_intent', consultar)
    chamada = AsyncMock(side_effect=capturar)
    monkeypatch.setattr(stripe_connect, 'api', chamada)
    if captura_confirmada:
        for _ in range(2):
            assert asyncio.run(stripe_apple_pay._processar(db, cfg, checkout)) == {'status': 'PAGO'}
        assert db.query(Venda).one().sitvenda == 'PAGA'
        assert db.query(Carrinho).one().sitcarrinho == 'FECHADO'
        assert db.query(PagVenda).one().vrpagvenda == Decimal('14')
        assert db.query(PedidoEntrega).one().cidadeentrega == 'Três Pontas'
        assert db.query(ReservaCompreGanhe).one().situacao == 'CONSUMIDA'
        assert db.query(CashbackMovimento).filter_by(tipomovimento='DEBITO').one().sitcashback == 'UTILIZADO'
        assert sorted((i.vrunititvenda, i.vrtaxaitvenda) for i in db.query(ItVenda)) == [
            (Decimal('0'), Decimal('0')), (Decimal('20'), Decimal('0.70')),
        ]
    else:
        with pytest.raises(httpx.ReadTimeout):
            asyncio.run(stripe_apple_pay._processar(db, cfg, checkout))
        db.rollback()
        assert checkout.status == 'CAPTURANDO'
        assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('4')
        estado = 'canceled'
        for _ in range(2):
            assert asyncio.run(stripe_apple_pay._processar(db, cfg, checkout)) == {'status': 'CANCELADO'}
        assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('10')
        assert db.query(ReservaCompreGanhe).one().situacao == 'LIBERADA'
        assert db.query(Venda).one().sitvenda == 'CANCELADA'
        assert db.query(PedidoEntrega).count() == 0
    chamada.assert_awaited_once()


def test_alteracao_do_cashback_cancela_autorizacao_e_reverte_venda_incompleta(db, checkout_stripe, monkeypatch):
    cfg, checkout = checkout_stripe
    db.query(CashbackSaldo).one().vrdisponivel = Decimal('2')
    db.commit()
    monkeypatch.setattr(stripe_apple_pay, '_consultar_intent',
                        AsyncMock(return_value=_autorizacao(checkout, 'requires_capture')))
    cancelar = AsyncMock(return_value={'status': 'canceled'})
    monkeypatch.setattr(stripe_connect, 'api', cancelar)

    resultado = asyncio.run(stripe_apple_pay._processar(db, cfg, checkout))

    assert resultado['status'] == 'CANCELADO'
    assert 'saldo de cashback mudou' in resultado['mensagem']
    cancelar.assert_awaited_once()
    assert cancelar.call_args.args[2].endswith('/cancel')
    assert db.query(Venda).count() == 0
    assert db.query(ReservaCompreGanhe).count() == 0
    assert db.query(CashbackMovimento).filter_by(tipomovimento='DEBITO').count() == 0
    assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('2')
