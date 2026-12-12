from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra os modelos.
from app.models.cardapio import Cardapio, CardapioItem, CardapioVersao
from app.models.evento import Evento
from app.models.itvenda import ItVenda
from app.models.venda import Venda
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.routers import entregas
from app.services.validade_evento_produto import evento_do_item, validar_itens_evento_para_compra
from app.services.venda_service import adicionar_itens_produto_venda


@compiles(BigInteger, 'sqlite')
def _sqlite_bigint(_tipo, _compiler, **_kwargs):
    return 'INTEGER'


def test_ficha_de_evento_desaparece_no_horario_exato_e_qr_bloqueia(monkeypatch):
    engine = create_engine('sqlite://')
    ItVenda.__table__.create(engine)
    fim = datetime(2026, 12, 13, 23)
    with Session(engine) as db:
        db.add_all([
            ItVenda(venda_id=1, tipoitem='PRODUTO', produto_id=1, vrunititvenda=10,
                    qrtokenitvenda='evento', dtexpiraevento=fim),
            ItVenda(venda_id=1, tipoitem='PRODUTO', produto_id=1, vrunititvenda=10,
                    qrtokenitvenda='normal'),
        ])
        db.commit()
        monkeypatch.setattr(entregas, '_hoje_brasil', lambda: fim.date())
        monkeypatch.setattr(entregas, '_agora_brasil', lambda: fim - timedelta(seconds=1))
        assert db.query(ItVenda).filter(*entregas._produto_pendente_e_valido()).count() == 2
        monkeypatch.setattr(entregas, '_agora_brasil', lambda: fim)
        assert [i.qrtokenitvenda for i in db.query(ItVenda).filter(*entregas._produto_pendente_e_valido())] == ['normal']
        with pytest.raises(HTTPException, match='expirou'):
            entregas._validar_horario_consumo(SimpleNamespace(dtexpiraevento=fim), fim)
        entregas._validar_horario_consumo(SimpleNamespace(dtexpiraevento=fim), fim - timedelta(seconds=1))
    engine.dispose()


def test_identifica_validade_da_ficha_a_partir_do_cardapio_do_evento():
    engine = create_engine('sqlite://')
    for model in (Evento, Cardapio, CardapioVersao, CardapioItem, Venda, ItVenda, BeneficioProdutoCampanha):
        model.__table__.create(engine)
    fim = datetime(2026, 12, 13, 23)
    with Session(engine) as db:
        db.add_all([
            Evento(evento_id=1, organizacao_id=1, loja_id=1, agendamensal_id=1, eventomodelo_id=1,
                   nmtituloevento='Evento', dtinicioevento=fim - timedelta(hours=10), dtfimevento=fim),
            Cardapio(cardapio_id=2, organizacao_id=1, nmcardapio='Evento', evento_id=1),
            CardapioVersao(cardapioversao_id=3, cardapio_id=2, nrversao=1),
            CardapioItem(cardapioitem_id=4, cardapioversao_id=3, cardapioversaocategoria_id=5,
                         produto_id=6, vrpreco=10),
        ])
        db.commit()
        assert evento_do_item(db, 4) == (1, fim)
        assert evento_do_item(db, None) == (None, None)
        evento = db.get(Evento, 1)
        evento.dtfimevento = datetime(2000, 1, 1)
        db.flush()
        with pytest.raises(HTTPException, match='O evento terminou'):
            validar_itens_evento_para_compra(db, [{'cardapioitem_id': 4}])
        evento.dtfimevento = fim
        db.flush()
        db.add(Venda(venda_id=7, cliente_id=8, loja_id=1, organizacao_id=1, tipovenda='PRODUTO', sitvenda='PENDENTE'))
        db.flush()
        adicionar_itens_produto_venda(db, venda_id=7, itens=[{'produto_id': 6, 'cardapioitem_id': 4, 'vrunitario': 10, 'qt': 1}])
        db.flush()
        ficha = db.query(ItVenda).filter_by(venda_id=7).one()
        assert (ficha.evento_produto_id, ficha.dtexpiraevento) == (1, fim)
    engine.dispose()
