import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
import main
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.carrinho import Carrinho
from app.models.cliente import Cliente
from app.models.itcarrinho import ItCarrinho
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.routers import pagamentos
from app.schemas.pagamentos import PagarNovoIn

@compiles(BigInteger, 'sqlite')
def _bigint(_type, _compiler, **_kwargs): return 'INTEGER'

def test_pix_mercado_pago_reserva_e_rejeicao_libera(monkeypatch):
    engine = create_engine('sqlite://')
    for model in (BeneficioProdutoCampanha, Produto, Cliente, Loja, Carrinho, ItCarrinho, ReservaCompreGanhe, CheckoutMercadoPago):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add(Produto(produto_id=3, organizacao_id=1, nmproduto='Cerveja', sitproduto='ATIVO'))
        db.add(Produto(produto_id=4, organizacao_id=1, nmproduto='Brinde', sitproduto='ATIVO'))
        db.add(Cliente(cliente_id=1, nmcliente='Cliente', emailcliente='teste@example.com', senhahashcli='x'))
        db.add(Loja(loja_id=2, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181', provedor_pagamento='MERCADO_PAGO', vrtaxaprod=0))
        db.add(Carrinho(carrinho_id=1, cliente_id=1, organizacao_id=1, loja_id=2, sitcarrinho='ABERTO'))
        db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
            produto_id=3, produto_brinde_id=4, tipo='COMPRE_GANHE', nmcampanha='Teste',
            dthrinicio=datetime(2020,1,1), situacao='ATIVA', qtlimite=1))
        db.add(ItCarrinho(carrinho_id=1, produto_id=3, produto_brinde_id=4,
                          beneficioprodutocampanha_id=1, vrunitario=5, qtitcarrinho=1))
        db.commit()
        itens = [{'produto_id': 3, 'produto_brinde_id': 4, 'campanha_id': 1,
                  'qtitcarrinho': 1, 'vrprecoprod': 5, 'pctaxaitvenda': 0}]
        monkeypatch.setattr(pagamentos, 'get_carrinho', lambda *_: {'carrinho_id': 1, 'itens': itens})
        monkeypatch.setattr(pagamentos, 'exigir_cliente_autenticado', lambda *_: None)
        monkeypatch.setattr(pagamentos, 'cancelar_uso_pendente', lambda *_: None)
        monkeypatch.setattr(pagamentos, 'obter_token_mercado_pago_loja', AsyncMock(return_value=('token', SimpleNamespace(lojamercadopago_id=1))))
        async def criar(**kwargs):
            assert db.query(ReservaCompreGanhe).one().situacao == 'RESERVADA'
            return {'id': 123, 'point_of_interaction': {'transaction_data': {'qr_code': 'pix'}}}
        monkeypatch.setattr(pagamentos, 'criar_pagamento_pix_mercado_pago', criar)
        payload = PagarNovoIn(cliente_id=1, organizacao_id=1, loja_id=2, dsmetodopag='PIX')
        resposta = asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, db, {'role':'cliente','sub':'1'}))
        checkout = db.query(CheckoutMercadoPago).one()
        assert resposta['status'] == 'PENDING'
        assert db.query(ReservaCompreGanhe).one().situacao == 'RESERVADA'
        with pytest.raises(HTTPException):
            asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, db, {'role':'cliente','sub':'1'}))
        monkeypatch.setattr(pagamentos, 'buscar_pagamento_mercado_pago_por_id', AsyncMock(return_value={
            'id': 123, 'status': 'cancelled', 'external_reference': checkout.external_reference}))
        result = asyncio.run(pagamentos._consultar_status_checkout_mercado_pago(checkout=checkout, db=db))
        assert result['status'] == 'CANCELADO'
        db.expire_all()
        assert db.query(ReservaCompreGanhe).one().situacao == 'LIBERADA'
    engine.dispose()
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.models.cashback_movimento import CashbackMovimento
from app.models.beneficio_produto import BeneficioProdutoResgate
from app.services import venda_gateway_service


def test_confirmacao_mercado_pago_gera_par_e_consome_reserva(monkeypatch):
    engine = create_engine('sqlite://')
    for model in (BeneficioProdutoCampanha, BeneficioProdutoResgate, Produto, Cliente, Loja,
                  Carrinho, ItCarrinho, ReservaCompreGanhe, CheckoutMercadoPago, Venda, ItVenda, PagVenda, CashbackMovimento):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add_all([
            Produto(produto_id=3, organizacao_id=1, nmproduto='Cerveja', sitproduto='ATIVO'),
            Produto(produto_id=4, organizacao_id=1, nmproduto='Brinde', sitproduto='ATIVO'),
            Loja(loja_id=2, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181', nrdiavalidade=90),
            Carrinho(carrinho_id=1, cliente_id=1, organizacao_id=1, loja_id=2, sitcarrinho='ABERTO'),
            BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
                produto_id=3, produto_brinde_id=4, tipo='COMPRE_GANHE', nmcampanha='Teste',
                dthrinicio=datetime(2020,1,1), situacao='ATIVA', qtlimite=1),
            ItCarrinho(carrinho_id=1, produto_id=3, produto_brinde_id=4,
                beneficioprodutocampanha_id=1, vrunitario=5, qtitcarrinho=1),
            ReservaCompreGanhe(campanha_id=1, carrinho_id=1, referencia='ref-mp', quantidade=1, situacao='RESERVADA'),
            CheckoutMercadoPago(checkout_mercadopago_id=1, carrinho_id=1, cliente_id=1, loja_id=2,
                lojamercadopago_id=1, preference_id='pix', payment_id='123', external_reference='ref-mp',
                status='PENDING', valor=5, vrcashbackusado=0),
        ])
        db.commit()
        itens = [{'produto_id': 3, 'produto_brinde_id': 4, 'campanha_id': 1,
                  'qtitcarrinho': 1, 'vrprecoprod': 5, 'pctaxaitvenda': 0}]
        def buscar_carrinho(*_, commit_revisao):
            assert commit_revisao is False
            return {'carrinho_id': 1, 'itens': itens}

        monkeypatch.setattr(venda_gateway_service, 'get_carrinho', buscar_carrinho)
        monkeypatch.setattr(venda_gateway_service, 'confirmar_uso', lambda *_: None)
        monkeypatch.setattr(venda_gateway_service, 'gerar_cashback_venda', lambda *_: None)
        monkeypatch.setattr(pagamentos, 'obter_token_mercado_pago_loja', AsyncMock(return_value=('token', None)))
        monkeypatch.setattr(pagamentos, 'buscar_pagamento_mercado_pago_por_id', AsyncMock(return_value={
            'id': 123, 'status': 'approved', 'transaction_amount': 5, 'external_reference': 'ref-mp'}))
        monkeypatch.setattr(pagamentos, '_notificar_confirmacao_mercado_pago', lambda *_: None)
        checkout = db.get(CheckoutMercadoPago, 1)
        resultado = asyncio.run(pagamentos._consultar_status_checkout_mercado_pago(checkout=checkout, db=db))
        assert resultado['status'] == 'PAGO'
        fichas = db.query(ItVenda).filter_by(venda_id=resultado['venda_id']).all()
        assert len(fichas) == 2
        assert {f.produto_id for f in fichas} == {3, 4}
        assert len({f.grupo_compre_ganhe for f in fichas}) == 1
        assert db.query(ReservaCompreGanhe).one().situacao == 'CONSUMIDA'
        assert asyncio.run(pagamentos._consultar_status_checkout_mercado_pago(checkout=checkout, db=db))['status'] == 'PAGO'
        assert db.query(ItVenda).count() == 2
    engine.dispose()
