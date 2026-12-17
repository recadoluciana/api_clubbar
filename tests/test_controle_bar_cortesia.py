from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import main  # Registra os modelos.
from app.routers.entregas import listar_produtos_controle_bar


def test_produtos_pendentes_informam_cortesia_e_valor_da_venda():
    db = MagicMock()
    pagamento = MagicMock()
    consulta = MagicMock()
    for metodo in ('join', 'outerjoin', 'filter', 'order_by'):
        getattr(consulta, metodo).return_value = consulta
    db.query.side_effect = [pagamento, consulta]
    base = dict(venda_id=1, dtcriacao=None, dtexpiraitvenda=None,
                dtentregaitvenda=None, nrmesa=None, dsobsitvenda=None, nmretiradacontrolebar=None,
                identregaitvenda='NAO', idcontrolebar='PENDENTE',
                nmuserentregaitvenda=None)
    cliente = SimpleNamespace(nmcliente='Cliente')
    produto = SimpleNamespace(nmproduto='Produto', urlfotoproduto='')
    consulta.all.return_value = [
        (SimpleNamespace(itvenda_id=1, vrunititvenda=Decimal('0.00'), **base), produto, cliente, True),
        (SimpleNamespace(itvenda_id=2, vrunititvenda=Decimal('2.70'), **base), produto, cliente, False),
    ]
    with patch('app.routers.entregas._usuario_barman_waiter', return_value=SimpleNamespace(loja_id=1)):
        itens = listar_produtos_controle_bar('pendentes', 7, {'sub': '7'}, db)['itens']
    assert [(i['eh_cortesia'], i['valor_unitario']) for i in itens] == [(True, 0.0), (False, 2.7)]
