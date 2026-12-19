import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from fastapi import HTTPException
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core import credential_crypto
from app.models.cliente import Cliente
from app.routers import mercado_pago_cartoes_globais as rota
from app.services.mercado_pago_cartao_global import dados_do_cartao


@pytest.mark.parametrize('vinculo_previo', [True, False])
def test_guarda_dados_criptografados_apenas_no_cartao(monkeypatch, vinculo_previo):
    engine = create_engine('sqlite://')
    Cliente.__table__.create(engine)
    rota.ClienteMercadoPagoGlobal.__table__.create(engine)
    rota.MercadoPagoDadosCartao.__table__.create(engine)
    monkeypatch.setattr(credential_crypto, 'ASAAS_CREDENTIAL_ENCRYPTION_KEY', Fernet.generate_key().decode())
    cartao = {
        'id': 'cartao-novo', 'last_four_digits': '1234', 'payment_method': {'id': 'visa'},
    }
    chamadas_de_criacao = [
        call('GET', '/v1/customers/search', 'token', params={'email': 'conta@example.com'}),
        call('POST', '/v1/customers', 'token', json={'email': 'conta@example.com'}),
    ]
    mercado_pago = AsyncMock(side_effect=[
        *([] if vinculo_previo else [{'results': []}, {'id': 'customer'}]),
        cartao,
        None,
    ])
    monkeypatch.setattr(rota, 'requisitar', mercado_pago)
    with Session(engine) as db:
        cliente = Cliente(cliente_id=42, nmcliente='Cliente de teste', emailcliente='conta@example.com',
                          nrcpfcliente='12345678909', senhahashcli='hash', emailconf='N')
        db.add(cliente)
        if vinculo_previo:
            db.add(rota.ClienteMercadoPagoGlobal(cliente_id=42, conta_mp_id='central', customer_id='customer'))
        db.commit()
        monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token', 'central', 'public-key')))
        dados = {'email': 'titular@example.com', 'cpf': '98765432100'}
        resultado = asyncio.run(rota.salvar(
            7, rota.CartaoIn(token='token-cartao', dados_cartao=dados), {'sub': '42'}, db,
        ))
        assert resultado['id'] == 'cartao-novo'
        assert 'dados_cartao' not in resultado
        assert mercado_pago.await_args_list == [
            *([] if vinculo_previo else chamadas_de_criacao),
            call('POST', '/v1/customers/customer/cards', 'token', json={'token': 'token-cartao'}),
        ]
        vinculo = rota.buscar(db, cliente.cliente_id, 'central')
        registro = db.get(rota.MercadoPagoDadosCartao, (42, 'central', 'customer', 'cartao-novo'))
        assert dados['email'] not in registro.dados_criptografados
        assert dados['cpf'] not in registro.dados_criptografados
        assert dados_do_cartao(db, vinculo, 'cartao-novo').model_dump() == dados
        assert dados_do_cartao(db, vinculo, 'cartao-antigo') is None
        assert cliente.emailcliente == 'conta@example.com'
        assert cliente.nrcpfcliente == '12345678909'
        assert cliente.emailconf == 'N'

        asyncio.run(rota.excluir(7, 'cartao-novo', {'sub': '42'}, db))
        assert dados_do_cartao(db, vinculo, 'cartao-novo') is None
    engine.dispose()


def test_listagem_sem_vinculo_nao_consulta_cartoes(monkeypatch):
    cliente = SimpleNamespace(cliente_id=42)
    monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token', 'central', 'public-key')))
    monkeypatch.setattr(rota, 'buscar', lambda *args: None)
    consulta = AsyncMock()
    monkeypatch.setattr(rota, 'requisitar', consulta)
    result = asyncio.run(rota.listar(7, {'sub': '42'}, None))
    assert result == {'customer_id': None, 'cards': [], 'public_key': 'public-key'}
    consulta.assert_not_awaited()


@pytest.mark.parametrize('emissor', [None, {'id': 123, 'name': 'Banco'}])
def test_listagem_retorna_somente_metadados_do_cartao(monkeypatch, emissor):
    cliente = SimpleNamespace(cliente_id=42)
    monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token', 'central', 'public-key')))
    monkeypatch.setattr(rota, 'buscar', lambda *args: SimpleNamespace(customer_id='customer'))
    consulta = AsyncMock(return_value=[{'id': 'card', 'last_four_digits': '1234',
                                       'payment_method': {'id': 'visa'}, 'card_number': 'nao-retornar',
                                       'issuer': emissor}])
    monkeypatch.setattr(rota, 'requisitar', consulta)
    resultado = asyncio.run(rota.listar(7, {'sub': '42'}, None))
    esperado = {'id': 'card', 'final': '1234', 'bandeira': 'visa'}
    if emissor:
        esperado['issuer_id'] = '123'
    assert resultado['cards'] == [esperado]


def test_nao_exclui_cartao_sem_vinculo(monkeypatch):
    cliente = SimpleNamespace(cliente_id=42)
    monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token', 'central', 'public-key')))
    monkeypatch.setattr(rota, 'buscar', lambda *args: None)
    consulta = AsyncMock()
    monkeypatch.setattr(rota, 'requisitar', consulta)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(rota.excluir(7, 'card', {'sub': '42'}, None))
    assert exc.value.status_code == 404
    consulta.assert_not_awaited()


def test_usuario_nao_cliente_nao_acessa_conta_central(monkeypatch):
    central = AsyncMock()
    monkeypatch.setattr(rota, 'credencial_central', central)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(rota.contexto(7, {'role': 'admin', 'sub': '42'}, None))
    assert exc.value.status_code == 403
    central.assert_not_awaited()


def test_nao_vincula_cadastro_existente_sem_email_confirmado(monkeypatch):
    cliente = SimpleNamespace(cliente_id=42, emailconf='N', emailcliente='conta@example.com')
    monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token', 'central', 'public-key')))
    monkeypatch.setattr(rota, 'buscar', lambda *args: None)
    consulta = AsyncMock(return_value={
        'results': [{'id': 'customer-antigo', 'email': 'conta@example.com'}],
    })
    monkeypatch.setattr(rota, 'requisitar', consulta)
    class Query:
        def filter_by(self, **kwargs): return self
        def with_for_update(self): return self
        def one(self): return cliente
    class DB:
        def query(self, model): return Query()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(rota.salvar(7, rota.CartaoIn(token='token'), {'sub': '42'}, DB()))
    assert exc.value.status_code == 409
    consulta.assert_awaited_once_with(
        'GET', '/v1/customers/search', 'token', params={'email': 'conta@example.com'},
    )


def test_salva_no_cliente_central_existente_com_email_confirmado(monkeypatch):
    cliente = SimpleNamespace(cliente_id=42, emailconf='S', emailcliente='cliente@example.test')
    monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token-central', 'central', 'public-key')))
    monkeypatch.setattr(rota, 'buscar', lambda *args: None)
    monkeypatch.setattr(rota, 'ClienteMercadoPagoGlobal', lambda **kwargs: SimpleNamespace(**kwargs))
    consulta = AsyncMock(side_effect=[
        {'results': [{'id': 'customer-central', 'email': 'cliente@example.test'}]},
        {'id': 'novo-cartao', 'last_four_digits': '1234', 'payment_method': {'id': 'visa'}},
    ])
    monkeypatch.setattr(rota, 'requisitar', consulta)
    class Query:
        def filter_by(self, **kwargs): return self
        def with_for_update(self): return self
        def one(self): return cliente
        def first(self): return None
    class DB:
        def __init__(self): self.adicionado = None
        def query(self, model): return Query()
        def add(self, item): self.adicionado = item
        def commit(self): pass
    db = DB()
    resultado = asyncio.run(rota.salvar(7, rota.CartaoIn(token='token-cartao'), {'sub': '42'}, db))
    assert db.adicionado.customer_id == 'customer-central'
    assert resultado['id'] == 'novo-cartao'
    assert consulta.await_args_list[1].args[:3] == ('POST', '/v1/customers/customer-central/cards', 'token-central')
