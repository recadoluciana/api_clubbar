from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import notificacao_produtos_service as service


def test_email_reune_foto_descricao_validade_e_qr_da_venda():
    item = SimpleNamespace(qrtokenitvenda='token', qtitvenda=1, dtexpiraitvenda=date(2026, 12, 31))
    cliente = SimpleNamespace(emailcliente=' cliente@example.com ', nmcliente='Ana')
    loja = SimpleNamespace(nmloja='Copo a Copo')
    produto = SimpleNamespace(nmproduto='Chá', dsproduto='Gelado', urlfotoproduto='/uploads/produtos/cha.png')
    db = MagicMock()
    db.query.return_value.join.return_value.join.return_value.join.return_value.outerjoin.return_value.filter.return_value.order_by.return_value.all.return_value = [(item, cliente, loja, produto)]
    with patch.object(service, 'url_api_publica', return_value='https://api.example.com'), patch.object(service, 'enviar_produtos_confirmados') as enviar:
        assert service.enviar_produtos_confirmados_da_venda(db, 42)
    dados = enviar.call_args.kwargs
    assert dados['destinatario'] == 'cliente@example.com'
    assert dados['produtos'][0] == {
        'produto': 'Chá', 'loja': 'Copo a Copo',
        'qr_url': 'https://api.example.com/publico/produtos/token/qr.png',
        'dados_qr': 'CLUBBAR-PRODUTO:token',
        'foto_url': 'https://api.example.com/uploads/produtos/cha.png',
        'descricao': 'Gelado', 'quantidade': '1', 'validade': '31/12/2026',
    }


def test_falha_de_email_nao_invalida_resgate_confirmado():
    with patch.object(service, 'enviar_produtos_confirmados_da_venda', side_effect=RuntimeError('indisponível')):
        service.enviar_confirmacao_produtos_sem_bloquear(MagicMock(), 42)


def test_foto_ausente_ou_esquema_invalido():
    assert service._url_foto_produto('https://api.example.com', None) == ''
    assert service._url_foto_produto('https://api.example.com', 'javascript:alert(1)') == ''
    assert service._url_foto_produto('https://api.example.com', 'https://img.example.com/produto.png') == 'https://img.example.com/produto.png'
