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
from app.core.security import criar_jwt, get_usuario_logado, get_usuario_opcional
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from app.models.checkout_asaas_item import CheckoutAsaasItem
from app.models.checkout_asaas_pagador import CheckoutAsaasPagador
from app.models.clisenha import CliSenha
from app.models.envio_campanha_promocional import EnvioCampanhaPromocional
from app.models.itcarrinho import ItCarrinho
from app.models.itvendaparticipantehistorico import ItVendaParticipanteHistorico
from app.models.reserva_ingresso_participante import ReservaIngressoParticipante
from app.models.clienteidentidadesocial import ClienteIdentidadeSocial
from app.models.auditoria import Auditoria
from app.models.coramensagem import CoraMensagem


@compiles(BigInteger, 'sqlite')
def _integer(_element, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.fixture
def db():
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conexao:
        for model in (Cliente, Venda, ItVenda, PedidoEntrega, CheckoutAsaas,
                      CheckoutMercadoPago, ReservaIngresso, Carrinho, ClienteAsaas,
                      DispositivoPromocao, ConsentimentoPromocao, ItCarrinho,
                      CheckoutAsaasItem, CheckoutAsaasPagador, CliSenha,
                      EnvioCampanhaPromocional, ItVendaParticipanteHistorico,
                      ReservaIngressoParticipante, ClienteIdentidadeSocial, Auditoria, CoraMensagem):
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


def test_exclusao_revoga_tokens_e_anonimiza_historico(db):
    cliente = db.get(Cliente, 3)
    cliente.nrcpfcliente = '12345678901'
    item = db.get(ItVenda, 2)
    item.nmparticipante = 'Ana Maria'
    item.cpfparticipante = '12345678901'
    item.dsobsitvenda = 'telefone pessoal'
    outro = db.get(ItVenda, 4)
    outro.nmparticipante = 'Outra pessoa'
    outro.cpfparticipante = '99999999999'
    db.add(ItVendaParticipanteHistorico(itvenda_id=2, cliente_id=3,
        nmparticipanteanterior='Ana Maria', cpfparticipanteanterior='12345678901',
        nmparticipantenovo='Outra pessoa', cpfparticipantenovo='99999999999'))
    db.add(ClienteIdentidadeSocial(cliente_id=3, provedor='google', subject='social', email='ana@example.com'))
    db.add(Auditoria(tabela='cliente', registro_id='3', acao='UPDATE', ator_tipo='cliente',
        ator_id='3', ator_nome='Ana Maria', ator_email='ana@example.com', dados_anteriores={'nome': 'Ana Maria'}))
    db.add(Auditoria(tabela='itvenda', registro_id='2', acao='UPDATE', ator_tipo='USUARIO',
        ator_nome='Operador', dados_anteriores={'cpf': '123.456.789-01', 'nome': 'Ana Maria', 'valor': 5}))
    db.add(CoraMensagem(cliente_id=3, origem='CLIENTE', mensagem='Dados pessoais'))
    db.commit()
    token = HTTPAuthorizationCredentials(scheme='Bearer', credentials=criar_jwt({'role': 'cliente', 'sub': '3'}))
    assert get_usuario_logado(token, db)['sub'] == '3'
    with patch.object(clientes, 'hash_senha', return_value='hash-removido'):
        _excluir(db)
    db.expire_all()
    assert db.get(ItVenda, 2).nmparticipante is None
    assert db.get(ItVenda, 2).cpfparticipante is None
    assert db.get(ItVenda, 2).dsobsitvenda is None
    assert db.get(ItVenda, 4).nmparticipante == 'Outra pessoa'
    historico = db.query(ItVendaParticipanteHistorico).one()
    assert historico.nmparticipanteanterior is None
    assert historico.nmparticipantenovo == 'Outra pessoa'
    assert db.query(ClienteIdentidadeSocial).count() == 0
    auditoria_cliente = db.query(Auditoria).filter(Auditoria.tabela == 'cliente').one()
    assert auditoria_cliente.ator_email is None
    assert auditoria_cliente.dados_anteriores is None
    auditoria_item = db.query(Auditoria).filter(Auditoria.tabela == 'itvenda').one()
    assert auditoria_item.dados_anteriores == {'cpf': '[removido]', 'nome': '[removido]', 'valor': 5}
    assert db.query(CoraMensagem).count() == 0
    for autenticar in (get_usuario_logado, get_usuario_opcional):
        with pytest.raises(HTTPException) as erro:
            autenticar(token, db)
        assert erro.value.status_code == 401


def test_exclusao_bloqueada_durante_entrega(db):
    db.add(PedidoEntrega(venda_id=10, situacaopedido='EM_ROTA', qrcode_token='entrega',
        cepentrega='12345678', enderecoentrega='Rua', numeroentrega='1', bairroentrega='Centro',
        cidade_id=1, estado_id=1, cidadeentrega='Cidade', ufentrega='MG'))
    db.commit()
    with pytest.raises(HTTPException) as erro:
        _excluir(db)
    assert erro.value.status_code == 409
    assert db.get(Cliente, 3).sitcliente == 'ATIVO'
    assert db.get(ItVenda, 1).sititvenda == 'ATIVO'


def test_exclusao_bloqueada_durante_pagamento(db):
    db.add(CheckoutMercadoPago(cliente_id=3, loja_id=1, preference_id='pref',
        external_reference='ref', status='PENDING', valor=10))
    db.commit()
    with pytest.raises(HTTPException) as erro:
        _excluir(db)
    assert erro.value.status_code == 409
    assert db.get(Cliente, 3).sitcliente == 'ATIVO'
