import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.routers import auth
from app.schemas.auth import EsqueciSenhaUsuarioRequest, RedefinirSenhaUsuarioRequest, UserLogin


class UserLoginSchemaTest(unittest.TestCase):
    def test_aceita_senha_legada_com_quatro_caracteres(self):
        dados = UserLogin(email="caixa@clubbar.com.br", senha="1234")

        self.assertEqual("caixa@clubbar.com.br", dados.email)
        self.assertEqual("1234", dados.senha)

    def test_rejeita_senha_com_menos_de_quatro_caracteres(self):
        with self.assertRaises(ValidationError):
            UserLogin(email="caixa@clubbar.com.br", senha="123")

    def test_login_operacional_do_caixa_nao_recebe_codigo_por_email(self):
        db = Mock()
        solicitacao = EsqueciSenhaUsuarioRequest(email="Caixa1@om.com")
        with patch.object(auth, "enviar_email_codigo") as enviar:
            resposta = auth.esqueci_senha_usuario(solicitacao, db)
        self.assertIn("message", resposta)
        db.query.assert_not_called()
        enviar.assert_not_called()

    def test_codigo_de_recuperacao_nao_altera_senha_do_login_operacional(self):
        db = Mock()
        dados = RedefinirSenhaUsuarioRequest(
            email="caixa1@mr7.com", codigo="123456", nova_senha="senha-teste",
        )
        with self.assertRaises(HTTPException) as erro:
            auth.redefinir_senha_usuario(dados, db)
        self.assertEqual(erro.exception.status_code, 400)
        db.query.assert_not_called()


if __name__ == "__main__":
    unittest.main()
