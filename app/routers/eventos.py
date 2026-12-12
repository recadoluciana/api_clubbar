from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import os
import uuid
import shutil
import traceback
import hashlib
import io
from html import escape
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import HTMLResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.core.security import get_usuario_logado
from app.services.storage_service import salvar_arquivo, salvar_bytes, obter_arquivo
from app.core.permissoes_loja import validar_mutacao_loja
from app.models.loja import Loja
from app.services.agenda_service import obter_ou_criar_agenda
from app.models.evento import Evento
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.eventolote import EventoLote
from app.models.eventoloteglobal import EventoLoteGlobal
from app.models.eventolotepreco import EventoLotePreco
from app.models.eventosetor import EventoSetor
from app.models.eventoatracao import EventoAtracao
from app.models.atracao import Atracao
from app.models.organizacao import Organizacao
from app.models.eventomodelo import EventoModelo
from app.models.leadestabelecimento import LeadEstabelecimento
from app.models.lojapoliticaingresso import LojaPoliticaIngresso
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.cliente import Cliente
from app.models.usuario import Usuario
from app.schemas.evento import EventoOutBR
from app.core.config import APP_ENV, UPLOAD_EVENTOS, PUBLIC_API_BASE_URL
from app.services.evento_imagem_service import imagem_evento
from app.services.reserva_ingresso_service import (
    lote_global_ativo,
    quantidade_disponivel_configuracao,
    quantidade_disponivel_modalidade,
)
from app.services.evento_edicao_service import validar_evento_editavel
from app.services.narracao_evento import texto_narracao_evento, gerar_audio_narracao, url_narracao_atual, hash_narracao

router = APIRouter(prefix="/eventos", tags=["eventos"])

STATUS_EVENTO_VALIDOS = {"RASCUNHO", "ATIVO", "INATIVO", "ENCERRADO", "CANCELADO"}


class CapacidadeEventoIn(BaseModel):
    qtcapacidadeevento: int = Field(gt=0)
    qtreservainterna: int = Field(default=0, ge=0)


class PublicarEventosIn(BaseModel):
    evento_ids: list[int] = Field(min_length=1)


def _resumo_capacidade_evento(db: Session, evento: Evento) -> dict:
    capacidade_setores = int(
        db.query(func.coalesce(func.sum(EventoSetor.qtcapacidade), 0))
        .filter(
            EventoSetor.evento_id == evento.evento_id,
            EventoSetor.sitsetor == "ATIVO",
        )
        .scalar()
        or 0
    )
    capacidade_evento = (
        int(evento.qtcapacidadeevento)
        if evento.qtcapacidadeevento is not None
        else None
    )
    return {
        "evento_id": evento.evento_id,
        "qtcapacidadeevento": capacidade_evento,
        "qtcapacidade_setores": capacidade_setores,
        "qtreservainterna": int(evento.qtreservainterna or 0),
        # Campo legado mantido para clientes antigos. A diferença agora é uma
        # reserva interna declarada, portanto não existe capacidade sem uso.
        "qtcapacidade_nao_distribuida": 0 if capacidade_evento is not None else None,
    }


def _evento_gerenciavel(db: Session, evento_id: int, usuario) -> Evento:
    evento = db.query(Evento).filter(Evento.evento_id == evento_id).first()
    if not evento:
        raise HTTPException(404, "Evento não encontrado.")
    validar_mutacao_loja(usuario, evento.organizacao_id, evento.loja_id)
    return evento


def _validar_audio_evento(nome: str, dados: bytes) -> tuple[str, str]:
    extensao = os.path.splitext(nome)[1].lower()
    valido = {
        '.mp3': ('audio/mpeg', dados.startswith(b'ID3') or (len(dados) > 1 and dados[0] == 0xff and dados[1] & 0xe0 == 0xe0)),
        '.m4a': ('audio/mp4', len(dados) >= 12 and dados[4:8] == b'ftyp'),
        '.wav': ('audio/wav', len(dados) >= 12 and dados[:4] == b'RIFF' and dados[8:12] == b'WAVE'),
    }
    if not dados or extensao not in valido or not valido[extensao][1]:
        raise HTTPException(422, 'Envie um arquivo de áudio MP3, M4A ou WAV válido.')
    return extensao, valido[extensao][0]


@router.put('/{evento_id}/audio')
async def atualizar_audio_evento(
    evento_id: int, arquivo: UploadFile = File(...),
    usuario=Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    evento = _evento_gerenciavel(db, evento_id, usuario)
    limite = 12 * 1024 * 1024
    dados = await arquivo.read(limite + 1)
    if len(dados) > limite:
        raise HTTPException(413, 'O áudio deve ter no máximo 12 MB.')
    extensao, tipo = _validar_audio_evento(arquivo.filename or '', dados)
    evento.urlaudioevento = salvar_bytes(f'eventos/audio/{uuid.uuid4().hex}{extensao}', dados, tipo)
    db.commit()
    return {'urlaudioevento': evento.urlaudioevento}


@router.delete('/{evento_id}/audio')
def remover_audio_evento(evento_id: int, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    evento = _evento_gerenciavel(db, evento_id, usuario)
    evento.urlaudioevento = None
    db.commit()
    return {'urlaudioevento': None}


@router.post('/{evento_id}/narracao/previa')
async def previa_narracao_evento(
    evento_id: int, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    evento = _evento_gerenciavel(db, evento_id, usuario)
    loja = db.query(Loja).filter(Loja.loja_id == evento.loja_id).first()
    texto = texto_narracao_evento(evento, loja.nmloja if loja else None)
    url_existente = url_narracao_atual(evento, loja.nmloja if loja else None)
    if url_existente and url_existente.startswith('/uploads/'):
        arquivo = obter_arquivo(url_existente.removeprefix('/uploads/'))
        if arquivo:
            return Response(content=arquivo[0], media_type='audio/wav', headers={'Cache-Control': 'no-store'})
    try:
        audio = await gerar_audio_narracao(texto)
    except Exception:
        raise HTTPException(503, 'Não foi possível gerar a prévia da narração.')
    digest = hash_narracao(texto)
    url = salvar_bytes(f'eventos/narracoes/{evento_id}/{uuid.uuid4().hex}.wav', audio, 'audio/wav')
    db.rollback()
    evento = db.query(Evento).filter_by(evento_id=evento_id).with_for_update().first()
    if not evento:
        raise HTTPException(404, 'Evento não encontrado.')
    validar_mutacao_loja(usuario, evento.organizacao_id, evento.loja_id)
    loja = db.get(Loja, evento.loja_id)
    nome_loja = loja.nmloja if loja else None
    if hash_narracao(texto_narracao_evento(evento, nome_loja)) != digest:
        db.rollback()
        raise HTTPException(409, 'Os dados do evento foram alterados. Gere a prévia novamente.')
    atual = url_narracao_atual(evento, nome_loja)
    if atual and atual.startswith('/uploads/'):
        arquivo = obter_arquivo(atual.removeprefix('/uploads/'))
        if arquivo:
            db.rollback()
            return Response(content=arquivo[0], media_type='audio/wav', headers={'Cache-Control': 'no-store'})
    evento.urlnarracaoevento = url
    evento.hashnarracaoevento = digest
    db.commit()
    return Response(content=audio, media_type='audio/wav', headers={'Cache-Control': 'no-store'})


def _eventos_gerenciaveis(
    db: Session,
    evento_ids: list[int],
    usuario: dict,
) -> list[Evento]:
    ids = list(dict.fromkeys(evento_ids))
    eventos = db.query(Evento).filter(Evento.evento_id.in_(ids)).all()
    encontrados = {evento.evento_id for evento in eventos}
    ausentes = [evento_id for evento_id in ids if evento_id not in encontrados]
    if ausentes:
        raise HTTPException(404, "Um ou mais eventos não foram encontrados.")

    for evento in eventos:
        validar_mutacao_loja(usuario, evento.organizacao_id, evento.loja_id)
    return eventos


def _publicar_eventos(db: Session, eventos: list[Evento]) -> int:
    for evento in eventos:
        validar_evento_editavel(evento)
    bloqueados = [
        evento.nmtituloevento
        for evento in eventos
        if evento.statusevento in {"CANCELADO", "ENCERRADO"}
    ]
    if bloqueados:
        raise HTTPException(
            422,
            "Não é possível publicar evento cancelado ou encerrado.",
        )

    sem_lote = []
    for evento in eventos:
        lote_configurado = (
            db.query(EventoLote.lote_id)
            .join(
                EventoLoteGlobal,
                EventoLoteGlobal.loteglobal_id == EventoLote.loteglobal_id,
            )
            .join(
                EventoSetor,
                EventoSetor.eventosetor_id == EventoLote.eventosetor_id,
            )
            .join(
                EventoLotePreco,
                EventoLotePreco.lote_id == EventoLote.lote_id,
            )
            .filter(
                EventoLoteGlobal.evento_id == evento.evento_id,
                EventoLoteGlobal.situacao == "ATIVO",
                EventoLote.situacao == "ATIVO",
                EventoSetor.sitsetor == "ATIVO",
                EventoLote.qtlimite > 0,
                EventoLotePreco.situacao == "ATIVO",
            )
            .first()
        )
        if lote_configurado is None:
            sem_lote.append(evento.nmtituloevento)

    if sem_lote:
        if len(sem_lote) == 1:
            detalhe = f"o evento '{sem_lote[0]}'"
        else:
            detalhe = "os eventos " + ", ".join(
                f"'{nome}'" for nome in sem_lote
            )
        raise HTTPException(
            422,
            f"Cadastre ao menos um lote global ativo e configurado para venda antes de publicar {detalhe}.",
        )

    publicados = 0
    for evento in eventos:
        if evento.statusevento != "ATIVO":
            evento.statusevento = "ATIVO"
            publicados += 1
    return publicados


def deslocar_programacao_atracoes(programacoes, deslocamento: timedelta) -> None:
    """Desloca a grade sem alterar a duração planejada de cada atração."""
    for programacao in programacoes:
        duracao_minutos = int(programacao.nrminutoduracao or 0)
        if duracao_minutos <= 0:
            duracao_minutos = max(
                1,
                int(
                    (programacao.dtfimatracao - programacao.dtinicioatracao)
                    .total_seconds()
                    // 60
                ),
            )
            programacao.nrminutoduracao = duracao_minutos
        programacao.dtinicioatracao += deslocamento
        programacao.dtfimatracao = programacao.dtinicioatracao + timedelta(
            minutes=duracao_minutos
        )


def normalizar_status_evento(valor: str) -> str:
    status = valor.strip().upper()
    if status not in STATUS_EVENTO_VALIDOS:
        raise HTTPException(status_code=422, detail="Status do evento inválido.")
    return status


def salvar_banner_evento(arquivo: UploadFile | None) -> str | None:
    if not arquivo or not arquivo.filename:
        return None

    extensao = os.path.splitext(arquivo.filename)[1].lower()
    nome_arquivo = f"{uuid.uuid4().hex}{extensao}"
    return salvar_arquivo(
        f"eventos/{nome_arquivo}", arquivo.file, arquivo.content_type
    )


def evento_to_out_br(
    db: Session,
    ev: Evento,
    nmloja: str | None = None,
    nmcidade: str | None = None,
    urllogoloja: str | None = None,
    total_vendas_loja: int = 0,
    atracoes: list[dict] | None = None,
):
    return {
        "evento_id": ev.evento_id,
        "organizacao_id": ev.organizacao_id,
        "loja_id": ev.loja_id,
        "nmtituloevento": ev.nmtituloevento,
        "dsdescevento": ev.dsdescevento,
        "dspoliticacancelamento": ev.dspoliticacancelamento,
        "dtinicioevento": ev.dtinicioevento,
        "dtfimevento": ev.dtfimevento,
        "qtcapacidadeevento": ev.qtcapacidadeevento,
        "nmlocalevento": ev.nmlocalevento,
        "dsendlocevento": ev.dsendlocevento,
        "urlbannerevento": imagem_evento(db, ev),
        "urlaudioevento": ev.urlaudioevento,
        "textonarracaoevento": texto_narracao_evento(ev, nmloja),
        "urlnarracaoevento": url_narracao_atual(ev, nmloja),
        "statusevento": ev.statusevento,
        "nmloja": nmloja,
        "nmcidade": nmcidade,
        "urllogoloja": urllogoloja,
        "total_vendas_loja": total_vendas_loja,
        "atracoes": atracoes or [],
    }


def atracoes_resumo_por_evento(
    db: Session, evento_ids: list[int]
) -> dict[int, list[dict]]:
    """Agrupa as atrações dos cards sem executar uma consulta por evento."""
    resultado = {evento_id: [] for evento_id in evento_ids}
    if not evento_ids:
        return resultado

    programacoes = (
        db.query(EventoAtracao, Atracao)
        .join(Atracao, Atracao.atracao_id == EventoAtracao.atracao_id)
        .options(joinedload(Atracao.estilos))
        .filter(EventoAtracao.evento_id.in_(evento_ids))
        .order_by(
            EventoAtracao.evento_id.asc(),
            EventoAtracao.dtinicioatracao.asc(),
            EventoAtracao.eventoatracao_id.asc(),
        )
        .all()
    )
    for programacao, atracao in programacoes:
        estilos = [
            estilo.nmestilomusical
            for estilo in atracao.estilos
            if estilo.nmestilomusical and estilo.sitestilomusical == "ATIVO"
        ]
        if not estilos and (atracao.dsestilomusical or "").strip():
            estilos = [
                estilo.strip()
                for estilo in atracao.dsestilomusical.split(",")
                if estilo.strip()
            ]
        resultado.setdefault(programacao.evento_id, []).append(
            {
                "atracao_id": atracao.atracao_id,
                "nmatracao": atracao.nmatracao,
                "urlbanneratracao": atracao.urlbanneratracao,
                "estilos": estilos,
            }
        )
    return resultado


@router.get("/{evento_id}/capacidade")
def obter_capacidade_evento(
    evento_id: int,
    payload=Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    return _resumo_capacidade_evento(db, _evento_gerenciavel(db, evento_id, payload))


@router.put("/{evento_id}/capacidade")
def atualizar_capacidade_evento(
    evento_id: int,
    dados: CapacidadeEventoIn,
    payload=Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    evento = _evento_gerenciavel(db, evento_id, payload)
    validar_evento_editavel(evento)
    capacidade_setores = int(
        db.query(func.coalesce(func.sum(EventoSetor.qtcapacidade), 0))
        .filter(
            EventoSetor.evento_id == evento.evento_id,
            EventoSetor.sitsetor == "ATIVO",
        )
        .scalar()
        or 0
    )
    if dados.qtcapacidadeevento != capacidade_setores + dados.qtreservainterna:
        raise HTTPException(
            422,
            "A capacidade total deve ser igual à soma dos setores ativos "
            f"({capacidade_setores} pessoas) e das reservas internas "
            f"({dados.qtreservainterna} pessoas).",
        )
    evento.qtcapacidadeevento = dados.qtcapacidadeevento
    evento.qtreservainterna = dados.qtreservainterna
    db.commit()
    db.refresh(evento)
    return _resumo_capacidade_evento(db, evento)


def agora_br() -> datetime:
    return datetime.now(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None)


def filtro_evento_atual_ou_proximo(agora: datetime):
    """Mantém eventos disponíveis até o horário de término configurado."""
    return or_(
        Evento.dtfimevento > agora,
        and_(
            Evento.dtfimevento.is_(None),
            Evento.dtinicioevento >= agora - timedelta(hours=6),
        ),
    )


def _ticketman_logado(db: Session, payload: dict) -> Usuario:
    try:
        usuario_id = int(payload.get("sub") or 0)
    except (TypeError, ValueError):
        usuario_id = 0
    usuario = db.query(Usuario).filter(Usuario.usuario_id == usuario_id).first()
    if usuario is None:
        raise HTTPException(404, "Usuário não encontrado.")
    if (usuario.dscargo or "").upper() != "TICKETMAN":
        raise HTTPException(403, "Acesso exclusivo do Ticketman.")
    if not usuario.loja_id:
        raise HTTPException(403, "O Ticketman não está vinculado a um estabelecimento.")
    return usuario


def _endereco_loja(loja: Loja) -> str:
    partes = [loja.endloja, loja.nrendeloja, loja.complementoloja, loja.dsbairroloja]
    return ", ".join(str(parte).strip() for parte in partes if str(parte or "").strip())


def _resumo_leitor_ingressos(db: Session, evento: Evento, loja: Loja) -> dict:
    filtros = [
        EventoLote.evento_id == evento.evento_id,
        ItVenda.tipoitem == "INGRESSO",
        ItVenda.sititvenda == "ATIVO",
        Venda.sitvenda == "PAGA",
    ]
    vendidos = int(
        db.query(func.coalesce(func.sum(ItVenda.qtitvenda), 0))
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(*filtros)
        .scalar()
        or 0
    )
    validados = int(
        db.query(func.coalesce(func.sum(ItVenda.qtitvenda), 0))
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(*filtros)
        .filter(ItVenda.identregaitvenda == "SIM")
        .scalar()
        or 0
    )
    local = (evento.nmlocalevento or "").strip() or loja.nmloja
    endereco = (evento.dsendlocevento or "").strip() or _endereco_loja(loja)
    return {
        "evento_id": evento.evento_id,
        "nmtituloevento": evento.nmtituloevento,
        "dtinicioevento": evento.dtinicioevento,
        "nmlocalevento": local,
        "dsendlocevento": endereco,
        "urlbannerevento": imagem_evento(db, evento),
        "vendidos": vendidos,
        "validados": validados,
        "faltam": max(0, vendidos - validados),
    }


@router.get("/leitor-ingressos/hoje")
def listar_eventos_do_dia_para_ticketman(
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    usuario = _ticketman_logado(db, payload)
    hoje = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    inicio = datetime.combine(hoje, time.min)
    fim = inicio + timedelta(days=1)
    agora = datetime.now(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None)
    eventos = (
        db.query(Evento, Loja)
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .filter(Evento.loja_id == usuario.loja_id)
        .filter(Evento.statusevento == "ATIVO")
        .filter(
            or_(
                and_(Evento.dtinicioevento >= inicio, Evento.dtinicioevento < fim),
                and_(Evento.dtfimevento > agora, Evento.dtfimevento < fim),
            )
        )
        .order_by(Evento.dtinicioevento.asc())
        .all()
    )
    return [_resumo_leitor_ingressos(db, evento, loja) for evento, loja in eventos]


@router.get("/leitor-ingressos/proximos")
def listar_proximos_eventos_para_ticketman(
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Eventos futuros e em andamento do estabelecimento do Ticketman."""
    usuario = _ticketman_logado(db, payload)
    agora = datetime.now(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None)
    fim_atracao = (
        db.query(func.max(EventoAtracao.dtfimatracao))
        .filter(EventoAtracao.evento_id == Evento.evento_id)
        .correlate(Evento)
        .scalar_subquery()
    )
    eventos = (
        db.query(Evento, Loja)
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .filter(Evento.loja_id == usuario.loja_id, Evento.statusevento == "ATIVO")
        .filter(or_(
            Evento.dtinicioevento >= agora,
            Evento.dtfimevento > agora,
            and_(Evento.dtfimevento.is_(None), fim_atracao.is_not(None), fim_atracao > agora),
            and_(Evento.dtfimevento.is_(None), fim_atracao.is_(None),
                 Evento.dtinicioevento >= agora - timedelta(hours=6)),
        ))
        .order_by(Evento.dtinicioevento.asc())
        .all()
    )
    return [_resumo_leitor_ingressos(db, evento, loja) for evento, loja in eventos]


@router.get("/{evento_id}/leitor-ingressos/resumo")
def resumo_evento_para_ticketman(
    evento_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    usuario = _ticketman_logado(db, payload)
    resultado = (
        db.query(Evento, Loja)
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .filter(Evento.evento_id == evento_id, Evento.loja_id == usuario.loja_id)
        .first()
    )
    if resultado is None:
        raise HTTPException(404, "Evento não encontrado no estabelecimento.")
    return _resumo_leitor_ingressos(db, *resultado)


@router.get("/{evento_id}/leitor-ingressos")
def listar_ingressos_para_ticketman(
    evento_id: int,
    situacao: str = "VENDIDOS",
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Lista os ingressos do evento para consulta operacional do Ticketman."""
    usuario = _ticketman_logado(db, payload)
    evento = (
        db.query(Evento)
        .filter(Evento.evento_id == evento_id, Evento.loja_id == usuario.loja_id)
        .first()
    )
    if evento is None:
        raise HTTPException(404, "Evento não encontrado no estabelecimento.")

    situacao = situacao.strip().upper()
    if situacao not in {"VENDIDOS", "VALIDADOS", "PENDENTES"}:
        raise HTTPException(422, "Situação de ingresso inválida.")

    filtros = [
        EventoLote.evento_id == evento.evento_id,
        ItVenda.tipoitem == "INGRESSO",
        ItVenda.sititvenda == "ATIVO",
        Venda.sitvenda == "PAGA",
    ]
    if situacao == "VALIDADOS":
        filtros.append(ItVenda.identregaitvenda == "SIM")
    elif situacao == "PENDENTES":
        filtros.append(
            or_(
                ItVenda.identregaitvenda.is_(None),
                ItVenda.identregaitvenda != "SIM",
            )
        )

    rows = (
        db.query(
            ItVenda.itvenda_id,
            ItVenda.qtitvenda,
            ItVenda.nmparticipante,
            ItVenda.cpfparticipante,
            ItVenda.identregaitvenda,
            ItVenda.dtentregaitvenda,
            Venda.dtcriacao.label("dtcompra"),
            Cliente.nmcliente,
            EventoLoteGlobal.nrlote,
            EventoLoteGlobal.nmlote,
            EventoSetor.nmsetor,
            EventoLotePreco.nmpreco,
            EventoLotePreco.tipopreco,
        )
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .join(EventoLoteGlobal, EventoLoteGlobal.loteglobal_id == EventoLote.loteglobal_id)
        .outerjoin(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .outerjoin(EventoSetor, EventoSetor.eventosetor_id == EventoLote.eventosetor_id)
        .outerjoin(EventoLotePreco, EventoLotePreco.lotepreco_id == ItVenda.lotepreco_id)
        .filter(*filtros)
        .order_by(ItVenda.identregaitvenda.desc(), Venda.dtcriacao.desc(), ItVenda.itvenda_id.desc())
        .all()
    )

    def _em_brasilia(valor: datetime | None) -> datetime | None:
        if valor is None:
            return None
        return valor.replace(tzinfo=ZoneInfo("America/Sao_Paulo")) if valor.tzinfo is None else valor.astimezone(ZoneInfo("America/Sao_Paulo"))

    return {
        "situacao": situacao,
        "evento": evento.nmtituloevento,
        "ingressos": [
            {
                "itvenda_id": int(row.itvenda_id),
                "quantidade": int(row.qtitvenda or 1),
                "participante": row.nmparticipante or "Não informado",
                "cpf_participante": row.cpfparticipante or "",
                "cliente": row.nmcliente or "Cliente não identificado",
                "lote": row.nmlote or f"Lote {row.nrlote or ''}".strip(),
                "setor": row.nmsetor or "Setor único",
                "modalidade": row.nmpreco or row.tipopreco or "Ingresso",
                "validado": row.identregaitvenda == "SIM",
                "data_compra": _em_brasilia(row.dtcompra),
                "data_validacao": _em_brasilia(row.dtentregaitvenda),
            }
            for row in rows
        ],
    }


@router.get("/lojas/{loja_id}/proximos", response_model=list[EventoOutBR])
def listar_eventos_proximos(
    loja_id: int,
    db: Session = Depends(get_db),
):
    hi = agora_br()

    eventos = (
        db.query(Evento, Loja.nmloja, Cidade.nmcidade)
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .join(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .join(Organizacao, Organizacao.organizacao_id == Evento.organizacao_id)
        .filter(Organizacao.sitorganizacao == "ATIVA")
        .filter(Evento.loja_id == loja_id)
        .filter(Evento.statusevento == "ATIVO")
        .filter(filtro_evento_atual_ou_proximo(hi))
        .order_by(Evento.dtinicioevento.asc())
        .all()
    )

    atracoes = atracoes_resumo_por_evento(
        db, [ev.evento_id for ev, _, _ in eventos]
    )
    return [
        evento_to_out_br(
            db, ev, nmloja, nmcidade, atracoes=atracoes.get(ev.evento_id)
        )
        for ev, nmloja, nmcidade in eventos
    ]


@router.get("/proximos", response_model=list[EventoOutBR])
def listar_eventos_proximos_global(
    cidade_id: int | None = None,
    db: Session = Depends(get_db),
):
    hi = agora_br()

    vendas_por_loja = (
        db.query(
            Venda.loja_id.label("loja_id"),
            func.count(Venda.venda_id).label("total_vendas"),
        )
        .filter(Venda.sitvenda == "PAGA")
        .group_by(Venda.loja_id)
        .subquery()
    )

    q = (
        db.query(
            Evento,
            Loja.nmloja,
            Cidade.nmcidade,
            Loja.urllogoloja,
            func.coalesce(vendas_por_loja.c.total_vendas, 0).label("total_vendas_loja"),
        )
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .join(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .outerjoin(vendas_por_loja, vendas_por_loja.c.loja_id == Loja.loja_id)
        .join(
            Organizacao,
            Organizacao.organizacao_id == Evento.organizacao_id,
        )
        .filter(Organizacao.sitorganizacao == "ATIVA")
        .filter(Evento.statusevento == "ATIVO")
        .filter(filtro_evento_atual_ou_proximo(hi))
    )

    if cidade_id:
        q = q.filter(Loja.cidade_id == cidade_id)

    eventos = (
        q.order_by(
            Evento.dtinicioevento.asc(),
            func.coalesce(vendas_por_loja.c.total_vendas, 0).desc(),
            Evento.evento_id.asc(),
        )
        .all()
    )

    atracoes = atracoes_resumo_por_evento(
        db, [ev.evento_id for ev, *_ in eventos]
    )
    return [
        evento_to_out_br(
            db,
            ev,
            nmloja,
            nmcidade,
            urllogoloja,
            total_vendas_loja,
            atracoes.get(ev.evento_id),
        )
        for ev, nmloja, nmcidade, urllogoloja, total_vendas_loja in eventos
    ]


def _cortesia_disponivel(db: Session, preco: EventoLotePreco) -> bool:
    if preco.situacao != "ATIVO" or not (
        (preco.tipopreco or "").strip().upper() == "CORTESIA"
        or (preco.vrpreco or 0) <= 0
    ):
        return False
    disponivel = quantidade_disponivel_modalidade(db, preco)
    return disponivel is None or disponivel > 0


@router.get("/cortesias-disponiveis", response_model=list[EventoOutBR])
def listar_eventos_com_cortesias_disponiveis(
    cidade_id: int | None = None,
    db: Session = Depends(get_db),
):
    """Lista eventos ativos cuja cortesia gratuita ainda pode ser retirada."""
    agora = agora_br()
    consulta = (
        db.query(
            Evento,
            Loja.nmloja,
            Cidade.nmcidade,
            Loja.urllogoloja,
        )
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .join(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .join(Organizacao, Organizacao.organizacao_id == Evento.organizacao_id)
        .join(EventoLoteGlobal, EventoLoteGlobal.evento_id == Evento.evento_id)
        .join(EventoLote, EventoLote.loteglobal_id == EventoLoteGlobal.loteglobal_id)
        .join(EventoLotePreco, EventoLotePreco.lote_id == EventoLote.lote_id)
        .filter(
            Organizacao.sitorganizacao == "ATIVA",
            Evento.statusevento == "ATIVO",
            filtro_evento_atual_ou_proximo(agora),
            EventoLoteGlobal.situacao == "ATIVO",
            EventoLote.situacao == "ATIVO",
            EventoLotePreco.situacao == "ATIVO",
            or_(
                func.upper(func.trim(EventoLotePreco.tipopreco)) == "CORTESIA",
                EventoLotePreco.vrpreco <= 0,
            ),
        )
    )
    if cidade_id:
        consulta = consulta.filter(Loja.cidade_id == cidade_id)

    candidatos = (
        consulta.distinct()
        .order_by(Evento.dtinicioevento.asc(), Evento.evento_id.asc())
        .all()
    )
    eventos = []
    for evento, nmloja, nmcidade, urllogoloja in candidatos:
        lote_atual = lote_global_ativo(db, evento.evento_id, agora)
        if lote_atual is None:
            continue

        possui_cortesia_disponivel = any(
            configuracao.situacao == "ATIVO"
            and configuracao.setor is not None
            and configuracao.setor.sitsetor == "ATIVO"
            and quantidade_disponivel_configuracao(db, configuracao) > 0
            and any(
                _cortesia_disponivel(db, preco)
                for preco in configuracao.precos
            )
            for configuracao in lote_atual.configuracoes_setor
        )
        if possui_cortesia_disponivel:
            eventos.append((evento, nmloja, nmcidade, urllogoloja))

    atracoes = atracoes_resumo_por_evento(
        db, [evento.evento_id for evento, *_ in eventos]
    )
    return [
        evento_to_out_br(
            db,
            evento,
            nmloja,
            nmcidade,
            urllogoloja,
            atracoes=atracoes.get(evento.evento_id),
        )
        for evento, nmloja, nmcidade, urllogoloja in eventos
    ]


@router.get("/loja/{loja_id}")
def listar_eventos_da_loja(
    loja_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    eventos = (
        db.query(Evento)
        .filter(Evento.loja_id == loja_id)
        .order_by(Evento.dtinicioevento.desc())
        .all()
    )

    base_url = str(request.base_url).rstrip("/")

    return [
        {
            "evento_id": evento.evento_id,
            "organizacao_id": evento.organizacao_id,
            "loja_id": evento.loja_id,
            "nmtituloevento": evento.nmtituloevento,
            "dsdescevento": evento.dsdescevento,
            "dspoliticacancelamento": evento.dspoliticacancelamento,
            "dtinicioevento": evento.dtinicioevento,
            "dtfimevento": evento.dtfimevento,
            "nmlocalevento": evento.nmlocalevento,
            "dsendlocevento": evento.dsendlocevento,
            "urlbannerevento": imagem_evento(db, evento),
            "statusevento": evento.statusevento,
        }
        for evento in eventos
    ]


@router.head("/compartilhar/{evento_id}", response_class=HTMLResponse)
@router.get("/compartilhar/{evento_id}", response_class=HTMLResponse)
def compartilhar_evento(evento_id: int, db: Session = Depends(get_db)):
    evento = db.query(Evento).filter(
        Evento.evento_id == evento_id, Evento.statusevento == "ATIVO"
    ).first()
    if not evento:
        raise HTTPException(404, "Evento não encontrado.")
    destino = f"/?evento_id={int(evento.evento_id)}&loja_id={int(evento.loja_id)}"
    titulo = escape(evento.nmtituloevento, quote=True)
    imagem = (imagem_evento(db, evento) or "").strip()
    if imagem.startswith("/uploads/"):
        base_api = PUBLIC_API_BASE_URL or (
            "https://api.clubbar.com.br" if APP_ENV in {"prod", "production"}
            else "https://apiclubbar-desenvolvimento.up.railway.app"
        )
        versao = hashlib.sha256(imagem.encode()).hexdigest()[:12]
        imagem = f"{base_api}/eventos/compartilhar/{evento.evento_id}/imagem.jpg?v={versao}"
    loja = db.query(Loja).filter(Loja.loja_id == evento.loja_id).first()
    local = (evento.nmlocalevento or (loja.nmloja if loja else "") or "").strip()
    if evento.dsendlocevento:
        endereco = evento.dsendlocevento.strip()
    elif loja:
        endereco = ", ".join(p.strip() for p in [loja.endloja or "", loja.nrendeloja or "", loja.dsbairroloja or ""] if p.strip())
    else:
        endereco = ""
    if loja and loja.cidade_id:
        cidade = db.query(Cidade).filter(Cidade.cidade_id == loja.cidade_id).first()
        estado = db.query(Estado).filter(Estado.estado_id == cidade.estado_id).first() if cidade else None
        cidade_estado = " - ".join(p for p in [(cidade.nmcidade or "").strip() if cidade else "", (estado.sgestado or "").strip() if estado else ""] if p)
        if cidade_estado and cidade_estado.lower() not in endereco.lower():
            endereco = ", ".join(p for p in [endereco, cidade_estado] if p)
    descricao = "Local: " + " — ".join(p for p in [local, endereco] if p)
    if descricao == "Local: ":
        descricao = "Veja os detalhes do evento no Clubbar."
    endereco_imagem = urlparse(imagem)
    meta_imagem = (
        f'<meta property="og:image" content="{escape(imagem, quote=True)}">'
        if endereco_imagem.scheme == "https" and endereco_imagem.netloc else ""
    )
    return HTMLResponse(
        f'''<!doctype html><html lang="pt-BR"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{titulo} | Clubbar</title><meta property="og:type" content="website">
<meta property="og:title" content="{titulo}">
<meta property="og:description" content="{escape(descricao, quote=True)}">
{meta_imagem}
</head><body><p>Redirecionando para o evento no Clubbar...</p>
<a href="{escape(destino, quote=True)}">Abrir evento</a>
<script>window.location.replace({destino!r});</script></body></html>''',
        headers={"Cache-Control": "no-cache"},
    )


@router.api_route("/compartilhar/{evento_id}/imagem.jpg", methods=["GET", "HEAD"])
def imagem_compartilhamento_evento(evento_id: int, db: Session = Depends(get_db)):
    evento = db.query(Evento).filter(
        Evento.evento_id == evento_id, Evento.statusevento == "ATIVO"
    ).first()
    if not evento:
        raise HTTPException(404, "Evento não encontrado.")
    imagem = (imagem_evento(db, evento) or "").strip()
    if not imagem.startswith("/uploads/"):
        raise HTTPException(404, "Imagem do evento não encontrada.")
    try:
        arquivo = obter_arquivo(imagem[len("/uploads/"):])
        if not arquivo:
            raise HTTPException(404, "Imagem do evento não encontrada.")
        with Image.open(io.BytesIO(arquivo[0])) as original:
            foto = ImageOps.exif_transpose(original).convert("RGB")
            foto.thumbnail((1200, 1200))
            destino = io.BytesIO()
            foto.save(destino, format="JPEG", quality=78, optimize=True)
        return Response(destino.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})
    except (ValueError, OSError, UnidentifiedImageError):
        raise HTTPException(404, "Imagem do evento não encontrada.")


@router.get("/{evento_id}")
def get_evento_por_id(
    evento_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    evento = (
        db.query(
            Evento,
            Loja.nmloja,
            Loja.dsbairroloja,
            Loja.endloja,
            Loja.nrendeloja,
            Cidade.nmcidade,
            Estado.sgestado,
            Organizacao.emailorganizacao,
            Organizacao.telorganizacao,
            EventoModelo.emailcontatoevento,
            EventoModelo.whatsappevento,
            EventoModelo.classificacaoetaria,
            LeadEstabelecimento.email,
            LeadEstabelecimento.email_responsavel,
            LeadEstabelecimento.telefone,
            LeadEstabelecimento.telefone_responsavel,
            Loja.nrtelloja,
        )
        .join(Loja, Loja.loja_id == Evento.loja_id)
        .join(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .join(Estado, Estado.estado_id == Cidade.estado_id)
        .join(Organizacao, Organizacao.organizacao_id == Evento.organizacao_id)
        .outerjoin(EventoModelo, EventoModelo.eventomodelo_id == Evento.eventomodelo_id)
        .outerjoin(
            LeadEstabelecimento,
            LeadEstabelecimento.leadestabelecimento_id == Loja.leadestabelecimento_id,
        )
        .filter(Evento.evento_id == evento_id)
        .filter(Organizacao.sitorganizacao == "ATIVA")
        .first()
    )

    if not evento:
        raise HTTPException(status_code=404, detail="Evento não encontrado")

    (
        evento_obj,
        nmloja,
        dsbairroloja,
        endloja,
        nrendloja,
        nmcidade,
        sgestado,
        email_organizacao,
        telefone_organizacao,
        email_evento,
        whatsapp_evento,
        classificacao_etaria,
        email_estabelecimento,
        email_responsavel_estabelecimento,
        whatsapp_estabelecimento,
        whatsapp_responsavel_estabelecimento,
        telefone_loja,
    ) = evento

    lotes = (
        db.query(EventoLote)
        .filter(EventoLote.evento_id == evento_id)
        .order_by(EventoLote.lote_id.asc())
        .all()
    )
    atracoes = (
        db.query(EventoAtracao, Atracao)
        .join(Atracao, Atracao.atracao_id == EventoAtracao.atracao_id)
        .filter(EventoAtracao.evento_id == evento_id)
        .order_by(EventoAtracao.dtinicioatracao.asc())
        .all()
    )

    base_url = str(request.base_url).rstrip("/")

    endereco_evento = evento_obj.dsendlocevento or endloja
    numero_endereco_evento = None if evento_obj.dsendlocevento else nrendloja
    local_evento    = evento_obj.nmlocalevento or nmloja
    resumo_capacidade = _resumo_capacidade_evento(db, evento_obj)
    politica_loja = db.query(LojaPoliticaIngresso).filter(
        LojaPoliticaIngresso.loja_id == evento_obj.loja_id
    ).first()

    return {
        "evento_id": evento_obj.evento_id,
        "organizacao_id": evento_obj.organizacao_id,
        "loja_id": evento_obj.loja_id,
        "nmtituloevento": getattr(evento_obj, "nmtituloevento", None),
        "classificacaoetaria": classificacao_etaria or "Livre",
        "dtinicioevento": getattr(evento_obj, "dtinicioevento", None),
        "dtfimevento": getattr(evento_obj, "dtfimevento", None),
        "qtcapacidadeevento": (
            resumo_capacidade["qtcapacidadeevento"]
            or resumo_capacidade["qtcapacidade_setores"]
        ),
        "nmlocalevento": local_evento,
        "dsendlocevento": endereco_evento,
        "nrendlocevento": numero_endereco_evento,
        "dsdescevento": getattr(evento_obj, "dsdescevento", None),
        "dspoliticacancelamento": evento_obj.dspoliticacancelamento,
        "email_evento": (email_evento or email_organizacao or "").strip(),
        "whatsapp_evento": (whatsapp_evento or telefone_organizacao or "").strip(),
        "email_estabelecimento": (
            email_estabelecimento or email_responsavel_estabelecimento or email_organizacao or ""
        ).strip(),
        "whatsapp_estabelecimento": (
            whatsapp_estabelecimento
            or whatsapp_responsavel_estabelecimento
            or telefone_loja
            or telefone_organizacao
            or ""
        ).strip(),
        "politica_loja": {
            "dspoliticaingresso": politica_loja.dspoliticaingresso,
            "dsorientacoesacesso": politica_loja.dsorientacoesacesso,
        } if politica_loja else None,
        "urlbannerevento": imagem_evento(db, evento_obj),
        "urlaudioevento": evento_obj.urlaudioevento,
        "textonarracaoevento": texto_narracao_evento(evento_obj, nmloja),
        "urlnarracaoevento": url_narracao_atual(evento_obj, nmloja),
        "statusevento": getattr(evento_obj, "statusevento", None),
        "nmloja": nmloja,
        "nmcidade": nmcidade,
        "sgestado": sgestado,
        "dsbairroloja": dsbairroloja,
        "endloja": endloja,
        "atracoes": [
            {
                "atracao_id": atracao.atracao_id,
                "nmatracao": atracao.nmatracao,
                "dsestilomusical": atracao.dsestilomusical,
                "estilos": [
                    {
                        "estilomusical_id": estilo.organizacaoestilomusical_id,
                        "nmestilomusical": estilo.nmestilomusical,
                    }
                    for estilo in atracao.estilos
                ],
                "dsatracao": atracao.dsatracao,
                "urlbanneratracao": atracao.urlbanneratracao,
                "dtinicioatracao": programacao.dtinicioatracao,
                "urlfoto2atracao": atracao.urlfoto2atracao,
                "urlfoto3atracao": atracao.urlfoto3atracao,
                "instagram": atracao.instagram,
                "telefone_contato": atracao.telefone_contato,
                "video_instagram": atracao.video_instagram,
                "video_youtube": atracao.video_youtube,
                "dtfimatracao": programacao.dtfimatracao,
                "nrminutoduracao": programacao.nrminutoduracao,
            }
            for programacao, atracao in atracoes
        ],
        "lotes": [
            {
                "lote_id": lista_lotes.lote_id,
                "nmlote": getattr(lista_lotes, "nmlote", None),
                "vrprecolote": float(lista_lotes.precos[0].vrpreco if lista_lotes.precos else 0),
                "qttotallote": getattr(lista_lotes, "qttotallote", None),
                "qtvendidalote": getattr(lista_lotes, "qtvendidalote", None),
                "statuslote": getattr(lista_lotes, "statuslote", None),
            }
            for lista_lotes in lotes
        ],
    }


@router.post("/publicar")
def publicar_eventos(
    dados: PublicarEventosIn,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    eventos = _eventos_gerenciaveis(db, dados.evento_ids, payload)
    publicados = _publicar_eventos(db, eventos)
    db.commit()
    return {
        "evento_ids": [evento.evento_id for evento in eventos],
        "mensagem": (
            f"{publicados} evento(s) publicado(s)."
            if publicados
            else "Os eventos selecionados já estão publicados."
        ),
    }


@router.post("/{evento_id}/publicar")
def publicar_evento(
    evento_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    evento = _evento_gerenciavel(db, evento_id, payload)
    publicados = _publicar_eventos(db, [evento])
    db.commit()
    return {
        "evento_id": evento.evento_id,
        "statusevento": evento.statusevento,
        "mensagem": (
            "Evento publicado com sucesso."
            if publicados
            else "Este evento já está publicado."
        ),
    }


@router.post("/{evento_id}/despublicar")
def despublicar_evento(
    evento_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    evento = _evento_gerenciavel(db, evento_id, payload)
    validar_evento_editavel(evento)
    if evento.statusevento == "ATIVO":
        evento.statusevento = "RASCUNHO"
        db.commit()
        mensagem = "Publicação do evento retirada."
    else:
        mensagem = "Este evento já não está publicado."
    return {
        "evento_id": evento.evento_id,
        "statusevento": evento.statusevento,
        "mensagem": mensagem,
    }


@router.post("")
def criar_evento(
    organizacao_id: int = Form(...),
    loja_id: int = Form(...),
    nmtituloevento: str = Form(...),
    dsdescevento: str | None = Form(None),
    dspoliticacancelamento: str | None = Form(None),
    dtinicioevento: str = Form(...),
    dtfimevento: str | None = Form(None),
    nmlocalevento: str | None = Form(None),
    dsendlocevento: str | None = Form(None),
    statusevento: str = Form("RASCUNHO"),
    urlbannerevento: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    raise HTTPException(status_code=410, detail="Eventos devem ser criados a partir de um evento padrão.")
    try:
        inicio_evento = datetime.fromisoformat(dtinicioevento)
        if inicio_evento.date() < datetime.now().date():
            raise HTTPException(
                status_code=422,
                detail="Não é permitido criar eventos em datas passadas.",
            )

        loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()
        if not loja:
            raise HTTPException(status_code=404, detail="Loja não encontrada")
        validar_mutacao_loja(usuario, loja.organizacao_id, loja_id)
        status_evento = normalizar_status_evento(statusevento)

        banner_url = salvar_banner_evento(urlbannerevento)
        agenda = obter_ou_criar_agenda(
            db, loja.organizacao_id, loja_id, inicio_evento
        )

        novo = Evento(
            organizacao_id=organizacao_id,
            loja_id=loja_id,
            agendamensal_id=agenda.agendamensal_id,
            nmtituloevento=nmtituloevento,
            dsdescevento=dsdescevento,
            dspoliticacancelamento=dspoliticacancelamento,
            dtinicioevento=inicio_evento,
            dtfimevento=datetime.fromisoformat(dtfimevento) if dtfimevento else None,
            nmlocalevento=nmlocalevento,
            dsendlocevento=dsendlocevento,
            urlbannerevento=banner_url,
            statusevento=status_evento,
        )

        db.add(novo)
        db.commit()
        db.refresh(novo)

        return {
            "mensagem": "Evento cadastrado com sucesso",
            "evento_id": novo.evento_id,
            "urlbannerevento": novo.urlbannerevento,
        }

    except HTTPException:
        raise

    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao criar evento: {str(e)}")


@router.put("/{evento_id}")
def atualizar_evento(
    evento_id: int,
    organizacao_id: int | None = Form(None),
    loja_id: int | None = Form(None),
    nmtituloevento: str | None = Form(None),
    dsdescevento: str | None = Form(None),
    dspoliticacancelamento: str | None = Form(None),
    dtinicioevento: str | None = Form(None),
    dtfimevento: str | None = Form(None),
    nmlocalevento: str | None = Form(None),
    dsendlocevento: str | None = Form(None),
    statusevento: str | None = Form(None),
    urlbannerevento: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    try:
        evento = db.query(Evento).filter(Evento.evento_id == evento_id).first()

        if not evento:
            raise HTTPException(status_code=404, detail="Evento não encontrado")
        validar_mutacao_loja(usuario, evento.organizacao_id, evento.loja_id)
        validar_evento_editavel(evento)

        novo_inicio = (
            datetime.fromisoformat(dtinicioevento)
            if dtinicioevento is not None
            else evento.dtinicioevento
        )
        novo_fim = (
            datetime.fromisoformat(dtfimevento)
            if dtfimevento is not None and dtfimevento
            else (None if dtfimevento == "" else evento.dtfimevento)
        )
        if novo_fim is not None and novo_fim <= novo_inicio:
            raise HTTPException(
                status_code=422,
                detail="O término do evento deve ser posterior ao início.",
            )
        novo_status = (
            normalizar_status_evento(statusevento)
            if statusevento is not None
            else evento.statusevento
        )

        if organizacao_id is not None:
            evento.organizacao_id = organizacao_id

        if loja_id is not None:
            loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()
            if not loja:
                raise HTTPException(status_code=404, detail="Loja não encontrada")
            evento.loja_id = loja_id

        if nmtituloevento is not None:
            evento.nmtituloevento = nmtituloevento

        if dsdescevento is not None:
            evento.dsdescevento = dsdescevento

        if dspoliticacancelamento is not None:
            evento.dspoliticacancelamento = dspoliticacancelamento

        deslocamento_atracoes = None
        if dtinicioevento is not None:
            deslocamento_atracoes = novo_inicio - evento.dtinicioevento
            evento.dtinicioevento = novo_inicio

        if deslocamento_atracoes and deslocamento_atracoes.total_seconds() != 0:
            programacoes = (
                db.query(EventoAtracao)
                .filter(EventoAtracao.evento_id == evento.evento_id)
                .order_by(EventoAtracao.dtinicioatracao)
                .all()
            )
            deslocar_programacao_atracoes(programacoes, deslocamento_atracoes)

        if dtfimevento is not None:
            from app.models.cardapio import Cardapio
            if novo_fim is None and (
                db.query(Cardapio.cardapio_id).filter(Cardapio.evento_id == evento.evento_id).first()
                or db.query(ItVenda.itvenda_id).filter(ItVenda.evento_produto_id == evento.evento_id).first()
            ):
                raise HTTPException(422, 'Informe o término do evento: há cardápio ou fichas vinculados.')
            if novo_fim is not None and novo_fim != evento.dtfimevento:
                db.query(ItVenda).filter(
                    ItVenda.evento_produto_id == evento.evento_id,
                    ItVenda.tipoitem == 'PRODUTO', ItVenda.identregaitvenda == 'NAO',
                    ItVenda.sititvenda == 'ATIVO',
                    or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > datetime.now(ZoneInfo('America/Sao_Paulo')).replace(tzinfo=None)),
                ).update({ItVenda.dtexpiraevento: novo_fim}, synchronize_session=False)
            evento.dtfimevento = novo_fim

        if nmlocalevento is not None:
            evento.nmlocalevento = nmlocalevento

        if dsendlocevento is not None:
            evento.dsendlocevento = dsendlocevento

        if statusevento is not None:
            evento.statusevento = novo_status

        if urlbannerevento is not None and urlbannerevento.filename:
            evento.urlbannerevento = salvar_banner_evento(urlbannerevento)

        agenda = obter_ou_criar_agenda(
            db,
            evento.organizacao_id,
            evento.loja_id,
            evento.dtinicioevento,
        )
        evento.agendamensal_id = agenda.agendamensal_id

        db.commit()
        db.refresh(evento)

        return {
            "mensagem": "Evento atualizado com sucesso",
            "evento": {
                "evento_id": evento.evento_id,
                "organizacao_id": evento.organizacao_id,
                "loja_id": evento.loja_id,
                "nmtituloevento": evento.nmtituloevento,
                "dsdescevento": evento.dsdescevento,
                "dspoliticacancelamento": evento.dspoliticacancelamento,
                "dtinicioevento": evento.dtinicioevento,
                "dtfimevento": evento.dtfimevento,
                "nmlocalevento": evento.nmlocalevento,
                "dsendlocevento": evento.dsendlocevento,
                "urlbannerevento": evento.urlbannerevento,
                "statusevento": evento.statusevento,
            }
        }

    except HTTPException:
        raise

    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar evento: {str(e)}")


@router.delete("/{evento_id}")
def deletar_evento(
    evento_id: int,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    try:
        evento = db.query(Evento).filter(Evento.evento_id == evento_id).first()

        if not evento:
            raise HTTPException(status_code=404, detail="Evento não encontrado")
        validar_mutacao_loja(usuario, evento.organizacao_id, evento.loja_id)
        validar_evento_editavel(evento)

        # A exclusão representa apenas esta ocorrência da agenda. O modelo e
        # as demais datas recorrentes permanecem intactos.
        for lote_global in db.query(EventoLoteGlobal).filter(EventoLoteGlobal.evento_id == evento_id).all():
            db.delete(lote_global)
        db.flush()
        db.delete(evento)
        db.commit()

        return {"mensagem": "Evento removido desta data com sucesso"}

    except HTTPException:
        raise

    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Esta data não pode ser excluída porque já possui reservas, vendas ou ingressos vinculados.")

    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao deletar evento: {str(e)}")

