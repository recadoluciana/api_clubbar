from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from main import app as _app

from app.routers import clientes
from app.models.cliente import Cliente
from app.schemas.cliente import ExcluirContaClienteRequest


def _dados():
    cliente = SimpleNamespace(cliente_id=3, nmcliente='  Ana Maria Silva  ',
                              sitcliente='ATIVO', senhahashcli='hash')
    db = MagicMock()
    q_cliente = MagicMock()
    q_cliente.filter.return_value = q_cliente
    q_cliente.with_for_update.return_value = q_cliente
    q_cliente.first.return_value = cliente
    outros = MagicMock()
    outros.filter.return_value = outros
    outros.first.return_value = None
    db.query.side_effect = lambda modelo: q_cliente if modelo is Cliente else outros
    return db, cliente


def test_nome_incorreto_nao_exclui_conta():
    db, cliente = _dados()
    with pytest.raises(HTTPException) as erro:
        clientes.excluir_minha_conta(ExcluirContaClienteRequest(primeiro_nome='Maria'),
                                     {'role': 'cliente', 'sub': '3'}, db)
    assert erro.value.status_code == 400
    assert cliente.sitcliente == 'ATIVO'
    db.commit.assert_not_called()


def test_nome_correto_ignora_caixa_e_espacos(monkeypatch):
    db, cliente = _dados()
    monkeypatch.setattr(clientes, 'remover_dados_historicos', lambda *_: None)
    monkeypatch.setattr(clientes, 'hash_senha', lambda _: 'hash-aleatorio')
    resultado = clientes.excluir_minha_conta(ExcluirContaClienteRequest(primeiro_nome=' aNA '),
                                            {'role': 'cliente', 'sub': '3'}, db)
    assert resultado.status_code == 204
    assert cliente.sitcliente == 'EXCLUIDO'
    db.commit.assert_called_once()


def test_continua_aceitando_senha_da_versao_anterior(monkeypatch):
    db, cliente = _dados()
    monkeypatch.setattr(clientes, 'remover_dados_historicos', lambda *_: None)
    monkeypatch.setattr(clientes, 'verificar_senha', lambda senha, _: senha == 'segredo')
    monkeypatch.setattr(clientes, 'hash_senha', lambda _: 'hash-aleatorio')
    clientes.excluir_minha_conta(ExcluirContaClienteRequest(senha_atual='segredo'),
                                 {'role': 'cliente', 'sub': '3'}, db)
    assert cliente.sitcliente == 'EXCLUIDO'


def test_nome_errado_nao_e_ignorado_mesmo_com_senha_valida(monkeypatch):
    db, cliente = _dados()
    monkeypatch.setattr(clientes, 'verificar_senha', lambda *_: True)
    with pytest.raises(HTTPException):
        clientes.excluir_minha_conta(ExcluirContaClienteRequest(primeiro_nome='Maria', senha_atual='segredo'),
                                     {'role': 'cliente', 'sub': '3'}, db)
    assert cliente.sitcliente == 'ATIVO'
