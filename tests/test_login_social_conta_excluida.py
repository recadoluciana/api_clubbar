import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from app.models.cliente import Cliente
from app.models.clienteidentidadesocial import ClienteIdentidadeSocial
from app.routers import auth
from app.schemas.auth import ClienteLoginSocial


@compiles(BigInteger, 'sqlite')
def _bigint_sqlite(_element, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.fixture
def db():
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conn:
        for model in (Cliente, ClienteIdentidadeSocial):
            conn.execute(CreateTable(model.__table__, include_foreign_key_constraints=[]))
    with Session(engine, autoflush=False) as session:
        yield session
    engine.dispose()


def _login(db, monkeypatch, email='apple@example.com'):
    monkeypatch.setattr(auth, '_validar_apple', lambda _: ('apple-sub', email))
    return auth.login_social(ClienteLoginSocial(provedor='apple', id_token='x' * 20), db)


def _cliente(db, status='EXCLUIDO'):
    cliente = Cliente(cliente_id=1, nmcliente='Conta excluída',
        emailcliente='excluido@example.invalid', senhahashcli='hash', sitcliente=status)
    db.add_all([cliente, ClienteIdentidadeSocial(cliente_id=1, provedor='apple',
        subject='apple-sub', email='apple@example.com')])
    db.commit()
    return cliente


def test_login_apple_apos_exclusao_antiga_cria_conta_nova(db, monkeypatch):
    _cliente(db)
    resposta = _login(db, monkeypatch)
    assert resposta['cliente']['cliente_id'] != 1
    assert db.get(Cliente, 1).sitcliente == 'EXCLUIDO'
    identidade = db.query(ClienteIdentidadeSocial).one()
    assert identidade.cliente_id == resposta['cliente']['cliente_id']
    assert db.get(Cliente, identidade.cliente_id).sitcliente == 'ATIVO'


def test_cliente_inativado_nao_e_reativado(db, monkeypatch):
    _cliente(db, 'INATIVO')
    with pytest.raises(HTTPException) as erro:
        _login(db, monkeypatch)
    assert erro.value.status_code == 403
    assert db.query(Cliente).count() == 1
    assert db.query(ClienteIdentidadeSocial).one().cliente_id == 1


def test_conta_excluida_sem_email_verificado_nao_perde_vinculo(db, monkeypatch):
    _cliente(db)
    with pytest.raises(HTTPException) as erro:
        _login(db, monkeypatch, None)
    assert erro.value.status_code == 409
    assert db.query(ClienteIdentidadeSocial).one().cliente_id == 1


def test_cliente_excluido_sem_vinculo_gera_novo_cadastro(db, monkeypatch):
    db.add(Cliente(cliente_id=1, nmcliente='Conta excluída',
        emailcliente='excluido@example.invalid', senhahashcli='hash', sitcliente='EXCLUIDO'))
    db.commit()
    resposta = _login(db, monkeypatch)
    assert resposta['cliente']['cliente_id'] != 1
    assert db.get(Cliente, 1).sitcliente == 'EXCLUIDO'
