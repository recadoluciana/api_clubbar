from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models.cliente import Cliente
from app.models.cliente_email_confirmacao import ClienteEmailConfirmacao
from app.routers import clientes


@pytest.fixture
def confirmacao_email(monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Cliente.__table__.create(engine)
    ClienteEmailConfirmacao.__table__.create(engine)
    with Session(engine) as db:
        db.add(Cliente(cliente_id=42, nmcliente='Cliente de teste',
                       emailcliente='cliente@example.test', senhahashcli='hash'))
        db.commit()

    def sessao():
        with Session(engine) as db:
            yield db

    envios = []
    usuario = {'sub': '42', 'role': 'cliente'}
    monkeypatch.setattr(clientes, 'enviar_confirmacao_email_cliente', lambda email, codigo: envios.append((email, codigo)))
    app = FastAPI()
    app.include_router(clientes.router)
    app.dependency_overrides[clientes.get_db] = sessao
    app.dependency_overrides[clientes.get_usuario_logado] = lambda: usuario
    with TestClient(app) as client:
        yield client, engine, usuario, envios
    engine.dispose()


_ROTA = '/clientes/me/confirmacao-email'


def test_confirma_apenas_o_email_cadastrado(confirmacao_email):
    client, engine, _, envios = confirmacao_email
    assert client.post(_ROTA, json={'email': 'outro@example.test'}).json() == {'confirmado': False}
    email, codigo = envios[0]
    assert email == 'cliente@example.test'
    with Session(engine) as db:
        pedido = db.get(ClienteEmailConfirmacao, 42)
        assert pedido.token_hash != codigo
        assert db.get(Cliente, 42).emailconf == 'N'

    assert client.post(f'{_ROTA}/verificar', json={'codigo': codigo}).json() == {'confirmado': True}
    with Session(engine) as db:
        cliente = db.get(Cliente, 42)
        assert cliente.emailconf == 'S'
        assert cliente.emailcliente == email
        assert db.get(ClienteEmailConfirmacao, 42) is None
    assert client.post(_ROTA).json() == {'confirmado': True}
    assert len(envios) == 1


def test_limita_reenvio_e_tentativas(confirmacao_email):
    client, engine, _, envios = confirmacao_email
    assert client.post(_ROTA).status_code == 200
    assert client.post(_ROTA).status_code == 429
    certo = envios[0][1]
    errado = f'{(int(certo) + 1) % 100_000_000:08d}'
    for _ in range(5):
        assert client.post(f'{_ROTA}/verificar', json={'codigo': errado}).status_code == 400
    assert client.post(f'{_ROTA}/verificar', json={'codigo': certo}).status_code == 400
    with Session(engine) as db:
        assert db.get(Cliente, 42).emailconf == 'N'


@pytest.mark.parametrize('alteracao', ['expiracao', 'email'])
def test_codigo_antigo_nao_confirma_email(confirmacao_email, alteracao):
    client, engine, _, envios = confirmacao_email
    assert client.post(_ROTA).status_code == 200
    with Session(engine) as db:
        if alteracao == 'expiracao':
            db.get(ClienteEmailConfirmacao, 42).enviado_em -= timedelta(minutes=11)
        else:
            db.get(Cliente, 42).emailcliente = 'outro@example.test'
        db.commit()
    assert client.post(f'{_ROTA}/verificar', json={'codigo': envios[0][1]}).status_code == 400
    assert client.get('/clientes/me').json()['email_confirmado'] is False


def test_outro_tipo_de_usuario_nao_solicita_codigo(confirmacao_email):
    client, _, usuario, envios = confirmacao_email
    usuario['role'] = 'operador'
    assert client.post(_ROTA).status_code == 403
    assert envios == []
