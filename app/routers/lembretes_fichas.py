from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import logging
import threading

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.security import get_usuario_logado
from app.database import SessionLocal, get_db
from app.models.cliente import Cliente
from app.models.dispositivo_promocao import DispositivoPromocao
from app.models.itvenda import ItVenda
from app.models.lembrete_ficha import LembreteFichaConfig, LembreteFichaTentativa
from app.models.pedidoentrega import PedidoEntrega
from app.models.produto import Produto
from app.models.venda import Venda
from app.routers.campanhas_promocionais import _loja_permitida
from app.services.envio_promocoes_service import enviar_email_promocional, enviar_push_promocional

router = APIRouter(prefix='/lembretes-fichas', tags=['Lembretes de fichas'])
logger = logging.getLogger(__name__)
_parar = threading.Event()
_thread = None


def agora_brasil():
    return datetime.now(ZoneInfo('America/Sao_Paulo')).replace(tzinfo=None, microsecond=0)


class Configuracao(BaseModel):
    email: bool = False
    push: bool = False
    ativo: bool | None = None


def _ativo(config):
    return bool(config and config.ativado_em and (config.email or config.push))


@router.get('/lojas/{loja_id}')
def consultar(loja_id: int, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _loja_permitida(loja_id, usuario, db)
    config = db.get(LembreteFichaConfig, loja_id)
    return {'email': bool(config and config.email), 'push': bool(config and config.push), 'ativo': _ativo(config)}


@router.put('/lojas/{loja_id}')
def configurar(loja_id: int, dados: Configuracao, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    ativo = dados.ativo if dados.ativo is not None else (dados.email or dados.push)
    if ativo and not (dados.email or dados.push):
        raise HTTPException(422, 'Selecione ao menos um canal para ativar a campanha.')
    # The store lock serializes initial creation and scheduler reservations.
    loja = _loja_permitida(loja_id, usuario, db)
    db.rollback()
    db.refresh(loja, with_for_update=True)
    config = db.get(LembreteFichaConfig, loja_id)
    if not config:
        config = LembreteFichaConfig(loja_id=loja_id, email=False, push=False)
        db.add(config)
    if ativo and not _ativo(config):
        config.ativado_em = agora_brasil()
    elif not ativo:
        config.ativado_em = None
    config.email, config.push = dados.email, dados.push
    db.commit()
    return {'email': config.email, 'push': config.push, 'ativo': _ativo(config)}


def _fichas(db, loja_id, cliente_id, hoje):
    return (db.query(Produto.nmproduto, ItVenda.dtexpiraitvenda,
                     func.sum(ItVenda.qtitvenda), func.min(ItVenda.dtcriacao))
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .filter(Venda.loja_id == loja_id, Venda.cliente_id == cliente_id,
                Venda.sitvenda == 'PAGA', ItVenda.tipoitem == 'PRODUTO',
                ItVenda.sititvenda == 'ATIVO', ItVenda.identregaitvenda == 'NAO',
                ~db.query(PedidoEntrega.pedidoentrega_id).filter(PedidoEntrega.venda_id == Venda.venda_id).exists(),
                or_(ItVenda.dtexpiraitvenda.is_(None), ItVenda.dtexpiraitvenda >= hoje),
                or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > agora_brasil()))
        .group_by(Produto.nmproduto, ItVenda.dtexpiraitvenda)
        .order_by(ItVenda.dtexpiraitvenda, Produto.nmproduto)
        .all())


def _linhas_fichas(fichas):
    linhas = []
    for nome, validade, quantidade, _ in fichas:
        data = validade.strftime('%d/%m/%Y') if validade else None
        prazo = f'expira em {data}' if data else 'sem data de expiração'
        linhas.append(f'{int(quantidade)}x {nome or "Produto"} — {prazo}')
    return linhas


def _mensagens_push(nome_loja, linhas):
    # FCM limits payload size; keep complete lines and split large inventories.
    prefixo = f'Fichas disponíveis no {nome_loja}:\n'
    mensagens, atual = [], prefixo
    for linha in linhas:
        separador = '' if atual == prefixo else '\n'
        if len((atual + separador + linha).encode('utf-8')) > 1800 and atual != prefixo:
            mensagens.append(atual)
            atual = prefixo
            separador = ''
        atual += separador + linha
    if atual != prefixo:
        mensagens.append(atual)
    return mensagens


def _reservar(db, loja_id, cliente_id, canal, agora):
    # A lock on the parent row also covers a first attempt without a log row.
    from app.models.loja import Loja
    # Begin a fresh transaction before locking: MySQL REPEATABLE READ must not
    # reuse the snapshot from the candidate query in another worker.
    db.rollback()
    loja = db.query(Loja).filter_by(loja_id=loja_id).with_for_update().first()
    config = db.get(LembreteFichaConfig, loja_id)
    cliente = db.get(Cliente, cliente_id)
    fichas = _fichas(db, loja_id, cliente_id, agora.date())
    ficha_em = min((linha[3] for linha in fichas if linha[3]), default=None)
    limite = agora - timedelta(days=3)
    if not (loja and config and getattr(config, canal) and config.ativado_em
            and config.ativado_em <= limite and ficha_em and ficha_em <= limite
            and cliente and cliente.sitcliente == 'ATIVO'):
        db.rollback()
        return None
    dispositivos = (db.query(DispositivoPromocao).filter_by(cliente_id=cliente_id).all()
                    if canal == 'push' else [])
    email = cliente.emailcliente if canal == 'email' else None
    if not (email or dispositivos):
        db.rollback()
        return None
    tentativa = db.get(LembreteFichaTentativa, (loja_id, cliente_id, canal))
    if tentativa and tentativa.tentado_em > limite:
        db.rollback()
        return None
    if not tentativa:
        tentativa = LembreteFichaTentativa(loja_id=loja_id, cliente_id=cliente_id, canal=canal)
        db.add(tentativa)
    tentativa.tentado_em, tentativa.situacao = agora, 'PROCESSANDO'
    destino = (loja.nmloja, email, [(d.token, d.plataforma) for d in dispositivos], _linhas_fichas(fichas))
    db.commit()
    return destino


def processar(db, agora=None):
    agora = (agora or agora_brasil()).replace(microsecond=0)
    configs = db.query(LembreteFichaConfig).filter(LembreteFichaConfig.ativado_em.isnot(None), or_(LembreteFichaConfig.email.is_(True), LembreteFichaConfig.push.is_(True))).all()
    for config in configs:
        loja_id = config.loja_id
        clientes = (db.query(Venda.cliente_id).join(ItVenda, ItVenda.venda_id == Venda.venda_id)
            .filter(Venda.loja_id == loja_id, Venda.cliente_id.isnot(None), Venda.sitvenda == 'PAGA',
                    ItVenda.tipoitem == 'PRODUTO', ItVenda.sititvenda == 'ATIVO',
                    ItVenda.identregaitvenda == 'NAO',
                    ~db.query(PedidoEntrega.pedidoentrega_id).filter(PedidoEntrega.venda_id == Venda.venda_id).exists(),
                    or_(ItVenda.dtexpiraitvenda.is_(None), ItVenda.dtexpiraitvenda >= agora.date()),
                    or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > agora))
            .distinct().all())
        for (cliente_id,) in clientes:
            for canal in ('email', 'push'):
                destino = _reservar(db, loja_id, cliente_id, canal, agora)
                if not destino:
                    continue
                nome, email, dispositivos, linhas = destino
                mensagem = f'Você tem fichas disponíveis no {nome}:\n' + '\n'.join(linhas)
                sucesso = False
                try:
                    if canal == 'email':
                        enviar_email_promocional(destinatario=email, titulo='Você tem ficha disponível', mensagem=mensagem + '\n\nAcesse sua carteira no Clubbar para utilizar:\nhttps://app.clubbar.com.br/')
                        sucesso = True
                    else:
                        for token, plataforma in dispositivos:
                            try:
                                for texto in _mensagens_push(nome, linhas):
                                    enviar_push_promocional(token_dispositivo=token, titulo='Você tem ficha disponível', mensagem=texto, plataforma=plataforma)
                                sucesso = True
                            except Exception:
                                logger.warning('Falha ao enviar notificação de lembrete de ficha')
                except Exception:
                    logger.warning('Falha ao enviar e-mail de lembrete de ficha')
                tentativa = db.get(LembreteFichaTentativa, (loja_id, cliente_id, canal))
                if tentativa and tentativa.tentado_em == agora:
                    tentativa.situacao = 'ENVIADO' if sucesso else 'FALHA'
                    db.commit()


def _executar():
    while not _parar.wait(60):
        try:
            with SessionLocal() as db:
                processar(db)
        except Exception:
            logger.exception('Não foi possível processar os lembretes de fichas')
        if _parar.wait(14 * 60):
            break


def iniciar():
    global _thread
    if _thread and _thread.is_alive():
        return
    _parar.clear()
    _thread = threading.Thread(target=_executar, daemon=True, name='lembretes-fichas')
    _thread.start()


def encerrar():
    _parar.set()
