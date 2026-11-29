from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services import carrinho_service


@pytest.mark.parametrize(('quantidade_pacote', 'tipo'), [(None, 'PERCENTUAL'), (None, 'ROLETA'), (3, 'PACOTE')])
def test_checkout_le_carrinho_com_campanha(quantidade_pacote, tipo, monkeypatch):
    carrinho = SimpleNamespace(carrinho_id=3, organizacao_id=1, usuario_id=None)
    item = SimpleNamespace(
        itcarrinho_id=4, produto_id=5, qtitcarrinho=1, vrunitario=2.7,
        beneficioprodutocampanha_id=6, beneficioprodutoresgate_id=None,
        cardapioitem_id=7, dsobsitcar=None, nmparticipante=None,
        cpfparticipante=None, lote_id=None,
    )
    produto = SimpleNamespace(produto_id=5, nmproduto='Chá gelado', idtipoproduto='P')
    loja = SimpleNamespace(vrtaxaprod=0)
    campanha = SimpleNamespace(beneficioprodutocampanha_id=6,
                               qtitenspacote=quantidade_pacote,
                               vrpacote=7 if quantidade_pacote else None, tipo=tipo)
    resultados = {
        carrinho_service.Carrinho: [carrinho], carrinho_service.ItCarrinho: [item],
        carrinho_service.Loja: [loja], carrinho_service.Produto: [produto],
        carrinho_service.BeneficioProdutoCampanha: [campanha],
    }
    db = MagicMock()
    def consulta(modelo):
        query = MagicMock()
        query.filter.return_value = query
        query.with_for_update.return_value = query
        query.all.return_value = resultados[modelo]
        query.first.return_value = resultados[modelo][0]
        return query
    db.query.side_effect = consulta
    monkeypatch.setattr(carrinho_service, 'revalidar_precos_carrinho', lambda *_: [])

    resultado = carrinho_service.get_carrinho(db, cliente_id=2, loja_id=1)

    assert resultado['total'] == 2.7
    assert resultado['itens'][0]['campanha_id'] == 6
    assert resultado['itens'][0]['qtitenspacote'] == quantidade_pacote
