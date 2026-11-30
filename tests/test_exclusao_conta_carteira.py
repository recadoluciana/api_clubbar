from datetime import datetime
from unittest.mock import patch

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable
from main import app as _app

from app.models.carrinho import Carrinho
from app.models.checkout_asaas import CheckoutAsaas
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.cliente import Cliente
from app.models.clienteasaas import ClienteAsaas
from app.models.consentimento_promocao import ConsentimentoPromocao
from app.models.dispositivo_promocao import DispositivoPromocao
from app.models.itvenda import ItVenda
from app.models.pedidoentrega import PedidoEntrega
from app.models.reserva_ingresso import ReservaIngresso
from app.models.venda import Venda
from app.routers import clientes
from app.schemas.cliente import ExcluirContaClienteRequest


@compiles(BigInteger, 'sqlite')
def _integer(_element, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.fixture
def db():
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conexao:
        for model in (Cliente, Venda, ItVenda, PedidoEntrega, CheckoutAsaas,
                      CheckoutMercadoPago, ReservaIngresso, Carrinho, ClienteAsaas,
                      DispositivoPromocao, ConsentimentoPromocao):
            conexao.execute(CreateTable(model.__table__, include_foreign_key_constraints=[]))
    db = sessionmaker(bind=engine, autoflush=False)()
    db.add_all([
        Cliente(cliente_id=3, nmcliente='Ana Maria', emailcliente='ana@example.com', senhahashcli='hash', sitcliente='ATIVO'),
        Cliente(cliente_id=4, nmcliente='Outro', emailcliente='outro@example.com', senhahashcli='hash', sitcliente='ATIVO'),
        Venda(venda_id=10, cliente_id=3, loja_id=1, organizacao_id=1, tipovenda='PRODUTO', sitvenda='PAGA', totalvenda=10),
        Venda(venda_id=11, cliente_id=4, loja_id=1, organizacao_id=1, tipovenda='PRODUTO', sitvenda='PAGA', totalvenda=10),
        ItVenda(itvenda_id=1, venda_id=10, tipoitem='PRODUTO', produto_id=1, qtitvenda=1, vrunititvenda=5, qrtokenitvenda='produto', sititvenda='ATIVO', identregaitvenda='NAO'),
        ItVenda(itvenda_id=2, venda_id=10, tipoitem='INGRESSO', produto_id=2, qtitvenda=1, vrunititvenda=5, qrtokenitvenda='ingresso', sititvenda='ATIVO', identregaitvenda='NAO'),
        ItVenda(itvenda_id=3, venda_id=10, tipoitem='PRODUTO', produto_id=1, qtitvenda=1, vrunititvenda=5, qrtokenitvenda='usado', sititvenda='ATIVO', identregaitvenda='SIM'),
        ItVenda(itvenda_id=4, venda_id=11, tipoitem='PRODUTO', produto_id=1, qtitvenda=1, vrunititvenda=5, qrtokenitvenda='outro', sititvenda='ATIVO', identregaitvenda='NAO'),
    ])
    db.commit()
    yield db
    db.close()
    engine.dispose()


def _excluir(db):
    return clientes.excluir_minha_conta(ExcluirContaClienteRequest(primeiro_nome='ana'),
                                       {'role': 'cliente', 'sub': '3'}, db)


def test_exclusao_invalida_apenas_itens_nao_utilizados_do_cliente(db):
    with patch.object(clientes, 'hash_senha', return_value='hash-removido'):
        assert _excluir(db).status_code == 204
    db.expire_all()
    assert db.get(Cliente, 3).sitcliente == 'EXCLUIDO'
    assert db.get(ItVenda, 1).sititvenda == 'CANCELADO'
    assert db.get(ItVenda, 2).sititvenda == 'CANCELADO'
    assert db.get(ItVenda, 3).sititvenda == 'ATIVO'
    assert db.get(ItVenda, 4).sititvenda == 'ATIVO'
    assert db.get(Venda, 10).sitvenda == 'PAGA'
    assert db.get(ItVenda, 1).vrreembolso is None
def test_nao_altera_cancelamento_que_ja_esta_em_processamento(db):
    db.get(ItVenda, 1).sititvenda = 'CANCELAMENTO_SOLICITADO'
    db.commit()
    with patch.object(clientes, 'hash_senha', return_value='hash-removido'):
        _excluir(db)
    db.expire_all()
    assert db.get(Cliente, 3).sitcliente == 'EXCLUIDO'
    assert db.get(ItVenda, 1).sititvenda == 'CANCELAMENTO_SOLICITADO'
    assert db.get(ItVenda, 2).sititvenda == 'CANCELADO'
