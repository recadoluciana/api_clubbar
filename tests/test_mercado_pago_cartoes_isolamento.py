import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.routers import mercado_pago_cartoes as routes


def test_listagem_nao_busca_cartoes_sem_vinculo(monkeypatch):
    cliente = SimpleNamespace(cliente_id=8)
    conta = SimpleNamespace(lojamercadopago_id=9, public_key='public-key')
    monkeypatch.setattr(routes, 'contexto', AsyncMock(return_value=(cliente, 'seller-token', conta)))
    monkeypatch.setattr(routes, 'buscar_vinculo', lambda db, cid, sid: None)
    request = AsyncMock()
    monkeypatch.setattr(routes, 'requisitar', request)
    result = asyncio.run(routes.listar(1, {'role': 'cliente', 'sub': '8'}, None))
    assert result['cards'] == [] and result['customer_id'] is None
    request.assert_not_awaited()


def test_exclusao_sem_vinculo_nao_chama_mercado_pago(monkeypatch):
    cliente = SimpleNamespace(cliente_id=8)
    conta = SimpleNamespace(lojamercadopago_id=9, public_key='public-key')
    monkeypatch.setattr(routes, 'contexto', AsyncMock(return_value=(cliente, 'seller-token', conta)))
    monkeypatch.setattr(routes, 'buscar_vinculo', lambda db, cid, sid: None)
    request = AsyncMock()
    monkeypatch.setattr(routes, 'requisitar', request)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes.excluir(1, 'cartao', {'role': 'cliente', 'sub': '8'}, None))
    assert exc.value.status_code == 404
    request.assert_not_awaited()


def test_contexto_rejeita_papel_que_nao_e_cliente(monkeypatch):
    obter = AsyncMock()
    monkeypatch.setattr(routes, 'obter_token_loja', obter)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes.contexto(1, {'role': 'admin', 'sub': '8'}, None))
    assert exc.value.status_code == 403
    obter.assert_not_awaited()


def test_criacao_exige_email_confirmado(monkeypatch):
    cliente = SimpleNamespace(cliente_id=8, emailconf='N')
    conta = SimpleNamespace(lojamercadopago_id=9, public_key='public-key')
    monkeypatch.setattr(routes, 'contexto', AsyncMock(return_value=(cliente, 'seller-token', conta)))
    monkeypatch.setattr(routes, 'buscar_vinculo', lambda *args: None)
    request = AsyncMock()
    monkeypatch.setattr(routes, 'requisitar', request)
    class Query:
        def filter_by(self, **kw): return self
        def with_for_update(self): return self
        def one(self): return cliente
    class DB:
        def query(self, model): return Query()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(routes.salvar(1, routes.CartaoIn(token='token'), {'role': 'cliente', 'sub': '8'}, DB()))
    assert exc.value.status_code == 409
    request.assert_not_awaited()
