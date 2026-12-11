import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.services import traducao_cardapio
from app.routers import produtos


def test_traducao_respeita_descricao_vazia(monkeypatch):
    class Resposta:
        def raise_for_status(self):
            pass

        def json(self):
            return {'output': [{'type': 'message', 'content': [{'type': 'output_text',
                'text': json.dumps({'name': 'Caipirinha', 'description': 'invented text'})}]}]}

    class Cliente:
        def __init__(self, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        async def post(self, *args, **kwargs):
            assert kwargs['json']['store'] is False
            return Resposta()

    monkeypatch.setattr(traducao_cardapio, 'OPENAI_API_KEY', 'test-key')
    monkeypatch.setattr(traducao_cardapio.httpx, 'AsyncClient', Cliente)
    assert asyncio.run(traducao_cardapio.traduzir_produto('Caipirinha', '')) == {
        'nmproduto_en': 'Caipirinha', 'dsproduto_en': ''}


def test_traducao_sem_servico_informa_indisponibilidade(monkeypatch):
    monkeypatch.setattr(traducao_cardapio, 'OPENAI_API_KEY', '')
    with pytest.raises(HTTPException) as erro:
        asyncio.run(traducao_cardapio.traduzir_produto('Bebida', 'Com limão'))
    assert erro.value.status_code == 503


def test_lote_nao_sobrescreve_revisao_feita_durante_traducao(monkeypatch):
    produto = SimpleNamespace(organizacao_id=1, nmproduto='Bebida', dsproduto='Com limão', nmproduto_en=None, dsproduto_en=None)
    db = MagicMock()
    query = db.query.return_value.filter.return_value
    query.first.return_value = produto
    query.with_for_update.return_value.first.return_value = produto
    monkeypatch.setattr(produtos, 'validar_gerenciamento_organizacao', lambda *_: None)

    async def traduzir(*_):
        produto.nmproduto_en = 'Reviewed name'
        return {'nmproduto_en': 'Automatic name', 'dsproduto_en': 'With lime'}

    monkeypatch.setattr(traducao_cardapio, 'traduzir_produto', traduzir)
    resultado = asyncio.run(produtos.traduzir_produto_pendente(2, db=db, usuario={}))
    assert resultado == {'traduzido': False}
    assert produto.nmproduto_en == 'Reviewed name'
    db.commit.assert_not_called()
