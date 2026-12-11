from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.routers.cardapios import _quantidades_por_status


def test_contagens_distinguem_rascunho_publicacao_e_cancelamento():
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE cardapioversao (cardapioversao_id INTEGER PRIMARY KEY, cardapio_id INTEGER, nrversao INTEGER, statusversao TEXT, dtiniciovigencia DATETIME, dtfimvigencia DATETIME)'))
        conn.execute(text('CREATE TABLE cardapioitem (cardapioitem_id INTEGER PRIMARY KEY, cardapioversao_id INTEGER, produto_id INTEGER, sititem TEXT)'))
        conn.execute(text('CREATE TABLE produto (produto_id INTEGER PRIMARY KEY, sitproduto TEXT)'))
        conn.execute(text("INSERT INTO produto VALUES (1,'ATIVO'),(2,'ATIVO'),(3,'INATIVO')"))
        conn.execute(text("INSERT INTO cardapioversao VALUES (1,7,9,'RASCUNHO',NULL,NULL),(2,7,10,'CANCELADA',NULL,NULL),(3,7,8,'PUBLICADA',NULL,NULL)"))
        conn.execute(text("INSERT INTO cardapioitem VALUES (1,1,1,'ATIVO'),(2,1,2,'ATIVO'),(3,1,3,'INATIVO'),(4,3,1,'ATIVO'),(5,3,2,'INATIVO'),(6,3,3,'ATIVO'),(7,2,2,'ATIVO')"))
    with Session(engine) as db:
        assert _quantidades_por_status(db, 7) == {
            'quantidade_produtos_publicados': 1,
            'quantidade_produtos_rascunho': 3,
        }
        db.execute(text("UPDATE cardapioversao SET statusversao='CANCELADA' WHERE cardapioversao_id=3"))
        assert _quantidades_por_status(db, 7)['quantidade_produtos_publicados'] == 0
        db.execute(text("UPDATE cardapioversao SET statusversao='PROGRAMADA', dtiniciovigencia=:inicio WHERE cardapioversao_id=3"), {'inicio': datetime(2027, 1, 1)})
        with patch('app.routers.cardapios._agora_brasilia', return_value=datetime(2026, 12, 11)):
            assert _quantidades_por_status(db, 7)['quantidade_produtos_publicados'] == 0
        with patch('app.routers.cardapios._agora_brasilia', return_value=datetime(2027, 1, 1) + timedelta(days=1)):
            assert _quantidades_por_status(db, 7)['quantidade_produtos_publicados'] == 1
    engine.dispose()
