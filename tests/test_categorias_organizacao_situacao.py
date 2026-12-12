import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException

from app.routers.categorias_organizacao import (
    CategoriaPadraoSituacaoIn,
    SelecaoCategoriasIn,
    alterar_situacao_categoria_organizacao,
    selecionar_padrao,
)
from app.models.cardapio import CategoriaPadrao


class CategoriaOrganizacaoSituacaoTest(unittest.TestCase):
    def setUp(self):
        self.categoria = SimpleNamespace(
            categoria_id=5,
            organizacao_id=2,
            categoriapadrao_id=None,
            nmcategoria="Bebidas",
            nmcategoria_en="Drinks",
            dsicone="local_drink",
            sitcategoria="ATIVA",
            idordcategoria=1,
        )
        self.db = MagicMock()
        self.db.query.return_value.filter.return_value.first.return_value = self.categoria

    def test_inativar_categoria(self):
        retorno = alterar_situacao_categoria_organizacao(
            2, 5, CategoriaPadraoSituacaoIn(sitcategoria="INATIVA"),
            payload={"organizacao_id": 2}, db=self.db,
        )
        self.assertEqual(retorno["sitcategoria"], "INATIVA")
        self.db.commit.assert_called_once()

    def test_nao_altera_outra_organizacao(self):
        with self.assertRaises(HTTPException) as erro:
            alterar_situacao_categoria_organizacao(
                2, 5, CategoriaPadraoSituacaoIn(sitcategoria="INATIVA"),
                payload={"organizacao_id": 3}, db=self.db,
            )
        self.assertEqual(erro.exception.status_code, 403)
        self.db.commit.assert_not_called()

    def test_situacao_invalida(self):
        with self.assertRaises(HTTPException) as erro:
            alterar_situacao_categoria_organizacao(
                2, 5, CategoriaPadraoSituacaoIn(sitcategoria="PENDENTE"),
                payload={"organizacao_id": 2}, db=self.db,
            )
        self.assertEqual(erro.exception.status_code, 422)
        self.db.commit.assert_not_called()

    def test_categoria_padrao_importa_nome_em_ingles(self):
        padrao = SimpleNamespace(categoriapadrao_id=7, nmcategoria='Cervejas',
            nmcategoria_en='Beers', dsicone='sports_bar', idordcategoria=1)
        consulta_padrao = MagicMock()
        consulta_padrao.filter.return_value.all.return_value = [padrao]
        consulta_org = MagicMock()
        consulta_org.filter.return_value.all.return_value = []
        consulta_org.filter.return_value.order_by.return_value.all.return_value = []
        self.db.query.side_effect = lambda model: consulta_padrao if model is CategoriaPadrao else consulta_org
        selecionar_padrao(2, SelecaoCategoriasIn(categorias_padrao_ids=[7]),
                          payload={'organizacao_id': 2}, db=self.db)
        categoria_criada = self.db.add.call_args.args[0]
        self.assertEqual(categoria_criada.nmcategoria_en, 'Beers')


if __name__ == "__main__":
    unittest.main()
