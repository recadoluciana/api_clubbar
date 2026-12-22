from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import asyncio

import pytest
from fastapi import HTTPException

from app.services.prazo_condicoes_comerciais import fim_prazo_meses, inicios_condicoes
from app.services.condicoes_comerciais import condicoes_negociadas
from app.routers import pagamentos, caixa
from app.schemas.pagamentos import PagarNovoIn


def test_prazos_independentes_no_contrato():
    texto = condicoes_negociadas(690, 0, 2, None, 1, 1, inicio_operacao=date(2026, 12, 10))
    assert 'Anuidade: R$ 690,00, sem prazo determinado' in texto
    assert 'Mensalidade: R$ 0,00 (isenção) durante 1 mês' in texto
    assert 'Taxa de produtos: 2,00% durante 1 mês' in texto
    assert 'Início de operação: 10/12/2026' in texto
    assert 'a partir da contratação ou do início da operação, o que ocorrer antes' in texto
    assert 'entre R$ 190,00 e R$ 390,00, conforme o volume de vendas de produtos, a partir do segundo mês' in texto
    assert 'de 3% a 6%, conforme o volume de vendas, a partir do segundo mês' in texto
    assert 'a partir da assinatura' not in texto
    assert 'vendas de produtos ficarão bloqueadas' not in texto
    assert 'três meses' not in texto


def test_data_de_assinatura_e_limites_do_mes():
    inicio = datetime(2028, 1, 31, 12, 30)
    assert fim_prazo_meses(inicio, 1) == datetime(2028, 2, 29, 12, 30)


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
def test_pagamento_de_produto_avanca_apos_expirar(gateway, monkeypatch):
    if gateway in {'pix_asaas', 'pix_caixa'}:
        monkeypatch.setenv('GATEWAY_PAGAMENTOS', 'ASAAS')
    loja = SimpleNamespace(loja_id=1, organizacao_id=1, prazo_taxa_produtos_meses=1,
                           dtinicio_taxa_produtos=datetime(2020, 1, 1), permiteentrega='N',
                           provedor_pagamento='MERCADO_PAGO')
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = loja
    payload = PagarNovoIn(cliente_id=1, organizacao_id=1, loja_id=1, dsmetodopag='PIX')
    monkeypatch.setattr(pagamentos, 'exigir_cliente_autenticado', lambda *args: None)
    monkeypatch.setattr(pagamentos, 'validar_publicacao_loja', lambda *args: None)
    monkeypatch.setattr(pagamentos, 'get_carrinho', lambda *args: {'carrinho_id': 1, 'itens': [{}]})
    monkeypatch.setattr(pagamentos, '_cancelar_tentativas_anteriores', AsyncMock())
    def chegou_ao_calculo(*args):
        raise HTTPException(418, 'Carrinho alcançou o cálculo')
    monkeypatch.setattr(pagamentos, '_recalcular_itens_carrinho', chegou_ao_calculo)
    monkeypatch.setattr(caixa, '_contexto_caixa', lambda *args: (loja, SimpleNamespace(cliente_id=1)))
    monkeypatch.setattr(caixa, 'ASAAS_API_KEY', 'teste')
    monkeypatch.setattr(caixa, 'get_carrinho', lambda *args: {'carrinho_id': 1, 'itens': [{}]})
    monkeypatch.setattr(caixa, '_recalcular_itens_carrinho', chegou_ao_calculo)
    with pytest.raises(HTTPException) as erro:
        if gateway == 'mercado_pago':
            asyncio.run(pagamentos.pagar_mercado_pago_cliente(payload, db, {}))
        elif gateway == 'asaas':
            asyncio.run(pagamentos.pagar_asaas(payload, db))
        elif gateway == 'pix_asaas':
            asyncio.run(pagamentos.criar_pix_cliente(payload, db, {}))
        else:
            asyncio.run(caixa.checkout_pix({'sub': 1}, db))
    assert erro.value.status_code == 418
