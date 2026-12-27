from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.usuario import Usuario
from app.schemas.usuario import UsuarioCreate, UsuarioUpdate, UsuarioOut
from app.core.security import hash_senha
from app.core.security import get_usuario_logado
from app.core.permissoes_loja import (
    validar_escopo_loja_opcional,
    validar_gerenciamento_organizacao,
)
from app.models.loja import Loja
from app.models.itvenda import ItVenda
from app.services.usuarios_operacionais import (
    CARGOS_COM_IDENTIFICACAO,
    gerar_identificacao_operacional,
)


router = APIRouter(tags=["Usuários"])


CARGOS_VALIDOS = {
    "SUPERADMIN",
    "ADMIN",
    "MANAGER",
    "CASHIER",
    "TOTEM",
    "BARMAN",
    "WAITER",
    "TICKETMAN",
    "MOTOBOY",
}
CARGOS_SEM_LOJA = {"SUPERADMIN", "ADMIN"}
CARGOS_COM_LOJA_OBRIGATORIA = {
    "MANAGER",
    "CASHIER",
    "TOTEM",
    "BARMAN",
    "WAITER",
    "TICKETMAN",
    "MOTOBOY",
}


def _normalizar_email(email: str) -> str:
    return email.strip().lower()


def _normalizar_cargo(cargo: str) -> str:
    return cargo.strip().upper()


def _validar_cargo(cargo: str) -> str:
    cargo_normalizado = _normalizar_cargo(cargo)

    if cargo_normalizado not in CARGOS_VALIDOS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cargo inválido.",
        )

    return cargo_normalizado


def _validar_loja_da_organizacao(
    db: Session,
    *,
    organizacao_id: int,
    loja_id: int | None,
) -> Loja | None:
    if loja_id is None:
        return

    loja = (
        db.query(Loja)
        .filter(
            Loja.loja_id == loja_id,
            Loja.organizacao_id == organizacao_id,
        )
        .first()
    )

    if not loja:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A loja informada não pertence a esta organização.",
        )
    return loja


def _validar_email_disponivel(
    db: Session, email: str, usuario_id: int | None = None,
) -> None:
    consulta = db.query(Usuario.usuario_id).filter(Usuario.emailuser == email)
    if usuario_id is not None:
        consulta = consulta.filter(Usuario.usuario_id != usuario_id)
    if consulta.first():
        raise HTTPException(status_code=400, detail="Já existe um usuário com este e-mail.")


def _salvar_usuario(db: Session, usuario: Usuario, loja: Loja | None) -> Usuario:
    try:
        if usuario.dscargo in CARGOS_COM_IDENTIFICACAO and not usuario.identificacao:
            db.flush()
            usuario.identificacao = gerar_identificacao_operacional(
                usuario.dscargo, loja.nmloja if loja else "", usuario.usuario_id,
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409, detail="Já existe um usuário com este acesso.",
        ) from exc
    db.refresh(usuario)
    return usuario


def _validar_vinculo_cargo_loja(cargo: str, loja_id: int | None) -> None:
    if cargo in CARGOS_SEM_LOJA and loja_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="SUPERADMIN e ADMIN nao podem estar vinculados a uma loja.",
        )
    if cargo in CARGOS_COM_LOJA_OBRIGATORIA and loja_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Manager e cargos operacionais devem estar vinculados a uma loja.",
        )


@router.get(
    "/organizacoes/{organizacao_id}/usuarios",
    response_model=list[UsuarioOut],
)
def listar_usuarios_por_organizacao(
    organizacao_id: int,
    usuario_logado: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    validar_gerenciamento_organizacao(usuario_logado, organizacao_id)
    consulta = db.query(Usuario).filter(Usuario.organizacao_id == organizacao_id)
    loja_usuario = usuario_logado.get("loja_id")
    if loja_usuario is not None:
        consulta = consulta.filter(Usuario.loja_id == int(loja_usuario))
    usuarios = (
        consulta
        .order_by(
            Usuario.usuario_id.asc(),
            Usuario.nmusuario.asc(),
        )
        .all()
    )

    return usuarios


@router.post(
    "/organizacoes/{organizacao_id}/usuarios",
    response_model=UsuarioOut,
    status_code=status.HTTP_201_CREATED,
)
def criar_usuario_por_organizacao(
    organizacao_id: int,
    payload: UsuarioCreate,
    usuario_logado: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    validar_escopo_loja_opcional(
        usuario_logado, organizacao_id, payload.loja_id
    )
    nome = payload.nmusuario.strip()
    cargo = _validar_cargo(
        payload.dscargo or "BARMAN",
    )
    if cargo == "SUPERADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SUPERADMIN somente pode ser criado na conversão de um lead em parceiro.",
        )

    if not nome:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe o nome do usuário.",
        )

    _validar_vinculo_cargo_loja(cargo, payload.loja_id)
    loja = _validar_loja_da_organizacao(
        db,
        organizacao_id=organizacao_id,
        loja_id=payload.loja_id,
    )

    email = None
    if cargo not in CARGOS_COM_IDENTIFICACAO:
        if not payload.emailuser:
            raise HTTPException(status_code=422, detail="Informe o e-mail do usuário.")
        email = _normalizar_email(payload.emailuser)
        _validar_email_disponivel(db, email)

    novo = Usuario(
        organizacao_id=organizacao_id,
        loja_id=payload.loja_id,
        nmusuario=nome,
        emailuser=email,
        senhahashuser=hash_senha(
            payload.senha,
        ),
        dscargo=cargo,
        situsuario=(
            payload.situsuario or "ATIVO"
        ).strip().upper(),
    )

    db.add(novo)
    return _salvar_usuario(db, novo, loja)


@router.put(
    "/organizacoes/{organizacao_id}/usuarios/{usuario_id}",
    response_model=UsuarioOut,
)
def atualizar_usuario_por_organizacao(
    organizacao_id: int,
    usuario_id: int,
    payload: UsuarioUpdate,
    usuario_logado: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    usuario = (
        db.query(Usuario)
        .filter(
            Usuario.usuario_id == usuario_id,
            Usuario.organizacao_id == organizacao_id,
        )
        .first()
    )

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuário não encontrado para esta organização.",
        )

    is_superadmin_alvo = usuario.dscargo.strip().upper() == "SUPERADMIN"
    is_proprio_superadmin = (
        is_superadmin_alvo
        and str(usuario_logado.get("dscargo") or "").strip().upper() == "SUPERADMIN"
        and int(usuario_logado.get("sub") or 0) == usuario.usuario_id
    )
    if is_superadmin_alvo and not is_proprio_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Somente o próprio SUPERADMIN pode alterar o seu cadastro.",
        )

    loja_final = (
        payload.loja_id
        if "loja_id" in payload.model_fields_set
        else usuario.loja_id
    )
    validar_escopo_loja_opcional(
        usuario_logado, organizacao_id, loja_final
    )

    cargo_final = _validar_cargo(payload.dscargo) if payload.dscargo else usuario.dscargo
    if cargo_final == "SUPERADMIN" and not is_superadmin_alvo:
        raise HTTPException(
            status_code=403,
            detail="Não é permitido promover um usuário para SUPERADMIN.",
        )
    if is_superadmin_alvo and cargo_final != "SUPERADMIN":
        raise HTTPException(
            status_code=403, detail="O cargo do SUPERADMIN não pode ser alterado.",
        )
    _validar_vinculo_cargo_loja(cargo_final, loja_final)
    loja = _validar_loja_da_organizacao(
        db, organizacao_id=organizacao_id, loja_id=loja_final,
    )
    cargo_operacional_anterior = usuario.dscargo in CARGOS_COM_IDENTIFICACAO
    if cargo_final in CARGOS_COM_IDENTIFICACAO:
        if not cargo_operacional_anterior:
            usuario.emailuser = None
    else:
        if payload.emailuser is not None:
            email = _normalizar_email(payload.emailuser)
            _validar_email_disponivel(db, email, usuario_id)
            usuario.emailuser = email
        elif cargo_operacional_anterior or not usuario.emailuser:
            raise HTTPException(status_code=422, detail="Informe o e-mail do usuário.")
        usuario.identificacao = None
    usuario.loja_id = loja_final
    usuario.dscargo = cargo_final

    # ---------------------------------------------------------
    # NOME
    # ---------------------------------------------------------

    if payload.nmusuario is not None:
        nome = payload.nmusuario.strip()

        if not nome:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Informe o nome do usuário.",
            )

        usuario.nmusuario = nome

    # ---------------------------------------------------------
    # STATUS
    # ---------------------------------------------------------

    if payload.situsuario is not None:
        usuario.situsuario = (
            payload.situsuario
            .strip()
            .upper()
        )

    # ---------------------------------------------------------
    # SENHA
    # ---------------------------------------------------------

    if (
        payload.senha is not None
        and payload.senha.strip()
    ):
        usuario.senhahashuser = hash_senha(
            payload.senha.strip(),
        )

    return _salvar_usuario(db, usuario, loja)


@router.delete(
    "/organizacoes/{organizacao_id}/usuarios/{usuario_id}",
    status_code=status.HTTP_200_OK,
)
def deletar_usuario_por_organizacao(
    organizacao_id: int,
    usuario_id: int,
    usuario_logado: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    usuario = (
        db.query(Usuario)
        .filter(
            Usuario.usuario_id == usuario_id,
            Usuario.organizacao_id == organizacao_id,
        )
        .first()
    )

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuário não encontrado para esta organização.",
        )

    validar_escopo_loja_opcional(
        usuario_logado, organizacao_id, usuario.loja_id
    )

    if usuario.dscargo == "SUPERADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="O usuário SUPERADMIN não pode ser excluído pelo cadastro de usuários.",
        )

    possui_entregas = (
        db.query(ItVenda.itvenda_id)
        .filter(ItVenda.userentregaitvenda == usuario_id)
        .first()
        is not None
    )
    if possui_entregas:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Este usuário não pode ser excluído porque possui entregas "
                "registradas. Altere o status para inativo para bloquear o acesso."
            ),
        )

    try:
        db.delete(usuario)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Este usuário possui registros vinculados e não pode ser excluído. "
                "Altere o status para inativo para bloquear o acesso."
            ),
        )

    return {
        "detail": "Usuário excluído com sucesso."
    }


@router.get(
    "/usuarios/{usuario_id}/loja",
)
def buscar_loja_usuario(
    usuario_id: int,
    db: Session = Depends(get_db),
):
    resultado = (
        db.query(
            Usuario,
            Loja,
        )
        .join(
            Loja,
            Loja.loja_id == Usuario.loja_id,
        )
        .filter(
            Usuario.usuario_id == usuario_id,
        )
        .first()
    )

    if not resultado:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Loja do usuário não encontrada.",
        )

    usuario, loja = resultado

    return {
        "usuario_id": usuario.usuario_id,
        "loja_id": loja.loja_id,
        "nmloja": loja.nmloja or "",
        "urllogoloja": loja.urllogoloja or "",
    }
