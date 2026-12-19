import hmac
import secrets
import unicodedata

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy import select
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel, Field

from app.database import get_db
from app.models.carrinho import Carrinho
from app.models.cliente import Cliente
from app.models.cliente_email_confirmacao import ClienteEmailConfirmacao
from app.models.mercado_pago_dados_cartao import MercadoPagoDadosCartao
from app.models.clienteasaas import ClienteAsaas
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.schemas.cliente import (
    AlterarSenhaClienteRequest,
    ClienteCpfInicial,
    ClienteEnderecoCobrancaUpdate,
    ClientePerfilUpdate,
    ExcluirContaClienteRequest,
)
from app.core.security import get_usuario_logado, verificar_senha, hash_senha
from app.core.config import JWT_SECRET
from app.core.cliente_auth import exigir_cliente_autenticado
from app.services.email_service import enviar_confirmacao_email_cliente
from app.services.exclusao_cliente_service import remover_dados_historicos

router = APIRouter(prefix="/clientes", tags=["Clientes"])
_VALIDADE_CONFIRMACAO = timedelta(minutes=10)
_INTERVALO_REENVIO = timedelta(minutes=1)
_TENTATIVAS_CONFIRMACAO = 5


class ConfirmarEmailRequest(BaseModel):
    codigo: str = Field(min_length=8, max_length=8, pattern=r'^[0-9]{8}$')


def _cliente_ativo_para_atualizar(usuario: dict, db: Session) -> Cliente:
    try:
        cliente_id = int(usuario['sub'])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(403, 'Cliente inválido.') from exc
    exigir_cliente_autenticado(usuario, cliente_id)
    cliente = db.scalar(
        select(Cliente).where(
            Cliente.cliente_id == cliente_id, Cliente.sitcliente == 'ATIVO',
        ).with_for_update()
    )
    if cliente is None:
        raise HTTPException(403, 'Cliente indisponível.')
    return cliente


def _hash_codigo_email(cliente: Cliente, codigo: str) -> str:
    dados = f'confirmar-email:{cliente.cliente_id}:{cliente.emailcliente}:{codigo}'
    return hmac.digest(JWT_SECRET.encode(), dados.encode(), 'sha256').hex()


@router.post('/me/confirmacao-email')
def solicitar_confirmacao_email(
    usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    cliente = _cliente_ativo_para_atualizar(usuario, db)
    if cliente.emailconf == 'S':
        return {'confirmado': True}

    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    pedido = db.get(ClienteEmailConfirmacao, cliente.cliente_id, with_for_update=True)
    if pedido and agora - pedido.enviado_em < _INTERVALO_REENVIO:
        raise HTTPException(429, 'Aguarde um minuto antes de pedir outro código.')
    if pedido is None:
        pedido = ClienteEmailConfirmacao(cliente_id=cliente.cliente_id)
        db.add(pedido)

    codigo = f'{secrets.randbelow(100_000_000):08d}'
    email = cliente.emailcliente
    pedido.token_hash = _hash_codigo_email(cliente, codigo)
    pedido.enviado_em = agora
    pedido.tentativas = 0
    db.commit()
    enviar_confirmacao_email_cliente(email, codigo)
    return {'confirmado': False}


@router.post('/me/confirmacao-email/verificar')
def verificar_confirmacao_email(
    payload: ConfirmarEmailRequest,
    usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db),
):
    cliente = _cliente_ativo_para_atualizar(usuario, db)
    if cliente.emailconf == 'S':
        return {'confirmado': True}
    pedido = db.get(ClienteEmailConfirmacao, cliente.cliente_id, with_for_update=True)
    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    if (
        pedido is None
        or agora - pedido.enviado_em >= _VALIDADE_CONFIRMACAO
        or pedido.tentativas >= _TENTATIVAS_CONFIRMACAO
    ):
        raise HTTPException(400, 'Solicite um novo código de confirmação.')
    if not hmac.compare_digest(pedido.token_hash, _hash_codigo_email(cliente, payload.codigo)):
        pedido.tentativas += 1
        db.commit()
        raise HTTPException(400, 'Código de confirmação incorreto.')

    cliente.emailconf = 'S'
    db.delete(pedido)
    db.commit()
    return {'confirmado': True}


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


@router.put("/me/alterar_senha")
def alterar_minha_senha(
    payload: AlterarSenhaClienteRequest,
    usuario_logado: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    try:
        cliente_id = int(usuario_logado["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Token inválido")

    cliente = (
        db.query(Cliente)
        .filter(Cliente.cliente_id == cliente_id)
        .first()
    )

    if not cliente:
        raise HTTPException(status_code=404, detail="Cliente não encontrado")

    if not verificar_senha(payload.senha_atual, cliente.senhahashcli):
        raise HTTPException(
            status_code=400,
            detail="A senha atual informada está incorreta. Verifique e tente novamente.",
        )

    if payload.senha_atual == payload.nova_senha:
        raise HTTPException(
            status_code=400,
            detail="A nova senha deve ser diferente da senha atual.",
        )

    if len(payload.nova_senha) < 6:
        raise HTTPException(
            status_code=400,
            detail="A nova senha deve conter pelo menos 6 caracteres.",
        )

    cliente.senhahashcli = hash_senha(payload.nova_senha)

    db.commit()

    return {"message": "Senha alterada com sucesso"}


@router.get("/me")
def perfil_cliente(
    usuario=Depends(get_usuario_logado),
    db: Session = Depends(get_db)
):
    role = usuario.get("role")
    sub = usuario.get("sub")

    if role != "cliente":
        raise HTTPException(status_code=403, detail="Acesso permitido apenas para cliente")

    cliente_id = int(sub)

    cli = db.query(Cliente).filter(Cliente.cliente_id == cliente_id).first()
    if not cli:
        raise HTTPException(status_code=404, detail="Cliente não cadastrado")

    if cli.sitcliente != "ATIVO":
        raise HTTPException(status_code=403, detail="Cliente inativo")

    return {
        "cliente_id": cli.cliente_id,
        "nmcliente": cli.nmcliente,
        "emailcliente": cli.emailcliente,
        "email_confirmado": cli.emailconf == "S",
        "nrtelcliente": cli.nrtelcliente,
        "nrcpfcliente": cli.nrcpfcliente,
        "endcliente": cli.endcliente,
        "nrendcliente": cli.nrendcliente,
        "complcliente": cli.complcliente,
        "bairrocliente": cli.bairrocliente,
        "cepcliente": cli.cepcliente,
        "cidadecliente": cli.cidadecliente,
        "ufcliente": cli.ufcliente,
        "idcidadeibge": cli.idcidadeibge,
    }


@router.put('/me/cpf')
def preencher_cpf_cliente(
    payload: ClienteCpfInicial,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    cpf = payload.nrcpfcliente
    if not _cpf_valido(cpf):
        raise HTTPException(422, 'Informe um CPF válido.')

    cliente = _cliente_ativo_para_atualizar(usuario, db)
    cpf_atual = (cliente.nrcpfcliente or '').strip()
    if cpf_atual:
        return {'nrcpfcliente': cpf_atual}

    cliente.nrcpfcliente = cpf
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, 'Já existe outro cliente cadastrado com este CPF.') from exc
    return {'nrcpfcliente': cpf}


@router.put("/me")
def atualizar_perfil_cliente(
    payload: ClientePerfilUpdate,
    usuario=Depends(get_usuario_logado),
    db: Session = Depends(get_db)
):
    role = usuario.get("role")
    sub = usuario.get("sub")

    if role != "cliente":
        raise HTTPException(status_code=403, detail="Acesso permitido apenas para cliente")

    cliente_id = int(sub)

    cli = db.query(Cliente).filter(Cliente.cliente_id == cliente_id).with_for_update().first()
    if not cli:
        raise HTTPException(status_code=404, detail="Cliente não cadastrado")

    if cli.sitcliente != "ATIVO":
        raise HTTPException(status_code=403, detail="Cliente inativo")

    telefone = ''.join(filter(str.isdigit, payload.nrtelcliente or '')) or None
    cep = ''.join(filter(str.isdigit, payload.cepcliente or '')) or None

    if "nrcpfcliente" in payload.model_fields_set:
        cpf_informado = (payload.nrcpfcliente or '').strip()
        cpf = ''.join(digito for digito in cpf_informado if digito in '0123456789')

        if cpf_informado and not _cpf_valido(cpf):
            raise HTTPException(status_code=422, detail="Informe um CPF válido.")

        if cpf and db.query(Cliente).filter(
            Cliente.nrcpfcliente == cpf,
            Cliente.cliente_id != cliente_id,
        ).first():
            raise HTTPException(
                status_code=400,
                detail="Já existe outro cliente cadastrado com este CPF.",
            )

        cli.nrcpfcliente = cpf or None

    cli.nmcliente = payload.nmcliente.strip()
    cli.nrtelcliente = telefone
    cli.endcliente = payload.endcliente.strip() if payload.endcliente else None
    cli.nrendcliente = payload.nrendcliente.strip() if payload.nrendcliente else None
    cli.complcliente = payload.complcliente.strip() if payload.complcliente else None
    cli.bairrocliente = payload.bairrocliente.strip() if payload.bairrocliente else None
    cli.cepcliente = cep
    cli.cidadecliente = payload.cidadecliente.strip() if payload.cidadecliente else None
    cli.ufcliente = payload.ufcliente.strip().upper() if payload.ufcliente else None
    cli.idcidadeibge = payload.idcidadeibge

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Já existe outro cliente cadastrado com este CPF.",
        )

    return {
        "message": "Dados atualizados com sucesso",
        "cliente_id": cli.cliente_id,
        "nmcliente": cli.nmcliente,
        "emailcliente": cli.emailcliente,
        "nrtelcliente": cli.nrtelcliente,
        "nrcpfcliente": cli.nrcpfcliente,
        "endcliente": cli.endcliente,
        "nrendcliente": cli.nrendcliente,
        "complcliente": cli.complcliente,
        "bairrocliente": cli.bairrocliente,
        "cepcliente": cli.cepcliente,
        "cidadecliente": cli.cidadecliente,
        "ufcliente": cli.ufcliente,
        "idcidadeibge": cli.idcidadeibge,
    }


@router.delete("/me", status_code=204)
def excluir_minha_conta(
    payload: ExcluirContaClienteRequest,
    usuario=Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Exclui o acesso e anonimiza os dados pessoais do cliente."""
    if usuario.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso permitido apenas para cliente")

    cliente_id = int(usuario.get("sub") or 0)
    cliente = db.query(Cliente).filter(Cliente.cliente_id == cliente_id).with_for_update().first()
    if not cliente:
        raise HTTPException(status_code=404, detail="Cliente não encontrado")
    if cliente.sitcliente != "ATIVO":
        raise HTTPException(status_code=403, detail="Cliente inativo")
    if payload.primeiro_nome is not None:
        nome_informado = unicodedata.normalize('NFKC', payload.primeiro_nome).strip().casefold()
        partes_nome = unicodedata.normalize('NFKC', cliente.nmcliente or '').split()
        nome_cadastrado = partes_nome[0].casefold() if partes_nome else ''
        if not nome_cadastrado or nome_informado != nome_cadastrado:
            raise HTTPException(status_code=400, detail="O primeiro nome informado não corresponde ao cadastro.")
    elif not payload.senha_atual or not verificar_senha(payload.senha_atual, cliente.senhahashcli):
        # Mantém compatibilidade com as versões antigas já instaladas.
        raise HTTPException(status_code=400, detail="A confirmação informada está incorreta.")

    remover_dados_historicos(db, cliente)
    vendas_cliente = select(Venda.venda_id).where(Venda.cliente_id == cliente_id)
    # Invalida os itens ainda não utilizados sem criar estorno financeiro.
    db.query(ItVenda).filter(
        ItVenda.venda_id.in_(vendas_cliente), ItVenda.sititvenda == 'ATIVO',
        (ItVenda.identregaitvenda.is_(None)) | (ItVenda.identregaitvenda != 'SIM'),
    ).update({ItVenda.sititvenda: 'CANCELADO', ItVenda.dtcancelamento: datetime.now()}, synchronize_session=False)

    # Itens pendentes não poderão ser reutilizados após o encerramento.
    db.query(Carrinho).filter(
        Carrinho.cliente_id == cliente_id,
        Carrinho.sitcarrinho == "ABERTO",
    ).update({Carrinho.sitcarrinho: "FECHADO"}, synchronize_session=False)

    # Remove o vínculo local com o intermediador de pagamento.
    db.query(ClienteAsaas).filter(
        ClienteAsaas.cliente_id == cliente_id,
    ).delete(synchronize_session=False)
    db.query(MercadoPagoDadosCartao).filter_by(cliente_id=cliente_id).delete(synchronize_session=False)
    db.query(ClienteEmailConfirmacao).filter_by(cliente_id=cliente_id).delete(synchronize_session=False)

    # Registros financeiros podem precisar ser mantidos por obrigação legal,
    # mas não devem conservar os dados de identificação da conta excluída.
    cliente.nmcliente = "Conta excluída"
    cliente.emailcliente = (
        f"conta-excluida-{cliente_id}-{secrets.token_hex(8)}@excluido.clubbar.invalid"
    )
    cliente.senhahashcli = hash_senha(secrets.token_urlsafe(32))
    cliente.sitcliente = "EXCLUIDO"
    cliente.emailconf = "N"
    cliente.nrtelcliente = None
    cliente.nrcpfcliente = None
    cliente.idclienteasaas = None
    cliente.endcliente = None
    cliente.nrendcliente = None
    cliente.complcliente = None
    cliente.bairrocliente = None
    cliente.cepcliente = None
    cliente.cidadecliente = None
    cliente.ufcliente = None
    cliente.idcidadeibge = None
    cliente.recebe_email_promocoes = False
    cliente.recebe_push_promocoes = False
    cliente.recebe_novidades_email = False
    db.commit()

    return Response(status_code=204)


@router.put("/me/endereco-cobranca")
def atualizar_endereco_cobranca(
    payload: ClienteEnderecoCobrancaUpdate,
    usuario=Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    if usuario.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso permitido apenas para cliente")

    cliente_id = int(usuario.get("sub") or 0)
    cli = db.query(Cliente).filter(Cliente.cliente_id == cliente_id).first()
    if not cli:
        raise HTTPException(status_code=404, detail="Cliente não encontrado")
    if cli.sitcliente != "ATIVO":
        raise HTTPException(status_code=403, detail="Cliente inativo")

    cep = ''.join(filter(str.isdigit, payload.cepcliente or ''))
    if len(cep) != 8:
        raise HTTPException(status_code=422, detail="Informe um CEP válido.")

    cli.endcliente = payload.endcliente.strip()
    cli.nrendcliente = payload.nrendcliente.strip()
    cli.complcliente = payload.complcliente.strip() if payload.complcliente else None
    cli.bairrocliente = payload.bairrocliente.strip()
    cli.cepcliente = cep
    cli.cidadecliente = payload.cidadecliente.strip()
    cli.ufcliente = payload.ufcliente.strip().upper()
    db.commit()

    return {"message": "Endereço de cobrança salvo com sucesso"}
