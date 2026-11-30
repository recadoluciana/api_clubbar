import unittest
from datetime import datetime

from app.core.responses import datas_operacionais_no_fuso_local


class DatasOperacionaisResponseTests(unittest.TestCase):
    def test_preserva_datas_sem_fuso_gravadas_no_horario_de_sao_paulo(self):
        resposta = datas_operacionais_no_fuso_local({
            "dtcriacao": "2026-09-19T00:16:06",
            "dtaceite": datetime(2026, 9, 19, 0, 20, 0),
        })

        self.assertEqual(resposta["dtcriacao"], "2026-09-19T00:16:06")
        self.assertEqual(resposta["dtaceite"], "2026-09-19T00:20:00")

    def test_nao_altera_datas_de_negocio_informadas_pelo_usuario(self):
        resposta = datas_operacionais_no_fuso_local({
            "dtinicioevento": "2026-09-19T22:00:00",
            "dtiniciovenda": "2026-09-18T18:00:00",
        })

        self.assertEqual(resposta["dtinicioevento"], "2026-09-19T22:00:00")
        self.assertEqual(resposta["dtiniciovenda"], "2026-09-18T18:00:00")

    def test_converte_datas_em_estruturas_aninhadas(self):
        resposta = datas_operacionais_no_fuso_local({
            "itens": [{"dtultatu": "2026-09-19T01:00:00"}],
        })

        self.assertEqual(resposta["itens"][0]["dtultatu"], "2026-09-19T01:00:00")

    def test_converte_instantes_utc_e_preserva_fuso_nos_prazos(self):
        resposta = datas_operacionais_no_fuso_local({
            'dtretirada': '2026-11-29T23:32:05Z',
            'data_expiracao': '2026-11-30T17:45:00-03:00',
            'dtexpiracao': '2026-11-30T20:45:00Z',
        })
        self.assertEqual(resposta['dtretirada'], '2026-11-29T20:32:05')
        self.assertEqual(resposta['data_expiracao'], '2026-11-30T17:45:00-03:00')
        self.assertEqual(resposta['dtexpiracao'], '2026-11-30T17:45:00-03:00')

    def test_preserva_horarios_do_banco_e_a_virada_de_dia(self):
        resposta = datas_operacionais_no_fuso_local({'itens': [
            {'dtretirada': datetime(2026, 11, 29, 20, 32, 5)},
            {'dtcriacao': datetime(2026, 11, 30, 0, 5)},
            {'dtcancelamento': datetime(2026, 11, 30, 23, 59, 59)},
            {'data_expiracao': datetime(2026, 12, 1, 0, 1)},
        ]})
        self.assertEqual(resposta['itens'][0]['dtretirada'], '2026-11-29T20:32:05')
        self.assertEqual(resposta['itens'][1]['dtcriacao'], '2026-11-30T00:05:00')
        self.assertEqual(resposta['itens'][2]['dtcancelamento'], '2026-11-30T23:59:59')
        self.assertEqual(resposta['itens'][3]['data_expiracao'], '2026-12-01T00:01:00-03:00')


if __name__ == "__main__":
    unittest.main()
