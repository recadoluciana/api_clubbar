import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security import criar_jwt
from app.models.cliente import Cliente
from app.database import get_db
from app.routers.pagamentos import router as pagamentos_router
from app.routers.reservas_ingressos import router as reservas_router


class AutorizacaoPagamentosTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(pagamentos_router)
        app.include_router(reservas_router)
        self.db = MagicMock()
        consulta_cliente = MagicMock()
        consulta_cliente.filter.return_value.first.return_value = (42,)
        consulta_padrao = self.db.query.return_value
        self.db.query.side_effect = lambda entidade, *args: (
            consulta_cliente if entidade is Cliente.cliente_id else consulta_padrao
        )
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.cliente = {"Authorization": "Bearer " + criar_jwt({"sub": "42", "role": "cliente"})}
        self.outro_cliente = {"Authorization": "Bearer " + criar_jwt({"sub": "99", "role": "cliente"})}
        self.parceiro = {"Authorization": "Bearer " + criar_jwt({"sub": "42", "role": "usuario"})}

    def tearDown(self):
        self.client.close()

    @patch.dict('os.environ', {'GATEWAY_PAGAMENTOS': 'ASAAS'})
    def test_criar_pagamento_exige_token_do_dono_do_carrinho(self):
        corpo = {"cliente_id": 42, "organizacao_id": 1, "loja_id": 2}
        for caminho in ("/pagamentos/pix", "/pagamentos/pagar-asaas"):
            for headers in ({}, self.outro_cliente, self.parceiro):
                self.assertEqual(403, self.client.post(caminho, json=corpo, headers=headers).status_code)
            with patch("app.routers.pagamentos.get_carrinho", return_value=None), patch(
                "app.routers.pagamentos.validar_publicacao_loja"
            ):
                self.assertEqual(404, self.client.post(caminho, json=corpo, headers=self.cliente).status_code)
            for origem in ({"usuario_id": 7}, {"origem_checkout": "PARTNER"}):
                self.assertEqual(
                    403,
                    self.client.post(caminho, json={**corpo, **origem}, headers=self.cliente).status_code,
                )

    def test_reserva_e_status_exigem_token_do_cliente(self):
        corpo = {"cliente_id": 42, "lote_id": 1, "lotepreco_id": 2, "quantidade": 1}
        for headers in ({}, self.outro_cliente, self.parceiro):
            self.assertEqual(403, self.client.post("/reservas-ingressos", json=corpo, headers=headers).status_code)
            self.assertEqual(403, self.client.post("/reservas-ingressos/8/pix", json={"cliente_id": 42}, headers=headers).status_code)
            self.assertEqual(403, self.client.get("/reservas-ingressos/8/status?cliente_id=42", headers=headers).status_code)
        with patch("app.routers.reservas_ingressos.criar_reserva") as criar:
            criar.return_value = SimpleNamespace(
                reserva_ingresso_id=8, organizacao_id=1, loja_id=2, cliente_id=42,
                evento_id=3, lote_id=1, lotepreco_id=2, tipobeneficio=None,
                qtreservada=1, vrunitario=10, pctaxa=0, vrtaxa=0,
                vrtotal=10, sitreserva="PREENCHENDO", dtexpiracao=datetime.now() + timedelta(minutes=20), venda_id=None,
            )
            self.assertEqual(200, self.client.post("/reservas-ingressos", json=corpo, headers=self.cliente).status_code)

    def test_mercado_pago_nao_exige_aprovacao_asaas(self):
        self.db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
            provedor_pagamento="MERCADO_PAGO", permiteentrega="N", organizacao_id=1
        )
        with patch("app.routers.pagamentos.validar_publicacao_loja", side_effect=AssertionError("Asaas não deve ser consultado")), patch(
            "app.routers.pagamentos.get_carrinho", return_value=None
        ):
            resposta = self.client.post(
                "/pagamentos/pagar-mercado-pago",
                json={"cliente_id": 42, "organizacao_id": 1, "loja_id": 2},
                headers=self.cliente,
            )
        self.assertEqual(400, resposta.status_code)
        self.assertEqual("Carrinho vazio", resposta.json()["detail"])

    def test_checkout_retorna_chave_publica_do_integrador(self):
        loja = SimpleNamespace(provedor_pagamento='MERCADO_PAGO', titularfinanceiro_id=10)
        config = SimpleNamespace(access_token_criptografado='token', public_key='chave-vendedor')
        self.db.query.return_value.filter.return_value.first.side_effect = [loja, config]
        with patch('app.routers.pagamentos.MERCADO_PAGO_PUBLIC_KEY', 'chave-integrador'):
            resposta = self.client.get('/pagamentos/lojas/2/provedor', headers=self.cliente)
        self.assertEqual(200, resposta.status_code)
        self.assertEqual('chave-integrador', resposta.json()['mercado_pago_public_key'])

    def test_mercado_pago_cartao_sem_token_nao_cria_preferencia(self):
        with patch("app.routers.pagamentos.criar_preferencia_mercado_pago") as preferencia:
            resposta = self.client.post(
                "/pagamentos/pagar-mercado-pago",
                json={"cliente_id": 42, "organizacao_id": 1, "loja_id": 2, "dsmetodopag": "CREDIT_CARD"},
                headers=self.cliente,
            )
        self.assertEqual(422, resposta.status_code)
        self.assertIn("Token", resposta.json()["detail"])
        preferencia.assert_not_called()

    def test_produto_nao_permite_pagamento_parcelado(self):
        resposta = self.client.post(
            "/pagamentos/pagar-mercado-pago",
            json={"cliente_id": 42, "organizacao_id": 1, "loja_id": 2,
                  "dsmetodopag": "CREDIT_CARD", "card_token": "token",
                  "payment_method_id": "visa", "installments": 2},
            headers=self.cliente,
        )
        self.assertEqual  (422, resposta.status_code)
        self.assertTrue(all(chamada.args[0] is Cliente.cliente_id for chamada in self.db.query.call_args_list))

    def test_status_checkout_nao_expoe_compra_de_outro_cliente(self):
        self.db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(cliente_id=42)
        for headers in ({}, self.outro_cliente, self.parceiro):
            self.assertEqual(403, self.client.get("/pagamentos/asaas/status/pay_123", headers=headers).status_code)


if __name__ == "__main__":
    unittest.main()
