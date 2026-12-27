from datetime import date, datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import main  # Registra os modelos ligados por chaves estrangeiras.
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.cliente import Cliente
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.venda import Venda
from app.routers.acompanhamento_vendas import vendas_produtos_no_periodo
from app.services.extrato_mercado_pago_point import LinhaExtrato


class VendasProdutosPeriodoTest(IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        for modelo in (Loja, Cliente, Venda, Produto, ItVenda, CheckoutMercadoPago):
            modelo.__table__.create(engine)
        self.db = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.db.close)
        self.dia = date(2026, 12, 26)
        self.admin = {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 1}
        self.db.add_all([
            Loja(loja_id=10, organizacao_id=1, nmloja='Loja 10', cpfcnpjloja='10'),
            Loja(loja_id=11, organizacao_id=1, nmloja='Loja 11', cpfcnpjloja='11'),
            Produto(produto_id=7, organizacao_id=1, nmproduto='Coca-Cola 200 ml'),
            Produto(produto_id=8, organizacao_id=1, nmproduto='Heineken'),
            Cliente(cliente_id=1, nmcliente='Cliente da loja', emailcliente='cliente@example.com', senhahashcli='teste'),
        ])
        for id_, loja_id, total, tipo, situacao in [
            (101, 10, 35, 'PRODUTO', 'PAGA'), (102, 10, 7, 'PRODUTO', 'PAGA'),
            (103, 10, 0, 'PRODUTO', 'PAGA'), (104, 10, 7, 'INGRESSO', 'PAGA'),
            (105, 10, 7, 'PRODUTO', 'PENDENTE'), (106, 11, 7, 'PRODUTO', 'PAGA'),
        ]:
            self.db.add(Venda(venda_id=id_, organizacao_id=1, loja_id=loja_id, cliente_id=1,
                              tipovenda=tipo, sitvenda=situacao, totalvenda=total,
                              dtcriacao=datetime(2026, 12, 26, 23, id_ - 100)))
        self.db.add_all([
            ItVenda(itvenda_id=1, venda_id=102, produto_id=7, tipoitem='PRODUTO', qrtokenitvenda='teste-1',
                    qtitvenda=1, vrunititvenda=3.50, identregaitvenda='SIM'),
            ItVenda(itvenda_id=2, venda_id=102, produto_id=7, tipoitem='PRODUTO', qrtokenitvenda='teste-2',
                    qtitvenda=1, vrunititvenda=3.50, identregaitvenda='NAO'),
            ItVenda(itvenda_id=3, venda_id=101, produto_id=8, tipoitem='PRODUTO', qrtokenitvenda='teste-3',
                    qtitvenda=1, vrunititvenda=35, identregaitvenda='NAO'),
            CheckoutMercadoPago(checkout_mercadopago_id=1, venda_id=101, lojamercadopago_id=14, loja_id=10,
                               cliente_id=1, preference_id='pref-1', external_reference='ref-1', valor=35),
            CheckoutMercadoPago(checkout_mercadopago_id=2, venda_id=102, lojamercadopago_id=14, loja_id=10,
                               cliente_id=1, preference_id='pref-2', external_reference='ref-2', valor=7),
        ])
        self.db.commit()

    async def test_cupons_paginados_e_total_liquido_do_periodo(self):
        conta = SimpleNamespace(organizacao_id=1, mercadopago_user_id='500')
        linhas = [
            LinhaExtrato({'id': venda_id, 'status': 'approved', 'transaction_amount': valor,
                          'transaction_amount_refunded': 0, 'transaction_details': {'net_received_amount': liquido}},
                         10, checkout=SimpleNamespace(venda_id=venda_id))
            for venda_id, valor, liquido in [(101, 35, 34.83), (102, 7, 6.74)]
        ]
        with (patch('app.services.vendas_produtos_periodo.obter_token_loja',
                    new=AsyncMock(return_value=('teste', conta))),
              patch('app.services.vendas_produtos_periodo.buscar_linhas_extrato',
                    new=AsyncMock(return_value=linhas)) as extrato):
            resultado = await vendas_produtos_no_periodo(self.dia, self.dia, 10, 1, 0, self.db, self.admin)
            extrato.assert_awaited_once()
            self.assertEqual(resultado['resumo'], {
                'quantidade': 2, 'bruto': 42, 'liquido': 41.57,
                'vendas_sem_liquido': 0, 'pode_ver_liquido': True,
            })
            self.assertTrue(resultado['possui_mais'])
            cupom, = resultado['vendas']
            self.assertEqual((cupom['id'], cupom['total'], cupom['liquido']), (102, 7, 6.74))
            self.assertEqual([item['situacao'] for item in cupom['itens']], ['ENTREGUE', 'PENDENTE'])

            extrato.return_value = linhas[:1]
            segunda = await vendas_produtos_no_periodo(self.dia, self.dia, 10, 1, 1, self.db, self.admin)
            self.assertFalse(segunda['possui_mais'])
            self.assertEqual(segunda['vendas'][0]['id'], 101)
            self.assertEqual(segunda['resumo']['vendas_sem_liquido'], 1)
            self.assertIsNone(segunda['resumo']['liquido'])

    async def test_gerente_ve_cupons_da_sua_loja_sem_dados_da_conta(self):
        gerente = {**self.admin, 'dscargo': 'MANAGER', 'loja_id': 10}
        with patch('app.services.vendas_produtos_periodo.obter_token_loja', new_callable=AsyncMock) as token:
            resultado = await vendas_produtos_no_periodo(self.dia, self.dia, 10, 30, 0, self.db, gerente)
            token.assert_not_awaited()
        self.assertFalse(resultado['resumo']['pode_ver_liquido'])
        self.assertEqual([venda['id'] for venda in resultado['vendas']], [102, 101])
        with self.assertRaises(HTTPException) as erro:
            await vendas_produtos_no_periodo(self.dia, self.dia, 11, 30, 0, self.db, gerente)
        self.assertEqual(erro.exception.status_code, 403)
