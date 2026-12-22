from datetime import datetime
import uuid
from html import escape
from io import BytesIO
from hashlib import sha256
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.security import get_operador_logado
from app.core.config import ASAAS_API_KEY
from app.database import get_db
from app.services.contrato_automatico import (
    TITULO_PRE_CONTRATO,
    _gerar_conteudo, campos_endereco_pendentes, contrato_integral_vigente,
    endereco_contrato, preencher_contrato_portal,
)
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.contratolead import LeadEstabelecimentoContrato
from app.models.contratopadrao import ContratoPadrao
from app.services.taxa_service import taxa_padrao_vigente
from app.models.leadestabelecimento import LeadEstabelecimento, StatusLeadEstabelecimento
from app.models.leadmensagem import LeadMensagem
from app.services.email_service import enviar_aviso_retificacao
import logging
from app.models.leadparceiro import LeadParceiro
from app.models.loja import Loja
from app.models.cobrancaimplantacao import CobrancaImplantacao
from app.services.portal_acesso_service import obter_lead_portal
from app.services.implantacao_service import reconciliar_cobranca_implantacao, saida_cobranca
from app.services.asaas_service import cancelar_checkout_asaas
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from app.utils.documento import normalizar_cpf_cnpj, validar_documento_acesso
from app.services.prazo_condicoes_comerciais import data_inicio_operacao
from app.utils.datetime_utils import formatar_data_br


router = APIRouter(prefix="/lead-estabelecimento-contratos", tags=["Contratos de estabelecimentos de leads"])
portal_router = APIRouter(prefix="/portal-parceiro", tags=["Portal do parceiro"])


class LeadEstabelecimentoContratoCreate(BaseModel):
    versao: str | None = Field(default=None, max_length=30)
    vrtaxaprod: float | None = Field(default=None, ge=0, le=100)
    vrtaxaing: float | None = Field(default=None, ge=0, le=100)
    cpfcnpj: str = Field(min_length=11, max_length=18)
    nmrazaosocial: str = Field(min_length=2, max_length=160)


class IsencaoImplantacaoIn(BaseModel):
    justificativa: str = Field(min_length=10, max_length=500)


def _contrato_original_aceito(
    db: Session, leadestabelecimento_id: int,
) -> LeadEstabelecimentoContrato:
    contrato = db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.leadestabelecimento_id
        == leadestabelecimento_id,
        LeadEstabelecimentoContrato.tipoinstrumento == "ORIGINAL",
        LeadEstabelecimentoContrato.status == "ACEITO",
    ).order_by(
        LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc()
    ).first()
    if contrato is None:
        raise HTTPException(409, "O pré-contrato precisa estar assinado antes da isenção.")
    return contrato


async def _registrar_isencao_implantacao(
    db: Session,
    contrato: LeadEstabelecimentoContrato,
    dados: IsencaoImplantacaoIn,
    operador: dict,
) -> CobrancaImplantacao:
    cobranca = db.query(CobrancaImplantacao).filter(
        CobrancaImplantacao.leadestabelecimentocontrato_id
        == contrato.leadestabelecimentocontrato_id
    ).with_for_update().first()

    if cobranca is not None:
        cobranca = await reconciliar_cobranca_implantacao(db, cobranca)
        if cobranca.status == "PAGA":
            raise HTTPException(409, "Uma implantação paga não pode ser isentada.")
        if cobranca.status == "ISENTA":
            return cobranca
        if cobranca.status == "PENDENTE" and cobranca.asaas_checkout_id:
            if not ASAAS_API_KEY:
                raise HTTPException(503, "Conta Asaas do Clubbar não configurada.")
            await cancelar_checkout_asaas(cobranca.asaas_checkout_id, ASAAS_API_KEY)
    else:
        cobranca = CobrancaImplantacao(
            leadestabelecimentocontrato_id=(
                contrato.leadestabelecimentocontrato_id
            ),
            leadestabelecimento_id=contrato.leadestabelecimento_id,
            valor=contrato.vrimplantacao,
            status="ISENTA",
            external_reference=(
                f"ISENCAO-IMPLANTACAO-"
                f"{contrato.leadestabelecimentocontrato_id}-"
                f"{uuid.uuid4().hex[:12]}"
            ),
        )
        db.add(cobranca)

    cobranca.status = "ISENTA"
    cobranca.justificativaisencao = dados.justificativa.strip()
    cobranca.operadorisencao_id = int(operador.get("sub") or 0) or None
    cobranca.dtisencao = datetime.now()
    db.commit()
    db.refresh(cobranca)
    return cobranca


def _resposta_pdf_contrato(contrato: LeadEstabelecimentoContrato) -> StreamingResponse:
    arquivo = BytesIO()
    estilos = getSampleStyleSheet()
    titulo = ParagraphStyle(
        "TituloClubbar", parent=estilos["Title"], alignment=TA_CENTER,
        fontName="Helvetica-Bold", fontSize=16, leading=20, spaceAfter=10,
    )
    corpo = ParagraphStyle(
        "CorpoContrato", parent=estilos["BodyText"],
        fontName="Helvetica", fontSize=9.5, leading=14, spaceAfter=7,
    )
    usa_novo_titulo = (
        contrato.status not in ("ACEITO", "CANCELADO")
        or (contrato.conteudocontrato or "").startswith(TITULO_PRE_CONTRATO)
    )
    titulo_documento = "Pré-contrato" if usa_novo_titulo else "Contrato"
    nome_documento = "pre-contrato" if usa_novo_titulo else "contrato"
    documento = SimpleDocTemplate(
        arquivo, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"{titulo_documento} Clubbar - {contrato.versao}",
    )
    historia = [
        Paragraph(f"CLUBBAR — {titulo_documento.upper()} DE PARCERIA", titulo),
        Paragraph(f"Versão {escape(contrato.versao)}", estilos["Normal"]),
        Spacer(1, 5 * mm),
    ]
    for bloco in (contrato.conteudocontrato or "").split("\n"):
        texto = escape(bloco.strip())
        historia.append(Paragraph(texto or "&nbsp;", corpo))
    documento.build(historia)
    arquivo.seek(0)
    nome = f"{nome_documento}-clubbar-{contrato.leadestabelecimentocontrato_id}.pdf"
    return StreamingResponse(
        arquivo, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@portal_router.get("/contratos/{leadestabelecimentocontrato_id}/pdf")
def contrato_pdf_portal(
    leadestabelecimentocontrato_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    contrato = db.query(LeadEstabelecimentoContrato).join(LeadEstabelecimento).filter(
        LeadEstabelecimentoContrato.leadestabelecimentocontrato_id == leadestabelecimentocontrato_id,
        LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
    ).first()
    if not contrato:
        raise HTTPException(404, "Pré-contrato não encontrado")
    return _resposta_pdf_contrato(contrato)


@router.get("/{leadestabelecimentocontrato_id}/pdf")
def contrato_pdf_admin(
    leadestabelecimentocontrato_id: int,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    contrato = db.get(
        LeadEstabelecimentoContrato, leadestabelecimentocontrato_id
    )
    if not contrato:
        raise HTTPException(404, "Pré-contrato não encontrado")
    if contrato.status != "ACEITO":
        raise HTTPException(409, "Somente instrumentos assinados podem ser baixados")
    return _resposta_pdf_contrato(contrato)


def _out(item: LeadEstabelecimentoContrato) -> dict:
    return {
        "leadestabelecimentocontrato_id": item.leadestabelecimentocontrato_id,
        "tipoinstrumento": item.tipoinstrumento or "ORIGINAL",
        "contratoorigem_id": item.contratoorigem_id,
        "nrretificacao": item.nrretificacao,
        "dsjustificativa": item.dsjustificativa,
        "leadestabelecimento_id": item.leadestabelecimento_id,
        "contratopadrao_id": item.contratopadrao_id,
        "taxapadrao_id": item.taxapadrao_id,
        "versao": item.versao,
        "status": item.status,
        "vrtaxaprod": float(item.vrtaxaprod),
        "vrtaxaing": float(item.vrtaxaing),
        "vrtaxaminimaingresso": float(item.vrtaxaminimaingresso),
        "vranuidade": float(item.vranuidade) if item.vranuidade is not None else None,
        "vrmensalidade": float(item.vrmensalidade) if item.vrmensalidade is not None else None,
        "prazo_anuidade_meses": item.prazo_anuidade_meses,
        "prazo_mensalidade_meses": item.prazo_mensalidade_meses,
        "prazo_taxa_produtos_meses": item.prazo_taxa_produtos_meses,
        "vrimplantacao": float(item.vrimplantacao),
        "modalidade_comercial": item.modalidade_comercial,
        "mensalidade_acordada": float(item.mensalidade_acordada) if item.mensalidade_acordada is not None else None,
        "tipopessoa": item.tipopessoa,
        "cpfcnpjcontratante": item.cpfcnpjcontratante,
        "nmrazaosocial": item.nmrazaosocial,
        "cepcontratante": item.cepcontratante,
        "enderecocontratante": item.enderecocontratante,
        "numerocontratante": item.numerocontratante,
        "complementocontratante": item.complementocontratante,
        "bairrocontratante": item.bairrocontratante,
        "estado_id_contratante": item.estado_id_contratante,
        "cidade_id_contratante": item.cidade_id_contratante,
        "conteudocontrato": item.conteudocontrato,
        "hashdocumento": item.hashdocumento,
        "nmsignatario": item.nmsignatario,
        "cpfcnpjsignatario": item.cpfcnpjsignatario,
        "dtaceite": item.dtaceite,
        "dtdisponibilizacao": item.dtdisponibilizacao,
        "dtcriacao": item.dtcriacao,
    }


def _contexto_contrato(
    db: Session,
    leadestabelecimento_id: int,
    dados: LeadEstabelecimentoContratoCreate,
    *,
    bloquear: bool = False,
) -> tuple[LeadEstabelecimento, LeadEstabelecimentoContrato]:
    consulta = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadestabelecimento_id == leadestabelecimento_id
    )
    if bloquear:
        consulta = consulta.with_for_update()
    estabelecimento = consulta.first()
    if not estabelecimento:
        raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")
    try:
        cpfcnpj = normalizar_cpf_cnpj(dados.cpfcnpj)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    razao_social = dados.nmrazaosocial.strip()
    if len(cpfcnpj) == 14 and not razao_social:
        raise HTTPException(422, "A razão social é obrigatória para pré-contrato com CNPJ")
    lead = db.query(LeadParceiro).filter(
        LeadParceiro.leadparceiro_id == estabelecimento.leadparceiro_id
    ).first()
    cidade = db.query(Cidade).filter(Cidade.cidade_id == estabelecimento.cidade_id).first()
    estado = db.query(Estado).filter(Estado.estado_id == estabelecimento.estado_id).first()
    modelo = db.query(ContratoPadrao).filter(
        ContratoPadrao.sitcontrato == "ATIVO"
    ).order_by(ContratoPadrao.contratopadrao_id.desc()).first()
    if not modelo:
        raise HTTPException(422, "Cadastre e ative um pré-contrato padrão antes de gerar pré-contratos")
    taxa = taxa_padrao_vigente(db)
    taxa_produtos = estabelecimento.vrtaxaprod
    taxa_ingressos = float(taxa.pctaxaingresso)
    taxa_minima = float(taxa.vrtaxaminimaingresso)
    anuidade = estabelecimento.vranuidade if estabelecimento.vranuidade is not None else taxa.vranuidade
    mensalidade = estabelecimento.vrmensalidade if estabelecimento.vrmensalidade is not None else taxa.vrmensalidade
    conteudo = _gerar_conteudo(
        estabelecimento,
        lead,
        cidade,
        estado,
        modelo.versao,
        taxa_produtos,
        taxa_ingressos,
        taxa_minima,
        modelo,
        razao_social,
        cpfcnpj,
        anuidade_padrao=anuidade, mensalidade_padrao=mensalidade,
        inicio_operacao=data_inicio_operacao(db, leadestabelecimento_id),
    )
    return estabelecimento, LeadEstabelecimentoContrato(
        leadestabelecimento_id=leadestabelecimento_id,
        contratopadrao_id=modelo.contratopadrao_id,
        taxapadrao_id=taxa.taxapadrao_id,
        status="RASCUNHO" if "{{CONDICOES_COMERCIAIS}}" in modelo.conteudomodelo else "ENVIADO",
        versao=modelo.versao,
        vrtaxaprod=taxa_produtos,
        vrtaxaing=taxa_ingressos,
        vrtaxaminimaingresso=taxa.vrtaxaminimaingresso,
        vranuidade=anuidade,
        vrmensalidade=mensalidade,
        prazo_anuidade_meses=estabelecimento.prazo_anuidade_meses,
        prazo_mensalidade_meses=estabelecimento.prazo_mensalidade_meses,
        prazo_taxa_produtos_meses=estabelecimento.prazo_taxa_produtos_meses,
        vrimplantacao=0,
        tipopessoa="PJ" if len(cpfcnpj) == 14 else "PF",
        cpfcnpjcontratante=cpfcnpj,
        nmrazaosocial=razao_social,
        cepcontratante=estabelecimento.cep,
        enderecocontratante=estabelecimento.endereco,
        numerocontratante=estabelecimento.numero,
        complementocontratante=estabelecimento.complemento,
        bairrocontratante=estabelecimento.bairro,
        estado_id_contratante=estabelecimento.estado_id,
        cidade_id_contratante=estabelecimento.cidade_id,
        conteudocontrato=conteudo,
        hashdocumento=sha256(conteudo.encode("utf-8")).hexdigest(),
    )


@router.get("/estabelecimento/{leadestabelecimento_id}")
def listar_contratos(
    leadestabelecimento_id: int,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    return [
        _out(item)
        for item in db.query(LeadEstabelecimentoContrato)
        .filter(LeadEstabelecimentoContrato.leadestabelecimento_id == leadestabelecimento_id)
        .order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc())
        .all()
    ]


@router.post(
    "/estabelecimento/{leadestabelecimento_id}/previsualizar",
)
def previsualizar_contrato(
    leadestabelecimento_id: int,
    dados: LeadEstabelecimentoContratoCreate,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    _, item = _contexto_contrato(db, leadestabelecimento_id, dados)
    return {"conteudocontrato": item.conteudocontrato}


@router.post(
    "/estabelecimento/{leadestabelecimento_id}",
    status_code=status.HTTP_201_CREATED,
)
def criar_contrato(
    leadestabelecimento_id: int,
    dados: LeadEstabelecimentoContratoCreate,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    estabelecimento, item = _contexto_contrato(
        db, leadestabelecimento_id, dados, bloquear=True,
    )
    contrato_aceito = db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.leadestabelecimento_id == leadestabelecimento_id,
        LeadEstabelecimentoContrato.status == "ACEITO",
    ).first()
    if estabelecimento.status in (
        StatusLeadEstabelecimento.ACEITOU_PARCERIA,
        StatusLeadEstabelecimento.CONVERTIDO,
    ) or contrato_aceito:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "O pré-contrato deste estabelecimento já foi aceito e não pode ser "
                "substituído. Uma alteração futura deverá ser feita por aditivo."
            ),
        )
    item.dtdisponibilizacao = datetime.now()
    estabelecimento.vrtaxaing = item.vrtaxaing
    estabelecimento.vrtaxaminimaingresso = item.vrtaxaminimaingresso
    estabelecimento.vranuidade = item.vranuidade
    estabelecimento.vrmensalidade = item.vrmensalidade
    db.add(item)
    db.add(
        LeadMensagem(
            leadparceiro_id=estabelecimento.leadparceiro_id,
            leadestabelecimento_id=leadestabelecimento_id,
            origem="CLUBBAR",
            mensagem="Pré-contrato enviado.",
            lida="N",
        )
    )
    db.commit()
    db.refresh(item)
    return _out(item)


class RetificacaoContratoIn(BaseModel):
    motivo: str = Field(min_length=10, max_length=500)
    cpfcnpj: str = Field(min_length=11, max_length=18)
    nmrazaosocial: str = Field(min_length=2, max_length=160)
    cep: str = Field(pattern=r"^\d{8}$")
    endereco: str = Field(min_length=1, max_length=255)
    numero: str = Field(min_length=1, max_length=20)
    bairro: str = Field(min_length=1, max_length=120)
    complemento: str | None = Field(default=None, max_length=120)
    estado_id: int = Field(gt=0)
    cidade_id: int = Field(gt=0)
    vrtaxaprod: Decimal = Field(ge=0, le=100, max_digits=10, decimal_places=2)
    vrtaxaing: Decimal = Field(ge=0, le=100, max_digits=10, decimal_places=2)
    vrtaxaminimaingresso: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    vranuidade: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    vrmensalidade: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    prazo_anuidade_meses: int | None = Field(default=None, ge=1, le=1200)
    prazo_mensalidade_meses: int | None = Field(default=None, ge=1, le=1200)
    prazo_taxa_produtos_meses: int | None = Field(default=None, ge=1, le=1200)
    renovar_taxa_produtos: bool = False
    renovar_anuidade: bool = False
    renovar_mensalidade: bool = False
    confirma_mesma_parte: bool = False


class ContratoSubstitutivoIn(BaseModel):
    contrato_vigente_id: int = Field(gt=0)
    conteudocontrato: str = Field(min_length=100)


@router.post("/estabelecimento/{leadestabelecimento_id}/substituicoes", status_code=201)
def disponibilizar_contrato_substitutivo(
    leadestabelecimento_id: int,
    dados: ContratoSubstitutivoIn,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    estabelecimento = db.get(LeadEstabelecimento, leadestabelecimento_id, with_for_update=True)
    if estabelecimento is None:
        raise HTTPException(404, "Estabelecimento não encontrado.")
    if estabelecimento.status not in (StatusLeadEstabelecimento.ACEITOU_PARCERIA, StatusLeadEstabelecimento.CONVERTIDO):
        raise HTTPException(409, "Só é possível substituir o pré-contrato de uma parceria aceita.")
    texto = dados.conteudocontrato.strip()
    if len(texto) < 100 or len(texto.encode("utf-8")) > 65535 or "{{" in texto:
        raise HTTPException(422, "Informe o texto completo do pré-contrato, com os dados preenchidos.")
    vigente = contrato_integral_vigente(db, leadestabelecimento_id)
    if vigente is None or vigente.leadestabelecimentocontrato_id != dados.contrato_vigente_id:
        raise HTTPException(409, "O pré-contrato vigente mudou. Confira a versão antes de emitir a substituição.")

    instrumentos = db.query(LeadEstabelecimentoContrato).filter_by(leadestabelecimento_id=leadestabelecimento_id)
    pendente = instrumentos.filter(LeadEstabelecimentoContrato.status.in_(("RASCUNHO", "ENVIADO"))).first()
    if pendente is not None:
        if (pendente.tipoinstrumento == "SUBSTITUICAO" and pendente.status == "ENVIADO"
                and pendente.contratoorigem_id == dados.contrato_vigente_id
                and pendente.conteudocontrato == texto):
            return _out(pendente)
        raise HTTPException(409, "Já existe um instrumento pendente para este estabelecimento.")

    condicoes = instrumentos.filter_by(
        contratoorigem_id=dados.contrato_vigente_id, tipoinstrumento="RETIFICACAO", status="ACEITO",
    ).order_by(LeadEstabelecimentoContrato.nrretificacao.desc()).first() or vigente
    campos = (
        "vrtaxaprod", "vrtaxaing", "vrtaxaminimaingresso", "vranuidade", "vrmensalidade",
        "prazo_anuidade_meses", "prazo_mensalidade_meses", "prazo_taxa_produtos_meses",
        "titularfinanceiro_id", "tipopessoa", "cpfcnpjcontratante", "nmrazaosocial",
        "cepcontratante", "enderecocontratante", "numerocontratante", "complementocontratante",
        "bairrocontratante", "estado_id_contratante", "cidade_id_contratante",
    )
    if not condicoes.cpfcnpjcontratante or not condicoes.nmrazaosocial:
        raise HTTPException(422, "Os dados do contratante estão incompletos no instrumento vigente.")
    item = LeadEstabelecimentoContrato(
        tipoinstrumento="SUBSTITUICAO", status="ENVIADO",
        contratoorigem_id=dados.contrato_vigente_id, leadestabelecimento_id=leadestabelecimento_id,
        contratopadrao_id=vigente.contratopadrao_id, taxapadrao_id=vigente.taxapadrao_id,
        versao=vigente.versao, vrimplantacao=vigente.vrimplantacao,
        conteudocontrato=texto, hashdocumento=sha256(texto.encode("utf-8")).hexdigest(),
        dtdisponibilizacao=datetime.now(),
        **{campo: getattr(condicoes, campo) for campo in campos},
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _out(item)


def _preparar_retificacao(db: Session, estabelecimento_id: int, dados: RetificacaoContratoIn):
    estabelecimento = db.get(LeadEstabelecimento, estabelecimento_id)
    if estabelecimento is None:
        raise HTTPException(404, "Estabelecimento não encontrado.")
    original = contrato_integral_vigente(db, estabelecimento_id)
    if original is None:
        raise HTTPException(409, "É necessário um pré-contrato original aceito para emitir uma retificação.")
    pendente = db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.contratoorigem_id == original.leadestabelecimentocontrato_id,
        LeadEstabelecimentoContrato.status.in_(("RASCUNHO", "ENVIADO")),
    ).first()
    if pendente is not None:
        raise HTTPException(409, "Já existe um instrumento pendente para este pré-contrato.")
    anterior = db.query(LeadEstabelecimentoContrato).filter(
        LeadEstabelecimentoContrato.contratoorigem_id == original.leadestabelecimentocontrato_id,
        LeadEstabelecimentoContrato.tipoinstrumento == "RETIFICACAO",
        LeadEstabelecimentoContrato.status == "ACEITO",
    ).order_by(LeadEstabelecimentoContrato.nrretificacao.desc()).first() or original
    cidade = db.get(Cidade, dados.cidade_id)
    estado = db.get(Estado, dados.estado_id)
    if cidade is None or estado is None or cidade.estado_id != estado.estado_id:
        raise HTTPException(422, "Cidade e estado informados são incompatíveis.")
    try:
        documento = normalizar_cpf_cnpj(dados.cpfcnpj)
        anterior_documento = normalizar_cpf_cnpj(anterior.cpfcnpjcontratante)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not documento or not anterior_documento:
        raise HTTPException(422, "O pré-contrato e a retificação precisam ter CPF/CNPJ informado.")
    if anterior_documento != documento:
        if len(anterior_documento) != len(documento):
            raise HTTPException(422, "A mudança entre CPF e CNPJ exige novo pré-contrato, não retificação.")
        if not dados.confirma_mesma_parte:
            raise HTTPException(422, "Confirme que o CPF/CNPJ corrigido pertence à mesma parte contratante.")
        try:
            validar_documento_acesso(documento)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if not all((valor or "").strip() for valor in (dados.endereco, dados.numero, dados.bairro, dados.nmrazaosocial, dados.motivo)):
        raise HTTPException(422, "Preencha os dados corrigidos e a justificativa.")
    numero = db.query(LeadEstabelecimentoContrato.nrretificacao).filter(
        LeadEstabelecimentoContrato.contratoorigem_id == original.leadestabelecimentocontrato_id,
        LeadEstabelecimentoContrato.tipoinstrumento == "RETIFICACAO",
    ).order_by(LeadEstabelecimentoContrato.nrretificacao.desc()).first()
    nrretificacao = int(numero[0] or 0) + 1 if numero else 1
    complemento = f", {dados.complemento.strip()}" if dados.complemento and dados.complemento.strip() else ""
    endereco_novo = f"{dados.endereco.strip()}, {dados.numero.strip()}{complemento}, bairro {dados.bairro.strip()}, {cidade.nmcidade}/{estado.sgestado}, CEP {dados.cep}"
    alteracoes = []
    def registrar(rotulo, antigo, novo):
        if str(antigo or "").strip() != str(novo or "").strip():
            alteracoes.append(f"{rotulo}: de '{antigo or 'não informado'}' para '{novo}'.")
    registrar("CPF/CNPJ", anterior.cpfcnpjcontratante, documento)
    registrar("Nome ou razão social", anterior.nmrazaosocial, dados.nmrazaosocial.strip())
    anterior_endereco = f"{anterior.enderecocontratante or 'não informado'}, {anterior.numerocontratante or 'não informado'}, bairro {anterior.bairrocontratante or 'não informado'}, CEP {anterior.cepcontratante or 'não informado'}"
    if (anterior.cepcontratante, anterior.enderecocontratante, anterior.numerocontratante, anterior.bairrocontratante, anterior.complementocontratante, anterior.estado_id_contratante, anterior.cidade_id_contratante) != (dados.cep, dados.endereco.strip(), dados.numero.strip(), dados.bairro.strip(), (dados.complemento or "").strip() or None, dados.estado_id, dados.cidade_id):
        alteracoes.append(f"Endereço: de '{anterior_endereco}' para '{endereco_novo}'.")
    registrar("Taxa de produtos", f"{Decimal(anterior.vrtaxaprod):.2f}%", f"{dados.vrtaxaprod:.2f}%")
    registrar("Taxa de ingressos", f"{Decimal(anterior.vrtaxaing):.2f}%", f"{dados.vrtaxaing:.2f}%")
    registrar("Valor mínimo cobrado por ingresso", f"R$ {Decimal(anterior.vrtaxaminimaingresso):.2f}", f"R$ {dados.vrtaxaminimaingresso:.2f}")
    def valor_novo(campo):
        return getattr(dados, campo) if campo in dados.model_fields_set else getattr(anterior, campo)
    for campo, rotulo in (("vranuidade", "Anuidade"), ("vrmensalidade", "Mensalidade")):
        antigo, novo = getattr(anterior, campo), valor_novo(campo)
        if antigo != novo:
            registrar(rotulo, 'não informado' if antigo is None else f'R$ {antigo:.2f}',
                      'não informado' if novo is None else f'R$ {novo:.2f}')
    for campo, rotulo in (("prazo_anuidade_meses", "Prazo da anuidade"),
                          ("prazo_mensalidade_meses", "Prazo da mensalidade"),
                          ("prazo_taxa_produtos_meses", "Prazo da taxa de produtos")):
        antigo, novo = getattr(anterior, campo), valor_novo(campo)
        if antigo != novo:
            registrar(rotulo, f'{antigo} mês(es)' if antigo else 'sem prazo determinado',
                      f'{novo} mês(es)' if novo else 'sem prazo determinado')
    if dados.renovar_taxa_produtos:
        alteracoes.append('Renovação da taxa de produtos a partir da assinatura deste termo.')
    if dados.renovar_anuidade:
        alteracoes.append('Renovação da anuidade a partir da assinatura deste termo.')
    if dados.renovar_mensalidade:
        alteracoes.append('Renovação da mensalidade a partir da assinatura deste termo.')
    if not alteracoes:
        raise HTTPException(422, "Nenhum dado foi alterado em relação ao instrumento vigente.")
    texto = (
        f"{nrretificacao}º TERMO DE RETIFICAÇÃO E RATIFICAÇÃO DO CONTRATO CLUBBAR\n"
        f"Contrato nº {original.leadestabelecimentocontrato_id}, aceito em {formatar_data_br(original.dtaceite) if original.dtaceite else 'data não registrada'} e identificado pelo hash {original.hashdocumento or 'não registrado'}.\n"
        f"Estabelecimento: {estabelecimento.nmestabelecimento}.\n"
        f"Justificativa: {dados.motivo.strip()}\n"
        "As partes retificam os dados abaixo, com efeitos a partir do aceite deste termo:\n"
        + "\n".join(f"- {linha}" for linha in alteracoes)
        + "\nOs prazos das condições comerciais alteradas ou renovadas contam do aceite deste termo; as demais mantêm seu início anterior."
        + "\nPermanecem ratificadas as demais cláusulas e condições do contrato original e dos termos anteriores que não forem incompatíveis com esta retificação."
    )
    return original, anterior, nrretificacao, documento, texto


@router.post("/estabelecimento/{leadestabelecimento_id}/retificacoes/previsualizar")
def previsualizar_retificacao(leadestabelecimento_id: int, dados: RetificacaoContratoIn, _: dict = Depends(get_operador_logado), db: Session = Depends(get_db)):
    _, _, numero, _, texto = _preparar_retificacao(db, leadestabelecimento_id, dados)
    return {"nrretificacao": numero, "conteudocontrato": texto}


@router.post("/estabelecimento/{leadestabelecimento_id}/retificacoes", status_code=201)
def criar_retificacao(leadestabelecimento_id: int, dados: RetificacaoContratoIn, _: dict = Depends(get_operador_logado), db: Session = Depends(get_db)):
    db.get(LeadEstabelecimento, leadestabelecimento_id, with_for_update=True)
    original, anterior, numero, documento, texto = _preparar_retificacao(db, leadestabelecimento_id, dados)
    def valor_novo(campo):
        return getattr(dados, campo) if campo in dados.model_fields_set else getattr(anterior, campo)
    item = LeadEstabelecimentoContrato(
        tipoinstrumento="RETIFICACAO", contratoorigem_id=original.leadestabelecimentocontrato_id,
        nrretificacao=numero, dsjustificativa=dados.motivo.strip(),
        mesmaparteconfirmada="S" if dados.confirma_mesma_parte else "N",
        leadestabelecimento_id=leadestabelecimento_id, contratopadrao_id=original.contratopadrao_id,
        taxapadrao_id=original.taxapadrao_id, status="ENVIADO", versao=original.versao,
        vrtaxaprod=dados.vrtaxaprod, vrtaxaing=dados.vrtaxaing,
        vrtaxaminimaingresso=dados.vrtaxaminimaingresso, vrimplantacao=original.vrimplantacao,
        vranuidade=valor_novo('vranuidade'), vrmensalidade=valor_novo('vrmensalidade'),
        prazo_anuidade_meses=valor_novo('prazo_anuidade_meses'),
        prazo_mensalidade_meses=valor_novo('prazo_mensalidade_meses'),
        prazo_taxa_produtos_meses=valor_novo('prazo_taxa_produtos_meses'),
        renova_taxa_produtos=dados.renovar_taxa_produtos,
        renova_anuidade=dados.renovar_anuidade,
        renova_mensalidade=dados.renovar_mensalidade,
        tipopessoa="PJ" if len(documento) == 14 else "PF", cpfcnpjcontratante=documento,
        nmrazaosocial=dados.nmrazaosocial.strip(), cepcontratante=dados.cep,
        enderecocontratante=dados.endereco.strip(), numerocontratante=dados.numero.strip(),
        bairrocontratante=dados.bairro.strip(), complementocontratante=(dados.complemento or "").strip() or None,
        estado_id_contratante=dados.estado_id, cidade_id_contratante=dados.cidade_id,
        conteudocontrato=texto, hashdocumento=sha256(texto.encode("utf-8")).hexdigest(),
        dtdisponibilizacao=datetime.now(),
    )
    db.add(item)
    estabelecimento = db.get(LeadEstabelecimento, leadestabelecimento_id)
    lead = db.get(LeadParceiro, estabelecimento.leadparceiro_id)
    db.add(LeadMensagem(
        leadparceiro_id=estabelecimento.leadparceiro_id,
        leadestabelecimento_id=leadestabelecimento_id, origem="CLUBBAR",
        mensagem=f"Retificação nº {numero} do contrato disponível para revisão e assinatura.", lida="N",
    ))
    db.commit()
    db.refresh(item)
    resultado = _out(item)
    try:
        enviar_aviso_retificacao(lead.email, lead.nmresponsavel, estabelecimento.nmestabelecimento, numero)
        resultado['email_enviado'] = True
    except Exception:
        logging.getLogger(__name__).exception('Falha ao enviar aviso de retificação id=%s', item.leadestabelecimentocontrato_id)
        resultado['email_enviado'] = False
    return resultado


@router.patch("/retificacoes/{retificacao_id}/cancelar")
def cancelar_retificacao(retificacao_id: int, _: dict = Depends(get_operador_logado), db: Session = Depends(get_db)):
    item = db.get(LeadEstabelecimentoContrato, retificacao_id, with_for_update=True)
    if item is None or item.tipoinstrumento != "RETIFICACAO":
        raise HTTPException(404, "Retificação não encontrada.")
    if item.status != "ENVIADO":
        raise HTTPException(409, "Somente uma retificação pendente pode ser cancelada.")
    item.status = "CANCELADO"
    db.commit()
    return _out(item)


@router.patch("/substituicoes/{contrato_id}/cancelar")
def cancelar_contrato_substitutivo(
    contrato_id: int, _: dict = Depends(get_operador_logado), db: Session = Depends(get_db),
):
    item = db.get(LeadEstabelecimentoContrato, contrato_id, with_for_update=True)
    if item is None or item.tipoinstrumento != "SUBSTITUICAO":
        raise HTTPException(404, "Pré-contrato substitutivo não encontrado.")
    if item.status != "ENVIADO":
        raise HTTPException(409, "Somente um pré-contrato pendente pode ser cancelado.")
    item.status = "CANCELADO"
    db.commit()
    return _out(item)


class DadosContratoPortal(BaseModel):
    cpfcnpj: str = Field(min_length=11, max_length=18)
    nmrazaosocial: str = Field(min_length=2, max_length=160)


class EnderecoContratoPortal(BaseModel):
    cep: str = Field(pattern=r"^\d{8}$")
    endereco: str = Field(min_length=1, max_length=255)
    numero: str = Field(min_length=1, max_length=20)
    bairro: str = Field(min_length=1, max_length=120)
    complemento: str | None = Field(default=None, max_length=120)
    estado_id: int = Field(gt=0)
    cidade_id: int = Field(gt=0)


@portal_router.patch("/contratos/{contrato_id}/dados")
def salvar_dados_contrato_portal(
    contrato_id: int, dados: DadosContratoPortal,
    lead: LeadParceiro = Depends(obter_lead_portal), db: Session = Depends(get_db),
):
    return _out(preencher_contrato_portal(db, lead.leadparceiro_id, contrato_id, dados.cpfcnpj, dados.nmrazaosocial))


@portal_router.patch("/contratos/{contrato_id}/endereco")
def atualizar_endereco_contrato_portal(
    contrato_id: int, dados: EnderecoContratoPortal,
    lead: LeadParceiro = Depends(obter_lead_portal), db: Session = Depends(get_db),
):
    item = db.query(LeadEstabelecimentoContrato).join(LeadEstabelecimento).filter(
        LeadEstabelecimentoContrato.leadestabelecimentocontrato_id == contrato_id,
        LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
    ).with_for_update().first()
    if item is None:
        raise HTTPException(404, "Pré-contrato não encontrado.")
    if item.status not in ("RASCUNHO", "ENVIADO"):
        raise HTTPException(409, "O endereço de um pré-contrato aceito não pode ser alterado.")
    if item.tipoinstrumento != "ORIGINAL":
        raise HTTPException(409, "Peça à equipe Clubbar a correção e reemissão do documento.")
    estabelecimento = db.get(LeadEstabelecimento, item.leadestabelecimento_id)
    cidade = db.get(Cidade, dados.cidade_id)
    estado = db.get(Estado, dados.estado_id)
    if cidade is None or estado is None or cidade.estado_id != estado.estado_id:
        raise HTTPException(422, "Selecione uma cidade e um estado compatíveis.")
    if not all((valor or "").strip() for valor in (dados.endereco, dados.numero, dados.bairro)):
        raise HTTPException(422, "Informe endereço, número e bairro do estabelecimento.")
    cidade_antiga = db.get(Cidade, estabelecimento.cidade_id) if estabelecimento.cidade_id else None
    estado_antigo = db.get(Estado, estabelecimento.estado_id) if estabelecimento.estado_id else None
    endereco_antigo = endereco_contrato(estabelecimento, cidade_antiga, estado_antigo)
    if endereco_antigo not in item.conteudocontrato:
        raise HTTPException(409, "O endereço não foi localizado no texto do pré-contrato. Solicite à equipe Clubbar um novo pré-contrato antes de assinar.")
    estabelecimento.cep = dados.cep
    estabelecimento.endereco = dados.endereco.strip()
    estabelecimento.numero = dados.numero.strip()
    estabelecimento.bairro = dados.bairro.strip()
    estabelecimento.complemento = (dados.complemento or "").strip() or None
    estabelecimento.estado_id = dados.estado_id
    estabelecimento.cidade_id = dados.cidade_id
    item.cepcontratante = estabelecimento.cep
    item.enderecocontratante = estabelecimento.endereco
    item.numerocontratante = estabelecimento.numero
    item.bairrocontratante = estabelecimento.bairro
    item.complementocontratante = estabelecimento.complemento
    item.estado_id_contratante = estabelecimento.estado_id
    item.cidade_id_contratante = estabelecimento.cidade_id
    item.conteudocontrato = item.conteudocontrato.replace(
        endereco_antigo, endereco_contrato(estabelecimento, cidade, estado)
    )
    item.hashdocumento = sha256(item.conteudocontrato.encode("utf-8")).hexdigest()
    db.commit()
    db.refresh(item)
    return _out(item)


async def _converter_apos_assinatura(db, lead, estabelecimento):
    # Reutiliza a mesma transação e as validações da conversão existente.
    from app.routers.leadparceiro import converter_lead_em_parceiro
    from app.schemas.leadparceiro import ConverterLeadParceiroIn

    await converter_lead_em_parceiro(
        lead.leadparceiro_id,
        ConverterLeadParceiroIn(
            leadestabelecimento_id=estabelecimento.leadestabelecimento_id,
            tipo_loja=estabelecimento.tipo,
            email_responsavel=lead.email,
        ),
        {},
        db,
    )


@portal_router.patch("/contratos/{leadestabelecimentocontrato_id}/aceitar")
async def aceitar_contrato(
    leadestabelecimentocontrato_id: int,
    request: Request,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    item = (
        db.query(LeadEstabelecimentoContrato)
        .join(
            LeadEstabelecimento,
            LeadEstabelecimento.leadestabelecimento_id
            == LeadEstabelecimentoContrato.leadestabelecimento_id,
        )
        .filter(
            LeadEstabelecimentoContrato.leadestabelecimentocontrato_id
            == leadestabelecimentocontrato_id,
            LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
        )
        .with_for_update()
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Pré-contrato não encontrado.")
    if item.status == "RASCUNHO":
        raise HTTPException(422, "Preencha os dados do pré-contrato antes de assinar.")
    if "{{CONDICOES_COMERCIAIS}}" in item.conteudocontrato:
        raise HTTPException(422, "Selecione a modalidade comercial antes de assinar.")
    if item.status not in ("ENVIADO", "ACEITO"):
        raise HTTPException(409, "Este instrumento não está disponível para assinatura.")
    contrato_inicial = item.tipoinstrumento not in ("RETIFICACAO", "SUBSTITUICAO")
    if item.status == "ACEITO" and contrato_inicial:
        vigente = contrato_integral_vigente(db, item.leadestabelecimento_id)
        if vigente and vigente.leadestabelecimentocontrato_id != item.leadestabelecimentocontrato_id:
            return _out(item)
    if item.status != "ACEITO":
        instante_aceite = datetime.now()
        estabelecimento = db.get(LeadEstabelecimento, item.leadestabelecimento_id)
        if not contrato_inicial:
            vigente = contrato_integral_vigente(db, item.leadestabelecimento_id)
            if vigente is None or vigente.leadestabelecimentocontrato_id != item.contratoorigem_id:
                raise HTTPException(409, "Este instrumento precisa se referir ao pré-contrato vigente.")
            if item.hashdocumento != sha256(item.conteudocontrato.encode("utf-8")).hexdigest():
                raise HTTPException(409, "A integridade do documento não confere.")
        if item.tipoinstrumento == "RETIFICACAO":
            cidade = db.get(Cidade, item.cidade_id_contratante)
            estado = db.get(Estado, item.estado_id_contratante)
            if (len("".join(c for c in (item.cepcontratante or "") if c.isdigit())) != 8
                or not all((v or "").strip() for v in (item.enderecocontratante, item.numerocontratante, item.bairrocontratante, item.nmrazaosocial))
                or cidade is None or estado is None or cidade.estado_id != estado.estado_id):
                raise HTTPException(422, "O termo de retificação contém dados obrigatórios incompletos.")
            # O contratante pode ter documento diferente do estabelecimento.
            # A assinatura não altera a identidade fiscal do lead ou da loja.
            estabelecimento.cep = item.cepcontratante
            estabelecimento.endereco = item.enderecocontratante
            estabelecimento.numero = item.numerocontratante
            estabelecimento.bairro = item.bairrocontratante
            estabelecimento.complemento = item.complementocontratante
            estabelecimento.estado_id = item.estado_id_contratante
            estabelecimento.cidade_id = item.cidade_id_contratante
            estabelecimento.vrtaxaprod = item.vrtaxaprod
            estabelecimento.vrtaxaing = item.vrtaxaing
            estabelecimento.vrtaxaminimaingresso = item.vrtaxaminimaingresso
            estabelecimento.vranuidade = item.vranuidade
            estabelecimento.vrmensalidade = item.vrmensalidade
            estabelecimento.prazo_anuidade_meses = item.prazo_anuidade_meses
            estabelecimento.prazo_mensalidade_meses = item.prazo_mensalidade_meses
            estabelecimento.prazo_taxa_produtos_meses = item.prazo_taxa_produtos_meses
            loja = db.query(Loja).filter(Loja.leadestabelecimento_id == estabelecimento.leadestabelecimento_id).first()
            if loja is not None:
                mudou_anuidade = loja.vranuidade != item.vranuidade or loja.prazo_anuidade_meses != item.prazo_anuidade_meses or item.renova_anuidade
                mudou_mensalidade = loja.vrmensalidade != item.vrmensalidade or loja.prazo_mensalidade_meses != item.prazo_mensalidade_meses or item.renova_mensalidade
                mudou_produtos = loja.vrtaxaprod != item.vrtaxaprod or loja.prazo_taxa_produtos_meses != item.prazo_taxa_produtos_meses or item.renova_taxa_produtos
                loja.endloja = item.enderecocontratante
                loja.nrendeloja = item.numerocontratante
                loja.nrceploja = item.cepcontratante
                loja.dsbairroloja = item.bairrocontratante
                loja.complementoloja = item.complementocontratante
                loja.estado_id = item.estado_id_contratante
                loja.cidade_id = item.cidade_id_contratante
                loja.vrtaxaprod = item.vrtaxaprod
                loja.vrtaxaing = item.vrtaxaing
                loja.vrtaxaminimaingresso = item.vrtaxaminimaingresso
                loja.vranuidade = item.vranuidade
                loja.vrmensalidade = item.vrmensalidade
                loja.prazo_anuidade_meses = item.prazo_anuidade_meses
                loja.prazo_mensalidade_meses = item.prazo_mensalidade_meses
                loja.prazo_taxa_produtos_meses = item.prazo_taxa_produtos_meses
                if mudou_anuidade: loja.dtinicio_anuidade = instante_aceite
                if mudou_mensalidade: loja.dtinicio_mensalidade = instante_aceite
                if mudou_produtos: loja.dtinicio_taxa_produtos = instante_aceite
        elif contrato_inicial:
            pendentes = campos_endereco_pendentes(estabelecimento)
            if pendentes:
                raise HTTPException(422, "Complete o endereço do estabelecimento antes de assinar: " + ", ".join(pendentes) + ".")
            cidade = db.get(Cidade, estabelecimento.cidade_id)
            estado = db.get(Estado, estabelecimento.estado_id)
            if cidade is None or estado is None or cidade.estado_id != estado.estado_id:
                raise HTTPException(422, "Corrija a cidade e o estado do estabelecimento antes de assinar.")
            if (
                item.cepcontratante != estabelecimento.cep
                or item.enderecocontratante != estabelecimento.endereco
                or item.numerocontratante != estabelecimento.numero
                or item.bairrocontratante != estabelecimento.bairro
                or item.estado_id_contratante != estabelecimento.estado_id
                or item.cidade_id_contratante != estabelecimento.cidade_id
                or endereco_contrato(estabelecimento, cidade, estado) not in item.conteudocontrato
            ):
                raise HTTPException(422, "O endereço do pré-contrato precisa ser atualizado antes da assinatura.")
            estabelecimento.vrtaxaprod = item.vrtaxaprod
            estabelecimento.vrtaxaing = item.vrtaxaing
            estabelecimento.vrtaxaminimaingresso = item.vrtaxaminimaingresso
            estabelecimento.vranuidade = item.vranuidade
            estabelecimento.vrmensalidade = item.vrmensalidade
            estabelecimento.prazo_anuidade_meses = item.prazo_anuidade_meses
            estabelecimento.prazo_mensalidade_meses = item.prazo_mensalidade_meses
            estabelecimento.prazo_taxa_produtos_meses = item.prazo_taxa_produtos_meses
        item.status = "ACEITO"
        item.nmsignatario = lead.nmresponsavel
        item.cpfcnpjsignatario = item.cpfcnpjcontratante
        item.ipaceite = request.client.host if request.client else None
        item.dtaceite = instante_aceite
        if contrato_inicial:
            estabelecimento.status = StatusLeadEstabelecimento.ACEITOU_PARCERIA
            estabelecimento.dtaceite = item.dtaceite
        else:
            db.commit()
            db.refresh(item)
    elif contrato_inicial:
        estabelecimento = db.get(LeadEstabelecimento, item.leadestabelecimento_id)
        status_estabelecimento = (
            estabelecimento.status.value
            if hasattr(estabelecimento.status, "value")
            else estabelecimento.status
        )
        if status_estabelecimento not in (
            StatusLeadEstabelecimento.ACEITOU_PARCERIA.value,
            StatusLeadEstabelecimento.CONVERTIDO.value,
            StatusLeadEstabelecimento.RECUSOU_PARCERIA.value,
        ):
            estabelecimento.status = StatusLeadEstabelecimento.ACEITOU_PARCERIA
            estabelecimento.dtaceite = item.dtaceite
    conversao_pendente = False
    if contrato_inicial:
        estabelecimento = db.get(LeadEstabelecimento, item.leadestabelecimento_id)
        status_atual = getattr(estabelecimento.status, "value", estabelecimento.status)
        if status_atual != StatusLeadEstabelecimento.CONVERTIDO.value:
            from app.routers.leadparceiro import EmailResponsavelJaCadastrado
            try:
                # A sessão de produção não faz autoflush; a conversão precisa
                # enxergar o aceite ainda dentro da mesma transação.
                db.flush()
                await _converter_apos_assinatura(db, lead, estabelecimento)
            except EmailResponsavelJaCadastrado:
                # A assinatura é registrada; a associação ao usuário existente
                # precisa ser resolvida sem transferir acesso entre empresas.
                db.commit()
                conversao_pendente = True
            except Exception:
                db.rollback()
                raise
        db.refresh(item)
    resultado = _out(item)
    if conversao_pendente:
        resultado["ativacao_pendente"] = True
    return resultado


@portal_router.get("/contratos/{leadestabelecimentocontrato_id}/implantacao")
async def consultar_implantacao_portal(
    leadestabelecimentocontrato_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    contrato = db.query(LeadEstabelecimentoContrato).join(LeadEstabelecimento).filter(
        LeadEstabelecimentoContrato.leadestabelecimentocontrato_id == leadestabelecimentocontrato_id,
        LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
    ).first()
    if not contrato or contrato.status != "ACEITO":
        raise HTTPException(404, "Pré-contrato aceito não encontrado")
    if contrato.tipoinstrumento == "RETIFICACAO":
        contrato = db.get(LeadEstabelecimentoContrato, contrato.contratoorigem_id)
        if contrato is None or contrato.status != "ACEITO":
            raise HTTPException(409, "Pré-contrato original aceito não encontrado.")
    raise HTTPException(410, "A taxa de implantação não é mais cobrada.")


@router.get("/estabelecimento/{leadestabelecimento_id}/implantacao")
async def consultar_implantacao_admin(
    leadestabelecimento_id: int,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    contrato = _contrato_original_aceito(db, leadestabelecimento_id)
    cobranca = db.query(CobrancaImplantacao).filter(
        CobrancaImplantacao.leadestabelecimentocontrato_id
        == contrato.leadestabelecimentocontrato_id
    ).first()
    if not cobranca:
        return {
            "cobrancaimplantacao_id": None,
            "leadestabelecimentocontrato_id": (
                contrato.leadestabelecimentocontrato_id
            ),
            "leadestabelecimento_id": leadestabelecimento_id,
            "organizacao_id": None,
            "valor": float(contrato.vrimplantacao or 0),
            "status": (
                "SEM_TAXA"
                if float(contrato.vrimplantacao or 0) <= 0
                else "NAO_GERADA"
            ),
            "checkout_url": None,
            "billing_type": None,
            "dtvencimento": None,
            "dtpagamento": None,
            "dtisencao": None,
            "justificativaisencao": None,
        }
    cobranca = await reconciliar_cobranca_implantacao(db, cobranca)
    return saida_cobranca(cobranca)


@router.patch("/estabelecimento/{leadestabelecimento_id}/implantacao/isentar")
async def isentar_implantacao_por_estabelecimento(
    leadestabelecimento_id: int,
    dados: IsencaoImplantacaoIn,
    operador: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    contrato = _contrato_original_aceito(db, leadestabelecimento_id)
    if float(contrato.vrimplantacao or 0) <= 0:
        raise HTTPException(409, "Este pré-contrato não possui taxa de implantação.")
    cobranca = await _registrar_isencao_implantacao(
        db, contrato, dados, operador
    )
    return saida_cobranca(cobranca)


@router.patch("/implantacao/{cobrancaimplantacao_id}/isentar")
async def isentar_implantacao(
    cobrancaimplantacao_id: int,
    dados: IsencaoImplantacaoIn,
    operador: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    cobranca = db.query(CobrancaImplantacao).filter(
        CobrancaImplantacao.cobrancaimplantacao_id == cobrancaimplantacao_id
    ).with_for_update().first()
    if not cobranca:
        raise HTTPException(404, "Cobrança de implantação não encontrada")
    contrato = db.get(
        LeadEstabelecimentoContrato,
        cobranca.leadestabelecimentocontrato_id,
    )
    if contrato is None:
        raise HTTPException(404, "Pré-contrato da implantação não encontrado.")
    cobranca = await _registrar_isencao_implantacao(
        db, contrato, dados, operador
    )
    return saida_cobranca(cobranca)
