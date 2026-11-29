import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.models.venda import Venda
from app.models.pagvenda import PagVenda
from app.models.itvenda import ItVenda
from app.routers import entregas


def _dados():
    venda = SimpleNamespace(venda_id=34, cliente_id=2, sitvenda='PAGA', totalvenda=10)
    pagamento = SimpleNamespace(sitpagvenda='PAGO', vrpagvenda=10)
    usado = SimpleNamespace(itvenda_id=1, identregaitvenda='SIM', sititvenda='ATIVO', tipoitem='PRODUTO', qtitvenda=1, vrunititvenda=10, vrtaxaitvenda=0)
    return venda, pagamento, usado


def test_consulta_avisa_quando_ha_produto_utilizado():
    venda, pagamento, usado = _dados()
    db = MagicMock()
    venda_query = MagicMock()
    venda_query.filter.return_value.first.return_value = venda
    pagamento_query = MagicMock()
    pagamento_query.filter.return_value.order_by.return_value.first.return_value = pagamento
    itens_query = MagicMock()
    itens_query.outerjoin.return_value.outerjoin.return_value.outerjoin.return_value.filter.return_value.order_by.return_value.all.return_value = [(usado, SimpleNamespace(nmproduto='Água'), None)]
    db.query.side_effect = lambda *args: venda_query if args == (Venda,) else pagamento_query if args == (PagVenda,) else itens_query
    result = entregas.consultar_cancelamento_transacao(34, {'role': 'cliente', 'sub': '2'}, db)
    assert result['pode_cancelar'] is False
    assert result['itens'][0]['utilizado'] is True
    assert 'já utilizado' in result['motivo_indisponibilidade']


def test_cancelamento_rejeita_compra_com_item_utilizado_antes_do_estorno():
    venda, pagamento, usado = _dados()
    livre = SimpleNamespace(identregaitvenda='NAO', sititvenda='ATIVO')
    db = MagicMock()
    venda_query = MagicMock()
    venda_query.join.return_value.filter.return_value.with_for_update.return_value.first.return_value = (venda, pagamento)
    itens_query = MagicMock()
    itens_query.filter.return_value.with_for_update.return_value.all.return_value = [livre, usado]
    db.query.side_effect = lambda *args: venda_query if args == (Venda, PagVenda) else itens_query
    with patch.object(entregas, 'estornar_pagamento_mercado_pago') as estorno:
        with pytest.raises(HTTPException) as erro:
            asyncio.run(entregas.cancelar_transacao(34, {'role': 'cliente', 'sub': '2'}, db))
    assert erro.value.status_code == 409
    estorno.assert_not_called()
    db.commit.assert_not_called()
