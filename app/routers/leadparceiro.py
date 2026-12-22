from app.services.lead_documento_service import tratar_integridade_documento
from app.services.condicoes_comerciais import REGRA_INICIO_PRAZOS, condicoes_posteriores
from app.services.prazo_condicoes_comerciais import (
    data_inicio_operacao,
    inicios_condicoes,
)
from app.services.contrato_automatico import (
    atualizar_contrato_pendente,
    contrato_base,
    garantir_contrato,
)
from app.services.endereco_lead import validar_cep_lead
from app.services.usuarios_operacionais import PERFIS_PADRAO, dominio_disponivel
import re
import secrets
import traceback
import unicodedata
from datetime import datetime

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.security import get_operador_logado
from app.core.security import hash_senha
from app.models.cidade import Cidade
from app.models.categoria import Categoria
from app.models.cardapio import CategoriaPadrao
from app.models.estado import Estado
from app.models.leadparceiro import LeadParceiro
from app.models.leadestabelecimento import LeadEstabelecimento
from app.schemas.leadparceiro import (
    LeadParceiroCreate,
    LeadParceiroOut,
    LeadParceiroCadastroOut,
    LeadParceiroUpdate,
    ConverterLeadParceiroIn,
    LeadEstabelecimentoCreate,
    LeadEstabelecimentoNovo,
    LeadEstabelecimentoUpdate,
    LeadEstabelecimentoOut,
)

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.leadparceiro import LeadParceiro
from app.models.loja import Loja
from app.models.organizacao import Organizacao
from app.models.usuario import Usuario
from app.models.titularfinanceiro import TitularFinanceiro
from app.models.contratolead import LeadEstabelecimentoContrato
from app.models.cobrancaimplantacao import CobrancaImplantacao
from app.models.leadmensagem import LeadMensagem
from app.services.portal_acesso_service import criar_acesso_portal
from app.services.email_service import (
    enviar_confirmacao_cadastro_lead,
    enviar_convite_parceiro,
    enviar_notificacao_interesse_suporte,
)
from app.utils.documento import (
    normalizar_cpf_cnpj,
    validar_documento_acesso,
    raiz_cnpj,
    tipo_estabelecimento_inferido,
)


CATEGORIAS_PADRAO = (
    "Cervejas",
    "Drinks",
    "Destilados",
    "Bebidas sem álcool",
    "Porções",
    "Lanches",
    "Combo",
    "Outros",
)


class EmailResponsavelJaCadastrado(HTTPException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail="Já existe um usuário cadastrado com este e-mail.",
        )


def _validar_email_organizacao(db: Session, email: str, lead_id: int | None = None):
    """Evita reservar o mesmo acesso para organizações diferentes."""
    email = email.strip().lower()
    outros_leads = db.query(LeadParceiro).filter(func.lower(LeadParceiro.email) == email)
    if lead_id is not None:
        outros_leads = outros_leads.filter(LeadParceiro.leadparceiro_id != lead_id)
    if outros_leads.first():
        raise HTTPException(409, "Este e-mail já está vinculado a outro cadastro. Use um e-mail próprio para esta organização ou acesse o cadastro existente para adicionar estabelecimentos.")
    usuario = db.query(Usuario).filter(func.lower(Usuario.emailuser) == email).first()
    if usuario:
        organizacao = db.query(Organizacao).filter(
            Organizacao.organizacao_id == usuario.organizacao_id,
            Organizacao.leadparceiro_id == lead_id,
        ).first() if lead_id is not None else None
        if not organizacao:
            raise HTTPException(409, "Este e-mail já pertence a um usuário de outra organização. Use um e-mail próprio para esta organização.")


router = APIRouter(
    prefix="/parceiros",
    tags=["Parceiros"],
)


def _dias_espera(dtcriacao: datetime) -> int:
    diferenca = datetime.now() - dtcriacao

    return max(diferenca.days, 0)


def _status_agregado(estabelecimentos) -> str:
    status_itens = {
        (item.get("status") if isinstance(item, dict) else item.status.value
         if hasattr(item.status, "value") else item.status)
        for item in estabelecimentos
    }
    for status_item in (
        "ACEITOU_PARCERIA",
        "NEGOCIANDO",
        "CONTATADO",
        "NOVO",
    ):
        if status_item in status_itens:
            return status_item
    if "CONVERTIDO" in status_itens:
        return "CONVERTIDO"
    return "RECUSOU_PARCERIA" if status_itens else "NOVO"


def _serializar_lead(
    lead: LeadParceiro,
    estabelecimento: LeadEstabelecimento | None = None,
    estado: Estado | None = None,
    cidade: Cidade | None = None,
    ultima_origem_mensagem: str | None = None,
) -> dict:
    return {
        "leadparceiro_id": lead.leadparceiro_id,
        "nmresponsavel": lead.nmresponsavel,
        "nmorganizacao": lead.nmorganizacao,
        # Campos-resumo do primeiro estabelecimento mantidos na resposta para
        # compatibilidade com as telas existentes; não ficam mais duplicados no lead.
        "nmestabelecimento": estabelecimento.nmestabelecimento if estabelecimento else "",
        "tipo": estabelecimento.tipo if estabelecimento else "BAR",
        "tipovenda": estabelecimento.tipovenda if estabelecimento else "AMBOS",
        "telefone": lead.telefone,
        "email": lead.email,
        "estado_id": estabelecimento.estado_id if estabelecimento else 0,
        "cidade_id": estabelecimento.cidade_id if estabelecimento else 0,
        "nmestado": estado.nmestado if estado else "",
        "sgestado": estado.sgestado if estado else "",
        "nmcidade": cidade.nmcidade if cidade else "",
        "mensagem": estabelecimento.mensagem if estabelecimento else None,
        "status": "NOVO",
        "dtcriacao": lead.dtcriacao,
        "dtultatu": lead.dtultatu,
        "dias_espera": _dias_espera(
            lead.dtcriacao,
        ),
        "aguardando_resposta": ultima_origem_mensagem == "LEAD",
        "estabelecimentos": [],
    }


def _serializar_estabelecimento(db: Session, item: LeadEstabelecimento) -> dict:
    contrato_assinado = (
        db.query(
            LeadEstabelecimentoContrato.conteudocontrato.contains(REGRA_INICIO_PRAZOS)
            .label("usa_regra_inicio"),
        )
        .filter(
            LeadEstabelecimentoContrato.leadestabelecimento_id == item.leadestabelecimento_id,
            LeadEstabelecimentoContrato.status == "ACEITO",
        )
        .order_by(
            (LeadEstabelecimentoContrato.tipoinstrumento != "RETIFICACAO").desc(),
            LeadEstabelecimentoContrato.dtaceite.desc(),
            LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc(),
        )
        .first()
    )
    posteriores = condicoes_posteriores(
        item.prazo_mensalidade_meses, item.prazo_taxa_produtos_meses, tipo_venda=item.tipovenda,
    )
    return {
        "leadestabelecimento_id": item.leadestabelecimento_id,
        "leadparceiro_id": item.leadparceiro_id,
        "nmestabelecimento": item.nmestabelecimento,
        "nmresponsavel": item.nmresponsavel,
        "telefone_responsavel": item.telefone_responsavel,
        "email_responsavel": item.email_responsavel,
        "tipo": item.tipo,
        "tipovenda": item.tipovenda,
        "cpfcnpj": item.cpfcnpj,
        "documento_conferido": bool(item.cpfcnpj and item.documento_conferido == item.cpfcnpj and item.nome_titular_conferido),
        "nome_titular_conferido": item.nome_titular_conferido,
        "telefone": item.telefone,
        "email": item.email,
        "estado_id": item.estado_id,
        "cidade_id": item.cidade_id,
        "cep": item.cep,
        "endereco": item.endereco,
        "numero": item.numero,
        "complemento": item.complemento,
        "bairro": item.bairro,
        "mensagem": item.mensagem,
        "status": item.status.value if hasattr(item.status, "value") else item.status,
        "vrtaxaprod": float(item.vrtaxaprod),
        "vrtaxaing": float(item.vrtaxaing),
        "vrtaxaminimaingresso": float(item.vrtaxaminimaingresso),
        "vranuidade": float(item.vranuidade) if item.vranuidade is not None else None,
        "vrmensalidade": float(item.vrmensalidade) if item.vrmensalidade is not None else None,
        "prazo_anuidade_meses": item.prazo_anuidade_meses,
        "prazo_mensalidade_meses": item.prazo_mensalidade_meses,
        "prazo_taxa_produtos_meses": item.prazo_taxa_produtos_meses,
        "contrato_assinado": contrato_assinado is not None,
        "inicio_operacao": data_inicio_operacao(db, item.leadestabelecimento_id),
        "regra_inicio_prazos": REGRA_INICIO_PRAZOS if posteriores else None,
        "condicoes_posteriores": list(posteriores.values()),
        "condicoes_posteriores_propostas": contrato_assinado is not None and not contrato_assinado.usa_regra_inicio,
        "dtcriacao": item.dtcriacao,
        "dtaceite": item.dtaceite,
        "dtconversao": item.dtconversao,
    }


def _carregar_estabelecimentos(db: Session, leadparceiro_id: int) -> list[dict]:
    itens = (
        db.query(LeadEstabelecimento)
        .filter(LeadEstabelecimento.leadparceiro_id == leadparceiro_id)
        .order_by(LeadEstabelecimento.leadestabelecimento_id.asc())
        .all()
    )
    return [_serializar_estabelecimento(db, item) for item in itens]


def _buscar_lead_com_localidade(
    db: Session,
    leadparceiro_id: int,
):
    lead = db.query(LeadParceiro).filter(
        LeadParceiro.leadparceiro_id == leadparceiro_id
    ).first()
    if not lead:
        return None
    estabelecimento = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadparceiro_id == leadparceiro_id
    ).order_by(LeadEstabelecimento.leadestabelecimento_id.asc()).first()
    if not estabelecimento:
        return lead, None, None, None
    estado = db.query(Estado).filter(Estado.estado_id == estabelecimento.estado_id).first()
    cidade = db.query(Cidade).filter(Cidade.cidade_id == estabelecimento.cidade_id).first()
    return lead, estabelecimento, estado, cidade

@router.post(
    "/interesse",
    response_model=LeadParceiroCadastroOut,
    status_code=status.HTTP_201_CREATED,
)
def criar_interesse_parceiro(
    payload: LeadParceiroCreate,
    db: Session = Depends(get_db),
):
    email_normalizado = str(payload.email).strip().lower()
    _validar_email_organizacao(db, email_normalizado)
    telefone_normalizado = "".join(
        caractere for caractere in payload.telefone if caractere.isdigit()
    )
    documentos = {item.cpfcnpj for item in payload.estabelecimentos}
    conflito = (db.query(LeadEstabelecimento.leadparceiro_id)
                .filter(LeadEstabelecimento.cpfcnpj.in_(documentos))
                .with_for_update().first())
    if conflito:
        raise HTTPException(status_code=409, detail="CPF ou CNPJ já cadastrado. Acesse o portal para adicionar outro estabelecimento.")

    localidades: list[tuple[Estado, Cidade]] = []
    for item in payload.estabelecimentos:
        estado = db.query(Estado).filter(Estado.estado_id == item.estado_id).first()
        cidade = db.query(Cidade).filter(Cidade.cidade_id == item.cidade_id).first()
        if not estado or not cidade or cidade.estado_id != item.estado_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cidade e estado inválidos para {item.nmestabelecimento}.",
            )
        if not all((valor or "").strip() for valor in (item.endereco, item.numero, item.bairro)):
            raise HTTPException(422, f"Complete o endereço de {item.nmestabelecimento}.")
        validar_cep_lead(item.cep, cidade, estado)
        localidades.append((estado, cidade))

    lead = LeadParceiro(
        nmresponsavel=payload.nmresponsavel,
        nmorganizacao=payload.nmorganizacao,
        telefone=telefone_normalizado,
        email=email_normalizado,
    )

    try:
        db.add(lead)

        # Gera o leadparceiro_id sem finalizar a transação.
        db.flush()

        estabelecimentos = [
            LeadEstabelecimento(
                leadparceiro_id=lead.leadparceiro_id,
                **{
                    **item.model_dump(),
                    "telefone": item.telefone or lead.telefone,
                    "email": item.email or lead.email,
                },
            )
            for item in payload.estabelecimentos
        ]
        db.add_all(estabelecimentos)
        db.flush()
        for estabelecimento in estabelecimentos:
            garantir_contrato(db, estabelecimento)

        db.commit()
        db.refresh(lead)

        resposta = _serializar_lead(
            lead,
            estabelecimentos[0],
            localidades[0][0],
            localidades[0][1],
        )

        resposta["acesso_portal"] = None
        resposta["estabelecimentos"] = [
            _serializar_estabelecimento(db, item) for item in estabelecimentos
        ]
        resposta["status"] = _status_agregado(estabelecimentos)

        try:
            enviar_confirmacao_cadastro_lead(
                destinatario=lead.email,
                lead={
                    "nmresponsavel": lead.nmresponsavel,
                    "nmorganizacao": lead.nmorganizacao,
                    "email": lead.email,
                    "telefone": lead.telefone,
                },
                estabelecimentos=[
                    {
                        **_serializar_estabelecimento(db, item),
                        "cidade": cidade.nmcidade if cidade else "",
                        "estado": estado.sgestado if estado else "",
                    }
                    for item, (estado, cidade) in zip(
                        estabelecimentos, localidades
                    )
                ],
                token=None,
            )
        except Exception:
            traceback.print_exc()

        try:
            enviar_notificacao_interesse_suporte(
                lead={
                    "nmresponsavel": lead.nmresponsavel,
                    "nmorganizacao": lead.nmorganizacao,
                    "email": lead.email,
                    "telefone": lead.telefone,
                },
                estabelecimentos=[_serializar_estabelecimento(db, item) for item in estabelecimentos],
            )
        except Exception:
            traceback.print_exc()

        return resposta

    except IntegrityError as erro:
        tratar_integridade_documento(db, erro)
    except Exception as erro:
        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao cadastrar interesse: {str(erro)}",
        ) from erro


@router.get(
    "",
    response_model=list[LeadParceiroOut],
)
def listar_interesses_parceiros(
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    ultima_origem_mensagem = (
        db.query(LeadMensagem.origem)
        .filter(LeadMensagem.leadparceiro_id == LeadParceiro.leadparceiro_id)
        .order_by(
            LeadMensagem.dtcriacao.desc(),
            LeadMensagem.leadmensagem_id.desc(),
        )
        .limit(1)
        .correlate(LeadParceiro)
        .scalar_subquery()
    )

    resultados = (
        db.query(
            LeadParceiro,
            ultima_origem_mensagem.label("ultima_origem_mensagem"),
        )
        .order_by(
            LeadParceiro.dtcriacao.asc(),
        )
        .all()
    )

    resposta = []
    for lead, origem in resultados:
        estabelecimentos = _carregar_estabelecimentos(db, lead.leadparceiro_id)
        primeiro_modelo = db.query(LeadEstabelecimento).filter(
            LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id
        ).order_by(LeadEstabelecimento.leadestabelecimento_id.asc()).first()
        estado = db.query(Estado).filter(Estado.estado_id == primeiro_modelo.estado_id).first() if primeiro_modelo else None
        cidade = db.query(Cidade).filter(Cidade.cidade_id == primeiro_modelo.cidade_id).first() if primeiro_modelo else None
        item = _serializar_lead(lead, primeiro_modelo, estado, cidade, origem)
        item["estabelecimentos"] = estabelecimentos
        item["status"] = _status_agregado(estabelecimentos)
        resposta.append(item)
    prioridade = {
        "NOVO": 1, "CONTATADO": 2, "NEGOCIANDO": 3,
        "ACEITOU_PARCERIA": 4, "CONVERTIDO": 5, "RECUSOU_PARCERIA": 6,
    }
    return sorted(resposta, key=lambda item: prioridade[item["status"]])


@router.get(
    "/{leadparceiro_id}",
    response_model=LeadParceiroOut,
)
def buscar_interesse_parceiro(
    leadparceiro_id: int,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    resultado = _buscar_lead_com_localidade(
        db,
        leadparceiro_id,
    )

    if not resultado:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lead não encontrado.",
        )

    lead, estabelecimento, estado, cidade = resultado

    resposta = _serializar_lead(
        lead,
        estabelecimento,
        estado,
        cidade,
    )
    resposta["estabelecimentos"] = _carregar_estabelecimentos(
        db, lead.leadparceiro_id
    )
    resposta["status"] = _status_agregado(resposta["estabelecimentos"])
    return resposta


class ConferenciaDocumentoIn(BaseModel):
    cpfcnpj: str = Field(min_length=11, max_length=18)
    nome_titular: str = Field(min_length=2, max_length=160)


class CorrecaoDocumentoEstabelecimentoIn(BaseModel):
    documento_atual: str = Field(min_length=11, max_length=18)
    novo_documento: str = Field(min_length=11, max_length=18)
    nome_titular: str = Field(min_length=2, max_length=160)


@router.post("/{leadparceiro_id}/estabelecimentos/{leadestabelecimento_id}/corrigir-documento")
def corrigir_documento_estabelecimento(
    leadparceiro_id: int, leadestabelecimento_id: int, dados: CorrecaoDocumentoEstabelecimentoIn,
    _: dict = Depends(get_operador_logado), db: Session = Depends(get_db),
):
    item = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadestabelecimento_id == leadestabelecimento_id,
        LeadEstabelecimento.leadparceiro_id == leadparceiro_id,
    ).with_for_update().first()
    if not item:
        raise HTTPException(404, "Estabelecimento não encontrado.")
    try:
        documento = validar_documento_acesso(dados.novo_documento)
        atual = normalizar_cpf_cnpj(dados.documento_atual)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if atual != item.cpfcnpj:
        raise HTTPException(409, "O documento foi alterado. Atualize a tela antes de continuar.")
    nome = dados.nome_titular.strip()
    if len(nome) < 2:
        raise HTTPException(422, "Informe o nome do titular conferido.")
    if db.query(LeadEstabelecimento.leadestabelecimento_id).filter(
        LeadEstabelecimento.cpfcnpj == documento,
        LeadEstabelecimento.leadparceiro_id != item.leadparceiro_id,
    ).first():
        raise HTTPException(409, "O CPF/CNPJ está vinculado a outra conta. Revise o cadastro com o suporte.")
    loja = db.query(Loja).filter(Loja.leadestabelecimento_id == item.leadestabelecimento_id).with_for_update().first()
    if loja and db.query(Loja.loja_id).filter(
        Loja.cpfcnpjloja == documento, Loja.organizacao_id != loja.organizacao_id,
    ).first():
        raise HTTPException(409, "O CPF/CNPJ está vinculado a outra organização. Revise o cadastro com o suporte.")
    item.cpfcnpj = documento
    item.documento_conferido = documento
    item.nome_titular_conferido = nome
    item.dtconferencia_documento = datetime.now()
    if loja:
        loja.cpfcnpjloja = documento
        loja.cnpjraiz = raiz_cnpj(documento)
        if len(documento) != 14:
            loja.tipoestabelecimento = None
    db.commit()
    return {"mensagem": "Documento do estabelecimento corrigido."}


@router.post("/{leadparceiro_id}/estabelecimentos/{leadestabelecimento_id}/conferir-documento")
def conferir_documento_estabelecimento(
    leadparceiro_id: int, leadestabelecimento_id: int, dados: ConferenciaDocumentoIn,
    _: dict = Depends(get_operador_logado), db: Session = Depends(get_db),
):
    item = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadestabelecimento_id == leadestabelecimento_id,
        LeadEstabelecimento.leadparceiro_id == leadparceiro_id,
    ).with_for_update().first()
    if not item:
        raise HTTPException(404, "Estabelecimento não encontrado.")
    try:
        documento = validar_documento_acesso(dados.cpfcnpj)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    nome = dados.nome_titular.strip()
    if len(nome) < 2:
        raise HTTPException(422, "Informe o nome do titular conferido.")
    if documento != item.cpfcnpj:
        raise HTTPException(409, "O CPF/CNPJ informado não corresponde ao cadastro atual.")
    item.documento_conferido = documento
    item.nome_titular_conferido = nome
    item.dtconferencia_documento = datetime.now()
    db.commit()
    return {"mensagem": "Conferência manual registrada."}


@router.post(
    "/{leadparceiro_id}/estabelecimentos",
    response_model=LeadEstabelecimentoOut,
    status_code=status.HTTP_201_CREATED,
)
def adicionar_estabelecimento(
    leadparceiro_id: int,
    payload: LeadEstabelecimentoNovo,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    raise HTTPException(
        status_code=403,
        detail="O cadastro de estabelecimentos do lead deve ser feito pelo site Clubbar.",
    )


@router.put(
    "/{leadparceiro_id}/estabelecimentos/{leadestabelecimento_id}",
    response_model=LeadEstabelecimentoOut,
)
def atualizar_estabelecimento(
    leadparceiro_id: int,
    leadestabelecimento_id: int,
    payload: LeadEstabelecimentoUpdate,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    item = (
        db.query(LeadEstabelecimento)
        .filter(
            LeadEstabelecimento.leadestabelecimento_id
            == leadestabelecimento_id,
            LeadEstabelecimento.leadparceiro_id == leadparceiro_id,
        )
        .with_for_update()
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")

    contrato_assinado = (
        db.query(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id)
        .filter(
            LeadEstabelecimentoContrato.leadestabelecimento_id
            == item.leadestabelecimento_id,
            LeadEstabelecimentoContrato.status == "ACEITO",
        )
        .first()
    )
    if contrato_assinado:
        raise HTTPException(
            status_code=409,
            detail=(
                "Os dados contratuais não podem ser alterados após a assinatura "
                "do contrato. Use uma retificação para alterar condições já assinadas."
            ),
        )

    cidade = db.query(Cidade).filter(Cidade.cidade_id == payload.cidade_id).first()
    if not cidade or cidade.estado_id != payload.estado_id:
        raise HTTPException(
            status_code=422,
            detail="Cidade e estado informados são incompatíveis.",
        )

    dados = payload.model_dump()
    documento = dados.get("cpfcnpj")
    if documento and db.query(LeadEstabelecimento.leadestabelecimento_id).filter(
        LeadEstabelecimento.cpfcnpj == documento,
        LeadEstabelecimento.leadparceiro_id != item.leadparceiro_id,
    ).with_for_update().first():
        raise HTTPException(409, "CPF ou CNPJ já cadastrado em outro estabelecimento.")
    taxa_produtos = dados.pop("vrtaxaprod", None)
    taxa_ingressos = dados.pop("vrtaxaing", None)
    minimo_ingresso = dados.pop("vrtaxaminimaingresso", None)
    anuidade = dados.pop("vranuidade", None)
    mensalidade = dados.pop("vrmensalidade", None)
    prazos = {campo: dados.pop(campo) for campo in (
        "prazo_anuidade_meses", "prazo_mensalidade_meses", "prazo_taxa_produtos_meses"
    ) if campo in payload.model_fields_set}
    for campo in ("prazo_anuidade_meses", "prazo_mensalidade_meses", "prazo_taxa_produtos_meses"):
        dados.pop(campo, None)
    for campo, valor in dados.items():
        setattr(item, campo, valor)
    if taxa_produtos is not None:
        item.vrtaxaprod = taxa_produtos
    if taxa_ingressos is not None:
        item.vrtaxaing = taxa_ingressos
    if minimo_ingresso is not None:
        item.vrtaxaminimaingresso = minimo_ingresso
    if anuidade is not None:
        item.vranuidade = anuidade
    if mensalidade is not None:
        item.vrmensalidade = mensalidade
    for campo, valor in prazos.items():
        setattr(item, campo, valor)
    try:
        atualizar_contrato_pendente(db, item)
        db.commit()
    except IntegrityError as erro:
        tratar_integridade_documento(db, erro)
    db.refresh(item)
    return _serializar_estabelecimento(db, item)


@router.put(
    "/{leadparceiro_id}",
    response_model=LeadParceiroOut,
)
def atualizar_interesse_parceiro(
    leadparceiro_id: int,
    payload: LeadParceiroUpdate,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    lead = (
        db.query(LeadParceiro)
        .filter(
            LeadParceiro.leadparceiro_id
            == leadparceiro_id,
        )
        .first()
    )

    if not lead:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lead não encontrado.",
        )

    if payload.email is not None:
        email_normalizado = str(payload.email).strip().lower()
        if email_normalizado != (lead.email or "").strip().lower():
            _validar_email_organizacao(db, email_normalizado, leadparceiro_id)
        payload.email = email_normalizado

    if payload.telefone is not None:
        telefone_normalizado = "".join(
            caractere for caractere in payload.telefone if caractere.isdigit()
        )
        payload.telefone = telefone_normalizado

    if payload.nmresponsavel is not None:
        lead.nmresponsavel = (
            payload.nmresponsavel
        )

    primeiro_estabelecimento = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadparceiro_id == leadparceiro_id
    ).order_by(LeadEstabelecimento.leadestabelecimento_id.asc()).first()
    if payload.tipo is not None and primeiro_estabelecimento:
        primeiro_estabelecimento.tipo = payload.tipo

    if payload.tipovenda is not None and primeiro_estabelecimento:
        primeiro_estabelecimento.tipovenda = payload.tipovenda

    if payload.mensagem is not None and primeiro_estabelecimento:
        primeiro_estabelecimento.mensagem = payload.mensagem.strip() or None

    if payload.telefone is not None:
        lead.telefone = payload.telefone

    if payload.email is not None:
        lead.email = payload.email

    try:
        db.commit()
    except IntegrityError as erro:
        db.rollback()
        detalhe = str(getattr(erro, "orig", erro)).lower()
        if "email" in detalhe:
            mensagem = "O e-mail informado já está cadastrado em outro lead."
        elif "telefone" in detalhe:
            mensagem = "O telefone informado já está cadastrado em outro lead."
        else:
            mensagem = "Não foi possível atualizar o lead por conflito de dados."
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=mensagem,
        ) from erro
    db.refresh(lead)

    resultado = _buscar_lead_com_localidade(
        db,
        leadparceiro_id,
    )

    if not resultado:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lead não encontrado após atualização.",
        )

    lead_atualizado, estabelecimento, estado, cidade = resultado

    resposta = _serializar_lead(
        lead_atualizado,
        estabelecimento,
        estado,
        cidade,
    )
    estabelecimentos = _carregar_estabelecimentos(db, leadparceiro_id)
    resposta["estabelecimentos"] = estabelecimentos
    resposta["status"] = _status_agregado(estabelecimentos)
    return resposta

def _somente_numeros(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")


def _normalizar_texto(valor: str) -> str:
    texto = unicodedata.normalize(
        "NFD",
        valor.strip().lower(),
    )

    return "".join(
        caractere
        for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )


def _nome_loja_por_tipo(tipo: str) -> str:
    tipo_normalizado = (
        _normalizar_texto(tipo)
        .replace("-", " ")
        .replace("_", " ")
    )

    if tipo_normalizado == "bar":
        return "Meu Bar"

    if tipo_normalizado in {
        "casa noturna",
        "casanoturna",
        "boate",
    }:
        return "Minha Casa Noturna"

    if tipo_normalizado in {
        "eventos",
        "evento",
        "produtor de eventos",
    }:
        return "Minha Empresa de Eventos"

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=(
            f'Tipo de estabelecimento não reconhecido: "{tipo}".'
        ),
    )


def _senha_inicial_superadmin(documento: str, nome_responsavel: str) -> str:
    numeros = _somente_numeros(documento)
    nome = "".join(
        caractere for caractere in nome_responsavel.strip() if caractere.isalnum()
    )
    if len(numeros) < 6 or len(nome) < 6:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Documento e nome do responsavel devem possuir ao menos 6 caracteres.",
        )

    return f"{numeros[:6]}{nome[:6]}"


def _identificador_email_loja(nome_loja: str) -> str:
    normalizado = unicodedata.normalize("NFKD", nome_loja)
    sem_acentos = "".join(c for c in normalizado if not unicodedata.combining(c))
    identificador = re.sub(r"[^a-z0-9]", "", sem_acentos.lower())
    if not identificador:
        raise HTTPException(422, "O nome da loja não permite gerar os usuários operacionais.")
    return identificador


def _nomes_para_conversao(
    lead: LeadParceiro, estabelecimento: LeadEstabelecimento
) -> tuple[str, str]:
    nome_organizacao = (lead.nmorganizacao or "").strip()
    nome_loja = (estabelecimento.nmestabelecimento or "").strip()
    if not nome_organizacao or len(nome_organizacao) > 120:
        raise HTTPException(
            status_code=422,
            detail="O nome da organização do lead deve ter até 120 caracteres.",
        )
    if not nome_loja or len(nome_loja) > 120:
        raise HTTPException(
            status_code=422,
            detail="O nome do estabelecimento deve ter até 120 caracteres.",
        )
    return nome_organizacao, nome_loja


def _endereco_loja_do_estabelecimento(
    estabelecimento: LeadEstabelecimento,
) -> dict:
    return {
        "endloja": estabelecimento.endereco,
        "nrceploja": estabelecimento.cep,
        "nrendeloja": estabelecimento.numero,
        "complementoloja": estabelecimento.complemento,
        "dsbairroloja": estabelecimento.bairro,
        "estado_id": estabelecimento.estado_id,
        "cidade_id": estabelecimento.cidade_id,
    }
    
@router.post(
    "/{leadparceiro_id}/converter-em-parceiro",
    status_code=status.HTTP_201_CREATED,
)
async def converter_lead_em_parceiro(
    leadparceiro_id: int,
    dados: ConverterLeadParceiroIn,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    lead = (
        db.query(LeadParceiro)
        .filter(
            LeadParceiro.leadparceiro_id
            == leadparceiro_id,
        )
        .first()
    )

    if not lead:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Lead parceiro não encontrado.",
        )

    consulta_estabelecimento = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadparceiro_id == leadparceiro_id
    )
    if dados.leadestabelecimento_id is not None:
        consulta_estabelecimento = consulta_estabelecimento.filter(
            LeadEstabelecimento.leadestabelecimento_id
            == dados.leadestabelecimento_id
        )
    estabelecimento = consulta_estabelecimento.order_by(
        LeadEstabelecimento.leadestabelecimento_id.asc()
    ).first()
    if not estabelecimento:
        raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")

    # A loja herda o documento cadastrado no site para o estabelecimento.
    try:
        documento_loja = validar_documento_acesso(estabelecimento.cpfcnpj)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "CPF/CNPJ do estabelecimento inválido; corrija o cadastro antes da conversão.") from exc
    if estabelecimento.documento_conferido != documento_loja or not (estabelecimento.nome_titular_conferido or "").strip():
        raise HTTPException(409, "Aguarde a conferência manual do titular do CPF/CNPJ pela equipe Clubbar.")
    nome_organizacao, nome_loja = _nomes_para_conversao(lead, estabelecimento)

    status_estabelecimento = (
        estabelecimento.status.value
        if hasattr(estabelecimento.status, "value")
        else estabelecimento.status
    )
    if status_estabelecimento == "CONVERTIDO":
        raise HTTPException(status_code=409, detail="Este estabelecimento já foi convertido.")
    if status_estabelecimento == "RECUSOU_PARCERIA":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Um estabelecimento que recusou a parceria não pode ser convertido.",
        )

    email_responsavel = str(dados.email_responsavel).strip().lower()
    organizacao_existente = (
        db.query(Organizacao)
        .filter(Organizacao.leadparceiro_id == leadparceiro_id)
        .first()
    )
    usuario_existente = (
        db.query(Usuario).filter(Usuario.emailuser == email_responsavel).first()
    )
    if dados.organizacao_id_destino is not None:
        if organizacao_existente and organizacao_existente.organizacao_id != dados.organizacao_id_destino:
            raise HTTPException(409, "Este lead já possui outra organização vinculada.")
        if (not usuario_existente
            or usuario_existente.organizacao_id != dados.organizacao_id_destino
            or usuario_existente.dscargo != "SUPERADMIN"
            or usuario_existente.situsuario != "ATIVO"):
            raise HTTPException(409, "O responsável precisa ter acesso ativo de superadmin à organização selecionada.")
        organizacao_existente = db.get(Organizacao, dados.organizacao_id_destino)
        if not organizacao_existente or organizacao_existente.sitorganizacao != "ATIVA":
            raise HTTPException(409, "Organização de destino não encontrada ou inativa.")
    if usuario_existente and not organizacao_existente:
        raise EmailResponsavelJaCadastrado()

    if status_estabelecimento != "ACEITOU_PARCERIA":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="O estabelecimento precisa ter aceitado a parceria antes da conversão.",
        )
    contrato_aceito = db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.leadestabelecimento_id == estabelecimento.leadestabelecimento_id,
        LeadEstabelecimentoContrato.status == "ACEITO",
    ).order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc()).first()
    if not contrato_aceito:
        raise HTTPException(409, "Pré-contrato aceito não encontrado")
    if db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.leadestabelecimento_id == estabelecimento.leadestabelecimento_id,
        LeadEstabelecimentoContrato.tipoinstrumento.in_(("RETIFICACAO", "SUBSTITUICAO")),
        LeadEstabelecimentoContrato.status == "ENVIADO",
    ).first():
        raise HTTPException(409, "Aguarde a assinatura do instrumento pendente antes de converter.")
    contrato_cobranca_id = contrato_base(db, contrato_aceito).leadestabelecimentocontrato_id
    cobranca_implantacao = db.query(CobrancaImplantacao).filter(
        CobrancaImplantacao.leadestabelecimentocontrato_id
        == contrato_cobranca_id
    ).first()
    senha_inicial = f"{secrets.randbelow(1_000_000):06d}"
    primeira_conversao = organizacao_existente is None

    try:
        categorias = []
        if primeira_conversao:
            nova_organizacao = Organizacao(
                nmorganizacao=nome_organizacao,
                emailorganizacao=email_responsavel,
                telorganizacao=lead.telefone.strip(),
                sitorganizacao="ATIVA",
                leadparceiro_id=lead.leadparceiro_id,
                nmresponsavelprincipal=lead.nmresponsavel.strip(),
            )
            db.add(nova_organizacao)
            db.flush()
        else:
            nova_organizacao = organizacao_existente

        titular_financeiro = None
        if dados.titularfinanceiro_id is not None:
            titular_financeiro = db.query(TitularFinanceiro).filter(
                TitularFinanceiro.titularfinanceiro_id == dados.titularfinanceiro_id,
                TitularFinanceiro.organizacao_id == nova_organizacao.organizacao_id,
            ).first()
            if not titular_financeiro:
                raise HTTPException(
                    status_code=422,
                    detail="Titular financeiro não pertence à organização deste lead.",
                )

        contratos_aceitos = db.query(LeadEstabelecimentoContrato).filter(
            LeadEstabelecimentoContrato.leadestabelecimento_id == estabelecimento.leadestabelecimento_id,
            LeadEstabelecimentoContrato.status == "ACEITO",
        ).order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.asc()).all()
        inicios = inicios_condicoes(contratos_aceitos)
        nova_loja = Loja(
            organizacao_id=nova_organizacao.organizacao_id,
            leadestabelecimento_id=estabelecimento.leadestabelecimento_id,
            titularfinanceiro_id=(
                titular_financeiro.titularfinanceiro_id
                if titular_financeiro else None
            ),
            nmloja=nome_loja,
            cpfcnpjloja=documento_loja,
            cnpjraiz=raiz_cnpj(documento_loja),
            tipoestabelecimento=tipo_estabelecimento_inferido(documento_loja),
            nmrazaosocial=(
                contrato_aceito.nmrazaosocial
                or estabelecimento.nmestabelecimento
            ).strip(),
            **_endereco_loja_do_estabelecimento(estabelecimento),
            dsrefeloja=None,
            sitloja="ATIVA",
            aberto24x7="N",
            nrtelloja=(estabelecimento.telefone or lead.telefone).strip(),
            nrdiavalidade=90,
            idvalidadeprod="S",
            vrtaxaprod=contrato_aceito.vrtaxaprod,
            vrtaxaing=contrato_aceito.vrtaxaing,
            vrtaxaminimaingresso=contrato_aceito.vrtaxaminimaingresso,
            vranuidade=contrato_aceito.vranuidade,
            vrmensalidade=contrato_aceito.vrmensalidade,
            prazo_anuidade_meses=contrato_aceito.prazo_anuidade_meses,
            prazo_mensalidade_meses=contrato_aceito.prazo_mensalidade_meses,
            prazo_taxa_produtos_meses=contrato_aceito.prazo_taxa_produtos_meses,
            dtinicio_anuidade=inicios['anuidade'],
            dtinicio_mensalidade=inicios['mensalidade'],
            dtinicio_taxa_produtos=inicios['produtos'],
            tipoloja=dados.tipo_loja,
            atendimentofisico="N" if dados.tipo_loja == "PRODUTOR_EVENTOS" else "S",
            vendaprodutos="S" if estabelecimento.tipovenda in {"PRODUTOS", "AMBOS"} else "N",
            vendaingressos="S" if estabelecimento.tipovenda in {"INGRESSOS", "AMBOS"} else "N",
        )

        db.add(nova_loja)

        # Obtém o loja_id antes do commit.
        db.flush()

        identificador_loja = _identificador_email_loja(nova_loja.nmloja)
        try:
            dominio_loja = dominio_disponivel(
                nova_loja.nmloja,
                nova_loja.loja_id,
                lambda email: db.query(Usuario).filter(Usuario.emailuser == email).first() is not None,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        senha_operacional = "101010"
        usuarios_operacionais = []
        perfis = [
            (f"{prefixo}@{dominio_loja}", cargo, nome)
            for prefixo, cargo, nome in PERFIS_PADRAO
        ]
        perfis.append((f"cashier{identificador_loja}@clubbar.com.br", "CASHIER", "Cashier"))
        for email_operacional, cargo, nome_cargo in perfis:
            if db.query(Usuario).filter(Usuario.emailuser == email_operacional).first():
                raise HTTPException(409, f"O usuário {email_operacional} já existe.")
            usuario_operacional = Usuario(
                organizacao_id=nova_organizacao.organizacao_id,
                loja_id=nova_loja.loja_id,
                nmusuario=f"{nome_cargo} - {nova_loja.nmloja}",
                emailuser=email_operacional,
                senhahashuser=hash_senha(senha_operacional),
                dscargo=cargo,
                situsuario="ATIVO",
            )
            db.add(usuario_operacional)
            usuarios_operacionais.append(usuario_operacional)
        db.flush()

        if primeira_conversao:
            categorias_padrao = db.query(CategoriaPadrao).filter(
                CategoriaPadrao.nmcategoria.in_(CATEGORIAS_PADRAO),
                CategoriaPadrao.sitcategoria == "ATIVA",
            ).all()
            padrao_por_nome = {item.nmcategoria: item for item in categorias_padrao}
            categorias = []
            for ordem, nome_categoria in enumerate(CATEGORIAS_PADRAO, start=1):
                padrao = padrao_por_nome.get(nome_categoria)
                categorias.append(
                    Categoria(
                        organizacao_id=nova_organizacao.organizacao_id,
                        categoriapadrao_id=(padrao.categoriapadrao_id if padrao else None),
                        nmcategoria=nome_categoria,
                        nmcategoria_en=(padrao.nmcategoria_en if padrao else None),
                        dsicone=(padrao.dsicone if padrao else "more_horiz"),
                        sitcategoria="ATIVA",
                        idordcategoria=(padrao.idordcategoria if padrao else ordem),
                    )
                )
            db.add_all(categorias)

        if primeira_conversao:
            superadmin = Usuario(
                organizacao_id=nova_organizacao.organizacao_id,
                loja_id=None,
                nmusuario=lead.nmresponsavel.strip(),
                emailuser=email_responsavel,
                senhahashuser=hash_senha(senha_inicial),
                dscargo="SUPERADMIN",
                situsuario="ATIVO",
            )
            db.add(superadmin)
            db.flush()
        else:
            superadmin = (
                db.query(Usuario)
                .filter(
                    Usuario.organizacao_id == nova_organizacao.organizacao_id,
                    Usuario.dscargo == "SUPERADMIN",
                )
                .first()
            )
            if not superadmin:
                raise HTTPException(status_code=409, detail="SUPERADMIN da organização não encontrado.")

        estabelecimento.status = "CONVERTIDO"
        estabelecimento.dtconversao = datetime.now()
        if cobranca_implantacao:
            cobranca_implantacao.organizacao_id = nova_organizacao.organizacao_id
        # O titular financeiro pertence à configuração de recebimentos da
        # organização/loja. O contrato registra apenas os dados do contratante
        # e não deve ser vinculado ao titular para permitir sua manutenção
        # independente no Partner.
        restantes = (
            db.query(LeadEstabelecimento)
            .filter(
                LeadEstabelecimento.leadparceiro_id == leadparceiro_id,
                LeadEstabelecimento.leadestabelecimento_id
                != estabelecimento.leadestabelecimento_id,
                LeadEstabelecimento.status.notin_(
                    ("CONVERTIDO", "RECUSOU_PARCERIA")
                ),
            )
            .count()
        )
        resultado = {
            "ok": True,
            "mensagem": "Lead convertido em parceiro com sucesso.",
            "leadparceiro_id": lead.leadparceiro_id,
            "leadestabelecimento_id": estabelecimento.leadestabelecimento_id,
            "status_lead": _status_agregado(
                db.query(LeadEstabelecimento).filter(
                    LeadEstabelecimento.leadparceiro_id == leadparceiro_id
                ).all()
            ),
            "status_estabelecimento": "CONVERTIDO",
            "tipo": estabelecimento.tipo,
            "tipovenda": estabelecimento.tipovenda,
            "organizacao": {
                "organizacao_id": nova_organizacao.organizacao_id,
                "nome": nova_organizacao.nmorganizacao,
            },
            "loja": {
                "loja_id": nova_loja.loja_id,
                "nome": nova_loja.nmloja,
            },
            "superadmin": {
                "usuario_id": superadmin.usuario_id,
                "nome": superadmin.nmusuario,
                "email": superadmin.emailuser,
                "senha_inicial": senha_inicial if primeira_conversao else None,
                "convite_enviado": False,
            },
            "categorias": [categoria.nmcategoria for categoria in categorias],
            "usuarios_operacionais": [
                {
                    "usuario_id": usuario.usuario_id,
                    "nome": usuario.nmusuario,
                    "email": usuario.emailuser,
                    "cargo": usuario.dscargo,
                    "senha_inicial": senha_operacional,
                }
                for usuario in usuarios_operacionais
            ],
        }

        db.commit()

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError as erro:
        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Não foi possível converter o lead. "
                "Verifique se o CNPJ ou outro dado "
                "já está cadastrado."
            ),
        ) from erro

    except Exception as erro:
        db.rollback()

        traceback.print_exc()

        raise HTTPException(
            status_code=500,
            detail=f"Erro ao converter lead: {str(erro)}",
        ) from erro

    # O convite é uma operação externa e só é enviado depois que toda a
    # conversão foi confirmada no banco. Uma indisponibilidade do provedor de
    # e-mail não transforma uma conversão concluída em erro HTTP 500.
    if primeira_conversao:
        try:
            enviar_convite_parceiro(
                destinatario=email_responsavel,
                nome_responsavel=lead.nmresponsavel,
                nome_organizacao=resultado["organizacao"]["nome"],
                senha_inicial=senha_inicial,
            )
            resultado["superadmin"]["convite_enviado"] = True
        except Exception:
            traceback.print_exc()

    return resultado


@router.post("/{leadparceiro_id}/reenviar-convite-parceiro")
def reenviar_convite_parceiro_convertido(
    leadparceiro_id: int,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    lead = (
        db.query(LeadParceiro)
        .filter(LeadParceiro.leadparceiro_id == leadparceiro_id)
        .first()
    )
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado.")
    organizacao = (
        db.query(Organizacao)
        .filter(Organizacao.leadparceiro_id == leadparceiro_id)
        .first()
    )
    if not organizacao:
        raise HTTPException(
            status_code=409,
            detail="A organização criada para este lead não foi encontrada.",
        )

    superadmin = (
        db.query(Usuario)
        .filter(
            Usuario.organizacao_id == organizacao.organizacao_id,
            Usuario.dscargo == "SUPERADMIN",
        )
        .first()
    )
    if not superadmin:
        raise HTTPException(
            status_code=409,
            detail="O usuário administrador do parceiro não foi encontrado.",
        )

    senha_inicial = f"{secrets.randbelow(1_000_000):06d}"
    try:
        superadmin.senhahashuser = hash_senha(senha_inicial)
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as erro:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Já existe um lead cadastrado com este e-mail e telefone.",
        ) from erro
    except Exception as erro:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Não foi possível gerar uma nova senha para o parceiro.",
        ) from erro

    convite_enviado = True
    try:
        enviar_convite_parceiro(
            destinatario=superadmin.emailuser,
            nome_responsavel=lead.nmresponsavel,
            nome_organizacao=organizacao.nmorganizacao,
            senha_inicial=senha_inicial,
        )
    except Exception:
        convite_enviado = False
        traceback.print_exc()

    return {
        "ok": True,
        "convite_enviado": convite_enviado,
        "email": superadmin.emailuser,
        "senha_inicial": senha_inicial,
    }
