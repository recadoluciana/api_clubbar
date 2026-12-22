from app.services.lead_documento_service import tratar_integridade_documento
from app.services.contrato_automatico import (
    atualizar_contrato_pendente,
    contrato_base,
    garantir_contrato,
)
#portalparceiro.py
from datetime import datetime, timedelta
from secrets import randbelow

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.leadagendamento import LeadAgendamento
from app.models.leadmaterial import LeadMaterial
from app.models.leadmensagem import LeadMensagem
from app.models.leadparceiro import LeadParceiro
from app.models.leadacesso import LeadCodigoAcesso
from app.core.security import hash_senha, verificar_senha
from app.models.leadestabelecimento import LeadEstabelecimento
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.contratolead import LeadEstabelecimentoContrato
from app.models.cobrancaimplantacao import CobrancaImplantacao
from app.services.implantacao_service import saida_cobranca
from app.schemas.portalparceiro import (
    PortalAgendamentoResposta,
    PortalStatusUpdate,
    PortalMensagemCreate,
    PortalEstabelecimentoCreate,
    PortalEstabelecimentoUpdate,
    PortalLoginLead,
    PortalSolicitarCodigo,
    PortalConfirmarCodigo,
    PortalRecuperarDados,
)
from app.services.portal_acesso_service import criar_acesso_portal, obter_lead_portal, revogar_acesso_portal
from app.services.email_service import (
    enviar_dados_portal_lead,
    enviar_codigo_acesso_portal,
    enviar_notificacao_interesse_suporte,
)
from app.services.endereco_lead import validar_cep_lead
from app.utils.documento import normalizar_cpf_cnpj, validar_documento_acesso


router = APIRouter(
    prefix="/portal-parceiro",
    tags=["Portal do parceiro"],
)


def _somente_digitos(valor: str | None) -> str:
    return "".join(caractere for caractere in (valor or "") if caractere.isdigit())


def _selecionar_lead_login(
    candidatos: list[LeadParceiro], telefone: str
) -> LeadParceiro | None:
    telefone_normalizado = _somente_digitos(telefone)
    return next(
        (
            candidato
            for candidato in candidatos
            if _somente_digitos(candidato.telefone) == telefone_normalizado
        ),
        None,
    )


def _lead_por_documento(db: Session, documento: str, email: str | None = None):
    # O e-mail só é solicitado quando o documento pertence a contas distintas.
    ids = (db.query(LeadEstabelecimento.leadparceiro_id)
           .filter(LeadEstabelecimento.cpfcnpj == documento).distinct().all())
    if len(ids) > 1 and not email:
        return None, True
    if email:
        candidatos = (db.query(LeadParceiro.leadparceiro_id)
                      .filter(LeadParceiro.leadparceiro_id.in_([item[0] for item in ids]),
                              func.lower(func.trim(LeadParceiro.email)) == str(email).strip().lower())
                      .limit(2).all())
        if len(candidatos) != 1:
            return None, False
        lead_id = candidatos[0][0]
    elif len(ids) == 1:
        lead_id = ids[0][0]
    else:
        return None, False
    lead = (db.query(LeadParceiro).filter(LeadParceiro.leadparceiro_id == lead_id)
            .with_for_update().first())
    return lead, False


def _validar_documento_portal(valor: str) -> str:
    try:
        return validar_documento_acesso(valor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Informe um CPF ou CNPJ válido.") from exc


@router.post("/sair", status_code=204)
def sair_portal(_: None = Depends(revogar_acesso_portal)):
    return None


def _mascarar_email_portal(email: str) -> str:
    local, dominio = email.strip().rsplit("@", 1)
    prefixo = local[:2] if len(local) > 2 else local[:1]
    return f"{prefixo}***@{dominio}"


@router.post("/solicitar-codigo")
def solicitar_codigo_portal(dados: PortalSolicitarCodigo, db: Session = Depends(get_db)):
    documento = _validar_documento_portal(dados.documento)
    mensagem = "Se houver cadastro para este documento, enviaremos um código ao e-mail cadastrado."
    lead, requer_email = _lead_por_documento(db, documento, dados.email)
    if requer_email:
        return {"requer_email": True, "mensagem": "Informe o e-mail da conta para receber o código."}
    if lead is None:
        return {"mensagem": mensagem}
    agora = datetime.now()
    recentes = (db.query(LeadCodigoAcesso).filter(
        LeadCodigoAcesso.leadparceiro_id == lead.leadparceiro_id,
        LeadCodigoAcesso.dtcriacao >= agora - timedelta(minutes=15)).count())
    if recentes >= 3:
        db.rollback()
        return {"mensagem": mensagem}
    db.query(LeadCodigoAcesso).filter(LeadCodigoAcesso.leadparceiro_id == lead.leadparceiro_id,
        LeadCodigoAcesso.usado == "N").update({"usado": "S"}, synchronize_session=False)
    codigo = f"{randbelow(1_000_000):06d}"
    db.add(LeadCodigoAcesso(leadparceiro_id=lead.leadparceiro_id, documento=documento,
        codigo_hash=hash_senha(codigo), expiracao=agora + timedelta(minutes=10), dtcriacao=agora))
    db.flush()
    enviar_codigo_acesso_portal(lead.email, codigo)
    db.commit()
    return {"mensagem": mensagem, "email_mascarado": _mascarar_email_portal(lead.email)}


@router.post("/confirmar-codigo")
def confirmar_codigo_portal(dados: PortalConfirmarCodigo, db: Session = Depends(get_db)):
    documento = _validar_documento_portal(dados.documento)
    lead, _ = _lead_por_documento(db, documento, dados.email)
    registro = None
    if lead is not None:
        registro = (db.query(LeadCodigoAcesso).filter(
            LeadCodigoAcesso.leadparceiro_id == lead.leadparceiro_id,
            LeadCodigoAcesso.documento == documento, LeadCodigoAcesso.usado == "N")
            .order_by(LeadCodigoAcesso.id.desc()).with_for_update().first())
    if registro is None or registro.expiracao < datetime.now() or registro.tentativas >= 5:
        db.rollback()
        raise HTTPException(status_code=401, detail="Código inválido ou expirado.")
    if not verificar_senha(dados.codigo, registro.codigo_hash):
        registro.tentativas += 1
        if registro.tentativas >= 5:
            registro.usado = "S"
        db.commit()
        raise HTTPException(status_code=401, detail="Código inválido ou expirado.")
    registro.usado = "S"
    token = criar_acesso_portal(db, leadparceiro_id=lead.leadparceiro_id)
    db.commit()
    return {"acesso": token}


@router.post("/entrar")
def entrar_portal(dados: PortalLoginLead):
    raise HTTPException(status_code=410, detail="Solicite um código de acesso com CPF ou CNPJ.")


@router.post("/recuperar-dados")
def recuperar_dados_portal(
    dados: PortalRecuperarDados, db: Session = Depends(get_db)
):
    email = str(dados.email).strip().lower()
    leads = (
        db.query(LeadParceiro)
        .filter(func.lower(func.trim(LeadParceiro.email)) == email)
        .order_by(LeadParceiro.leadparceiro_id.desc())
        .all()
    )
    if leads:
        enviar_dados_portal_lead(
            email,
            [
                {"nome": lead.nmresponsavel, "telefone": lead.telefone}
                for lead in leads
            ],
        )
    return {
        "mensagem": "Cadastro encontrado, um novo e-mail foi enviado para você poder acessar o botão Já sou cadastrado e continuar com a contratação do nosso app."
        if leads
        else "Não encontramos um cadastro com esses dados."
    }


@router.post("/estabelecimentos", status_code=status.HTTP_201_CREATED)
def cadastrar_estabelecimento(
    dados: PortalEstabelecimentoCreate,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    cidade = db.query(Cidade).filter(Cidade.cidade_id == dados.cidade_id).first()
    estado = db.get(Estado, dados.estado_id)
    if not cidade or not estado or cidade.estado_id != dados.estado_id:
        raise HTTPException(
            status_code=422,
            detail="Cidade e estado informados são incompatíveis.",
        )
    if not all((valor or "").strip() for valor in (dados.endereco, dados.numero, dados.bairro)):
        raise HTTPException(422, "Preencha o endereço completo do estabelecimento.")
    validar_cep_lead(dados.cep, cidade, estado)
    try:
        documento = validar_documento_acesso(dados.cpfcnpj)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    outro = (db.query(LeadEstabelecimento.leadparceiro_id)
             .filter(LeadEstabelecimento.cpfcnpj == documento,
                     LeadEstabelecimento.leadparceiro_id != lead.leadparceiro_id)
             .with_for_update().first())
    if outro:
        raise HTTPException(409, "CPF ou CNPJ já vinculado a outra conta. Entre em contato com o suporte.")
    item = LeadEstabelecimento(
        leadparceiro_id=lead.leadparceiro_id,
        nmestabelecimento=dados.nmestabelecimento.strip(),
        nmresponsavel=(dados.nmresponsavel or "").strip() or None,
        telefone_responsavel=dados.telefone_responsavel,
        email_responsavel=(
            str(dados.email_responsavel).lower()
            if dados.email_responsavel
            else None
        ),
        tipo=dados.tipo,
        tipovenda=dados.tipovenda,
        cpfcnpj=documento,
        telefone=dados.telefone or lead.telefone,
        email=str(dados.email).lower() if dados.email else lead.email,
        estado_id=dados.estado_id,
        cidade_id=dados.cidade_id,
        cep=dados.cep,
        endereco=dados.endereco,
        numero=dados.numero,
        complemento=dados.complemento,
        bairro=dados.bairro,
        mensagem=(dados.mensagem or "").strip() or None,
    )
    try:
        db.add(item)
        db.flush()
        garantir_contrato(db, item)
        db.commit()
    except IntegrityError as erro:
        tratar_integridade_documento(db, erro)
    db.refresh(item)
    try:
        enviar_notificacao_interesse_suporte(
            lead={
                "nmresponsavel": lead.nmresponsavel,
                "nmorganizacao": lead.nmorganizacao,
                "email": lead.email,
                "telefone": lead.telefone,
            },
            estabelecimentos=[
                {
                    "nmestabelecimento": item.nmestabelecimento,
                    "tipo": item.tipo,
                    "tipovenda": item.tipovenda,
                }
            ],
            novo_estabelecimento=True,
        )
    except Exception:
        import traceback
        traceback.print_exc()
    return {
        "leadestabelecimento_id": item.leadestabelecimento_id,
        "nmestabelecimento": item.nmestabelecimento,
        "status": item.status,
    }


@router.patch("/estabelecimentos/{leadestabelecimento_id}")
def atualizar_estabelecimento_portal(
    leadestabelecimento_id: int,
    dados: PortalEstabelecimentoUpdate,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    item = (
        db.query(LeadEstabelecimento)
        .filter(
            LeadEstabelecimento.leadestabelecimento_id == leadestabelecimento_id,
            LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
        )
        .first()
    )
    if not item:
        raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")

    contrato_assinado = (
        db.query(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id)
        .filter(
            LeadEstabelecimentoContrato.leadestabelecimento_id == item.leadestabelecimento_id,
            LeadEstabelecimentoContrato.status == "ACEITO",
        )
        .first()
    )
    if contrato_assinado:
        raise HTTPException(
            status_code=409,
            detail="Os dados não podem mais ser alterados após a assinatura do contrato.",
        )

    cidade = db.query(Cidade).filter(Cidade.cidade_id == dados.cidade_id).first()
    estado = db.get(Estado, dados.estado_id)
    if not cidade or not estado or cidade.estado_id != dados.estado_id:
        raise HTTPException(status_code=422, detail="Cidade e estado informados são incompatíveis.")
    validar_cep_lead(dados.cep, cidade, estado)

    if dados.nmestabelecimento is not None:
        item.nmestabelecimento = dados.nmestabelecimento
    item.nmresponsavel = (dados.nmresponsavel or "").strip() or None
    item.telefone_responsavel = dados.telefone_responsavel
    if "email_responsavel" in dados.model_fields_set:
        item.email_responsavel = str(dados.email_responsavel).strip().lower() if dados.email_responsavel else None
    item.tipo = dados.tipo
    item.tipovenda = dados.tipovenda
    if "cpfcnpj" in dados.model_fields_set:
        documento = _validar_documento_portal(dados.cpfcnpj or "")
        outro = (db.query(LeadEstabelecimento.leadparceiro_id)
                 .filter(LeadEstabelecimento.cpfcnpj == documento,
                         LeadEstabelecimento.leadparceiro_id != lead.leadparceiro_id)
                 .with_for_update().first())
        if outro:
            raise HTTPException(409, "CPF ou CNPJ já vinculado a outra conta. Entre em contato com o suporte.")
        item.cpfcnpj = documento
    item.estado_id = dados.estado_id
    item.cidade_id = dados.cidade_id
    item.cep = dados.cep
    item.endereco = dados.endereco.strip()
    item.numero = dados.numero.strip()
    item.complemento = (dados.complemento or "").strip() or None
    item.bairro = dados.bairro.strip()
    try:
        atualizar_contrato_pendente(db, item)
        db.commit()
    except IntegrityError as erro:
        tratar_integridade_documento(db, erro)
    db.refresh(item)
    return {
        "leadestabelecimento_id": item.leadestabelecimento_id,
        "mensagem": "Dados do estabelecimento atualizados com sucesso.",
    }


@router.get("/resumo")
def obter_resumo(
    leadestabelecimento_id: int | None = None,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    if leadestabelecimento_id is not None:
        estabelecimento_valido = (
            db.query(LeadEstabelecimento.leadestabelecimento_id)
            .filter(
                LeadEstabelecimento.leadestabelecimento_id
                == leadestabelecimento_id,
                LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
            )
            .first()
        )
        if estabelecimento_valido is None:
            raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")

    filtro_mensagem = [LeadMensagem.leadparceiro_id == lead.leadparceiro_id]
    filtro_agendamento = [
        LeadAgendamento.leadparceiro_id == lead.leadparceiro_id
    ]
    filtro_material = [LeadMaterial.leadparceiro_id == lead.leadparceiro_id]
    if leadestabelecimento_id is not None:
        filtro_mensagem.append(
            LeadMensagem.leadestabelecimento_id == leadestabelecimento_id
        )
        filtro_agendamento.append(
            LeadAgendamento.leadestabelecimento_id == leadestabelecimento_id
        )
        filtro_material.append(
            LeadMaterial.leadestabelecimento_id == leadestabelecimento_id
        )

    mensagens_nao_lidas = (
        db.query(func.count(LeadMensagem.leadmensagem_id))
        .filter(
            *filtro_mensagem,
            LeadMensagem.origem == "CLUBBAR",
            LeadMensagem.lida == "N",
        )
        .scalar()
        or 0
    )

    mensagens_recebidas = (
        db.query(func.count(LeadMensagem.leadmensagem_id))
        .filter(
            *filtro_mensagem,
            LeadMensagem.origem == "CLUBBAR",
        )
        .scalar()
        or 0
    )

    mensagens_enviadas = (
        db.query(func.count(LeadMensagem.leadmensagem_id))
        .filter(
            *filtro_mensagem,
            LeadMensagem.origem == "LEAD",
        )
        .scalar()
        or 0
    )

    agendamentos_pendentes = (
        db.query(func.count(LeadAgendamento.leadagendamento_id))
        .filter(
            *filtro_agendamento,
            LeadAgendamento.status == "PENDENTE",
        )
        .scalar()
        or 0
    )

    agendamentos = (
        db.query(func.count(LeadAgendamento.leadagendamento_id))
        .filter(*filtro_agendamento)
        .scalar()
        or 0
    )

    materiais = (
        db.query(func.count(LeadMaterial.leadmaterial_id))
        .filter(*filtro_material)
        .scalar()
        or 0
    )

    estabelecimentos = (
        db.query(LeadEstabelecimento)
        .filter(LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id)
        .order_by(LeadEstabelecimento.leadestabelecimento_id.asc())
        .all()
    )
    cidades_por_id = {
        item.cidade_id: db.get(Cidade, item.cidade_id)
        for item in estabelecimentos if item.cidade_id
    }
    estados_por_id = {
        item.estado_id: db.get(Estado, item.estado_id)
        for item in estabelecimentos if item.estado_id
    }
    contratos_por_estabelecimento: dict[int, list[dict]] = {}
    cobrancas_por_contrato: dict[int, dict] = {}
    ids_estabelecimentos = [item.leadestabelecimento_id for item in estabelecimentos]
    if ids_estabelecimentos:
        contratos = (
            db.query(LeadEstabelecimentoContrato)
            .filter(LeadEstabelecimentoContrato.leadestabelecimento_id.in_(ids_estabelecimentos))
            .order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc())
            .all()
        )
        substituidos = {
            contrato.contratoorigem_id: contrato.leadestabelecimentocontrato_id
            for contrato in contratos
            if contrato.tipoinstrumento == "SUBSTITUICAO" and contrato.status == "ACEITO"
        }
        for contrato in contratos:
            contrato_cobranca_id = contrato_base(db, contrato).leadestabelecimentocontrato_id
            cobranca = db.query(CobrancaImplantacao).filter(
                CobrancaImplantacao.leadestabelecimentocontrato_id
                == contrato_cobranca_id
            ).first()
            if cobranca:
                cobrancas_por_contrato[contrato.leadestabelecimentocontrato_id] = saida_cobranca(cobranca)
            contratos_por_estabelecimento.setdefault(
                contrato.leadestabelecimento_id, []
            ).append(
                {
                    "leadestabelecimentocontrato_id": contrato.leadestabelecimentocontrato_id,
                    "tipoinstrumento": contrato.tipoinstrumento or "ORIGINAL",
                    "contratoorigem_id": contrato.contratoorigem_id,
                    "substituido_por_id": substituidos.get(contrato.leadestabelecimentocontrato_id),
                    "nrretificacao": contrato.nrretificacao,
                    "dsjustificativa": contrato.dsjustificativa,
                    "versao": contrato.versao,
                    "status": contrato.status,
                    "conteudocontrato": contrato.conteudocontrato,
                    "vranuidade": float(contrato.vranuidade) if contrato.vranuidade is not None else None,
                    "vrmensalidade": float(contrato.vrmensalidade) if contrato.vrmensalidade is not None else None,
                    "prazo_anuidade_meses": contrato.prazo_anuidade_meses,
                    "prazo_mensalidade_meses": contrato.prazo_mensalidade_meses,
                    "prazo_taxa_produtos_meses": contrato.prazo_taxa_produtos_meses,
                    "hashdocumento": contrato.hashdocumento,
                    "nmsignatario": contrato.nmsignatario,
                    "cpfcnpjsignatario": contrato.cpfcnpjsignatario,
                    "cpfcnpjcontratante": contrato.cpfcnpjcontratante,
                    "nmrazaosocial": contrato.nmrazaosocial,
                    "cepcontratante": contrato.cepcontratante,
                    "enderecocontratante": contrato.enderecocontratante,
                    "numerocontratante": contrato.numerocontratante,
                    "bairrocontratante": contrato.bairrocontratante,
                    "complementocontratante": contrato.complementocontratante,
                    "estado_id_contratante": contrato.estado_id_contratante,
                    "cidade_id_contratante": contrato.cidade_id_contratante,
                    "vrtaxaprod": float(contrato.vrtaxaprod),
                    "vrtaxaing": float(contrato.vrtaxaing),
                    "vrtaxaminimaingresso": float(contrato.vrtaxaminimaingresso),
                    "vrimplantacao": float(contrato.vrimplantacao),
                    "dtaceite": contrato.dtaceite,
                    "cobranca_implantacao": cobrancas_por_contrato.get(
                        contrato.leadestabelecimentocontrato_id
                    ),
                }
            )

    return {
        "leadparceiro_id": lead.leadparceiro_id,
        "nmresponsavel": lead.nmresponsavel,
        "nmorganizacao": lead.nmorganizacao,
        "email": lead.email,
        "telefone": lead.telefone,
        "nmestabelecimento": estabelecimentos[0].nmestabelecimento if estabelecimentos else "",
        "tipo": estabelecimentos[0].tipo if estabelecimentos else "BAR",
        "tipovenda": estabelecimentos[0].tipovenda if estabelecimentos else "AMBOS",
        "mensagens_nao_lidas": int(mensagens_nao_lidas),
        "mensagens_recebidas": int(mensagens_recebidas),
        "mensagens_enviadas": int(mensagens_enviadas),
        "agendamentos_pendentes": int(agendamentos_pendentes),
        "agendamentos": int(agendamentos),
        "materiais": int(materiais),
        "estabelecimentos": [
            {
                "leadestabelecimento_id": item.leadestabelecimento_id,
                "nmestabelecimento": item.nmestabelecimento,
                "nmresponsavel": item.nmresponsavel or lead.nmresponsavel,
                "telefone_responsavel": item.telefone_responsavel or lead.telefone,
                "email_responsavel": item.email_responsavel or lead.email,
                "tipo": item.tipo,
                "tipovenda": item.tipovenda,
                "cpfcnpj": item.cpfcnpj,
                "telefone": item.telefone,
                "email": item.email,
                "cep": item.cep,
                "endereco": item.endereco,
                "numero": item.numero,
                "complemento": item.complemento,
                "bairro": item.bairro,
                "cidade_id": item.cidade_id,
                "estado_id": item.estado_id,
                "nmcidade": getattr(cidades_por_id.get(item.cidade_id), "nmcidade", None),
                "sgestado": getattr(estados_por_id.get(item.estado_id), "sgestado", None),
                "status": item.status.value if hasattr(item.status, "value") else item.status,
                "vrtaxaprod": float(item.vrtaxaprod),
                "vrtaxaing": float(item.vrtaxaing),
                "vrtaxaminimaingresso": float(item.vrtaxaminimaingresso),
                "dtaceite": item.dtaceite,
                "dtconversao": item.dtconversao,
                "dtcriacao": item.dtcriacao,
                "dtultatu": item.dtultatu,
                "contratos": contratos_por_estabelecimento.get(
                    item.leadestabelecimento_id, []
                ),
            }
            for item in estabelecimentos
        ],
    }


@router.get("/mensagens")
def listar_mensagens(
    leadestabelecimento_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    mensagens = (
        db.query(LeadMensagem)
        .filter(
            LeadMensagem.leadparceiro_id == lead.leadparceiro_id,
            LeadMensagem.leadestabelecimento_id == leadestabelecimento_id,
        )
        .order_by(
            LeadMensagem.dtcriacao.asc(),
            LeadMensagem.leadmensagem_id.asc(),
        )
        .all()
    )

    alterou = False
    for mensagem in mensagens:
        if mensagem.origem == "CLUBBAR" and mensagem.lida == "N":
            mensagem.lida = "S"
            alterou = True

    if alterou:
        db.commit()

    return [
        {
            "leadmensagem_id": item.leadmensagem_id,
            "origem": item.origem,
            "mensagem": item.mensagem,
            "lida": item.lida,
            "dtcriacao": item.dtcriacao,
        }
        for item in mensagens
    ]


@router.post("/mensagens", status_code=status.HTTP_201_CREATED)
def enviar_mensagem(
    dados: PortalMensagemCreate,
    leadestabelecimento_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    estabelecimento = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadestabelecimento_id == leadestabelecimento_id,
        LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id,
    ).first()
    if not estabelecimento:
        raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")
    mensagem = LeadMensagem(
        leadparceiro_id=lead.leadparceiro_id,
        leadestabelecimento_id=leadestabelecimento_id,
        origem="LEAD",
        mensagem=dados.mensagem.strip(),
        lida="N",
    )

    db.add(mensagem)
    db.commit()
    db.refresh(mensagem)

    return {
        "leadmensagem_id": mensagem.leadmensagem_id,
        "origem": mensagem.origem,
        "mensagem": mensagem.mensagem,
        "lida": mensagem.lida,
        "dtcriacao": mensagem.dtcriacao,
    }


@router.delete("/mensagens/{item_id}")
def excluir_ultima_mensagem_lead(
    item_id: int,
    leadestabelecimento_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    ultima = db.query(LeadMensagem).filter(
        LeadMensagem.leadparceiro_id == lead.leadparceiro_id,
        LeadMensagem.leadestabelecimento_id == leadestabelecimento_id,
        LeadMensagem.origem == "LEAD",
    ).order_by(LeadMensagem.dtcriacao.desc(), LeadMensagem.leadmensagem_id.desc()).first()
    if not ultima or ultima.leadmensagem_id != item_id:
        raise HTTPException(
            status_code=409,
            detail="Somente a última mensagem enviada por você pode ser excluída.",
        )
    db.delete(ultima)
    db.commit()
    return {"ok": True}


@router.get("/agendamentos")
def listar_agendamentos(
    leadestabelecimento_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    itens = (
        db.query(LeadAgendamento)
        .filter(
            LeadAgendamento.leadparceiro_id == lead.leadparceiro_id,
            LeadAgendamento.leadestabelecimento_id == leadestabelecimento_id,
        )
        .order_by(
            LeadAgendamento.dtagendamento.desc(),
            LeadAgendamento.leadagendamento_id.desc(),
        )
        .all()
    )

    return [
        {
            "leadagendamento_id": item.leadagendamento_id,
            "tipo": item.tipo,
            "dtagendamento": item.dtagendamento,
            "observacao": item.observacao,
            "status": item.status,
            "dtcriacao": item.dtcriacao,
        }
        for item in itens
    ]


@router.patch("/agendamentos/{leadagendamento_id}/resposta")
def responder_agendamento(
    leadagendamento_id: int,
    dados: PortalAgendamentoResposta,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    agendamento = (
        db.query(LeadAgendamento)
        .filter(
            LeadAgendamento.leadagendamento_id == leadagendamento_id,
            LeadAgendamento.leadparceiro_id == lead.leadparceiro_id,
        )
        .first()
    )

    if agendamento is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agendamento não encontrado.",
        )

    if agendamento.status != "PENDENTE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Este agendamento já foi respondido ou encerrado.",
        )

    agendamento.status = dados.status
    db.commit()
    db.refresh(agendamento)

    return {
        "ok": True,
        "leadagendamento_id": agendamento.leadagendamento_id,
        "status": agendamento.status,
    }


@router.get("/materiais")
def listar_materiais(
    leadestabelecimento_id: int,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    itens = (
        db.query(LeadMaterial)
        .filter(
            LeadMaterial.leadparceiro_id == lead.leadparceiro_id,
            LeadMaterial.leadestabelecimento_id == leadestabelecimento_id,
        )
        .order_by(
            LeadMaterial.dtcriacao.asc(),
            LeadMaterial.leadmaterial_id.asc(),
        )
        .all()
    )

    return [
        {
            "leadmaterial_id": item.leadmaterial_id,
            "titulo": item.titulo,
            "descricao": item.descricao,
            "tipo": item.tipo,
            "urlarquivo": item.urlarquivo,
            "dtcriacao": item.dtcriacao,
        }
        for item in itens
    ]


@router.patch("/status")
def registrar_status(
    dados: PortalStatusUpdate,
    lead: LeadParceiro = Depends(obter_lead_portal),
    db: Session = Depends(get_db),
):
    consulta = db.query(LeadEstabelecimento).filter(
        LeadEstabelecimento.leadparceiro_id == lead.leadparceiro_id
    )
    if dados.leadestabelecimento_id is not None:
        consulta = consulta.filter(
            LeadEstabelecimento.leadestabelecimento_id
            == dados.leadestabelecimento_id
        )
    estabelecimento = consulta.order_by(
        LeadEstabelecimento.leadestabelecimento_id.asc()
    ).first()
    if estabelecimento is None:
        raise HTTPException(status_code=404, detail="Estabelecimento não encontrado.")

    status_atual = (
        estabelecimento.status.value
        if hasattr(estabelecimento.status, "value")
        else estabelecimento.status
    )
    if status_atual == "CONVERTIDO":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A parceria já foi convertida e não pode ser alterada.",
        )

    if dados.status == "ACEITOU_PARCERIA":
        contrato = (
            db.query(LeadEstabelecimentoContrato)
            .filter(
                LeadEstabelecimentoContrato.leadestabelecimento_id
                == estabelecimento.leadestabelecimento_id
            )
            .order_by(LeadEstabelecimentoContrato.leadestabelecimentocontrato_id.desc())
            .first()
        )
        if not contrato or contrato.status != "ACEITO":
            raise HTTPException(
                status_code=409,
                detail="Leia e aceite o contrato deste estabelecimento antes de aceitar a parceria.",
            )
    estabelecimento.status = dados.status
    if dados.status == 'ACEITOU_PARCERIA':
        estabelecimento.dtaceite = datetime.now()
    db.commit()

    return {
        "ok": True,
        "leadestabelecimento_id": estabelecimento.leadestabelecimento_id,
        "status": estabelecimento.status,
        "mensagem": "Status registrado com sucesso.",
    }
