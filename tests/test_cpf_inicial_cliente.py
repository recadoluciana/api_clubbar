import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.models.cliente import Cliente
from app.routers import clientes


@pytest.fixture
def perfil_cliente():
    engine = create_engine(
        'sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool,
    )
    Cliente.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            Cliente(cliente_id=1, nmcliente='Cliente Teste',
                    emailcliente='cliente@example.test', senhahashcli='hash'),
            Cliente(cliente_id=2, nmcliente='Outro Cliente', nrcpfcliente='11144477735',
                    emailcliente='outro@example.test', senhahashcli='hash'),
        ])
        db.commit()

    def sessao():
        with Session(engine) as db:
            yield db

    usuario = {'sub': '1', 'role': 'cliente'}
    app = FastAPI()
    app.include_router(clientes.router)
    app.dependency_overrides[clientes.get_db] = sessao
    app.dependency_overrides[clientes.get_usuario_logado] = lambda: usuario
    with TestClient(app) as client:
        yield client, usuario
    engine.dispose()


_ROTA = '/clientes/me/cpf'


def test_preenche_cpf_vazio_sem_alterar_outros_dados_ou_sobrescrever(perfil_cliente):
    client, _ = perfil_cliente
    cpf_cliente = {'nrcpfcliente': '52998224725'}
    assert client.put(_ROTA, json={**cpf_cliente, 'emailcliente': 'terceiro@example.test'}).json() == cpf_cliente
    assert client.put(_ROTA, json=cpf_cliente).json() == cpf_cliente
    assert client.put(_ROTA, json={'nrcpfcliente': '12345678909'}).json() == cpf_cliente

    perfil = client.get('/clientes/me').json()
    assert perfil['nrcpfcliente'] == cpf_cliente['nrcpfcliente']
    assert perfil['emailcliente'] == 'cliente@example.test'
    assert perfil['nmcliente'] == 'Cliente Teste'


@pytest.mark.parametrize(('cpf', 'status'), [('00000000000', 422), ('11144477735', 409)])
def test_cpf_invalido_ou_ja_cadastrado_mantem_o_perfil_vazio(perfil_cliente, cpf, status):
    client, _ = perfil_cliente
    assert client.put(_ROTA, json={'nrcpfcliente': cpf}).status_code == status
    assert client.get('/clientes/me').json()['nrcpfcliente'] is None
    assert client.put(_ROTA, json={'nrcpfcliente': '52998224725'}).status_code == 200


def test_restringe_preenchimento_ao_cliente_autenticado(perfil_cliente):
    client, usuario = perfil_cliente
    usuario['role'] = 'operador'
    assert client.put(_ROTA, json={'nrcpfcliente': '52998224725'}).status_code == 403
    usuario['role'] = 'cliente'
    assert client.get('/clientes/me').json()['nrcpfcliente'] is None


@pytest.mark.parametrize('cpf_vazio', [None, '', '   '])
def test_perfil_pode_apagar_cpf_cadastrado(perfil_cliente, cpf_vazio):
    client, _ = perfil_cliente
    cpf_cliente = {'nrcpfcliente': '52998224725'}
    assert client.put(_ROTA, json=cpf_cliente).status_code == 200

    resposta = client.put('/clientes/me', json={
        'nmcliente': 'Cliente Teste',
        'nrcpfcliente': cpf_vazio,
    })
    assert resposta.status_code == 200
    assert resposta.json()['nrcpfcliente'] is None
    assert client.get('/clientes/me').json()['nrcpfcliente'] is None
    assert client.put(_ROTA, json=cpf_cliente).json() == cpf_cliente


@pytest.mark.parametrize(('cpf', 'status'), [('123', 422), ('111.444.777-35', 400)])
def test_perfil_rejeita_cpf_invalido_ou_duplicado(perfil_cliente, cpf, status):
    client, _ = perfil_cliente
    resposta = client.put('/clientes/me', json={'nmcliente': 'Cliente Teste', 'nrcpfcliente': cpf})
    assert resposta.status_code == status
    assert client.get('/clientes/me').json()['nrcpfcliente'] is None


def test_perfil_preserva_cpf_quando_o_campo_nao_e_enviado(perfil_cliente):
    client, _ = perfil_cliente
    resposta = client.put('/clientes/me', json={
        'nmcliente': 'Cliente Teste',
        'nrcpfcliente': '529.982.247-25',
    })
    assert resposta.status_code == 200

    resposta = client.put('/clientes/me', json={'nmcliente': 'Cliente Atualizado'})
    assert resposta.status_code == 200
    assert resposta.json()['nrcpfcliente'] == '52998224725'
