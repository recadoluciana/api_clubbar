from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from main import app as _app

from app.routers import entregas


def _db():
    item = SimpleNamespace(itvenda_id=1, tipoitem='PRODUTO', sititvenda='ATIVO',
                           identregaitvenda='NAO', idcontrolebar='PENDENTE',
                           vrunititvenda=Decimal('7.00'), qtitvenda=1)
    outro = SimpleNamespace(itvenda_id=2, tipoitem='PRODUTO', vrunititvenda=Decimal('3.00'), qtitvenda=1)
    venda = SimpleNamespace(venda_id=9, cliente_id=3, loja_id=4, sitvenda='PAGA', dtcriacao=datetime.now())
    pagamento = SimpleNamespace(sitpagvenda='PAGO', provedor='MERCADO_PAGO', idtransacaopagvenda='123', vrpagvenda=Decimal('8.00'))
    checkout = SimpleNamespace(vrcashbackusado=Decimal('2.00'))
    credito = SimpleNamespace(cashback_movimento_id=12, vrcashback=Decimal('1.00'), sitcashback='PENDENTE')
    db = MagicMock()
    def query(*modelos):
        q = MagicMock()
        q.join.return_value = q
        q.filter.return_value = q
        q.order_by.return_value = q
        if len(modelos) == 3:
            q.first.return_value = (item, venda, pagamento)
        elif modelos[0] is entregas.CheckoutMercadoPago:
            q.first.return_value = checkout
        elif modelos[0] is entregas.ItVenda:
            q.all.return_value = [item, outro]
        elif modelos[0] is entregas.CashbackSaldo:
            q.first.return_value = SimpleNamespace(vrdisponivel=Decimal('0'), vrpendente=Decimal('1.00'))
        elif modelos[0] is not entregas.CashbackMovimento:
            q.scalar.return_value = 0
        else:
            q.first.return_value = credito
        return q
    db.query.side_effect = query
    return db, item


def test_previa_rateia_valor_pago_e_cashback(monkeypatch):
    db, _ = _db()
    monkeypatch.setattr(entregas, '_politica_vigente', lambda *_: None)
    resultado = entregas.consultar_cancelamento_produto(1, {'role': 'cliente', 'sub': '3'}, db)
    assert resultado == {'valor_gateway': 5.6, 'valor_cashback_usado': 1.4, 'valor_cashback_gerado': .7}


def test_previa_nao_permite_produto_utilizado(monkeypatch):
    db, item = _db()
    item.identregaitvenda = 'SIM'
    with pytest.raises(HTTPException) as erro:
        entregas.consultar_cancelamento_produto(1, {'role': 'cliente', 'sub': '3'}, db)
    assert erro.value.status_code == 409


def test_previa_nao_permite_compra_de_outro_cliente():
    db, _ = _db()
    with pytest.raises(HTTPException) as erro:
        entregas.consultar_cancelamento_produto(1, {'role': 'cliente', 'sub': '4'}, db)
    assert erro.value.status_code == 403
