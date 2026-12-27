import logging
import os
import requests

import jwt
from fastapi import APIRouter, HTTPException, Depends
from fastapi import Request
from fastapi.responses import RedirectResponse
from urllib.parse import parse_qsl, urlencode
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.database import get_db

from datetime import datetime, timedelta
from secrets import randbelow, token_urlsafe

from app.models.cliente import Cliente
from app.models.clienteidentidadesocial import ClienteIdentidadeSocial
from app.models.usuario import Usuario
from app.models.usuariosenha import UsuarioSenha
from app.models.organizacao import Organizacao
from app.schemas.auth import (
    ClienteRegister, ClienteLogin, ClienteLoginSocial, ClientePublic, UserLogin,
    EsqueciSenhaUsuarioRequest, RedefinirSenhaUsuarioRequest,
)
from app.core.security import hash_senha, verificar_senha, criar_jwt, get_usuario_logado
from app.services.email_service import enviar_email_codigo
from app.services.usuarios_operacionais import (
    CARGOS_COM_IDENTIFICACAO,
    eh_login_operacional_do_caixa,
)

from passlib.exc import UnknownHashError

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

_APPLE_ISSUER = 'https://appleid.apple.com'
_APPLE_KEYS = jwt.PyJWKClient('https://appleid.apple.com/auth/keys')


@router.post('/apple/android/callback', include_in_schema=False)
async def apple_android_callback(request: Request):
    """Reencaminha o resultado Apple ao aplicativo Android, sem registrá-lo."""
    if 'application/x-www-form-urlencoded' not in request.headers.get('content-type', ''):
        raise HTTPException(status_code=415, detail='Formato inválido.')
    body = await request.body()
    if len(body) > 32768:
        raise HTTPException(status_code=413, detail='Resposta muito grande.')
    try:
        params = parse_qsl(body.decode('utf-8'), keep_blank_values=True, max_num_fields=20)
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(status_code=400, detail='Resposta inválida.')
    allowed = {'code', 'id_token', 'state', 'user', 'error'}
    if any(key not in allowed for key, _ in params) or len({k for k, _ in params}) != len(params):
        raise HTTPException(status_code=400, detail='Resposta inválida.')
    url = 'intent://callback?' + urlencode(params) + '#Intent;package=br.com.clubbar.cliente;scheme=signinwithapple;end'
    return RedirectResponse(url, status_code=303, headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})


def _valores_de_ambiente(nome: str) -> list[str]:
    return [valor.strip() for valor in os.getenv(nome, '').split(',') if valor.strip()]


@router.get('/social-config')
def obter_configuracao_social():
    """Expõe somente a configuração pública necessária ao login social web."""
    client_ids = _valores_de_ambiente('GOOGLE_OAUTH_CLIENT_IDS')
    return {'google_client_id': client_ids[0] if client_ids else ''}


def _validar_google(id_token: str | None, access_token: str | None) -> tuple[str, str]:
    client_ids = _valores_de_ambiente('GOOGLE_OAUTH_CLIENT_IDS')
    # Cliente web do projeto Firebase usado pelo login do aplicativo Android.
    client_ids += _valores_de_ambiente('GOOGLE_ANDROID_OAUTH_CLIENT_IDS') or [
        '495413135257-5seomcf9qirheq60iojbf4k5k16bnb9s.apps.googleusercontent.com'
    ]
    if not client_ids:
        raise HTTPException(status_code=503, detail='Login com Google não configurado.')

    try:
        if not id_token and access_token:
            resposta = requests.get(
                'https://oauth2.googleapis.com/tokeninfo',
                params={'access_token': access_token},
                timeout=10,
            )
            resposta.raise_for_status()
            dados = resposta.json()
            if dados.get('aud') not in client_ids:
                raise ValueError('Client ID Google inválido.')
            if dados.get('email_verified') not in {'true', True}:
                raise ValueError('E-mail Google não confirmado.')
            return str(dados['sub']), str(dados['email']).lower().strip()

        if not id_token:
            raise ValueError('Token Google ausente.')
        dados = google_id_token.verify_oauth2_token(
            id_token,
            google_requests.Request(),
            audience=client_ids,
        )
        if dados.get('iss') not in {'accounts.google.com', 'https://accounts.google.com'}:
            raise ValueError('Emissor Google inválido.')
        if dados.get('email_verified') is not True:
            raise ValueError('E-mail Google não confirmado.')
        subject = str(dados['sub'])
        email = str(dados['email']).lower().strip()
        return subject, email
    except HTTPException:
        raise
    except Exception as erro:
        logger.warning('Token Google recusado: %s', erro)
        raise HTTPException(status_code=401, detail='Não foi possível validar a conta Google.')


def _validar_apple(id_token: str) -> tuple[str, str | None]:
    service_ids = _valores_de_ambiente('APPLE_SERVICE_IDS')
    if not service_ids:
        raise HTTPException(status_code=503, detail='Login com Apple não configurado.')

    try:
        chave = _APPLE_KEYS.get_signing_key_from_jwt(id_token)
        dados = jwt.decode(
            id_token,
            chave.key,
            algorithms=['RS256'],
            audience=service_ids,
            issuer=_APPLE_ISSUER,
            options={'require': ['exp', 'iat', 'sub']},
        )
        email = dados.get('email')
        email_confirmado = dados.get('email_verified')
        if email and email_confirmado not in (True, 'true'):
            raise ValueError('E-mail Apple não confirmado.')
        return str(dados['sub']), str(email).lower().strip() if email else None
    except HTTPException:
        raise
    except Exception as erro:
        logger.warning('Token Apple recusado: %s', erro)
        raise HTTPException(status_code=401, detail='Não foi possível validar a conta Apple.')


def _resposta_login_cliente(cli: Cliente) -> dict:
    token = criar_jwt(
        {'sub': str(cli.cliente_id), 'role': 'cliente'},
        expires_delta=timedelta(days=1000),
    )
    return {
        'access_token': token,
        'token_type': 'bearer',
        'cliente': {
            'cliente_id': cli.cliente_id,
            'nmcliente': cli.nmcliente,
            'emailcliente': cli.emailcliente,
            'emailconf': cli.emailconf,
        },
    }


def _cpf_valido(cpf: str) -> bool:
    if len(cpf) != 11 or len(set(cpf)) == 1:
        return False

    for tamanho in (9, 10):
        soma = sum(
            int(cpf[indice]) * (tamanho + 1 - indice)
            for indice in range(tamanho)
        )
        digito = (soma * 10) % 11
        if digito == 10:
            digito = 0
        if digito != int(cpf[tamanho]):
            return False

    return True

@router.post("/register_cliente")
def register_cliente(data: ClienteRegister, db: Session = Depends(get_db)):
    email = data.emailcliente.lower().strip()

    existe = db.query(Cliente).filter(Cliente.emailcliente == email).first()
    if existe:
        raise HTTPException(status_code=400, detail="E-mail já cadastrado")

    telefone = (data.nrtelcliente or "").strip()

    cpf = ''.join(filter(str.isdigit, data.nrcpfcliente or ""))

    if cpf and not _cpf_valido(cpf):
        raise HTTPException(status_code=422, detail="Informe um CPF válido.")

    if cpf:
        cliente_existente = (
            db.query(Cliente)
            .filter(Cliente.nrcpfcliente == cpf)
            .first()
        )
        if cliente_existente:
            raise HTTPException(
                status_code=400,
                detail="Já existe um cliente cadastrado com este CPF."
            )

    endereco = (data.endcliente or "").strip()
    numero = (data.nrendcliente or "").strip()
    bairro = (data.bairrocliente or "").strip()
    cidade = (data.cidadecliente or "").strip()
    uf = (data.ufcliente or "").strip().upper()
    cep = ''.join(filter(str.isdigit, data.cepcliente or ""))
    endereco_informado = any((endereco, numero, bairro, cidade, uf, cep))

    if endereco_informado and (
        not all((endereco, numero, bairro, cidade))
        or len(uf) != 2
        or len(cep) != 8
    ):
        raise HTTPException(
            status_code=422,
            detail="Informe o endereço completo ou deixe todos os campos de endereço em branco.",
        )

    cli = Cliente(
        nmcliente=(data.nmcliente or "").strip(),
        emailcliente=email,
        senhahashcli=hash_senha(data.senhahashcli),
        nrtelcliente=telefone or None,
        nrcpfcliente=cpf or None,
        endcliente=endereco or None,
        nrendcliente=numero or None,
        complcliente=(data.complcliente or "").strip() or None,
        bairrocliente=bairro or None,
        cepcliente=cep or None,
        cidadecliente=cidade or None,
        ufcliente=uf or None,
    )

    db.add(cli)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.query(Cliente).filter(Cliente.nrcpfcliente == cpf).first():
            raise HTTPException(
                status_code=400,
                detail="Já existe um cliente cadastrado com este CPF.",
            )
        raise HTTPException(
            status_code=400,
            detail="Já existe um cliente cadastrado com estes dados.",
        )
    db.refresh(cli)

    token = criar_jwt(
        {"sub": str(cli.cliente_id), "role": "cliente"},
        expires_delta=timedelta(days=1000),
    )

    return {
        "access_token": token,
        "cliente": {
            "cliente_id": cli.cliente_id,
            "nmcliente": cli.nmcliente,
            "emailcliente": cli.emailcliente,
            "emailconf": cli.emailconf,
        },
    }

@router.post("/login")
def login(data: ClienteLogin, db: Session = Depends(get_db)):

    email = data.email.lower().strip()

    cli = db.query(Cliente).filter(Cliente.emailcliente == email).first()
    if not cli:
        raise HTTPException(
            status_code=404,
            detail="E-mail digitado não encontrado. Verifique o e-mail informado.",
        )

    if cli.sitcliente != "ATIVO":
        raise HTTPException(status_code=403, detail="Cliente inativo")

    if not verificar_senha(data.senha, cli.senhahashcli):
        raise HTTPException(
            status_code=401,
            detail="Senha não está correta. Verifique e tente novamente.",
        )

    return _resposta_login_cliente(cli)


@router.post('/login-social')
def login_social(data: ClienteLoginSocial, db: Session = Depends(get_db)):
    """Autentica um cliente já cadastrado por uma identidade social validada."""
    if data.provedor == 'google':
        subject, email = _validar_google(data.id_token, data.access_token)
    else:
        if not data.id_token:
            raise HTTPException(status_code=401, detail='Token Apple ausente.')
        subject, email = _validar_apple(data.id_token)

    identidade = (
        db.query(ClienteIdentidadeSocial)
        .filter(
            ClienteIdentidadeSocial.provedor == data.provedor,
            ClienteIdentidadeSocial.subject == subject,
        )
        .first()
    )

    if identidade:
        cli = db.query(Cliente).filter(Cliente.cliente_id == identidade.cliente_id).first()
        if not cli:
            raise HTTPException(status_code=401, detail='Conta social sem cliente vinculado.')
        if cli.sitcliente == 'EXCLUIDO':
            # Versões antigas não removiam esse vínculo ao excluir a conta.
            # Só o descartamos após uma autenticação social válida e com email
            # verificado, para criar uma conta nova sem reativar a anterior.
            if not email:
                raise HTTPException(status_code=409, detail='Não foi possível obter o e-mail da conta social. Tente novamente ou procure o suporte.')
            db.delete(identidade)
            db.flush()
            identidade = None
    if not identidade:
        if not email:
            raise HTTPException(
                status_code=409,
                detail=(
                    'A Apple não forneceu um e-mail para localizar o cadastro. '
                    'Use a conta Apple que compartilha o e-mail já cadastrado no Clubbar '
                    'ou entre com e-mail e senha.'
                ),
            )
        cli = db.query(Cliente).filter(Cliente.emailcliente == email).first()
        if cli and cli.sitcliente != 'ATIVO':
            raise HTTPException(status_code=403, detail='Cliente inativo')
        if not cli:
            nome_social = email.split('@', 1)[0].replace('.', ' ').replace('_', ' ').strip()
            cli = Cliente(
                nmcliente=nome_social[:120] or 'Cliente Clubbar',
                emailcliente=email,
                senhahashcli=hash_senha(token_urlsafe(32)),
                sitcliente='ATIVO',
                emailconf='S',
            )
            db.add(cli)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                cli = db.query(Cliente).filter(Cliente.emailcliente == email).first()
                if not cli:
                    raise HTTPException(status_code=409, detail='Não foi possível criar o cliente social.')
                if cli.sitcliente != 'ATIVO':
                    raise HTTPException(status_code=403, detail='Cliente inativo')
        identidade = ClienteIdentidadeSocial(
            cliente_id=cli.cliente_id,
            provedor=data.provedor,
            subject=subject,
            email=email,
        )
        db.add(identidade)
        cli.emailconf = 'S'
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail='Esta conta social já está vinculada a outro cliente.')

    if cli.sitcliente != 'ATIVO':
        raise HTTPException(status_code=403, detail='Cliente inativo')

    return _resposta_login_cliente(cli)


@router.post("/loginuser")
def loginuser(data: UserLogin, db: Session = Depends(get_db)):
    consulta = (
        db.query(Usuario, Organizacao.nmorganizacao)
        .outerjoin(
            Organizacao,
            Organizacao.organizacao_id == Usuario.organizacao_id,
        )
    )
    if data.identificacao is not None:
        consulta = consulta.filter(
            Usuario.identificacao == data.identificacao.lower(),
            Usuario.dscargo.in_(CARGOS_COM_IDENTIFICACAO),
        )
        erro_login = "Identificação ou senha inválida"
    else:
        consulta = consulta.filter(Usuario.emailuser == data.email.lower().strip())
        erro_login = "E-mail ou senha inválidos"
    row = consulta.first()

    if not row:
        raise HTTPException(status_code=401, detail=erro_login)

    user, nmorganizacao = row

    if user.situsuario != "ATIVO":
        raise HTTPException(status_code=403, detail="Usuário inativo")

    try:
        ok = verificar_senha(data.senha, user.senhahashuser)
    except UnknownHashError:
        raise HTTPException(
            status_code=401,
            detail=erro_login,
        )

    if not ok:
        raise HTTPException(status_code=401, detail=erro_login)

    token = criar_jwt(
        {
            "sub": str(user.usuario_id),
            "role": "usuario",
            "dscargo": user.dscargo,
            "organizacao_id": user.organizacao_id,
            "loja_id": user.loja_id,
        },
        expires_delta=timedelta(days=1000),
    )

    return {
        "access_token": token,
        "token_type": "bearer",

        "usuario_id": user.usuario_id,
        "nmusuario": user.nmusuario,
        "emailuser": user.emailuser,
        "identificacao": user.identificacao,

        "loja_id": user.loja_id,
        "organizacao_id": user.organizacao_id,
        "nmorganizacao": nmorganizacao or "",

        "dscargo": user.dscargo,
    }

@router.post("/esqueci-senha-user")
def esqueci_senha_usuario(
    data: EsqueciSenhaUsuarioRequest,
    db: Session = Depends(get_db),
):
    email = data.email.lower().strip()
    mensagem = (
        "Se o e-mail estiver cadastrado, enviaremos um código de recuperação. "
        "Verifique também sua caixa de spam."
    )
    if eh_login_operacional_do_caixa(email):
        return {"message": mensagem}
    usuario = db.query(Usuario).filter(Usuario.emailuser == email).first()
    if not usuario or usuario.dscargo in CARGOS_COM_IDENTIFICACAO:
        return {"message": mensagem}

    codigo = f"{randbelow(1_000_000):06d}"
    agora = datetime.now()
    db.query(UsuarioSenha).filter(
        UsuarioSenha.usuario_id == usuario.usuario_id,
        UsuarioSenha.usado == "N",
    ).update({"usado": "S"}, synchronize_session=False)
    db.add(UsuarioSenha(
        usuario_id=usuario.usuario_id,
        codigohash=hash_senha(codigo),
        expiracao=agora + timedelta(minutes=15),
        usado="N",
        dtcriacao=agora,
    ))
    db.flush()
    try:
        enviar_email_codigo(usuario.emailuser, codigo)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"message": mensagem}


@router.post("/redefinir-senha-user")
def redefinir_senha_usuario(
    data: RedefinirSenhaUsuarioRequest,
    db: Session = Depends(get_db),
):
    email = data.email.lower().strip()
    if eh_login_operacional_do_caixa(email):
        raise HTTPException(status_code=400, detail="Código inválido ou expirado.")
    usuario = db.query(Usuario).filter(Usuario.emailuser == email).first()
    if not usuario or usuario.dscargo in CARGOS_COM_IDENTIFICACAO:
        raise HTTPException(status_code=400, detail="Código inválido ou expirado.")

    registros = db.query(UsuarioSenha).filter(
        UsuarioSenha.usuario_id == usuario.usuario_id,
        UsuarioSenha.usado == "N",
    ).order_by(UsuarioSenha.usuariosenha_id.desc()).limit(5).all()
    agora = datetime.now()
    registro_valido = next((registro for registro in registros
        if registro.expiracao >= agora and verificar_senha(data.codigo, registro.codigohash)
    ), None)
    if registro_valido is None:
        raise HTTPException(status_code=400, detail="Código inválido ou expirado.")

    usuario.senhahashuser = hash_senha(data.nova_senha)
    registro_valido.usado = "S"
    db.query(UsuarioSenha).filter(
        UsuarioSenha.usuario_id == usuario.usuario_id,
        UsuarioSenha.usado == "N",
    ).update({"usado": "S"}, synchronize_session=False)
    db.commit()
    return {"message": "Senha redefinida com sucesso."}

@router.get("/debug/hora")
def debug_hora():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return {
        "server_now": str(datetime.now()),
        "br_now": str(datetime.now(ZoneInfo("America/Sao_Paulo"))),
    }
