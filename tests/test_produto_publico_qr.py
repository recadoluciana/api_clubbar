from io import BytesIO
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException
from PIL import Image

from app.routers.produto_publico import baixar_qr_produto, _imagem_situacao_produto


TOKEN = 'a' * 32


def consultar(status_item='ATIVO', entregue='NAO', status_venda='PAGA', data=None, nome=None):
    item = SimpleNamespace(qrtokenitvenda=TOKEN, sititvenda=status_item, identregaitvenda=entregue,
                           dtentregaitvenda=data, nmuserentregaitvenda=nome)
    db = Mock()
    db.query.return_value.join.return_value.filter.return_value.first.return_value = (item, status_venda)
    return db


def test_produto_ativo_exibe_qr_sem_cache():
    with patch('app.routers.produto_publico.gerar_qr_png', return_value=b'qr') as gerar:
        resposta = baixar_qr_produto(TOKEN, consultar())
    gerar.assert_called_once_with('CLUBBAR-PRODUTO:' + TOKEN)
    assert resposta.body == b'qr'
    assert 'no-store' in resposta.headers['cache-control']


@pytest.mark.parametrize(('status_item', 'entregue', 'status_venda', 'mensagem'), [
    ('CANCELADO', 'NAO', 'PAGA', 'Produto cancelado'),
    ('ATIVO', 'NAO', 'CANCELADA', 'Produto cancelado'),
])
def test_produto_encerrado_exibe_situacao(status_item, entregue, status_venda, mensagem):
    with patch('app.routers.produto_publico._imagem_situacao_produto', return_value=b'aviso') as imagem, \
         patch('app.routers.produto_publico.gerar_qr_png') as gerar:
        resposta = baixar_qr_produto(TOKEN, consultar(status_item, entregue, status_venda))
    imagem.assert_called_once_with(mensagem)
    gerar.assert_not_called()
    assert resposta.body == b'aviso'
    assert resposta.media_type == 'image/png'


def test_imagem_de_situacao_e_png_legivel():
    imagem = Image.open(BytesIO(_imagem_situacao_produto('Produto retirado', data_retirada='07/12/2026 às 16:53', entregue_por='Barman')))
    assert imagem.format == 'PNG'
    assert imagem.size[0] == 520
    assert imagem.size[1] >= 180
    assert imagem.getbbox() is not None


def test_retirada_mostra_data_e_responsavel():
    with patch('app.routers.produto_publico._imagem_situacao_produto', return_value=b'aviso') as imagem:
        baixar_qr_produto(TOKEN, consultar(entregue='SIM', data=datetime(2026, 12, 7, 16, 53), nome=' Ana '))
    imagem.assert_called_once_with('Produto retirado', data_retirada='07/12/2026 às 16:53', entregue_por='Ana')


def test_retirada_sem_dados_nao_inventa_informacoes():
    with patch('app.routers.produto_publico._imagem_situacao_produto', return_value=b'aviso') as imagem:
        baixar_qr_produto(TOKEN, consultar(entregue='SIM'))
    imagem.assert_called_once_with('Produto retirado', data_retirada='Não informado', entregue_por='Não informado')


def test_nome_longo_nao_corta_imagem():
    imagem = Image.open(BytesIO(_imagem_situacao_produto('Produto retirado', data_retirada='07/12/2026 às 16:53', entregue_por='A' * 100)))
    assert imagem.height > 200


def test_produto_nao_pago_nao_expoe_qr():
    with pytest.raises(HTTPException) as erro:
        baixar_qr_produto(TOKEN, consultar(status_venda='PENDENTE'))
    assert erro.value.status_code == 404


def test_token_inexistente_ou_curto_nao_expoe_imagem():
    db = consultar()
    db.query.return_value.join.return_value.filter.return_value.first.return_value = None
    for token in (TOKEN, 'curto'):
        with pytest.raises(HTTPException) as erro:
            baixar_qr_produto(token, db)
        assert erro.value.status_code == 404
