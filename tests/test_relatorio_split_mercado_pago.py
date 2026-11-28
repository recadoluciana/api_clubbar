import asyncio
import csv
import io
import os
import unittest
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app.core.security import criar_jwt
from app.routers import relatorio_split_mercado_pago as relatorio
from app.services.relatorio_split_estrutura import corpo_estrutura, criar_estrutura
import httpx


class QueryFake:
    def join(self, *args): return self
    def filter(self, *args): return self
    def all(self): return [('111',)]


class RelatorioSplitTest(unittest.TestCase):
    def setUp(self):
        self.usuario = {'role': 'usuario', 'dscargo': 'ADMIN', 'organizacao_id': 42}
        self.comprovante = criar_jwt({'tipo': 'relatorio_split', 'organizacao_id': 42, 'relatorio_id': '321'})

    def test_comprovante_de_outra_empresa_e_recusado(self):
        with self.assertRaises(HTTPException) as erro:
            relatorio._report_id(self.comprovante, 43)
        self.assertEqual(erro.exception.status_code, 403)

    def test_admin_e_necessario(self):
        with self.assertRaises(HTTPException):
            asyncio.run(relatorio.gerar(relatorio.Periodo(inicio=date(2026, 1, 1), fim=date(2026, 1, 2)), {'role': 'usuario', 'dscargo': 'OPERADOR', 'organizacao_id': 42}))

    def test_config_aceita_id_uuid_do_notificador(self):
        config = {'MERCADO_PAGO_REPORT_ACCESS_TOKEN': 'teste', 'MERCADO_PAGO_REPORT_STRUCTURE_ID': '123', 'MERCADO_PAGO_REPORT_NOTIFIER_ID': 'af8e72c5-98ad-4df6-927c-290be33de3bf'}
        with patch.dict(os.environ, config):
            self.assertEqual(relatorio._config(), ('teste', 123, config['MERCADO_PAGO_REPORT_NOTIFIER_ID']))

    def test_criacao_da_estrutura_usa_formato_e_colunas_do_relatorio(self):
        requisicoes = []
        def responder(request):
            requisicoes.append(request)
            return httpx.Response(201, json={'id': 123}, headers={'x-request-id': 'pedido-1'})
        with httpx.Client(transport=httpx.MockTransport(responder)) as client:
            resultado = criar_estrutura('token-teste', client)
        self.assertEqual(resultado, (201, '123', 'pedido-1'))
        request = requisicoes[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(str(request.url), relatorio.BASE + '/structures')
        self.assertEqual(request.headers['content-type'], 'application/json')
        dados = json.loads(request.content)
        self.assertEqual(dados['display_timezone'], 'GMT-03')
        self.assertEqual(dados['file_format'], {'prefix': 'marketplace', 'column_separator': ';', 'decimal_separator': '.'})
        self.assertEqual([coluna['key'] for coluna in dados['columns']], list(relatorio.CAMPOS_OBRIGATORIOS))
        self.assertTrue(all(coluna['alias'] == '' for coluna in dados['columns']))
        self.assertEqual(dados, corpo_estrutura())

    def test_recusa_da_estrutura_nao_inventa_id(self):
        with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(403, headers={'x-request-id': 'pedido-2'}))) as client:
            self.assertEqual(criar_estrutura('token-teste', client), (403, None, 'pedido-2'))

    def test_brasilia_periodo_e_gerado_em_utc(self):
        resposta = SimpleNamespace(json=lambda: {'request_id': 321})
        with patch.object(relatorio, '_config', return_value=('token', 1, 2)), patch.object(relatorio, '_request', new_callable=AsyncMock, return_value=resposta) as request:
            asyncio.run(relatorio.gerar(relatorio.Periodo(inicio=date(2026, 1, 1), fim=date(2026, 1, 2)), self.usuario))
        datas = request.call_args.kwargs['json']['origin']['data']
        self.assertEqual(datas['date_start'], '2026-01-01T03:00:00Z')
        self.assertEqual(datas['date_end'], '2026-01-03T02:59:59.999000Z')

    def test_somente_pagamentos_autorizados_sao_exibidos(self):
        saida = io.StringIO()
        writer = csv.DictWriter(saida, fieldnames=relatorio.CAMPOS, delimiter=';')
        writer.writeheader()
        writer.writerow({'PAYMENT': '111', 'COLLECTOR': '10', 'TRANSACTION_AMOUNT': '110'})
        writer.writerow({'PAYMENT': '222', 'COLLECTOR': '20', 'TRANSACTION_AMOUNT': '999'})
        respostas = [SimpleNamespace(json=lambda: {'status': 'available'}), SimpleNamespace(content=saida.getvalue().encode())]
        with patch.object(relatorio, '_config', return_value=('token', 1, 2)), patch.object(relatorio, '_request', new_callable=AsyncMock, side_effect=respostas):
            resultado = asyncio.run(relatorio.consultar({'comprovante': self.comprovante}, self.usuario, SimpleNamespace(query=lambda *args: QueryFake())))
        self.assertEqual([item['PAYMENT'] for item in resultado['itens']], ['111'])

    def test_estrutura_sem_pedido_opcional_preserva_filtro_por_empresa(self):
        saida = io.StringIO()
        writer = csv.DictWriter(saida, fieldnames=relatorio.CAMPOS_OBRIGATORIOS, delimiter=';')
        writer.writeheader()
        writer.writerow({'PAYMENT': '111', 'TRANSACTION_AMOUNT': '110'})
        writer.writerow({'PAYMENT': '222', 'TRANSACTION_AMOUNT': '999'})
        respostas = [SimpleNamespace(json=lambda: {'status': 'available'}), SimpleNamespace(content=saida.getvalue().encode())]
        with patch.object(relatorio, '_config', return_value=('token', 1, 2)), patch.object(relatorio, '_request', new_callable=AsyncMock, side_effect=respostas):
            resultado = asyncio.run(relatorio.consultar({'comprovante': self.comprovante}, self.usuario, SimpleNamespace(query=lambda *args: QueryFake())))
        self.assertEqual([item['PAYMENT'] for item in resultado['itens']], ['111'])
        self.assertEqual(resultado['itens'][0]['PURCHASE_ORDER'], '')

    def test_estrutura_incompleta_nao_e_aceita(self):
        respostas = [SimpleNamespace(json=lambda: {'status': 'available'}), SimpleNamespace(content=b'PAYMENT;COLLECTOR\n111;10')]
        with patch.object(relatorio, '_config', return_value=('token', 1, 2)), patch.object(relatorio, '_request', new_callable=AsyncMock, side_effect=respostas):
            with self.assertRaises(HTTPException) as erro:
                asyncio.run(relatorio.consultar({'comprovante': self.comprovante}, self.usuario, SimpleNamespace()))
        self.assertEqual(erro.exception.status_code, 502)
