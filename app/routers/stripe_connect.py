import asyncio
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.permissoes_loja import validar_mutacao_loja
from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.loja import Loja
from app.models.stripe_connect import LojaStripe
from app.models.usuario import Usuario
from app.services import stripe_connect as stripe


router = APIRouter(prefix=stripe.PREFIXO, tags=['Stripe Connect'])
logger = logging.getLogger(__name__)
COOKIE = '__Host-clubbar-connect-loja'
HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff'}
EMISSOR = 'clubbar-stripe-connect-lojas'


def _loja_gerenciada(db, usuario, loja_id, *, bloquear=False):
    query = db.query(Loja).filter_by(loja_id=loja_id)
    loja = (query.with_for_update() if bloquear else query).first()
    if not loja:
        raise HTTPException(404, 'Estabelecimento não encontrado.')
    validar_mutacao_loja(usuario, loja.organizacao_id, loja.loja_id)
    cadastro = db.get(Usuario, int(usuario['sub']))
    if not cadastro or cadastro.situsuario != 'ATIVO':
        raise HTTPException(403, 'Usuário indisponível.')
    validar_mutacao_loja({
        'role': 'usuario', 'dscargo': cadastro.dscargo,
        'organizacao_id': cadastro.organizacao_id, 'loja_id': cadastro.loja_id,
    }, loja.organizacao_id, loja.loja_id)
    return loja


def _configurar():
    cfg = stripe.config()
    if not cfg:
        raise HTTPException(503, 'Stripe Connect ainda não está configurado.')
    return cfg


def _estado(cfg, claims):
    agora = datetime.now(timezone.utc)
    return jwt.encode({**claims, 'iss': EMISSOR, 'aud': cfg.origem,
                       'exp': agora + timedelta(minutes=15), 'iat': agora,
                       'jti': secrets.token_urlsafe(24)}, cfg.segredo, algorithm='HS256')


def _ler_estado(cfg, ticket, tipo):
    try:
        claims = jwt.decode(ticket, cfg.segredo, algorithms=['HS256'], issuer=EMISSOR,
                            audience=cfg.origem, options={'require_exp': True})
        if claims.get('tipo') != tipo:
            raise JWTError()
    except JWTError as exc:
        raise HTTPException(400, 'Autorização expirada. Reabra a conexão no Partner.') from exc
    return claims


async def _consultar_dominio_checkout(cfg, conta):
    nome = cfg.dominio_cliente
    try:
        dominio = await stripe.buscar_dominio_pagamento(cfg, conta, nome)
    except (httpx.HTTPError, ValueError):
        return {'dominio_checkout': nome, 'dominio_checkout_situacao': 'INDISPONIVEL'}
    if dominio is not None and not dominio.get('enabled'):
        return {'dominio_checkout': nome, 'dominio_checkout_situacao': 'DESATIVADO'}
    return {'dominio_checkout': nome, 'dominio_checkout_situacao':
            'ATIVO' if dominio and stripe.dominio_pronto(dominio, cfg, nome=nome) else 'PENDENTE'}


async def _registrar_dominio_checkout_apos_conexao(cfg, conta, loja_id):
    for tentativa in range(2):
        try:
            await stripe.registrar_dominio_pagamento(cfg, conta, cfg.dominio_cliente)
            return
        except (httpx.HTTPError, HTTPException, ValueError) as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            transitorio = isinstance(exc, httpx.TransportError) or (
                status is not None and (status in {409, 429} or status >= 500)
            )
            if tentativa == 0 and transitorio:
                await asyncio.sleep(1)
                continue
            logger.warning('Cadastro do domínio do checkout Stripe pendente loja=%s', loja_id)
            return


@router.get('/{loja_id:int}')
async def consultar(loja_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    loja = _loja_gerenciada(db, usuario, loja_id)
    cfg = stripe.config()
    if not cfg or not stripe.titular_ativo(db, loja):
        return {'disponivel': False}
    conta = stripe.vinculo(db, loja, cfg)
    resultado = {'disponivel': True, 'conectada': bool(conta), 'percentual': float(loja.vrtaxaprod or 0),
                 'pronta': False, 'apple_pay': False, 'pode_ativar': False}
    if conta:
        try:
            resultado['pronta'] = stripe.conta_pronta(await stripe.conta_stripe(cfg, conta.conta))
            if cfg.pagamentos and resultado['pronta']:
                resultado['pode_ativar'] = stripe.loja_no_escopo(loja_id)
                if resultado['pode_ativar'] and conta.dominio_id:
                    dominio = await stripe.api(cfg, 'GET', f'/v1/payment_method_domains/{conta.dominio_id}', conta=conta.conta)
                    resultado['apple_pay'] = stripe.dominio_pronto(dominio, cfg)
        except (httpx.HTTPError, ValueError) as exc:
            raise stripe.erro_stripe() from exc
        resultado.update(await _consultar_dominio_checkout(cfg, conta.conta))
    return resultado


@router.post('/{loja_id:int}/conectar')
def conectar(loja_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    cfg = _configurar()
    loja = _loja_gerenciada(db, usuario, loja_id)
    if not stripe.titular_ativo(db, loja):
        raise HTTPException(409, 'Associe um titular financeiro ativo primeiro.')
    if stripe.vinculo(db, loja, cfg):
        raise HTTPException(409, 'A Stripe já está conectada a este estabelecimento.')
    ticket = _estado(cfg, {'tipo': 'inicio', 'loja': loja_id, 'titular': loja.titularfinanceiro_id,
                           'sub': str(usuario['sub'])})
    return {'url': f'{cfg.origem}{stripe.PREFIXO}/autorizar#{ticket}'}


@router.get('/autorizar', include_in_schema=False)
def autorizar():
    nonce = secrets.token_urlsafe(18)
    return HTMLResponse(f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8">
    <title>Conectar com a Stripe</title><p id="status">Redirecionando para a Stripe…</p>
    <script nonce="{nonce}">
    const ticket = location.hash.slice(1);
    history.replaceState(null, '', location.pathname);
    fetch('autorizar', {{method: 'POST', body: ticket}}).then(async r => {{
      if (!r.ok) throw new Error();
      location.replace((await r.json()).url);
    }}).catch(() => document.querySelector('#status').textContent = 'Reabra a conexão no Partner.');
    </script></html>''', headers={**HEADERS, 'Content-Security-Policy':
        f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'"})


@router.post('/autorizar', include_in_schema=False)
async def autorizar_navegador(request: Request):
    cfg = _configurar()
    if request.headers.get('origin') != cfg.origem:
        raise HTTPException(403, 'Origem inválida.')
    ticket = (await request.body()).decode('ascii', errors='ignore')
    claims = _ler_estado(cfg, ticket, 'inicio')
    state = _estado(cfg, {**claims, 'tipo': 'oauth'})
    params = urlencode({'response_type': 'code', 'client_id': cfg.client_id, 'scope': 'read_write',
                        'redirect_uri': f'{cfg.origem}{stripe.PREFIXO}/callback', 'state': state,
                        'stripe_user[country]': 'BR'})
    resposta = JSONResponse({'url': f'https://connect.stripe.com/oauth/authorize?{params}'}, headers=HEADERS)
    resposta.set_cookie(COOKIE, state, secure=True, httponly=True, samesite='lax', max_age=900)
    return resposta


@router.get('/callback', include_in_schema=False)
async def callback(request: Request, tarefas: BackgroundTasks, db: Session = Depends(get_db)):
    cfg = _configurar()
    state = request.query_params.get('state', '')
    codigo = request.query_params.get('code', '')
    request.scope['query_string'] = b''
    cookie = request.cookies.get(COOKIE, '')
    if not state.isascii() or not cookie.isascii() or not secrets.compare_digest(state, cookie):
        raise HTTPException(400, 'Autorização expirada. Reabra a conexão no Partner.')
    claims = _ler_estado(cfg, state, 'oauth')
    if not codigo or len(codigo) > 512:
        mensagem = 'Autorização interrompida. Você pode tentar novamente no Partner.'
    else:
        cadastro = db.get(Usuario, int(claims['sub']))
        if not cadastro:
            raise HTTPException(403, 'Usuário indisponível.')
        loja = _loja_gerenciada(db, {'role': 'usuario', 'sub': claims['sub'], 'dscargo': cadastro.dscargo,
            'organizacao_id': cadastro.organizacao_id, 'loja_id': cadastro.loja_id}, claims['loja'], bloquear=True)
        if loja.titularfinanceiro_id != claims['titular'] or not stripe.titular_ativo(db, loja):
            raise HTTPException(409, 'O titular financeiro mudou. Reabra a conexão no Partner.')
        if stripe.vinculo(db, loja, cfg):
            raise HTTPException(409, 'A Stripe já está conectada a este estabelecimento.')
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                troca = await client.post('https://connect.stripe.com/oauth/token', auth=(cfg.chave_oauth, ''),
                                          data={'grant_type': 'authorization_code', 'code': codigo})
                troca.raise_for_status()
                autorizacao = troca.json()
            conta = autorizacao.get('stripe_user_id', '')
            if (not stripe.CONTA.fullmatch(conta) or autorizacao.get('livemode') is not cfg.producao
                    or autorizacao.get('scope') != 'read_write'):
                raise HTTPException(409, 'Conta Stripe incompatível com esta operação.')
            dados = await stripe.conta_stripe(cfg, conta)
        except (httpx.HTTPError, ValueError) as exc:
            raise stripe.erro_stripe() from exc
        if dados.get('country') != 'BR' or not stripe.conta_paga_tarifas(dados):
            raise HTTPException(409, 'Selecione uma conta Stripe brasileira em que a tarifa seja cobrada do parceiro.')
        loja_id = loja.loja_id
        db.merge(LojaStripe(loja_id=loja_id, titularfinanceiro_id=loja.titularfinanceiro_id,
                            conta=conta, producao=cfg.producao, conectada=True, dominio_id=None))
        db.commit()
        tarefas.add_task(_registrar_dominio_checkout_apos_conexao, cfg, conta, loja_id)
        mensagem = ('Conta Stripe vinculada. O cadastro do domínio do checkout foi iniciado. '
                    'Volte à aba do Clubbar Partner e atualize a situação.')
    resposta = HTMLResponse(f'<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
                            f'<title>Stripe Connect · Clubbar</title><p>{mensagem}</p></html>', headers=HEADERS)
    resposta.delete_cookie(COOKIE, secure=True, httponly=True, samesite='lax')
    return resposta


@router.post('/{loja_id:int}/sincronizar-dominio-checkout')
async def sincronizar_dominio_checkout(
    loja_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado),
):
    cfg = _configurar()
    loja = _loja_gerenciada(db, usuario, loja_id)
    vinculo = stripe.vinculo(db, loja, cfg)
    if not vinculo or not stripe.titular_ativo(db, loja):
        raise HTTPException(409, 'Conecte a conta Stripe da loja antes de cadastrar o domínio.')
    try:
        await stripe.registrar_dominio_pagamento(cfg, vinculo.conta, cfg.dominio_cliente)
    except (httpx.HTTPError, ValueError) as exc:
        raise stripe.erro_stripe() from exc
    return {'dominio_checkout': cfg.dominio_cliente, 'dominio_checkout_situacao': 'ATIVO'}


@router.post('/{loja_id:int}/ativar-apple-pay')
async def ativar_apple_pay(loja_id: int, db: Session = Depends(get_db), usuario: dict = Depends(get_usuario_logado)):
    cfg = _configurar()
    loja = _loja_gerenciada(db, usuario, loja_id, bloquear=True)
    vinculo = stripe.vinculo(db, loja, cfg)
    if not cfg.pagamentos or not stripe.loja_no_escopo(loja_id) or not vinculo or not stripe.titular_ativo(db, loja):
        raise HTTPException(409, 'O Apple Pay via Stripe ainda não está disponível para esta loja.')
    try:
        if not stripe.conta_pronta(await stripe.conta_stripe(cfg, vinculo.conta)):
            raise HTTPException(409, 'A Stripe ainda precisa liberar os pagamentos e repasses da loja.')
        dominio = await stripe.registrar_dominio_pagamento(cfg, vinculo.conta, cfg.dominio)
    except (httpx.HTTPError, ValueError) as exc:
        raise stripe.erro_stripe() from exc
    vinculo.dominio_id = dominio['id']
    db.commit()
    return {'apple_pay': True}
