from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.security import get_usuario_logado
from app.database import get_db
from app.routers.carrinho import router as carrinho
from app.routers.cashback import router as cashback
from app.routers.compras import router as compras


def test_rotas_negam_outro_cliente_antes_de_consultar_dados():
    app = FastAPI()
    for router in (carrinho, cashback, compras):
        app.include_router(router)
    db = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_usuario_logado] = lambda: {'role': 'cliente', 'sub': '2'}
    with TestClient(app) as client:
        for url in ('/carrinho/qt?cliente_id=3&loja_id=1',
                    '/carrinho/qtde_itens_geral?cliente_id=3',
                    '/carrinho/itens?cliente_id=3&organizacao_id=1&loja_id=1',
                    '/carrinho/lojas?cliente_id=3',
                    '/cashback/carteira?cliente_id=3',
                    '/cashback/resumo?cliente_id=3&loja_id=1',
                    '/cashback/disponivel?cliente_id=3&loja_id=1&total_compra=10',
                    '/compras?cliente_id=3'):
            assert client.get(url).status_code == 403
    db.query.assert_not_called()
