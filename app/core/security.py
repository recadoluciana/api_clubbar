# app/core/security.py
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from passlib.context import CryptContext
from jose import jwt
from jose.exceptions import ExpiredSignatureError, JWTError

from app.core.config import JWT_SECRET, JWT_EXPIRES_MIN
from app.database import get_db
from app.models.cliente import Cliente
from sqlalchemy.orm import Session

pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

bearer_scheme = HTTPBearer(auto_error=False)  # <- não explode sozinho, a gente controla

def hash_senha(senha: str) -> str:
    return pwd_context.hash(senha)

def verificar_senha(senha: str, senha_hash: str) -> bool:
    return pwd_context.verify(senha, senha_hash)

def criar_jwt(payload: dict, expires_delta: timedelta | None = None) -> str:
    now = datetime.now(timezone.utc)

    data = {
        **payload,
        "iat": int(now.timestamp()),
    }

    # 👇 só adiciona exp se quiser expiração
    if expires_delta is not None:
        exp = now + expires_delta
        data["exp"] = int(exp.timestamp())

    return jwt.encode(data, JWT_SECRET, algorithm="HS256")


def verificar_jwt(token: str) -> dict:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        return payload
    except ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expirado")
    except JWTError:
        raise HTTPException(status_code=401, detail="Token inválido")


def _validar_cliente_ativo(payload: dict, db: Session) -> None:
    if payload.get("role") != "cliente":
        return
    try:
        cliente_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Token inválido")
    ativo = db.query(Cliente.cliente_id).filter(
        Cliente.cliente_id == cliente_id, Cliente.sitcliente == "ATIVO"
    ).first()
    if not ativo:
        raise HTTPException(status_code=401, detail="Sessão encerrada")


def get_usuario_logado(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> dict:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=403, detail="Não autenticado")

    token = credentials.credentials
    payload = verificar_jwt(token)

    # (opcional, mas eu recomendo) garante que tem "sub"
    if "sub" not in payload:
        raise HTTPException(status_code=404, detail="Token sem 'sub'")

    _validar_cliente_ativo(payload, db)
    return payload


def get_usuario_opcional(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> dict | None:
    """Retorna o usuário quando houver sessão, sem bloquear consultas públicas."""
    if not credentials or not credentials.credentials:
        return None
    payload = verificar_jwt(credentials.credentials)
    _validar_cliente_ativo(payload, db)
    return payload


def get_operador_logado(payload: dict = Depends(get_usuario_logado)) -> dict:
    if payload.get("role") != "operador":
        raise HTTPException(status_code=403, detail="Acesso exclusivo de operador Clubbar")
    return payload
