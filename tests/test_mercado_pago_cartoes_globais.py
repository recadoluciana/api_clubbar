import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.routers import mercado_pago_cartoes_globais as rota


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


def test_nao_salva_cartao_sem_email_confirmado(monkeypatch):
    cliente = SimpleNamespace(cliente_id=42, emailconf='N')
    monkeypatch.setattr(rota, 'contexto', AsyncMock(return_value=(cliente, 'token', 'central', 'public-key')))
    monkeypatch.setattr(rota, 'buscar', lambda *args: None)
    consulta = AsyncMock()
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
    consulta.assert_not_awaited()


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
