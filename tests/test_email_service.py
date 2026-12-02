import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.services.email_service import (
    enviar_confirmacao_cadastro_lead,
    enviar_email_codigo,
    enviar_produtos_confirmados,
)
from app.services.ingresso_qrcode_service import dados_qr_produto
from app.services.email_templates import template_email_clubbar


class RespostaBrevoFalsa:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text


class EmailServiceTest(unittest.TestCase):
    @patch('app.services.email_service._enviar_email_smtp')
    def test_produtos_confirmados_incluem_qr_no_email_e_anexo(self, enviar):
        enviar_produtos_confirmados(
            destinatario='cliente@example.com',
            nome_cliente='Ana',
            produtos=[
                {
                    'produto': 'Água',
                    'loja': 'Remelexo Brasil',
                    'qr_url': 'https://api.clubbar.com.br/publico/produtos/token/qr.png',
                    'dados_qr': dados_qr_produto('token'),
                    'foto_url': 'https://api.clubbar.com.br/uploads/produtos/agua.png',
                    'descricao': 'Água mineral & fresca',
                    'quantidade': '1',
                    'validade': '31/12/2026',
                }
            ],
        )

        destinatario, assunto, html, anexos = enviar.call_args.args
        self.assertEqual('cliente@example.com', destinatario)
        self.assertIn('produtos Clubbar', assunto)
        self.assertIn('Água', html)
        self.assertIn('Remelexo Brasil', html)
        self.assertNotIn('Produto confirmado', html)
        self.assertNotIn('Seu QR Code de retirada já está disponível.', html)
        self.assertNotIn('<h2', html)
        self.assertIn('Seu pagamento/resgate foi confirmado.', html)
        self.assertNotIn('Retirada em:', html)
        self.assertIn('text-align:justify', html)
        self.assertIn('/publico/produtos/token/qr.png', html)
        self.assertIn('/uploads/produtos/agua.png', html)
        self.assertIn('Água mineral &amp; fresca', html)
        self.assertIn('Quantidade: 1', html)
        self.assertIn('Válido até: 31/12/2026', html)
        self.assertIn('/static/logo_coruja_clubbar.png', html)
        self.assertIn('width="150"', html)
        self.assertIn('Venda digital para bares, casas noturnas e eventos.', html)
        self.assertIn('Sua balada começa aqui.', html)
        self.assertEqual('produto-clubbar-1.png', anexos[0]['nome'])
        self.assertTrue(anexos[0]['conteudo'])

    def test_outros_emails_mantem_cabecalho_original(self):
        html = template_email_clubbar(titulo='Teste', conteudo_html='Conteúdo')
        self.assertIn('/assets/images/logo.png', html)
        self.assertIn('width="230"', html)
        self.assertIn('Teste</h2>', html)
        self.assertNotIn('Sua balada começa aqui.', html)

    def test_qr_de_produto_usa_prefixo_esperado_pelo_leitor(self):
        self.assertEqual(
            'CLUBBAR-PRODUTO:token-seguro',
            dados_qr_produto('token-seguro'),
        )

    @patch('app.services.email_service._enviar_email')
    def test_confirmacao_cadastro_inclui_lead_e_estabelecimentos(self, enviar):
        enviar_confirmacao_cadastro_lead(
            'bia@example.com',
            {
                'nmresponsavel': 'Bia Binatto',
                'nmorganizacao': 'Grupo Bia',
                'email': 'bia@example.com',
                'telefone': '35999999999',
            },
            [
                {
                    'nmestabelecimento': 'Bia Bar',
                    'tipo': 'BAR',
                    'tipovenda': 'AMBOS',
                    'cidade': 'Alfenas',
                    'estado': 'MG',
                }
            ],
        )

        destinatario, assunto, html = enviar.call_args.args
        self.assertEqual('bia@example.com', destinatario)
        self.assertIn('Confirmação', assunto)
        self.assertIn('Bia Binatto', html)
        self.assertIn('Grupo Bia', html)
        self.assertIn('Bia Bar', html)
        self.assertIn('Alfenas - MG', html)

    def test_ip_nao_autorizado_retorna_indisponibilidade_sem_expor_brevo(self):
        resposta = RespostaBrevoFalsa(
            401,
            'We have detected you are using an unrecognised IP address',
        )
        with (
            patch('app.services.email_service.BREVO_API_KEY', 'chave'),
            patch('app.services.email_service.BREVO_FROM_EMAIL', 'suporte@clubbar.com.br'),
            patch('app.services.email_service.httpx.post', return_value=resposta),
            self.assertRaises(HTTPException) as erro,
        ):
            enviar_email_codigo('cliente@example.com', '123456')

        self.assertEqual(503, erro.exception.status_code)
        self.assertIn('temporariamente indisponível', erro.exception.detail)
        self.assertNotIn('unrecognised IP', erro.exception.detail)

    def test_erro_generico_do_brevo_retorna_bad_gateway(self):
        resposta = RespostaBrevoFalsa(400, 'invalid_parameter')
        with (
            patch('app.services.email_service.BREVO_API_KEY', 'chave'),
            patch('app.services.email_service.BREVO_FROM_EMAIL', 'suporte@clubbar.com.br'),
            patch('app.services.email_service.httpx.post', return_value=resposta),
            self.assertRaises(HTTPException) as erro,
        ):
            enviar_email_codigo('cliente@example.com', '123456')

        self.assertEqual(502, erro.exception.status_code)
        self.assertNotIn('invalid_parameter', erro.exception.detail)


if __name__ == '__main__':
    unittest.main()

