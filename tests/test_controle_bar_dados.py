from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

import main  # Registra os modelos.
from app.routers.entregas import DadosControleBarIn, atualizar_dados_controle_bar


def test_edita_dados_sem_reiniciar_preparacao():
    db = MagicMock()
    item = SimpleNamespace(idcontrolebar='EM_PRODUCAO', nrmesa='1',
                           nmretiradacontrolebar=None, dsobsitvenda=None,
                           dtentregaitvenda='inicio original')
    db.query.return_value.join.return_value.filter.return_value.first.return_value = (
        item, SimpleNamespace(loja_id=8))
    dados = DadosControleBarIn(nrmesa=' 5 ', nome=' Ana ', observacao=' Sem gelo ')
    with patch('app.routers.entregas._usuario_barman_waiter', return_value=SimpleNamespace(loja_id=8)):
        resultado = atualizar_dados_controle_bar(1, dados, 7, {}, db)
    assert resultado['nome_retirada'] == 'Ana'
    assert item.nrmesa == '5' and item.dsobsitvenda == 'Sem gelo'
    assert item.dtentregaitvenda == 'inicio original'
    db.commit.assert_called_once()


@pytest.mark.parametrize('loja,status,erro', [(9, 'EM_PRODUCAO', 403), (8, 'ENTREGUE', 409)])
def test_impede_edicao_em_outra_loja_ou_produto_ja_entregue(loja, status, erro):
    db = MagicMock()
    item = SimpleNamespace(idcontrolebar=status)
    db.query.return_value.join.return_value.filter.return_value.first.return_value = (
        item, SimpleNamespace(loja_id=loja))
    with patch('app.routers.entregas._usuario_barman_waiter', return_value=SimpleNamespace(loja_id=8)):
        with pytest.raises(HTTPException) as exc:
            atualizar_dados_controle_bar(1, DadosControleBarIn(nrmesa='', nome='', observacao=''), 7, {}, db)
    assert exc.value.status_code == erro
    db.commit.assert_not_called()
