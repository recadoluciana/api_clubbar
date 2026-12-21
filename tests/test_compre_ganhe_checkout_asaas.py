from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_asaas_item import CheckoutAsaasItem
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.produto import Produto
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.routers.carrinho import _verificar_carrinho_sem_pagamento_promocional
from app.routers.pagamentos import _reservar_checkout_asaas_compre_ganhe
from app.services.compre_ganhe_reserva_service import liberar_reserva

@compiles(BigInteger, 'sqlite')
def _bigint(_type, _compiler, **_kwargs): return 'INTEGER'

def test_checkout_asaas_preserva_brinde_e_reserva_antes_da_cobranca():
    engine = create_engine('sqlite://')
    for model in (BeneficioProdutoCampanha, Produto, Carrinho, ItCarrinho, ReservaCompreGanhe, CheckoutAsaas, CheckoutAsaasItem):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add(Produto(produto_id=4, organizacao_id=1, nmproduto='Brinde', sitproduto='ATIVO'))
        db.add(Carrinho(carrinho_id=1, cliente_id=1, organizacao_id=1, loja_id=2, sitcarrinho='ABERTO'))
        db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
            produto_id=3, produto_brinde_id=4, tipo='COMPRE_GANHE', nmcampanha='Teste',
            dthrinicio=datetime(2020, 1, 1), situacao='ATIVA', qtlimite=1))
        db.add(ItCarrinho(carrinho_id=1, produto_id=3, produto_brinde_id=4,
                          beneficioprodutocampanha_id=1, vrunitario=5, qtitcarrinho=1))
        db.commit()
        itens = [{'produto_id': 3, 'produto_brinde_id': 4, 'campanha_id': 1,
                  'qtitcarrinho': 1, 'vrunitario': 5, 'nmproduto': 'Produto', 'subtotal': 5}]
        with patch('app.routers.pagamentos.registrar_snapshot_doacao'), patch('app.routers.pagamentos.vincular_uso_ao_checkout'):
            checkout = _reservar_checkout_asaas_compre_ganhe(db, itens=itens, carrinho_id=1,
                cliente_id=1, loja_id=2, referencia='PIX-teste', valor=5, taxa=0,
                cashback=Decimal(0), wallet_loja='wallet', entrega=None, pix=True,
                debitos=[], campanha_doacao=None)
        db.expire_all()
        assert checkout.status == 'CREATING_PIX'
        assert db.query(CheckoutAsaasItem).one().produto_brinde_id == 4
        assert db.query(ReservaCompreGanhe).one().situacao == 'RESERVADA'
        with pytest.raises(HTTPException):
            _verificar_carrinho_sem_pagamento_promocional(db, 1)
        liberar_reserva(db, referencia='PIX-teste'); db.commit()
        _verificar_carrinho_sem_pagamento_promocional(db, 1)
    engine.dispose()
import asyncio
from unittest.mock import AsyncMock
from app.models.loja import Loja
from app.routers import pagamentos
from app.schemas.pagamentos import PagarNovoIn

@pytest.mark.parametrize('falha', [False, True, 'recusada'])
def test_pix_asaas_reserva_antes_da_chamada_e_preserva_resposta_perdida(monkeypatch, falha):
    monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'ASAAS')
    engine = create_engine('sqlite://')
    for model in (BeneficioProdutoCampanha, Produto, Loja, Carrinho, ItCarrinho, ReservaCompreGanhe, CheckoutAsaas, CheckoutAsaasItem):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add(Produto(produto_id=3, organizacao_id=1, nmproduto='Produto', sitproduto='ATIVO'))
        db.add(Produto(produto_id=4, organizacao_id=1, nmproduto='Brinde', sitproduto='ATIVO'))
        db.add(Loja(loja_id=2, organizacao_id=1, nmloja='Loja', cpfcnpjloja='11222333000181'))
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
        monkeypatch.setattr(pagamentos, '_cancelar_tentativas_anteriores', AsyncMock())
        monkeypatch.setattr(pagamentos, 'obter_conta_asaas_da_loja', lambda *_: ('chave', 'wallet'))
        monkeypatch.setattr(pagamentos, 'obter_campanha_doacao_vigente', lambda *_ , **__: None)
        monkeypatch.setattr(pagamentos, 'validar_campanha_para_split', lambda *_ , **__: None)
        monkeypatch.setattr(pagamentos, 'garantir_webhook_pagamentos_asaas', AsyncMock())
        monkeypatch.setattr(pagamentos, 'obter_ou_criar_customer_asaas_loja', AsyncMock(return_value='cliente'))
        monkeypatch.setattr(pagamentos, 'montar_splits_pagamento', lambda *_ , **__: [])
        monkeypatch.setattr(pagamentos, 'registrar_snapshot_doacao', lambda *_ , **__: None)
        monkeypatch.setattr(pagamentos, 'vincular_uso_ao_checkout', lambda *_ , **__: None)
        monkeypatch.setattr(pagamentos, 'cancelar_uso_pendente', lambda *_: None)
        async def criar(**kwargs):
            assert db.query(ReservaCompreGanhe).one().situacao == 'RESERVADA'
            assert db.query(CheckoutAsaasItem).one().produto_brinde_id == 4
            if falha == 'recusada': raise pagamentos.CriacaoCobrancaAsaasRecusada(422, 'recusada')
            if falha: raise RuntimeError('resposta perdida')
            return {'payment': {'id': 'pago'}, 'qrCode': {'payload': 'pix'}}
        monkeypatch.setattr(pagamentos, 'criar_cobranca_pix_asaas', criar)
        payload = PagarNovoIn(cliente_id=1, organizacao_id=1, loja_id=2, dsmetodopag='PIX')
        if falha:
            with pytest.raises(HTTPException):
                asyncio.run(pagamentos.criar_pix_cliente(payload, db, {'role':'cliente','sub':'1'}))
            assert db.query(CheckoutAsaas).one().status == ('REJECTED' if falha == 'recusada' else 'CREATING_PIX')
        else:
            resultado = asyncio.run(pagamentos.criar_pix_cliente(payload, db, {'role':'cliente','sub':'1'}))
            assert resultado['pix_copia_cola'] == 'pix'
            assert db.query(CheckoutAsaas).one().status == 'PENDING'
        assert db.query(ReservaCompreGanhe).one().situacao == ('LIBERADA' if falha == 'recusada' else 'RESERVADA')
    engine.dispose()
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.services.venda_gateway_service import criar_venda_paga_por_checkout_snapshot


def test_checkout_confirmado_entrega_ambos_e_consome_reserva(monkeypatch):
    engine = create_engine('sqlite://')
    for model in (BeneficioProdutoCampanha, Produto, Carrinho, ItCarrinho, ReservaCompreGanhe,
                  CheckoutAsaas, CheckoutAsaasItem, Venda, ItVenda, PagVenda):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add(Carrinho(carrinho_id=1, cliente_id=1, organizacao_id=1, loja_id=2, sitcarrinho='ABERTO'))
        db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
            produto_id=3, produto_brinde_id=4, tipo='COMPRE_GANHE', nmcampanha='Teste',
            dthrinicio=datetime(2020,1,1), situacao='ATIVA', qtlimite=1))
        db.add(CheckoutAsaas(checkout_asaas_id=1, carrinho_id=1, cliente_id=1, loja_id=2,
            checkout_id='pix', external_reference='ref-1', status='PENDING', valor=5))
        db.add(CheckoutAsaasItem(checkout_asaas_item_id=1, checkout_asaas_id=1, produto_id=3,
            produto_brinde_id=4, beneficioprodutocampanha_id=1, nmproduto='Produto', quantidade=1,
            vrunitario=5, subtotal=5, total_com_taxa=5, pctaxaitvenda=0, vrtaxaitvenda=0))
        db.add(ReservaCompreGanhe(campanha_id=1, carrinho_id=1, referencia='ref-1', quantidade=1, situacao='RESERVADA'))
        db.commit()
        monkeypatch.setattr('app.services.venda_gateway_service.validar_confirmacao_asaas_checkout', lambda *_ , **__: None)
        monkeypatch.setattr('app.services.venda_gateway_service.set_venda_como_paga', lambda *_ , **__: {'ok': True})
        monkeypatch.setattr('app.services.venda_gateway_service.gerar_cashback_venda', lambda *_: None)
        resultado = asyncio.run(criar_venda_paga_por_checkout_snapshot(db, checkout_asaas_id=1,
            gateway='ASAAS', pagamento={'id':'pag-1', 'status':'RECEIVED'}))
        db.flush()
        fichas = db.query(ItVenda).filter_by(venda_id=resultado['venda_id']).all()
        assert len(fichas) == 2
        assert {f.produto_id for f in fichas} == {3, 4}
        assert len({f.grupo_compre_ganhe for f in fichas}) == 1
        assert db.query(ReservaCompreGanhe).one().situacao == 'CONSUMIDA'
    engine.dispose()
from app.routers import asaas_webhook as webhook

class _Request:
    headers = {}
    def __init__(self, event, ref):
        self.body = {'event': event, 'checkout': {'id': 'checkout-real', 'externalReference': ref}}
    async def json(self): return self.body


def test_webhook_checkout_criado_e_expirado_libera_reserva(monkeypatch):
    engine = create_engine('sqlite://')
    for model in (BeneficioProdutoCampanha, ReservaCompreGanhe, CheckoutAsaas):
        model.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add(CheckoutAsaas(checkout_asaas_id=1, carrinho_id=1, cliente_id=1, loja_id=2,
            checkout_id='ref-1', external_reference='ref-1', status='CREATING', valor=5))
        db.add(ReservaCompreGanhe(campanha_id=1, carrinho_id=1, referencia='ref-1', quantidade=1, situacao='RESERVADA'))
        db.commit()
        monkeypatch.setattr(webhook, 'validar_token_webhook_asaas', lambda *_: None)
        monkeypatch.setattr(webhook, 'cancelar_uso_pendente', lambda *_: None)
        criado = asyncio.run(webhook.asaas_webhook(_Request('CHECKOUT_CREATED', 'ref-1'), db))
        assert criado['status'] == 'ACTIVE'
        assert db.get(CheckoutAsaas, 1).checkout_id == 'checkout-real'
        fim = asyncio.run(webhook.asaas_webhook(_Request('CHECKOUT_EXPIRED', 'ref-1'), db))
        assert fim['status'] == 'EXPIRED'
        db.expire_all()
        assert db.query(ReservaCompreGanhe).one().situacao == 'LIBERADA'
    engine.dispose()
