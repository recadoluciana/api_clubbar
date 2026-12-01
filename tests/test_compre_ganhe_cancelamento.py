from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from app.routers.entregas import consultar_cancelamento_produto

def test_promocao_bloqueia_cancelamento_individual():
    item = SimpleNamespace(grupo_compre_ganhe='par')
    venda = SimpleNamespace(cliente_id=5)
    pagamento = SimpleNamespace(dsmetodopag='PIX')
    db = MagicMock()
    db.query.return_value.join.return_value.join.return_value.filter.return_value.order_by.return_value.first.return_value = (item, venda, pagamento)
    with pytest.raises(HTTPException) as erro:
        consultar_cancelamento_produto(1, {'role': 'cliente', 'sub': '5'}, db)
    assert erro.value.status_code == 409
    assert 'não pode ser cancelada automaticamente' in erro.value.detail
