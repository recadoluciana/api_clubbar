from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.routers.acompanhamento_vendas import listar_compras_produtos, _estimar_liquido_produto, _filtro_situacao_produto, _FUSO_BRASIL
from app.models.itvenda import ItVenda
from sqlalchemy import create_engine, select, text
from app.core.responses import ClubbarJSONResponse
import json


def test_estimativa_usa_comissao_historica_e_metodo_de_pagamento():
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0'), 'CREDIT_CARD', 'MERCADO_PAGO', 1) == Decimal('2.85')
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0'), 'PIX', 'MERCADO_PAGO', 1) == Decimal('2.97')
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0.30'), 'CREDIT_CARD', 'MERCADO_PAGO', 1) == Decimal('2.55')
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0.30'), 'PIX', 'MERCADO_PAGO', 1) == Decimal('2.67')
    assert _estimar_liquido_produto(Decimal('0'), None, None, None, None) == Decimal('0.00')
    assert _estimar_liquido_produto(Decimal('3'), None, 'PIX', 'MERCADO_PAGO', 1) is None
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0.30'), 'PIX', 'ASAAS', 1) is None
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0.30'), 'OUTRO', 'MERCADO_PAGO', 1) is None
    assert _estimar_liquido_produto(Decimal('3'), Decimal('0.30'), 'PIX', 'MERCADO_PAGO', 2) is None


def test_compras_filtram_dias_e_informam_fuso_de_brasilia():
    banco = MagicMock()
    query = banco.query.return_value
    for metodo in ("join", "outerjoin", "filter", "order_by", "offset", "limit"):
        getattr(query, metodo).return_value = query
    query.all.return_value = [SimpleNamespace(
        itvenda_id=1, venda_id=34, loja_id=1, nmloja="Loja", cliente_id=1,
        nmcliente="Cliente", emailcliente="", produto_id=1, nmproduto="Água",
        urlfotoproduto=None, quantidade=1, qtitvenda=1, vrunititvenda=3, vrtaxaitvenda=Decimal('0.03'),
        dtcompra=datetime(2026, 11, 16, 0, 53, 57), identregaitvenda="NAO",
        dtentregaitvenda=datetime(2026, 11, 29, 20, 32, 5), nmuserentregaitvenda=None, dtexpiraitvenda=None,
    )]
    with patch("app.routers.acompanhamento_vendas._validar_loja"):
        resultado = listar_compras_produtos(
            situacao="TODOS", loja_id=1, inicio=date(2026, 9, 1),
            fim=date(2026, 11, 15), limite=500, offset=0, db=banco,
            usuario={"role": "usuario", "dscargo": "ADMIN", "organizacao_id": 1},
        )
    valores = [
        criterio.right.value
        for chamada in query.filter.call_args_list
        for criterio in chamada.args
        if getattr(getattr(criterio, "left", None), "name", None) == "dtcriacao"
    ]
    assert valores == [datetime(2026, 9, 1, 0), datetime(2026, 11, 16, 0)]
    assert resultado["itens"][0]["dtcompra"] == "2026-11-16T00:53:57-03:00"
    assert resultado["itens"][0]["dtretirada"] == "2026-11-29T20:32:05-03:00"
    resposta = json.loads(ClubbarJSONResponse(content=resultado).body)
    assert resposta['itens'][0]['dtretirada'] == '2026-11-29T20:32:05'
    assert resultado["itens"][0]["valor_total"] == 3
    assert resultado["itens"][0]["valor_apos_comissao"] == 2.97
    query.offset.assert_called_once_with(0)


def test_compras_aplicam_offset_da_paginacao():
    banco = MagicMock()
    query = banco.query.return_value
    for metodo in ("join", "outerjoin", "filter", "order_by", "offset", "limit"):
        getattr(query, metodo).return_value = query
    query.all.return_value = []
    with patch("app.routers.acompanhamento_vendas._validar_loja"):
        listar_compras_produtos(
            situacao="TODOS", loja_id=1, inicio=None, fim=None,
            limite=500, offset=500, db=banco,
            usuario={"role": "usuario", "dscargo": "ADMIN", "organizacao_id": 1},
        )
    query.offset.assert_called_once_with(500)
    query.limit.assert_called_once_with(500)


def test_filtros_separam_expirados_pendentes_e_retirados():
    hoje = date(2026, 12, 7)
    engine = create_engine('sqlite://')
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE itvenda (itvenda_id INTEGER, identregaitvenda TEXT, dtexpiraitvenda DATE, dtexpiraevento DATETIME)'))
        conn.execute(text("INSERT INTO itvenda VALUES (1, 'NAO', NULL, NULL), (2, 'NAO', '2026-12-07', NULL), (3, 'NAO', '2026-12-06', NULL), (4, 'SIM', '2026-12-06', NULL)"))
        def ids(situacao):
            return set(conn.execute(select(ItVenda.__table__.c.itvenda_id).where(_filtro_situacao_produto(situacao, hoje))).scalars())
        assert ids('PENDENTES') == {1, 2}
        assert ids('EXPIRADOS') == {3}
        assert ids('RETIRADOS') == {4}
    engine.dispose()


def test_api_informa_validade_e_expiracao_sem_contar_retirado():
    banco = MagicMock()
    query = banco.query.return_value
    for metodo in ('join', 'outerjoin', 'filter', 'order_by', 'offset', 'limit'):
        getattr(query, metodo).return_value = query
    ontem = datetime.now(_FUSO_BRASIL).date() - timedelta(days=1)
    base = dict(itvenda_id=1, venda_id=34, loja_id=1, nmloja='Loja', cliente_id=1,
        nmcliente='Cliente', emailcliente='', produto_id=1, nmproduto='Água',
        urlfotoproduto=None, qtitvenda=1, vrunititvenda=3, vrtaxaitvenda=None,
        dtcompra=datetime(2026, 1, 1), dtentregaitvenda=None, nmuserentregaitvenda=None,
        dtexpiraitvenda=ontem)
    query.all.return_value = [SimpleNamespace(**base, identregaitvenda='NAO'),
                              SimpleNamespace(**{**base, 'itvenda_id': 2}, identregaitvenda='SIM')]
    with patch('app.routers.acompanhamento_vendas._validar_loja'):
        resultado = listar_compras_produtos(situacao='TODOS', loja_id=1, inicio=None, fim=None,
            limite=500, offset=0, db=banco, usuario={'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 1})
    assert resultado['itens'][0]['expirado'] is True
    assert resultado['itens'][0]['data_validade'] == ontem.isoformat()
    assert resultado['itens'][1]['expirado'] is False
