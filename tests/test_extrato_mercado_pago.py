import unittest
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.models.cliente import Cliente
from app.routers.titularfinanceiro import extrato_mercado_pago
from app.services.extrato_mercado_pago_point import (
    LinhaExtrato, VinculoCaixa, completar_dados_financeiros_point, vendas_point_confirmadas,
)
from app.services.extrato_mercado_pago_service import resumir_vendas_pagamentos


class ExtratoMercadoPagoTest(unittest.IsolatedAsyncioTestCase):
    def test_resumo_exclui_pagamentos_nao_aprovados_e_preserva_centavos(self):
        pagamentos = [
            {'status': 'approved', 'transaction_amount': 5.54, 'transaction_amount_refunded': 0, 'transaction_details': {'net_received_amount': 2.50}},
            {'status': 'approved', 'transaction_amount': 11.08, 'transaction_amount_refunded': 0, 'transaction_details': {'net_received_amount': 5}},
            {'status': 'rejected', 'transaction_amount': 5.54},
            {'status': 'refunded', 'transaction_amount': 3},
        ]
        self.assertEqual(resumir_vendas_pagamentos(pagamentos), {'bruto': 16.62, 'liquido': 7.5, 'reembolso_parcial': False})

    def test_resumo_nao_inventa_liquido_sem_dados_ou_com_reembolso_parcial(self):
        pagamento = {'status': 'approved', 'transaction_amount': 10, 'transaction_amount_refunded': 2, 'transaction_details': {'net_received_amount': 9}}
        self.assertEqual(resumir_vendas_pagamentos([pagamento]), {'bruto': 10.0, 'liquido': None, 'reembolso_parcial': True})
        pagamento['transaction_amount_refunded'] = None
        self.assertIsNone(resumir_vendas_pagamentos([pagamento])['liquido'])
        pagamento['transaction_amount_refunded'] = 0
        pagamento['transaction_details'] = {}
        self.assertIsNone(resumir_vendas_pagamentos([pagamento])['liquido'])

    async def test_manager_nao_acessa_historico_da_conta(self):
        with self.assertRaises(HTTPException) as erro:
            await extrato_mercado_pago(1, 2, db=None, payload={'role': 'usuario', 'dscargo': 'MANAGER', 'organizacao_id': 1})
        self.assertEqual(403, erro.exception.status_code)

    @patch('app.routers.titularfinanceiro.httpx.AsyncClient')
    @patch('app.routers.titularfinanceiro.obter_token_loja', new_callable=AsyncMock)
    @patch('app.routers.titularfinanceiro._resolver_titular')
    async def test_retorna_pagamentos_e_indica_paginacao(self, resolver, token, cliente):
        resolver.return_value = (None, SimpleNamespace(loja_id=2))
        token.return_value = ('segredo', SimpleNamespace(lojamercadopago_id=10, mercadopago_user_id=None))
        resposta = SimpleNamespace(is_error=False, json=lambda: {
            'paging': {'total': 3},
            'results': [
                {'id': 123, 'transaction_amount': 5, 'status': 'approved'},
                {'id': 345, 'transaction_amount': 4, 'status': 'approved', 'payer': {'first_name': 'Pessoa', 'last_name': 'Pagadora'}},
                {'id': 456, 'transaction_amount': 8, 'status': 'approved'},
            ],
        })
        cliente.return_value.__aenter__.return_value.get = AsyncMock(return_value=resposta)
        db = unittest.mock.MagicMock()
        checkouts = [
            SimpleNamespace(payment_id=str(pagamento), external_reference=None, carrinho_id=5,
                            reserva_ingresso_id=None, venda_id=None, cliente_id=cliente_id)
            for pagamento, cliente_id in [(123, 7), (345, 8)]
        ]
        consulta_extrato = db.query.return_value
        consulta_extrato.filter.return_value.all.return_value = checkouts
        colunas_cliente = SimpleNamespace(**{
            campo: Cliente.__table__.c[campo]
            for campo in ('cliente_id', 'nmcliente', 'cliente_padrao')
        })
        engine = create_engine('sqlite://')
        with Session(engine) as sessao, patch('app.routers.titularfinanceiro.Cliente', colunas_cliente):
            sessao.execute(text('CREATE TABLE cliente (cliente_id INTEGER, nmcliente TEXT, cliente_padrao TEXT)'))
            sessao.execute(text("INSERT INTO cliente VALUES (7, ' Cliente Cadastrada ', 'N'), (8, 'Consumidor não identificado', 'S')"))
            db.query.side_effect = lambda *colunas: (
                sessao.query(*colunas) if colunas[0] is colunas_cliente.cliente_id else consulta_extrato
            )
            resultado = await extrato_mercado_pago(1, 2, date(2026, 11, 1), date(2026, 11, 7), 0, db, {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 1})
        engine.dispose()
        self.assertEqual(resultado['pagamentos'][0]['id'], '123')
        self.assertEqual(resultado['pagamentos'][0]['nome_cliente_cadastrado'], 'Cliente Cadastrada')
        self.assertIsNone(resultado['pagamentos'][0]['nome_cliente'])
        self.assertIsNone(resultado['pagamentos'][1]['nome_cliente_cadastrado'])
        self.assertEqual(resultado['pagamentos'][1]['nome_cliente'], 'Pessoa Pagadora')
        self.assertEqual(resultado['conta_extrato']['id'], 10)
        self.assertEqual(resultado['pagamentos'][0]['tipo_venda'], 'PRODUTO')
        self.assertEqual(len(resultado['pagamentos']), 2)
        self.assertFalse(resultado['possui_mais'])
        self.assertNotIn('segredo', str(resultado))

    @patch('app.routers.titularfinanceiro.httpx.AsyncClient')
    @patch('app.routers.titularfinanceiro.obter_token_loja', new_callable=AsyncMock)
    @patch('app.routers.titularfinanceiro._resolver_titular')
    async def test_resumo_abrange_todas_as_paginas(self, resolver, token, cliente):
        resolver.return_value = (None, SimpleNamespace(loja_id=2))
        token.return_value = ('segredo', SimpleNamespace(lojamercadopago_id=10, mercadopago_user_id=None))
        itens = [{'id': i, 'status': 'approved', 'transaction_amount': 2, 'transaction_amount_refunded': 0, 'transaction_details': {'net_received_amount': 1}} for i in range(1, 52)]
        respostas = [SimpleNamespace(is_error=False, json=lambda parte=parte: {'paging': {'total': 51}, 'results': parte}) for parte in (itens[:50], itens[50:])]
        cliente.return_value.__aenter__.return_value.get = AsyncMock(side_effect=respostas)
        db = unittest.mock.MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [SimpleNamespace(payment_id=str(i), external_reference=None, carrinho_id=5, reserva_ingresso_id=None, venda_id=None, cliente_id=None) for i in range(1, 52)]
        resultado = await extrato_mercado_pago(1, 2, date(2026, 11, 1), date(2026, 11, 7), 50, db, {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 1})
        self.assertEqual(len(resultado['pagamentos']), 1)
        self.assertEqual(resultado['resumo']['bruto'], 102)
        self.assertEqual(resultado['resumo']['liquido'], 51)

    @patch('app.routers.titularfinanceiro.httpx.AsyncClient')
    @patch('app.routers.titularfinanceiro.obter_token_loja', new_callable=AsyncMock)
    @patch('app.routers.titularfinanceiro._resolver_titular')
    async def test_pix_presencial_do_caixa_vinculado_aparece_uma_so_vez(self, resolver, token, cliente):
        resolver.return_value = (None, SimpleNamespace(loja_id=10))
        token.return_value = ('segredo', SimpleNamespace(lojamercadopago_id=14, mercadopago_user_id='500'))
        pix = {
            'id': 111, 'collector_id': 500, 'store_id': '50', 'pos_id': '51',
            'transaction_amount': 35, 'transaction_amount_refunded': 0,
            'payment_method_id': 'pix', 'status': 'approved',
            'point_of_interaction': {'type': 'INSTORE'},
            'transaction_details': {'net_received_amount': 34.83},
        }
        itens = [pix, pix, {**pix, 'id': 112, 'pos_id': '999'}, {**pix, 'id': 113, 'collector_id': 999}]
        cliente.return_value.__aenter__.return_value.get = AsyncMock(return_value=SimpleNamespace(
            is_error=False, json=lambda: {'results': itens, 'paging': {'total': len(itens)}},
        ))
        db = unittest.mock.MagicMock()
        db.query.return_value.filter.return_value.all.return_value = []
        with (
            patch('app.routers.titularfinanceiro.caixas_point_da_conta',
                  return_value={('50', '51'): [VinculoCaixa(10, 14)]}),
            patch('app.services.extrato_mercado_pago_consulta.vendas_point_confirmadas', return_value=[]),
            patch('app.routers.titularfinanceiro.obter_dados_titular', new=AsyncMock(return_value={})),
        ):
            resultado = await extrato_mercado_pago(8, 10, date(2026, 12, 26), date(2026, 12, 26), 0, db,
                {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 8, 'loja_id': 10})
        self.assertEqual(resultado['total'], 1)
        pagamento, = resultado['pagamentos']
        self.assertEqual((pagamento['id'], pagamento['loja_id'], pagamento['descricao']), ('111', 10, 'Pix presencial'))
        self.assertEqual(pagamento['nome_cliente_cadastrado'], 'Consumidor não identificado')
        self.assertEqual(pagamento['itens'], [])
        self.assertEqual(resultado['resumo']['liquido'], 34.83)

    def test_venda_point_local_ainda_ausente_da_payments_api(self):
        checkout = SimpleNamespace(
            checkout_mercadopago_id=8, payment_id='PAY01ABCDEF', status='PAGO',
            dtcriacao=datetime(2026, 12, 27, 0, 50), valor=Decimal('35.00'), loja_id=10,
        )
        db = unittest.mock.MagicMock()
        db.query.return_value.join.return_value.outerjoin.return_value.filter.return_value.all.return_value = [
            (checkout, 'PAGA', 'CREDITO'), (checkout, 'PAGA', 'CREDITO'),
        ]
        vistos = set()
        dia = date(2026, 12, 26)
        venda, = vendas_point_confirmadas(db, 14, True, dia, dia, vistos)
        self.assertEqual(venda.pagamento['id'], 'PAY01ABCDEF')
        self.assertEqual(venda.pagamento['payment_type_id'], 'credit_card')
        self.assertEqual(venda.loja_id, 10)
        self.assertIsNone(resumir_vendas_pagamentos([venda.pagamento])['liquido'])
        self.assertEqual(vendas_point_confirmadas(db, 14, True, dia, dia, vistos), [])

    @patch('app.routers.titularfinanceiro.httpx.AsyncClient')
    @patch('app.routers.titularfinanceiro.obter_token_loja', new_callable=AsyncMock)
    @patch('app.routers.titularfinanceiro._resolver_titular')
    async def test_extrato_consulta_point_por_id_quando_ausente_da_busca(self, resolver, token, cliente):
        resolver.return_value = (None, SimpleNamespace(loja_id=10))
        token.return_value = ('token-teste', SimpleNamespace(lojamercadopago_id=14, mercadopago_user_id='500'))
        itens = [
            {'id': numero, 'status': 'approved', 'transaction_amount': bruto,
             'transaction_amount_refunded': 0, 'transaction_details': {'net_received_amount': liquido}}
            for numero, bruto, liquido in [(1, 7, 6.97), (2, 35, 34.83), (3, 7, 6.66), (4, 7, 6.66)]
        ]
        venda_point = {
            'id': 197639653586, 'collector_id': 500, 'status': 'approved', 'transaction_amount': 7,
            'transaction_amount_refunded': 0, 'transaction_details': {'net_received_amount': 6.74},
            'fee_details': [{'type': 'mercadopago_fee', 'amount': 0.26}], 'money_release_status': 'released',
            'date_created': '2026-12-26T23:25:00-03:00',
        }
        consulta = AsyncMock(side_effect=[
            SimpleNamespace(is_error=False, json=lambda: {'results': itens, 'paging': {'total': len(itens)}}),
            SimpleNamespace(is_error=False, status_code=200, json=lambda: venda_point),
        ])
        cliente.return_value.__aenter__.return_value.get = consulta
        db = unittest.mock.MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [
            SimpleNamespace(checkout_mercadopago_id=item['id'], payment_id=str(item['id']), loja_id=10,
                            external_reference=None, carrinho_id=5, reserva_ingresso_id=None, venda_id=None,
                            cliente_id=None)
            for item in itens
        ]
        checkout_point = SimpleNamespace(
            checkout_mercadopago_id=12, payment_id='197639653586', status='PAGO',
            dtcriacao=datetime(2026, 12, 27, 2, 24), valor=Decimal('7.00'), loja_id=10,
            venda_id=None, reserva_ingresso_id=None, cliente_id=None,
        )
        db.query.return_value.join.return_value.outerjoin.return_value.filter.return_value.all.return_value = [
            (checkout_point, 'PAGA', 'CREDITO'),
        ]
        with (patch('app.routers.titularfinanceiro.caixas_point_da_conta', return_value={}),
              patch('app.routers.titularfinanceiro.obter_dados_titular', new=AsyncMock(return_value={}))):
            resultado = await extrato_mercado_pago(
                8, 10, date(2026, 12, 26), date(2026, 12, 27), 0, db,
                {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 8, 'loja_id': 10},
            )
        self.assertEqual(consulta.await_count, 2)
        self.assertTrue(consulta.await_args.args[0].endswith('/v1/payments/197639653586'))
        self.assertEqual(resultado['total'], 5)
        self.assertEqual(resultado['resumo'], {'bruto': 63, 'liquido': 61.86, 'reembolso_parcial': False})
        venda = resultado['pagamentos'][0]
        self.assertEqual(venda['id'], '197639653586')
        self.assertEqual(venda['data'], '2026-12-27T02:24:00+00:00')
        self.assertEqual(venda['liquido_recebido'], 6.74)
        self.assertEqual(venda['situacao_liberacao'], 'released')

    async def test_referencia_de_order_point_antiga_respeita_conta_recebedora(self):
        checkout = SimpleNamespace(preference_id='ORD0000111122223333', external_reference='CBPOINT-VENDA')
        linha = LinhaExtrato({'id': 'PAY01ABCDEF', 'status': 'approved', 'transaction_amount': 7},
                            10, 'PRODUTO', checkout, presencial=True)
        ordem = {'id': checkout.preference_id, 'type': 'point', 'external_reference': checkout.external_reference,
                 'transactions': {'payments': [{'id': 'PAY01ABCDEF', 'reference_id': '123'}]}}
        pagamento = {'id': 123, 'collector_id': 999, 'status': 'approved', 'transaction_amount_refunded': 0,
                     'transaction_details': {'net_received_amount': 6.74}}
        with (patch('app.services.extrato_mercado_pago_point.consultar_order', new=AsyncMock(return_value=ordem)),
              patch('app.services.extrato_mercado_pago_point.buscar_pagamento_por_id', new=AsyncMock(return_value=pagamento)) as buscar):
            linhas = await completar_dados_financeiros_point([linha], token='token', recebedor='500')
            buscar.assert_awaited_once_with(access_token='token', payment_id='123')
            self.assertIsNone(resumir_vendas_pagamentos(item.pagamento for item in linhas)['liquido'])
            pagamento['collector_id'] = 500
            linhas = await completar_dados_financeiros_point([linha], token='token', recebedor='500')
        self.assertEqual(linhas[0].pagamento['id'], 123)
        self.assertEqual(resumir_vendas_pagamentos(item.pagamento for item in linhas)['liquido'], 6.74)


class FiltroExtratoTitularTest(unittest.TestCase):
    def test_somente_lojas_do_titular_e_organizacao_e_respeita_escopo(self):
        from sqlalchemy import create_engine, text, select
        from app.models.checkout_mercadopago import CheckoutMercadoPago
        from app.models.loja import Loja
        from app.routers.titularfinanceiro import _filtro_lojas_extrato

        engine = create_engine('sqlite:///:memory:')
        with engine.begin() as conn:
            conn.execute(text('CREATE TABLE loja (loja_id INTEGER, organizacao_id INTEGER, titularfinanceiro_id INTEGER)'))
            conn.execute(text('CREATE TABLE checkout_mercadopago (checkout_mercadopago_id INTEGER, loja_id INTEGER)'))
            conn.execute(text('INSERT INTO loja VALUES (1, 1, 10), (2, 1, 10), (3, 1, 20), (4, 2, 10)'))
            conn.execute(text('INSERT INTO checkout_mercadopago VALUES (1, 1), (2, 2), (3, 3), (4, 4)'))
            loja = SimpleNamespace(**{name: Loja.__table__.c[name] for name in ('loja_id', 'organizacao_id', 'titularfinanceiro_id')})
            checkout = CheckoutMercadoPago.__table__.c
            db = SimpleNamespace(query=lambda column: select(column))
            with patch('app.routers.titularfinanceiro.Loja', loja):
                def ids(escopo):
                    filtro = _filtro_lojas_extrato(db, 1, 10, 1, escopo)
                    return list(conn.execute(select(checkout.checkout_mercadopago_id).where(filtro).order_by(checkout.checkout_mercadopago_id)).scalars())
                self.assertEqual(ids(None), [1, 2])
                self.assertEqual(ids(1), [1])


if __name__ == '__main__':
    unittest.main()
