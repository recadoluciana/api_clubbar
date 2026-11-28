from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, File, UploadFile
from fastapi.responses import RedirectResponse
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
import logging
import uuid
import re
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.security import get_usuario_logado, verificar_jwt
from app.database import get_db
from app.models.campanha_promocional import CampanhaPromocional
from app.models.loja import Loja
from app.models.cliente import Cliente
from app.models.dispositivo_promocao import DispositivoPromocao
from app.models.envio_campanha_promocional import EnvioCampanhaPromocional
from app.models.venda import Venda
from app.database import SessionLocal
from app.services.envio_promocoes_service import enviar_email_promocional, enviar_push_promocional, verificar_configuracao_push, CanalIndisponivel, FalhaEnvio
from app.routers.painel_gerencial import _extrair_escopo
from app.services.storage_service import salvar_bytes


router = APIRouter(prefix='/campanhas-promocionais', tags=['Campanhas promocionais'])
logger = logging.getLogger(__name__)


class CampanhaIn(BaseModel):
    loja_id: int = Field(gt=0)
    titulo: str = Field(min_length=1, max_length=100)
    mensagem: str = Field(min_length=1, max_length=1024)
    url_banner: str | None = Field(default=None, max_length=255)


class EnvioIn(BaseModel):
    push: bool = False
    email: bool = False
    cliente_ids: list[int] | None = None


def _loja_permitida(loja_id: int, usuario: dict, db: Session) -> Loja:
    organizacao_id, loja_restrita = _extrair_escopo(usuario)
    if loja_restrita is not None and loja_restrita != loja_id:
        raise HTTPException(403, 'Acesso negado para este estabelecimento')
    loja = db.query(Loja).filter(Loja.loja_id == loja_id, Loja.organizacao_id == organizacao_id).first()
    if loja is None:
        raise HTTPException(404, 'Estabelecimento não encontrado')
    return loja


@router.get('/clientes')
def clientes_disponiveis(usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    """Clientes ativos que já compraram em algum estabelecimento da organização."""
    organizacao_id, loja_restrita = _extrair_escopo(usuario)
    consulta = (db.query(Cliente)
                .join(Venda, Venda.cliente_id == Cliente.cliente_id)
                .filter(Venda.organizacao_id == organizacao_id,
                        Cliente.sitcliente == 'ATIVO') )
    if loja_restrita is not None:
        consulta = consulta.filter(Venda.loja_id == loja_restrita)
    clientes = consulta.distinct().order_by(Cliente.nmcliente.asc()).all()
    return [{
        'cliente_id': c.cliente_id,
        'nome': c.nmcliente,
        'email': c.emailcliente,
        'recebe_email': bool(c.recebe_email_promocoes and c.emailcliente),
        'recebe_push': bool(c.recebe_push_promocoes),
    } for c in clientes]


def _saida(c: CampanhaPromocional) -> dict:
    return {'id': c.id, 'loja_id': c.loja_id, 'titulo': c.titulo, 'mensagem': c.mensagem,
            'url_banner': c.url_banner, 'status': c.status, 'criado_em': c.criado_em}


def _processar_envios(campanha_id: int) -> None:
    """Marca cada tentativa antes do envio; falhas incertas não são repetidas automaticamente."""
    with SessionLocal() as db:
        ids = [r[0] for r in db.query(EnvioCampanhaPromocional.id).filter_by(campanha_id=campanha_id, status='PENDENTE').all()]
        for envio_id in ids:
            envio = db.query(EnvioCampanhaPromocional).filter_by(id=envio_id).with_for_update().first()
            if not envio or envio.status != 'PENDENTE':
                db.rollback()
                continue
            campanha = db.query(CampanhaPromocional).filter_by(id=campanha_id).first()
            cliente = db.query(Cliente).filter_by(cliente_id=envio.cliente_id, sitcliente='ATIVO').first()
            dispositivo = db.query(DispositivoPromocao).filter_by(id=envio.dispositivo_id, cliente_id=envio.cliente_id).first() if envio.dispositivo_id else None
            permitido = bool(cliente and getattr(cliente, f'recebe_{envio.canal}_promocoes', False))
            destinatario = (dispositivo.token if dispositivo else None) if envio.canal == 'push' else (cliente.emailcliente if cliente else None)
            if not permitido or not destinatario:
                envio.status = 'IGNORADO'
                db.commit()
                continue
            titulo, mensagem, canal = campanha.titulo, campanha.mensagem, envio.canal
            banner = campanha.url_banner
            loja = db.query(Loja).filter_by(loja_id=campanha.loja_id).first()
            nome_loja = loja.nmloja if loja else None
            envio.status = 'PROCESSANDO'
            db.commit()
            try:
                if canal == 'push':
                    enviar_push_promocional(token_dispositivo=destinatario, titulo=titulo, mensagem=mensagem, plataforma=dispositivo.plataforma, envio_id=envio.id, nome_loja=nome_loja, url_banner=banner)
                else:
                    enviar_email_promocional(destinatario=destinatario, titulo=titulo, mensagem=mensagem, envio_id=envio.id, nome_loja=nome_loja, url_banner=banner)
                envio.status = 'ENVIADO'
            except Exception as exc:
                envio.status = 'FALHA'
                codigo = exc.codigo if isinstance(exc, FalhaEnvio) else 'ERRO_INTERNO'
                logger.warning('Falha de campanha: campanha=%s envio=%s canal=%s plataforma=%s codigo=%s',
                               campanha_id, envio.id, canal, dispositivo.plataforma if dispositivo else '-', codigo)
            db.commit()
        campanha = db.query(CampanhaPromocional).filter_by(id=campanha_id).with_for_update().first()
        if campanha:
            estados = [r[0] for r in db.query(EnvioCampanhaPromocional.status).filter_by(campanha_id=campanha_id).all()]
            campanha.status = 'EM_ENVIO' if any(s in {'PENDENTE', 'PROCESSANDO'} for s in estados) else ('CONCLUIDA' if all(s in {'ENVIADO', 'IGNORADO'} for s in estados) else 'CONCLUIDA_COM_FALHAS')
            db.commit()


@router.get('/{campanha_id}/resultado')
def resultado(campanha_id: int, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    campanha = db.query(CampanhaPromocional).filter_by(id=campanha_id).first()
    if not campanha:
        raise HTTPException(404, 'Campanha não encontrada')
    _loja_permitida(campanha.loja_id, usuario, db)
    contagem = {}
    destinatarios = {}
    registros = (db.query(EnvioCampanhaPromocional, Cliente)
                 .outerjoin(Cliente, Cliente.cliente_id == EnvioCampanhaPromocional.cliente_id)
                 .filter(EnvioCampanhaPromocional.campanha_id == campanha_id)
                 .order_by(EnvioCampanhaPromocional.id).all())
    for envio, cliente in registros:
        chave = f'{envio.canal}_{envio.status.lower()}'
        contagem[chave] = contagem.get(chave, 0) + 1
        destinatario = destinatarios.setdefault(envio.cliente_id, {
            'cliente_id': envio.cliente_id,
            'nome': cliente.nmcliente if cliente else 'Cliente indisponível',
            'email': cliente.emailcliente if cliente else None,
            'envios': [],
        })
        destinatario['envios'].append({'canal': envio.canal, 'status': envio.status,
                                      'clicado_em': envio.clicado_em})
    return {**_saida(campanha), 'entregas': contagem,
            'destinatarios': sorted(destinatarios.values(), key=lambda item: item['nome'].casefold())}


@router.get('/clique-email')
def clique_email(token: str, db: Session = Depends(get_db)):
    dados = verificar_jwt(token)
    destino = dados.get('url')
    if dados.get('tipo') != 'campanha_email_clique' or not isinstance(destino, str):
        raise HTTPException(400, 'Link inválido')
    partes = urlsplit(destino)
    if partes.scheme not in ('http', 'https') or not partes.hostname or partes.username or partes.password:
        raise HTTPException(400, 'Link inválido')
    envio = db.query(EnvioCampanhaPromocional).filter_by(id=dados.get('envio_id'), canal='email').first()
    if not envio:
        raise HTTPException(404, 'Link indisponível')
    if envio.clicado_em is None:
        envio.clicado_em = datetime.now(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None)
        db.commit()
    return RedirectResponse(destino, status_code=302)


@router.post('/{campanha_id}/enviar')
def enviar(campanha_id: int, dados: EnvioIn, background: BackgroundTasks, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    campanha = db.query(CampanhaPromocional).filter_by(id=campanha_id).with_for_update().first()
    if not campanha:
        raise HTTPException(404, 'Campanha não encontrada')
    _loja_permitida(campanha.loja_id, usuario, db)
    if campanha.status != 'RASCUNHO':
        raise HTTPException(409, 'Esta campanha já foi enviada ou está em processamento.')
    if not dados.push and not dados.email:
        raise HTTPException(422, 'Selecione ao menos um canal.')
    if dados.push:
        try:
            verificar_configuracao_push()
        except CanalIndisponivel as exc:
            raise HTTPException(503, str(exc)) from exc
    total = 0
    selecionados = set(dados.cliente_ids or [])
    if dados.push:
        dispositivos = (db.query(DispositivoPromocao)
                        .join(Cliente, Cliente.cliente_id == DispositivoPromocao.cliente_id)
                        .filter(Cliente.recebe_push_promocoes.is_(True), Cliente.sitcliente == 'ATIVO')
                        .filter(DispositivoPromocao.cliente_id.in_(selecionados) if dados.cliente_ids is not None else True)
                        .all())
        for dispositivo in dispositivos:
            db.add(EnvioCampanhaPromocional(campanha_id=campanha.id, cliente_id=dispositivo.cliente_id, dispositivo_id=dispositivo.id, destinatario_chave=f'p:{dispositivo.id}', canal='push'))
            total += 1
    if dados.email:
        clientes = (db.query(Cliente)
                    .filter(Cliente.recebe_email_promocoes.is_(True), Cliente.sitcliente == 'ATIVO', Cliente.emailcliente.isnot(None), Cliente.emailcliente != '')
                    .filter(Cliente.cliente_id.in_(selecionados) if dados.cliente_ids is not None else True)
                    .all())
        for cliente in clientes:
            db.add(EnvioCampanhaPromocional(campanha_id=campanha.id, cliente_id=cliente.cliente_id, destinatario_chave=f'e:{cliente.cliente_id}', canal='email'))
            total += 1
    if not total:
        raise HTTPException(409, 'Não há clientes autorizados com e-mail ou dispositivo cadastrado para os canais selecionados.')
    campanha.status = 'EM_ENVIO'
    db.commit()
    background.add_task(_processar_envios, campanha.id)
    return {'status': campanha.status, 'destinatarios': total}


@router.post('/{campanha_id}/retomar')
def retomar(campanha_id: int, background: BackgroundTasks, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    campanha = db.query(CampanhaPromocional).filter_by(id=campanha_id).first()
    if not campanha:
        raise HTTPException(404, 'Campanha não encontrada')
    _loja_permitida(campanha.loja_id, usuario, db)
    if campanha.status != 'EM_ENVIO':
        raise HTTPException(409, 'Esta campanha não está em envio.')
    background.add_task(_processar_envios, campanha.id)
    return {'status': campanha.status}


@router.get('/lojas/{loja_id}')
def listar(loja_id: int, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _loja_permitida(loja_id, usuario, db)
    campanhas = db.query(CampanhaPromocional).filter_by(loja_id=loja_id).order_by(CampanhaPromocional.id.desc()).limit(100).all()
    return [_saida(c) for c in campanhas]


@router.post('', status_code=201)
def criar(dados: CampanhaIn, usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _loja_permitida(dados.loja_id, usuario, db)
    titulo, mensagem = dados.titulo.strip(), dados.mensagem.strip()
    if not titulo or not mensagem:
        raise HTTPException(422, 'Informe título e mensagem.')
    try:
        usuario_id = int(usuario.get('sub'))
    except (TypeError, ValueError):
        raise HTTPException(401, 'Sessão inválida')
    if dados.url_banner and not re.fullmatch(rf'/uploads/campanhas/{dados.loja_id}/[0-9a-f]{{32}}\.(jpg|png)', dados.url_banner):
        raise HTTPException(422, 'Imagem de campanha inválida para este estabelecimento.')
    campanha = CampanhaPromocional(loja_id=dados.loja_id, titulo=titulo, mensagem=mensagem, url_banner=dados.url_banner, status='RASCUNHO', criado_por=usuario_id)
    db.add(campanha)
    db.commit()
    db.refresh(campanha)
    return _saida(campanha)


@router.post('/lojas/{loja_id}/banner', status_code=201)
async def upload_banner(loja_id: int, arquivo: UploadFile = File(...), usuario=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _loja_permitida(loja_id, usuario, db)
    dados = await arquivo.read(1024 * 1024 + 1)
    if len(dados) > 1024 * 1024:
        raise HTTPException(413, 'A imagem deve ter no máximo 1 MB.')
    if dados.startswith(b'\xff\xd8\xff'):
        ext, tipo = 'jpg', 'image/jpeg'
    elif dados.startswith(b'\x89PNG\r\n\x1a\n'):
        ext, tipo = 'png', 'image/png'
    else:
        raise HTTPException(422, 'Selecione uma imagem JPG ou PNG.')
    return {'url': salvar_bytes(f'campanhas/{loja_id}/{uuid.uuid4().hex}.{ext}', dados, tipo)}
