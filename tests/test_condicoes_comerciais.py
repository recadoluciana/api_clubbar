import unittest
from decimal import Decimal
from fastapi import HTTPException
from app.services.condicoes_comerciais import condicoes_comerciais


class CondicoesComerciaisTest(unittest.TestCase):
    def test_experiencia_sem_mensalidade(self):
        texto, valor = condicoes_comerciais("EXPERIENCIA", None)
        self.assertIsNone(valor)
        self.assertIn("três meses", texto)
        self.assertIn("sem acordo posterior", texto)

    def test_mensalidade_explicitamente_informada(self):
        texto, valor = condicoes_comerciais("MENSALIDADE", "123.45")
        self.assertEqual(Decimal("123.45"), valor)
        self.assertIn("R$ 123,45", texto)

    def test_valores_invalidos_nao_sao_aceitos(self):
        for valor in (None, 0, -1, "NaN", "1.999", "inf"):
            with self.subTest(valor=valor), self.assertRaises(HTTPException):
                condicoes_comerciais("MENSALIDADE", valor)
        with self.assertRaises(HTTPException):
            condicoes_comerciais("EXPERIENCIA", 1)

    def test_valores_independentes_e_isencao_na_experiencia(self):
        texto, mensal = condicoes_comerciais("EXPERIENCIA", None, anuidade_padrao=120, mensalidade_padrao=0)
        self.assertEqual(Decimal('0'), mensal)
        self.assertIn('primeiros três meses', texto)
        self.assertIn('Anuidade: R$ 120,00', texto)
        self.assertIn('mensalidade: isenta', texto)
        texto, mensal = condicoes_comerciais("MENSALIDADE", None, anuidade_padrao=0, mensalidade_padrao=25)
        self.assertEqual(Decimal('25'), mensal)
        self.assertIn('Anuidade: isenta', texto)
        self.assertIn('mensalidade: R$ 25,00', texto)
        with self.assertRaises(HTTPException):
            condicoes_comerciais("MENSALIDADE", 40, anuidade_padrao=0, mensalidade_padrao=25)
