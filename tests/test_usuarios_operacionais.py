import unittest

from app.services.usuarios_operacionais import (
    PERFIS_CONVERSAO,
    gerar_identificacao_operacional,
    iniciais_loja,
)


class UsuariosOperacionaisTest(unittest.TestCase):
    def test_conversao_cria_um_bartender_e_um_server_por_loja(self):
        self.assertEqual(
            [(cargo, nome) for cargo, nome in PERFIS_CONVERSAO if cargo in {"BARMAN", "WAITER"}],
            [("BARMAN", "Bartender 1"), ("WAITER", "Server 1")],
        )

    def test_iniciais_sem_acentos_e_preposicoes(self):
        self.assertEqual(iniciais_loja("Motor Rock"), "mr")
        self.assertEqual(iniciais_loja("Forró do X"), "fx")

    def test_identificacao_usa_cargo_iniciais_e_usuario_id(self):
        self.assertEqual(
            gerar_identificacao_operacional("CASHIER", "Oh! Madalena", 123),
            "cashier-om-123",
        )
        self.assertEqual(
            gerar_identificacao_operacional("BARMAN", "Outro Madalena", 124),
            "barman-om-124",
        )


if __name__ == "__main__":
    unittest.main()
