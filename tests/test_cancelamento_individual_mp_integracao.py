import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable
from main import app as _app

from app.models.cashback_config import CashbackConfig
from app.models.cashback_movimento import CashbackMovimento
from app.models.cashback_saldo import CashbackSaldo
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.itvenda import ItVenda
from app.models.pagvenda import PagVenda
from app.models.reembolso_produto import ReembolsoProduto
from app.models.venda import Venda
from app.routers import entregas
from app.routers import reconciliacao_cancelamentos as reconciliacao


@compiles(BigInteger, 'sqlite')
def _integer(_element, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.fixture
def db(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conexao:
        for model in (Venda, ItVenda, PagVenda, CheckoutMercadoPago, CashbackSaldo,
                      CashbackMovimento, CashbackConfig, ReembolsoProduto):
            conexao.execute(CreateTable(model.__table__, include_foreign_key_constraints=[]))
    session = sessionmaker(bind=engine, autoflush=False)()
    session.add_all([
        Venda(venda_id=9, cliente_id=3, loja_id=4, organizacao_id=1, tipovenda='PRODUTO',
              sitvenda='PAGA', totalvenda=8, dtcriacao=datetime.now()),
        ItVenda(itvenda_id=1, venda_id=9, tipoitem='PRODUTO', produto_id=1, qtitvenda=1,
                vrunititvenda=7, qrtokenitvenda='token1', sititvenda='ATIVO', identregaitvenda='NAO'),
        ItVenda(itvenda_id=2, venda_id=9, tipoitem='PRODUTO', produto_id=2, qtitvenda=1,
                vrunititvenda=3, qrtokenitvenda='token2', sititvenda='ATIVO', identregaitvenda='NAO'),
        PagVenda(venda_id=9, lojamercadopago_id=5, dsmetodopag='PIX', vrpagvenda=8,
                 sitpagvenda='PAGO', provedor='MERCADO_PAGO', idtransacaopagvenda='123'),
        CheckoutMercadoPago(venda_id=9, cliente_id=3, loja_id=4, preference_id='123',
                            payment_id='123', external_reference='ref', valor=8, vrcashbackusado=2),
        CashbackSaldo(cliente_id=3, loja_id=4, organizacao_id=1, vrdisponivel=8, vrpendente=1),
        CashbackConfig(loja_id=4, organizacao_id=1, nrdiavalidade=90),
        CashbackMovimento(cashback_movimento_id=10, cliente_id=3, loja_id=4, organizacao_id=1,
                          tipomovimento='CREDITO', sitcashback='DISPONIVEL', vrcashback=10,
                          dtvalidade=datetime.now()+timedelta(days=30)),
        CashbackMovimento(cashback_movimento_id=11, cliente_id=3, loja_id=4, organizacao_id=1,
                          cashback_movimento_origem_id=10, venda_uso_id=9, tipomovimento='DEBITO',
                          sitcashback='UTILIZADO', vrcashback=2),
        CashbackMovimento(cashback_movimento_id=12, cliente_id=3, loja_id=4, organizacao_id=1,
                          venda_origem_id=9, tipomovimento='CREDITO', sitcashback='PENDENTE',
                          vrcashback=1, dtliberacao=datetime.now()+timedelta(days=7),
                          dtvalidade=datetime.now()+timedelta(days=90)),
    ])
    session.commit()
    monkeypatch.setattr(entregas, '_politica_vigente', lambda *_: None)
    monkeypatch.setattr(entregas, 'obter_token_loja', AsyncMock(return_value=('token', None)))
    yield session
    session.close()
    engine.dispose()


def _executar(db):
    return asyncio.run(entregas.cancelar_produto(1, {'role': 'cliente', 'sub': '3'}, db))


def test_cancelamento_reembolsa_item_e_mantem_outro(db, monkeypatch):
    estorno = AsyncMock(return_value={'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'approved'})
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    resultado = _executar(db)
    assert resultado['cancelado']
    assert estorno.await_args.kwargs['valor'] == Decimal('5.60')
    assert db.get(ItVenda, 1).sititvenda == 'CANCELADO'
    assert db.get(ItVenda, 2).sititvenda == 'ATIVO'
    assert db.get(Venda, 9).sitvenda == 'PAGA'
    assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('9.40')
    assert db.query(CashbackSaldo).one().vrpendente == Decimal('0.30')
    assert db.get(ReembolsoProduto, 1).situacao == 'CONCLUIDO'
    _executar(db)
    assert estorno.await_count == 1


def test_estorno_pendente_e_consultado_sem_novo_post(db, monkeypatch):
    estorno = AsyncMock(return_value={'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'in_process'})
    consulta = AsyncMock(return_value={'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'approved'})
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    monkeypatch.setattr(entregas, 'consultar_reembolso_mercado_pago', consulta)
    assert _executar(db)['processando']
    assert db.get(ItVenda, 1).sititvenda == 'CANCELAMENTO_SOLICITADO'
    assert _executar(db)['cancelado']
    assert estorno.await_count == 1 and consulta.await_count == 1
    assert db.get(ItVenda, 2).sititvenda == 'ATIVO'


def test_administrador_concilia_somente_item_da_propria_organizacao(db, monkeypatch):
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', AsyncMock(
        return_value={'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'in_process'}))
    monkeypatch.setattr(entregas, 'consultar_reembolso_mercado_pago', AsyncMock(
        return_value={'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'approved'}))
    assert _executar(db)['processando']
    with pytest.raises(HTTPException) as erro:
        asyncio.run(reconciliacao.concluir_produto_mercado_pago(1, {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 2}, db))
    assert erro.value.status_code == 404
    resultado = asyncio.run(reconciliacao.concluir_produto_mercado_pago(1, {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 1}, db))
    assert resultado['cancelado']
    assert db.get(ItVenda, 2).sititvenda == 'ATIVO'


def test_recusa_devolve_reserva_e_mantem_produtos(db, monkeypatch):
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', AsyncMock(side_effect=entregas.ReembolsoRecusadoDefinitivo(409, 'Recusado')))
    with pytest.raises(HTTPException):
        _executar(db)
    assert db.get(ItVenda, 1).sititvenda == 'ATIVO'
    assert db.get(ItVenda, 2).sititvenda == 'ATIVO'
    assert db.query(CashbackSaldo).one().vrpendente == Decimal('1.00')
    assert db.get(ReembolsoProduto, 1).situacao == 'RECUSADO'


def test_falha_de_comunicacao_conserva_reserva_e_repete_com_mesma_tentativa(db, monkeypatch):
    estorno = AsyncMock(side_effect=[HTTPException(502, 'Sem resposta'),
        {'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'approved'}])
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException):
        _executar(db)
    assert db.get(ItVenda, 1).sititvenda == 'CANCELAMENTO_SOLICITADO'
    assert db.query(CashbackSaldo).one().vrpendente == Decimal('0.30')
    assert _executar(db)['cancelado']
    assert estorno.await_count == 2
    assert estorno.await_args_list[0].kwargs['tentativa'] == estorno.await_args_list[1].kwargs['tentativa']
    assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('9.40')


def test_recusa_ambigua_nao_libera_reserva(db, monkeypatch):
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', AsyncMock(
        side_effect=HTTPException(409, 'Reembolso em andamento')))
    with pytest.raises(HTTPException):
        _executar(db)
    assert db.get(ItVenda, 1).sititvenda == 'CANCELAMENTO_SOLICITADO'
    assert db.get(ReembolsoProduto, 1).situacao == 'SOLICITADO'
    assert db.query(CashbackSaldo).one().vrpendente == Decimal('0.30')


def test_recusa_definitiva_permite_nova_tentativa_com_chave_distinta(db, monkeypatch):
    estorno = AsyncMock(side_effect=[entregas.ReembolsoRecusadoDefinitivo(409, 'Saldo insuficiente'),
        {'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'approved'}])
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException):
        _executar(db)
    assert _executar(db)['cancelado']
    assert [c.kwargs['tentativa'] for c in estorno.await_args_list] == [1, 2]


def test_falha_antiga_sem_identificador_exige_suporte(db, monkeypatch):
    estorno = AsyncMock(side_effect=HTTPException(502, 'Sem resposta'))
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException):
        _executar(db)
    db.get(ReembolsoProduto, 1).dtcriacao = entregas._agora_brasil() - timedelta(hours=13)
    db.commit()
    with pytest.raises(HTTPException) as erro:
        _executar(db)
    assert erro.value.status_code == 409
    assert estorno.await_count == 1


def test_resposta_divergente_nao_cancela_produto(db, monkeypatch):
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', AsyncMock(
        return_value={'id': 42, 'payment_id': 123, 'amount': 5.5, 'status': 'approved'}))
    with pytest.raises(HTTPException) as erro:
        _executar(db)
    assert erro.value.status_code == 503
    assert db.get(ItVenda, 1).sititvenda == 'CANCELAMENTO_SOLICITADO'
    assert db.get(ItVenda, 2).sititvenda == 'ATIVO'


def test_produto_utilizado_nao_inicia_estorno(db, monkeypatch):
    db.get(ItVenda, 1).identregaitvenda = 'SIM'
    db.commit()
    estorno = AsyncMock()
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException) as erro:
        _executar(db)
    assert erro.value.status_code == 409
    estorno.assert_not_awaited()


def test_outro_produto_utilizado_nao_impede_cancelamento_individual(db, monkeypatch):
    db.get(ItVenda, 2).identregaitvenda = 'SIM'
    db.commit()
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', AsyncMock(
        return_value={'id': 42, 'payment_id': 123, 'amount': 5.6, 'status': 'approved'}))
    assert _executar(db)['cancelado']
    assert db.get(ItVenda, 1).sititvenda == 'CANCELADO'
    assert db.get(ItVenda, 2).sititvenda == 'ATIVO'
    assert db.get(ItVenda, 2).identregaitvenda == 'SIM'


def test_cashback_gerado_ja_gasto_sem_saldo_bloqueia_estorno(db, monkeypatch):
    credito = db.get(CashbackMovimento, 12)
    credito.sitcashback = 'UTILIZADO'
    db.query(CashbackSaldo).one().vrdisponivel = 0
    db.query(CashbackSaldo).one().vrpendente = 0
    db.commit()
    estorno = AsyncMock()
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException) as erro:
        _executar(db)
    assert erro.value.status_code == 409
    assert 'insuficiente' in erro.value.detail
    assert 'R$ 0,70' in erro.value.detail
    estorno.assert_not_awaited()


def test_mensagem_considera_cashback_pendente_ja_comprometido(db, monkeypatch):
    db.add(CashbackMovimento(cliente_id=3, loja_id=4, organizacao_id=1,
                             cashback_movimento_origem_id=12, tipomovimento='DEBITO',
                             sitcashback='PENDENTE', vrcashback=Decimal('0.60')))
    saldo = db.query(CashbackSaldo).one()
    saldo.vrpendente = Decimal('0.40')
    saldo.vrdisponivel = Decimal('0.20')
    db.commit()
    estorno = AsyncMock()
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException) as erro:
        _executar(db)
    assert 'R$ 0,30' in erro.value.detail
    estorno.assert_not_awaited()


def test_outro_cliente_nao_pode_cancelar(db, monkeypatch):
    estorno = AsyncMock()
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', estorno)
    with pytest.raises(HTTPException) as erro:
        asyncio.run(entregas.cancelar_produto(1, {'role': 'cliente', 'sub': '4'}, db))
    assert erro.value.status_code == 403
    estorno.assert_not_awaited()


def test_cancelar_ambos_separadamente_fechando_venda(db, monkeypatch):
    async def estornar(**kwargs):
        return {'id': 40 + kwargs['itvenda_id'], 'payment_id': 123,
                'amount': float(kwargs['valor']), 'status': 'approved'}
    monkeypatch.setattr(entregas, 'estornar_pagamento_mercado_pago', AsyncMock(side_effect=estornar))
    assert _executar(db)['cancelado']
    assert asyncio.run(entregas.cancelar_produto(2, {'role': 'cliente', 'sub': '3'}, db))['cancelado']
    assert db.get(Venda, 9).sitvenda == 'CANCELADA'
    assert db.query(PagVenda).one().sitpagvenda == 'CANCELADO'
    assert db.query(CashbackSaldo).one().vrdisponivel == Decimal('10.00')
    assert db.query(CashbackSaldo).one().vrpendente == Decimal('0.00')
    assert db.get(ItVenda, 1).vrreembolso == Decimal('5.60')
    assert db.get(ItVenda, 2).vrreembolso == Decimal('2.40')
