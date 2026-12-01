import importlib
import pkgutil

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.models

for module in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f'app.models.{module.name}')

from app.services.cortesia_evento_service import validar_cortesia_unica_por_cpf, validar_titular_cortesia, buscar_cortesia_existente
from types import SimpleNamespace
from unittest.mock import MagicMock
from app.routers import reservas_ingressos


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE cliente (cliente_id INTEGER PRIMARY KEY, nmcliente TEXT)'))
        conn.execute(text('CREATE TABLE venda (venda_id INTEGER PRIMARY KEY, sitvenda TEXT, cliente_id INTEGER)'))
        conn.execute(text('CREATE TABLE eventoloteglobal (loteglobal_id INTEGER PRIMARY KEY, evento_id INTEGER)'))
        conn.execute(text('CREATE TABLE eventolotesetor (lote_id INTEGER PRIMARY KEY, loteglobal_id INTEGER)'))
        conn.execute(text('CREATE TABLE itvenda (itvenda_id INTEGER PRIMARY KEY, venda_id INTEGER, lote_id INTEGER, cpfparticipante TEXT, tipoitem TEXT, sititvenda TEXT, vrunititvenda NUMERIC)'))
        conn.execute(text("INSERT INTO cliente VALUES (1, 'Maria Silva')"))
        conn.execute(text("INSERT INTO venda VALUES (1, 'PAGA', 1), (2, 'CANCELADA', NULL)"))
        conn.execute(text('INSERT INTO eventoloteglobal VALUES (1, 10), (2, 11)'))
        conn.execute(text('INSERT INTO eventolotesetor VALUES (1, 1), (2, 2)'))
        conn.execute(text("INSERT INTO itvenda VALUES (1, 1, 1, '12345678909', 'INGRESSO', 'ATIVO', 0), (2, 1, 1, '98765432100', 'INGRESSO', 'ATIVO', 5), (3, 2, 1, '11111111111', 'INGRESSO', 'CANCELADO', 0)"))
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_bloqueia_gratuito_existente_no_mesmo_evento(db):
    with pytest.raises(HTTPException) as erro:
        validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='12345678909')
    assert erro.value.status_code == 409
    assert erro.value.detail == 'Este CPF já resgatou uma cortesia deste evento. O resgate foi feito pela conta Maria.'


def test_bloqueia_cpf_com_formatacao_em_registro_antigo(db):
    db.execute(text("UPDATE itvenda SET cpfparticipante='123.456.789-09' WHERE itvenda_id=1"))
    with pytest.raises(HTTPException):
        validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='12345678909')


def test_nao_bloqueia_outro_evento_pago_cancelado_ou_proprio_item(db):
    validar_cortesia_unica_por_cpf(db, evento_id=11, cpf='12345678909')
    validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='98765432100')
    validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='11111111111')
    validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='12345678909', ignorar_itvenda_id=1)


def test_cancelamento_pendente_ainda_impede_novo_resgate(db):
    db.execute(text("UPDATE itvenda SET sititvenda='CANCELAMENTO_SOLICITADO' WHERE itvenda_id=1"))
    with pytest.raises(HTTPException):
        validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='12345678909')


def test_cliente_que_ja_resgatou_nao_resgata_com_outro_cpf(db):
    with pytest.raises(HTTPException) as erro:
        validar_cortesia_unica_por_cpf(db, evento_id=10, cpf='52998224725', cliente_id=1)
    assert erro.value.status_code == 409


def test_consulta_usa_mesma_regra_do_resgate(db):
    assert buscar_cortesia_existente(db, evento_id=10, cpf='123.456.789-09', cliente_id=1)
    assert buscar_cortesia_existente(db, evento_id=10, cpf='', cliente_id=1)
    assert buscar_cortesia_existente(db, evento_id=10, cpf='', cliente_id=2) is None
    assert buscar_cortesia_existente(db, evento_id=11, cpf='12345678909', cliente_id=1) is None


def test_status_exige_cliente_e_nao_revela_dados_de_terceiros(monkeypatch):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(nrcpfcliente='12345678909')
    buscar = MagicMock(return_value=object())
    monkeypatch.setattr(reservas_ingressos, 'buscar_cortesia_existente', buscar)
    assert reservas_ingressos.status_cortesia_evento(10, {'role': 'cliente', 'sub': '1'}, db) == {'resgatada': True}
    assert buscar.call_args.kwargs['cliente_id'] == 1
    with pytest.raises(HTTPException):
        reservas_ingressos.status_cortesia_evento(10, {'role': 'usuario', 'sub': '1'}, db)


@pytest.mark.parametrize('nome,cpf', [('Outra Pessoa', '12345678909'), ('Maria Silva', '52998224725')])
def test_cortesia_rejeita_nome_ou_cpf_de_outra_pessoa(nome, cpf):
    db = MagicMock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = SimpleNamespace(nmcliente='Maria Silva', nrcpfcliente='123.456.789-09')
    with pytest.raises(HTTPException) as erro:
        validar_titular_cortesia(db, cliente_id=1, nome=nome, cpf=cpf)
    assert erro.value.status_code == 422


def test_titular_exige_cpf_cadastrado_valido():
    db = MagicMock()
    db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = SimpleNamespace(nmcliente='Maria Silva', nrcpfcliente=None)
    with pytest.raises(HTTPException) as erro:
        validar_titular_cortesia(db, cliente_id=1, nome='Maria Silva', cpf='12345678909')
    assert 'dados pessoais' in erro.value.detail
