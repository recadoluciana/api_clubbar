from datetime import datetime
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable

from main import app as _app  # Registra todos os modelos para o SQLAlchemy.
from app.models.cliente import Cliente
from app.models.evento import Evento
from app.models.eventolote import EventoLote
from app.models.eventoloteglobal import EventoLoteGlobal
from app.models.itvenda import ItVenda
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.usuario import Usuario
from app.models.venda import Venda
from app.routers import entregas


@compiles(BigInteger, 'sqlite')
def _integer(_element, _compiler, **_kwargs):
    return 'INTEGER'


@pytest.mark.parametrize('criada_em', [datetime(2026, 9, 17), datetime(2026, 10, 17), datetime(2026, 11, 6)])
@pytest.mark.parametrize('situacao,usado', [('ATIVO', 'NAO'), ('ATIVO', 'SIM'), ('CANCELADO', 'NAO')])
def test_consulta_qr_historico_sem_alterar_ingresso(criada_em, situacao, usado):
    # Token fictício no formato de 32 caracteres observado no banco.
    token = '0123456789abcdef0123456789abcdef'
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conn:
        for model in (Cliente, Loja, Usuario, Venda, ItVenda, Produto, Evento, EventoLote, EventoLoteGlobal):
            conn.execute(CreateTable(model.__table__, include_foreign_key_constraints=[]))
    db = sessionmaker(bind=engine)()
    try:
        db.add_all([
            Cliente(cliente_id=1, nmcliente='Cliente teste', emailcliente='teste@example.com', senhahashcli='x'),
            Loja(loja_id=1, organizacao_id=1, nmloja='Loja teste', cpfcnpjloja='12345678901'),
            Usuario(usuario_id=1, organizacao_id=1, loja_id=1, nmusuario='Ticketman', emailuser='teste@example.com', senhahashuser='x', dscargo='TICKETMAN'),
            Venda(venda_id=1, organizacao_id=1, loja_id=1, cliente_id=1, tipovenda='INGRESSO', sitvenda='PAGA', dtcriacao=criada_em),
            ItVenda(itvenda_id=1, venda_id=1, tipoitem='INGRESSO', qtitvenda=1, vrunititvenda=0, qrtokenitvenda=token, sititvenda=situacao, identregaitvenda=usado, dtcriacao=criada_em),
        ])
        db.commit()
        with patch.object(entregas, '_pedido_entrega_por_token', return_value=None):
            if situacao == 'CANCELADO':
                with pytest.raises(HTTPException) as erro:
                    entregas.buscar_item_por_token(token, 1, {'sub': '1'}, db)
                assert erro.value.status_code == 409
            else:
                resultado = entregas.buscar_item_por_token(token, 1, {'sub': '1'}, db)
                assert resultado['idtipoproduto'] == 'I'
                assert resultado['itvenda_id'] == 1
                assert resultado['disponivel'] is (usado == 'NAO')
        db.expire_all()
        item = db.get(ItVenda, 1)
        assert item.qrtokenitvenda == token
        assert item.identregaitvenda == usado
        assert item.sititvenda == situacao
    finally:
        db.close()
        engine.dispose()
