"""Gera uma narração reutilizável para eventos futuros publicados."""

import asyncio
import logging
import threading
import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, or_
from app.core.config import OPENAI_API_KEY
from app.database import SessionLocal
from app.models.evento import Evento
from app.models.loja import Loja
from app.services.narracao_evento import gerar_audio_narracao, hash_narracao, texto_narracao_evento
from app.services.storage_service import salvar_bytes

logger = logging.getLogger(__name__)
_parar = threading.Event()
_thread = None


def _reservar():
    agora = datetime.now()
    with SessionLocal() as db:
        candidatos = (db.query(Evento, Loja.nmloja).join(Loja, Loja.loja_id == Evento.loja_id)
                      .filter(Evento.statusevento == 'ATIVO', or_(
                          Evento.dtfimevento > agora,
                          and_(Evento.dtfimevento.is_(None), Evento.dtinicioevento >= agora - timedelta(hours=6)),
                      ))
                      .order_by(Evento.dtinicioevento).all())
        for evento, nome_loja in candidatos:
            texto = texto_narracao_evento(evento, nome_loja)
            if evento.urlnarracaoevento and evento.hashnarracaoevento == hash_narracao(texto):
                continue
            if evento.dttentativanarracao and evento.dttentativanarracao > agora - timedelta(minutes=15):
                continue
            evento_id = evento.evento_id
            db.rollback()
            evento = db.query(Evento).filter_by(evento_id=evento_id).with_for_update().first()
            if not evento or evento.statusevento != 'ATIVO':
                db.rollback()
                continue
            loja = db.get(Loja, evento.loja_id)
            texto = texto_narracao_evento(evento, loja.nmloja if loja else None)
            if (evento.urlnarracaoevento and evento.hashnarracaoevento == hash_narracao(texto)) or (
                evento.dttentativanarracao and evento.dttentativanarracao > agora - timedelta(minutes=15)
            ):
                db.rollback()
                continue
            evento.dttentativanarracao = agora
            db.commit()
            return evento_id, texto
    return None


def _processar_uma():
    tarefa = _reservar()
    if tarefa is None:
        return False
    evento_id, texto = tarefa
    try:
        audio = asyncio.run(gerar_audio_narracao(texto))
        digest = hash_narracao(texto)
        url = salvar_bytes(f'eventos/narracoes/{evento_id}/{uuid.uuid4().hex}.wav', audio, 'audio/wav')
        with SessionLocal() as db:
            evento = db.query(Evento).filter_by(evento_id=evento_id).with_for_update().first()
            if evento:
                loja = db.get(Loja, evento.loja_id)
                if (hash_narracao(texto_narracao_evento(evento, loja.nmloja if loja else None)) == digest
                    and not (evento.urlnarracaoevento and evento.hashnarracaoevento == digest)):
                    evento.urlnarracaoevento = url
                    evento.hashnarracaoevento = digest
                db.commit()
    except Exception:
        logger.exception('Falha ao gerar a narração do evento %s', evento_id)
    return True


def _executar():
    while not _parar.wait(10):
        try:
            if not _processar_uma():
                _parar.wait(60)
        except Exception:
            logger.exception('Falha no processamento de narrações')
            _parar.wait(60)


def iniciar():
    global _thread
    if not OPENAI_API_KEY or (_thread and _thread.is_alive()):
        return
    _parar.clear()
    _thread = threading.Thread(target=_executar, daemon=True, name='narracoes-eventos')
    _thread.start()


def encerrar():
    _parar.set()
