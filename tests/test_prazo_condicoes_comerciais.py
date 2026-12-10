from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
import asyncio

import pytest
from fastapi import HTTPException

from app.services.prazo_condicoes_comerciais import exigir_taxa_produtos_negociada, exigir_condicao_para_itens, fim_prazo_meses, inicios_condicoes
from app.services.condicoes_comerciais import condicoes_negociadas
from app.routers import pagamentos, caixa
from app.schemas.pagamentos import PagarNovoIn


def test_prazos_independentes_no_contrato():
    texto = condicoes_negociadas(690, 0, 2, None, 1, 1)
    assert 'Anuidade: R$ 690,00, sem prazo determinado' in texto
    assert 'Mensalidade: R$ 0,00 (isenção) durante 1 mês' in texto
    assert 'Taxa de produtos: 2,00% durante 1 mês' in texto
    assert 'negociado entre as partes' in texto
    assert 'vendas de produtos ficarão bloqueadas' in texto
    assert 'três meses' not in texto


def test_data_de_assinatura_e_limites_do_mes():
    inicio = datetime(2028, 1, 31, 12, 30)
    assert fim_prazo_meses(inicio, 1) == datetime(2028, 2, 29, 12, 30)
    loja = SimpleNamespace(prazo_taxa_produtos_meses=1, dtinicio_taxa_produtos=inicio)
    exigir_taxa_produtos_negociada(loja, datetime(2028, 2, 29, 12, 29))
    with pytest.raises(HTTPException) as exc:
        exigir_taxa_produtos_negociada(loja, datetime(2028, 2, 29, 12, 30))
    assert exc.value.status_code == 409
    exigir_taxa_produtos_negociada(SimpleNamespace(prazo_taxa_produtos_meses=None))
    with pytest.raises(HTTPException):
        exigir_taxa_produtos_negociada(SimpleNamespace(prazo_taxa_produtos_meses=1, dtinicio_taxa_produtos=None))
    expirada = SimpleNamespace(prazo_taxa_produtos_meses=1, dtinicio_taxa_produtos=datetime(2020, 1, 1))
    exigir_condicao_para_itens(expirada, [{'idtipoproduto': 'I'}])
    with pytest.raises(HTTPException):
        exigir_condicao_para_itens(expirada, [{'idtipoproduto': 'I'}, {'idtipoproduto': 'P'}])


def test_retificacao_renova_apenas_a_condicao_que_mudou():
    primeira = SimpleNamespace(dtaceite=datetime(2026, 1, 1), vranuidade=690,
        vrmensalidade=0, vrtaxaprod=2, prazo_anuidade_meses=None,
        prazo_mensalidade_meses=1, prazo_taxa_produtos_meses=1, renova_taxa_produtos=False)
    segunda = SimpleNamespace(**{**vars(primeira), 'dtaceite': datetime(2026, 2, 1),
                               'renova_taxa_produtos': True})
    inicios = inicios_condicoes([primeira, segunda])
    assert inicios['anuidade'] == primeira.dtaceite
    assert inicios['mensalidade'] == primeira.dtaceite
    assert inicios['produtos'] == segunda.dtaceite


@pytest.mark.parametrize('gateway', ['mercado_pago', 'asaas', 'pix_asaas', 'pix_caixa'])
def test_pagamento_de_produto_nao_inicia_apos_expirar(gateway, monkeypatch):
    loja = SimpleNamespace(loja_id=1, organizacao_id=1, prazo_taxa_produtos_meses=1,
                           dtinicio_taxa_produtos=datetime(2020, 1, 1), permiteentrega='N')
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = loja
    payload = PagarNovoIn(cliente_id=1, organizacao_id=1, loja_id=1, dsmetodopag='PIX')
    monkeypatch.setattr(pagamentos, 'exigir_cliente_autenticado', lambda *args: None)
    monkeypatch.setattr(pagamentos, 'validar_publicacao_loja', lambda *args: None)
    monkeypatch.setattr(pagamentos, 'get_carrinho', lambda *args: {'carrinho_id': 1, 'itens': [{}]})
    monkeypatch.setattr(caixa, '_contexto_caixa', lambda *args: (loja, SimpleNamespace(cliente_id=1)))
    monkeypatch.setattr(caixa, 'ASAAS_API_KEY', 'teste')
    monkeypatch.setattr(caixa, 'get_carrinho', lambda *args: {'carrinho_id': 1, 'itens': [{}]})
    with pytest.raises(HTTPException) as erro:
        if gateway == 'mercado_pago':
            asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, db, {}))
        elif gateway == 'asaas':
            asyncio.run(pagamentos.pagar_asaas(payload, db))
        elif gateway == 'pix_asaas':
            asyncio.run(pagamentos.criar_pix_cliente(payload, db, {}))
        else:
            asyncio.run(caixa.checkout_pix({'sub': 1}, db))
    assert erro.value.status_code == 409
