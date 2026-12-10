from datetime import datetime

from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra os modelos e relacionamentos.
from app.models.cidade import Cidade
from app.models.evento import Evento
from app.models.eventolote import EventoLote
from app.models.eventoloteglobal import EventoLoteGlobal
from app.models.eventolotepreco import EventoLotePreco
from app.models.eventosetor import EventoSetor
from app.models.loja import Loja
from app.models.organizacao import Organizacao
from app.routers import eventos


@compiles(BigInteger, 'sqlite')
def bigint_sqlite(_type, _compiler, **_kwargs):
    return 'INTEGER'


def test_lista_inclui_ingresso_gratuito_e_respeita_limite_da_modalidade(monkeypatch):
    engine = create_engine('sqlite://')
    for modelo in (Cidade, Organizacao, Loja, Evento, EventoSetor, EventoLoteGlobal, EventoLote, EventoLotePreco):
        modelo.__table__.create(engine)
    with Session(engine) as db:
        db.add(Cidade(cidade_id=1, pais_id=1, estado_id=1, nmcidade='São Paulo'))
        db.add(Organizacao(organizacao_id=1, nmorganizacao='Casa', emailorganizacao='casa@example.com', telorganizacao='1', sitorganizacao='ATIVA'))
        db.add(Loja(loja_id=1, organizacao_id=1, cidade_id=1, nmloja='Casa', cpfcnpjloja='1'))
        for evento_id, tipo, valor in [(1, 'INTEIRA', 0), (2, 'INTEIRA', 0), (3, 'INTEIRA', 10), (4, 'CORTESIA', 3)]:
            db.add(Evento(evento_id=evento_id, organizacao_id=1, loja_id=1, agendamensal_id=1,
                          eventomodelo_id=1, nmtituloevento=f'Evento {evento_id}',
                          dtinicioevento=datetime(2099, 1, 1), statusevento='ATIVO'))
            db.add(EventoSetor(eventosetor_id=evento_id, organizacao_id=1, loja_id=1,
                               evento_id=evento_id, nmsetor='Único', qtcapacidade=100, sitsetor='ATIVO'))
            db.add(EventoLoteGlobal(loteglobal_id=evento_id, organizacao_id=1, loja_id=1,
                                    evento_id=evento_id, nrlote=1, nmlote='Lote', situacao='ATIVO'))
            db.add(EventoLote(lote_id=evento_id, loteglobal_id=evento_id, eventosetor_id=evento_id,
                              qtlimite=100, situacao='ATIVO'))
            db.add(EventoLotePreco(lotepreco_id=evento_id, lote_id=evento_id, modalidade_id=1,
                                   nmpreco='Ingresso', tipopreco=tipo, vrpreco=valor, situacao='ATIVO'))
        db.commit()
        monkeypatch.setattr(eventos, 'lote_global_ativo', lambda db, evento_id, agora: db.get(EventoLoteGlobal, evento_id))
        monkeypatch.setattr(eventos, 'quantidade_disponivel_configuracao', lambda db, lote: 100)
        monkeypatch.setattr(eventos, 'quantidade_disponivel_modalidade', lambda db, preco: 0 if preco.lotepreco_id == 2 else None)
        monkeypatch.setattr(eventos, 'atracoes_resumo_por_evento', lambda db, ids: {})
        monkeypatch.setattr(eventos, 'evento_to_out_br', lambda db, evento, *args, **kwargs: evento.evento_id)
        assert eventos.listar_eventos_com_cortesias_disponiveis(db=db) == [1, 4]
    engine.dispose()
