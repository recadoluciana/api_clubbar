import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from app.routers.entregas import cancelar_transacao, cancelar_produto, consultar_cancelamento_transacao
from app.models.venda import Venda
from app.models.pagvenda import PagVenda


def test_transacao_de_cortesia_nao_pode_ser_cancelada():
    venda = SimpleNamespace(cliente_id=5, sitvenda='PAGA')
    pagamento = SimpleNamespace(sitpagvenda='PAGO', dsmetodopag='CORTESIA')
    db = MagicMock()
    q_venda = MagicMock()
    q_venda.join.return_value.filter.return_value.with_for_update.return_value.first.return_value = (venda, pagamento)
    db.query.return_value = q_venda
    with pytest.raises(HTTPException) as erro:
        asyncio.run(cancelar_transacao(1, {'role': 'cliente', 'sub': '5'}, db))
    assert erro.value.status_code == 409
    assert 'Cortesias' in erro.value.detail
    db.commit.assert_not_called()


def test_consulta_de_cortesia_nao_oferece_cancelamento():
    venda = SimpleNamespace(cliente_id=5, sitvenda='PAGA')
    pagamento = SimpleNamespace(sitpagvenda='PAGO', dsmetodopag='CORTESIA')
    db = MagicMock()
    q_venda, q_pagamento = MagicMock(), MagicMock()
    q_venda.filter.return_value.first.return_value = venda
    q_pagamento.filter.return_value.order_by.return_value.first.return_value = pagamento
    db.query.side_effect = lambda model: q_venda if model is Venda else q_pagamento
    with pytest.raises(HTTPException) as erro:
        consultar_cancelamento_transacao(1, {'role': 'cliente', 'sub': '5'}, db)
    assert erro.value.status_code == 409
