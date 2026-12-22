from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
import os
import uuid
import shutil
import traceback
import json
from datetime import datetime, timedelta

from app.database import get_db
from app.models.loja import Loja
from app.models.lojaconteudo import LojaConteudo
from app.models.leadestabelecimento import LeadEstabelecimento
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.organizacao import Organizacao
from app.models.produto import Produto
from app.core.config import UPLOAD_LOJAS
from app.services.storage_service import salvar_arquivo
from app.core.security import get_usuario_logado
from app.core.permissoes_loja import validar_gerenciamento_organizacao
from app.models.cashback_config import CashbackConfig
from app.models.lojaestilomusical import LojaEstiloMusical
from app.models.organizacaoestilomusical import OrganizacaoEstiloMusical
from app.services.cashback_service import obter_ou_criar_config
from app.models.titularfinanceiro import TitularFinanceiro
from app.models.cancelamentoparceria import CancelamentoParceria
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.eventolote import EventoLote
from app.models.eventolotepreco import EventoLotePreco
from app.models.evento import Evento
from app.models.eventosetor import EventoSetor
from app.models.cliente import Cliente
from app.services.titular_financeiro_service import sincronizar_integracao_asaas_da_loja
from app.services.email_service import enviar_notificacao_cancelamento_parceria_suporte
from app.utils.documento import validar_documento_acesso
from app.utils.datetime_utils import FUSO_BRASIL

router = APIRouter(prefix="/lojas", tags=["Lojas"])


def _pendencias_cancelamento(db: Session, loja_id: int) -> list[dict]:
    itens = (db.query(
        ItVenda, Venda, Evento, Produto, Cliente, EventoSetor, EventoLotePreco,
    )
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
        .outerjoin(
            EventoSetor,
            EventoSetor.eventosetor_id == EventoLote.eventosetor_id,
        )
        .outerjoin(
            EventoLotePreco,
            EventoLotePreco.lotepreco_id == ItVenda.lotepreco_id,
        )
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .outerjoin(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(Venda.loja_id == loja_id, Venda.sitvenda == 'PAGA', ItVenda.sititvenda == 'ATIVO')
        .all())
    agora = datetime.now()
    hoje = agora.date()
    pendencias = []
    for item, venda, evento, produto, cliente, setor, preco in itens:
        produto_pendente = (
            item.tipoitem == 'PRODUTO'
            and item.identregaitvenda != 'SIM'
            and (item.dtexpiraitvenda is None or item.dtexpiraitvenda >= hoje)
            and (getattr(item, 'dtexpiraevento', None) is None or item.dtexpiraevento > datetime.now(FUSO_BRASIL).replace(tzinfo=None))
        )
        ingresso_pendente = (
            item.tipoitem == 'INGRESSO'
            and item.identregaitvenda != 'SIM'
            and (evento is None or evento.dtinicioevento >= agora)
        )
        if not (produto_pendente or ingresso_pendente):
            continue

        pendencias.append({
            'itvenda_id': item.itvenda_id,
            'tipo': item.tipoitem,
            'quantidade': item.qtitvenda,
            'nome': produto.nmproduto if produto else (evento.nmtituloevento if evento else 'Ingresso'),
            'data_compra': venda.dtcriacao,
            'nome_cliente': cliente.nmcliente if cliente else 'Cliente não informado',
            'email_cliente': cliente.emailcliente if cliente else None,
            'telefone_cliente': cliente.nrtelcliente if cliente else None,
            'validade_produto': item.dtexpiraitvenda if item.tipoitem == 'PRODUTO' else None,
            'data_evento': evento.dtinicioevento if evento else None,
            'local_evento': evento.nmlocalevento if evento else None,
            'endereco_evento': evento.dsendlocevento if evento else None,
            'nome_participante': item.nmparticipante if item.tipoitem == 'INGRESSO' else None,
            'cpf_participante': item.cpfparticipante if item.tipoitem == 'INGRESSO' else None,
            'tipo_ingresso': ' • '.join(
                parte for parte in [
                    setor.nmsetor if setor else None,
                    preco.nmpreco if preco else None,
                ] if parte
            ) or None,
            'motivo': 'Produto ainda não retirado' if item.tipoitem == 'PRODUTO' else 'Ingresso ainda não utilizado',
        })
    return pendencias


@router.get('/{loja_id}/cancelamento-parceria')
def consultar_cancelamento_parceria(loja_id: int, db: Session = Depends(get_db), payload: dict = Depends(get_usuario_logado)):
    loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()
    if not loja: raise HTTPException(404, 'Loja não encontrada')
    validar_permissao_mutacao_loja(payload, organizacao_id=loja.organizacao_id, loja_id=loja_id)
    pedido = db.query(CancelamentoParceria).filter(CancelamentoParceria.loja_id == loja_id).first()
    return {'solicitado': bool(pedido), 'aviso_previo_ate': pedido.dtavisoate if pedido else None, 'pendencias': _pendencias_cancelamento(db, loja_id)}


@router.post('/{loja_id}/cancelamento-parceria')
def solicitar_cancelamento_parceria(loja_id: int, body: dict, db: Session = Depends(get_db), payload: dict = Depends(get_usuario_logado)):
    loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()
    if not loja: raise HTTPException(404, 'Loja não encontrada')
    validar_permissao_mutacao_loja(payload, organizacao_id=loja.organizacao_id, loja_id=loja_id)
    justificativa = str(body.get('justificativa') or '').strip()
    if not justificativa: raise HTTPException(422, 'Conte o que saiu errado para registrar o cancelamento.')
    pedido = db.query(CancelamentoParceria).filter(CancelamentoParceria.loja_id == loja_id).first()
    if not pedido:
        pedido = CancelamentoParceria(loja_id=loja_id, justificativa=justificativa, dtavisoate=datetime.now() + timedelta(days=30))
        db.add(pedido); db.commit(); db.refresh(pedido)
        parceiro = db.query(Organizacao).filter(Organizacao.organizacao_id == loja.organizacao_id).first()
        try:
            enviar_notificacao_cancelamento_parceria_suporte(
                estabelecimento=loja.nmloja,
                parceiro=parceiro.nmorganizacao if parceiro else 'Parceiro não informado',
                data_hora=pedido.dtsolicitacao.strftime('%d/%m/%Y às %H:%M'),
                justificativa=pedido.justificativa,
            )
        except Exception as erro:
            print(f'[CANCELAMENTO PARCERIA] Não foi possível avisar o suporte: {erro}')
    return {'mensagem': 'Intenção de cancelamento registrada.', 'aviso_previo_ate': pedido.dtavisoate, 'pendencias': _pendencias_cancelamento(db, loja_id)}


@router.delete('/{loja_id}/cancelamento-parceria')
def retirar_cancelamento_parceria(loja_id: int, db: Session = Depends(get_db), payload: dict = Depends(get_usuario_logado)):
    loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()
    if not loja: raise HTTPException(404, 'Loja não encontrada')
    validar_permissao_mutacao_loja(payload, organizacao_id=loja.organizacao_id, loja_id=loja_id)
    pedido = db.query(CancelamentoParceria).filter(CancelamentoParceria.loja_id == loja_id).first()
    if not pedido: raise HTTPException(404, 'Não há solicitação de cancelamento para este estabelecimento.')
    justificativa = pedido.justificativa
    db.delete(pedido)
    db.commit()
    parceiro = db.query(Organizacao).filter(Organizacao.organizacao_id == loja.organizacao_id).first()
    try:
        enviar_notificacao_cancelamento_parceria_suporte(
            estabelecimento=loja.nmloja,
            parceiro=parceiro.nmorganizacao if parceiro else 'Parceiro não informado',
            data_hora=datetime.now().strftime('%d/%m/%Y às %H:%M'),
            justificativa=justificativa,
            retirada=True,
        )
    except Exception as erro:
        print(f'[CANCELAMENTO PARCERIA] Não foi possível avisar o suporte: {erro}')
    return {'mensagem': 'Solicitação de cancelamento de parceria retirada.'}


def estilos_da_loja(db: Session, loja_id: int) -> list[dict]:
    estilos = (
        db.query(OrganizacaoEstiloMusical)
        .join(
            LojaEstiloMusical,
            LojaEstiloMusical.organizacaoestilomusical_id
            == OrganizacaoEstiloMusical.organizacaoestilomusical_id,
        )
        .filter(
            LojaEstiloMusical.loja_id == loja_id,
            OrganizacaoEstiloMusical.sitestilomusical == "ATIVO",
        )
        .order_by(OrganizacaoEstiloMusical.nmestilomusical.asc())
        .all()
    )
    return [
        {
            "estilomusical_id": estilo.organizacaoestilomusical_id,
            "organizacaoestilomusical_id": estilo.organizacaoestilomusical_id,
            "nmestilomusical": estilo.nmestilomusical,
        }
        for estilo in estilos
    ]


def salvar_estilos_da_loja(
    db: Session,
    loja: Loja,
    estilos_ids_json: str | None,
) -> None:
    if estilos_ids_json is None:
        return
    try:
        ids = {int(valor) for valor in json.loads(estilos_ids_json)}
    except (TypeError, ValueError, json.JSONDecodeError):
        raise HTTPException(422, "A lista de estilos musicais é inválida.")

    estilos = (
        db.query(OrganizacaoEstiloMusical)
        .filter(
            OrganizacaoEstiloMusical.organizacao_id == loja.organizacao_id,
            OrganizacaoEstiloMusical.organizacaoestilomusical_id.in_(ids),
            OrganizacaoEstiloMusical.sitestilomusical == "ATIVO",
        )
        .all()
        if ids
        else []
    )
    if len(estilos) != len(ids):
        raise HTTPException(
            422,
            "Selecione somente estilos musicais ativos da sua organização.",
        )
    db.query(LojaEstiloMusical).filter(
        LojaEstiloMusical.loja_id == loja.loja_id
    ).delete(synchronize_session=False)
    db.add_all(
        [
            LojaEstiloMusical(
                loja_id=loja.loja_id,
                organizacaoestilomusical_id=estilo_id,
            )
            for estilo_id in ids
        ]
    )


def validar_permissao_mutacao_loja(
    payload: dict,
    *,
    organizacao_id: int,
    loja_id: int | None = None,
    criando: bool = False,
) -> None:
    cargo = str(payload.get("dscargo") or "").strip().upper()
    organizacao_usuario = payload.get("organizacao_id")
    loja_usuario = payload.get("loja_id")
    if payload.get("role") != "usuario" or cargo not in {"SUPERADMIN", "ADMIN", "MANAGER"}:
        raise HTTPException(status_code=403, detail="Você não possui permissão para alterar lojas.")
    if int(organizacao_usuario or 0) != organizacao_id:
        raise HTTPException(status_code=403, detail="A loja não pertence à sua organização.")
    if loja_usuario is not None and (criando or int(loja_usuario) != loja_id):
        raise HTTPException(
            status_code=403,
            detail="Você não pode alterar esta loja. Seu acesso permite apenas consultá-la.",
        )


def validar_localidade(db: Session, estado_id: int, cidade_id: int) -> None:
    cidade = (
        db.query(Cidade)
        .filter(
            Cidade.cidade_id == cidade_id,
            Cidade.estado_id == estado_id,
        )
        .first()
    )
    if not cidade:
        raise HTTPException(
            status_code=422,
            detail="Cidade não encontrada ou não pertence ao estado informado.",
        )


def validar_aberto24x7(valor: str) -> str:
    valor_normalizado = valor.strip().upper()
    if valor_normalizado not in {"S", "N"}:
        raise HTTPException(
            status_code=422,
            detail="aberto24x7 deve possuir o valor 'S' ou 'N'.",
        )
    return valor_normalizado


def validar_configuracao_validade(
    idvalidadeprod: str,
    nrdiavalidade: int,
) -> tuple[str, int]:
    controle = idvalidadeprod.strip().upper()
    if controle not in {"S", "N"}:
        raise HTTPException(
            status_code=422,
            detail="idvalidadeprod deve possuir o valor 'S' ou 'N'.",
        )
    if nrdiavalidade < 0:
        raise HTTPException(
            status_code=422,
            detail="nrdiavalidade não pode ser negativo.",
        )
    if controle == "S" and nrdiavalidade == 0:
        raise HTTPException(
            status_code=422,
            detail="nrdiavalidade deve ser maior que zero quando a validade estiver ativa.",
        )
    return controle, nrdiavalidade


def validar_campo_endereco(
    valor: str | None,
    nome_campo: str,
    tamanho_maximo: int,
    obrigatorio: bool = False,
) -> str | None:
    if valor is None:
        if obrigatorio:
            raise HTTPException(
                status_code=422,
                detail=f"{nome_campo} é obrigatório.",
            )
        return None
    valor_normalizado = valor.strip()
    if obrigatorio and not valor_normalizado:
        raise HTTPException(
            status_code=422,
            detail=f"{nome_campo} é obrigatório.",
        )
    if len(valor_normalizado) > tamanho_maximo:
        raise HTTPException(
            status_code=422,
            detail=f"{nome_campo} deve possuir no máximo {tamanho_maximo} caracteres.",
        )
    return valor_normalizado or None


def salvar_logo_loja(arquivo: UploadFile | None) -> str | None:
    if not arquivo or not arquivo.filename:
        return None

    extensao = os.path.splitext(arquivo.filename)[1].lower()
    nome_arquivo = f"{uuid.uuid4().hex}{extensao}"
    return salvar_arquivo(
        f"lojas/{nome_arquivo}", arquivo.file, arquivo.content_type
    )


@router.get("/listar_todas")
def listar_todas_lojas(request: Request, db: Session = Depends(get_db)):
    rows = (
        db.query(
            Loja.loja_id,
            Loja.organizacao_id,
            Loja.estado_id,
            Organizacao.nmorganizacao,
            Loja.nmloja,
            Loja.endloja,
            Loja.nrceploja,
            Loja.nrendeloja,
            Loja.aberto24x7,
            Loja.idvalidadeprod,
            Loja.nrtelloja,
            Loja.urllogoloja,
            Loja.urlfachadaloja,
            Loja.dsinstaloja,
            Loja.vrtaxaprod,
            Loja.vrtaxaing,
            Loja.vrtaxaminimaingresso,
            Loja.permiteentrega,
        )
        .join(Organizacao, Organizacao.organizacao_id == Loja.organizacao_id)
        .filter(Loja.sitloja == "ATIVA")
        .order_by(Loja.nmloja.asc())
        .all()
    )

    base_url = str(request.base_url).rstrip("/")

    return [
        {
            "loja_id": r.loja_id,
            "organizacao_id": r.organizacao_id,
            "estado_id": r.estado_id,
            "nmorganizacao": r.nmorganizacao,
            "nmloja": r.nmloja,
            "endloja": r.endloja,
            "nrceploja": r.nrceploja,
            "nrendeloja": r.nrendeloja,
            "aberto24x7": r.aberto24x7,
            "idvalidadeprod": r.idvalidadeprod,
            "nrtelloja": r.nrtelloja,
            "urllogoloja": f"{r.urllogoloja}" if r.urllogoloja else None,
            "urlfachadaloja": r.urlfachadaloja,
            "dsinstaloja": r.dsinstaloja,
            "vrtaxaprod": float(r.vrtaxaprod or 0),
            "vrtaxaing": float(r.vrtaxaing or 0),
            "vrtaxaminimaingresso": float(r.vrtaxaminimaingresso or 0),
            "permiteentrega": r.permiteentrega,
        }
        for r in rows
    ]


from sqlalchemy.orm import aliased

@router.get("/listar_todas_ativas")
def listar_todas_lojas_ativas(
    request: Request,
    cidade_id: int | None = None,
    db: Session = Depends(get_db)
):
    rows = (
        db.query(
            Loja.loja_id,
            Loja.organizacao_id,
            Loja.estado_id,
            Organizacao.nmorganizacao,
            Loja.nmloja,
            LojaConteudo.dsdetalhadaloja,
            Loja.endloja,
            Loja.nrceploja,
            Loja.nrendeloja,
            Loja.dsbairroloja,
            Cidade.nmcidade,
            Loja.aberto24x7,
            Loja.atendimentofisico,
            Loja.vendaprodutos,
            Loja.idvalidadeprod,
            Loja.nrtelloja,
            Loja.urllogoloja,
            Loja.urlfachadaloja,
            Loja.dsinstaloja,
            Loja.vrtaxaprod,
            Loja.vrtaxaing,
            Loja.vrtaxaminimaingresso,
            Loja.permiteentrega,
            Estado.sgestado,
            Loja.dtcriacao,
        )
        .join(Organizacao, Organizacao.organizacao_id == Loja.organizacao_id)
        .outerjoin(
            LojaConteudo,
            (LojaConteudo.loja_id == Loja.loja_id) & (Organizacao.sitorganizacao == "ATIVA"),
        )
        .outerjoin(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .outerjoin(Estado, Estado.estado_id == Loja.estado_id)
        .filter(Loja.sitloja == "ATIVA")
    )

    if cidade_id is not None:
        rows = rows.filter(Loja.cidade_id == cidade_id)

    lojas = rows.order_by(Loja.nmloja.asc()).all()

    resultado = []
    for r in lojas:
        estilos = estilos_da_loja(db, r.loja_id)
        resultado.append({
            "loja_id": r.loja_id,
            "organizacao_id": r.organizacao_id,
            "estado_id": r.estado_id,
            "nmorganizacao": r.nmorganizacao,
            "nmloja": r.nmloja,
            "dsdetalhadaloja": r.dsdetalhadaloja or "",
            "endloja": r.endloja,
            "nrceploja": r.nrceploja,
            "nrendeloja": r.nrendeloja,
            "dsbairroloja": r.dsbairroloja or "",
            "nmcidade": r.nmcidade or "",
            "aberto24x7": r.aberto24x7,
            "atendimentofisico": r.atendimentofisico,
            "vendaprodutos": r.vendaprodutos,
            "idvalidadeprod": r.idvalidadeprod,
            "nrtelloja": r.nrtelloja,
            "urllogoloja": f"{r.urllogoloja}" if r.urllogoloja else None,
            "urlfachadaloja": r.urlfachadaloja,
            "dsinstaloja": r.dsinstaloja,
            "vrtaxaprod": float(r.vrtaxaprod or 0),
            "vrtaxaing": float(r.vrtaxaing or 0),
            "vrtaxaminimaingresso": float(r.vrtaxaminimaingresso or 0),
            "permiteentrega": r.permiteentrega,
            "sgestado": r.sgestado or "",
            "dtcriacao": r.dtcriacao,
            "estilos": estilos,
            "dsestiloloja": ", ".join(e["nmestilomusical"] for e in estilos),
        })
    return resultado

@router.get("/com_retirada")
def listar_lojas_com_retirada_pendente(
    request: Request,
    cliente_id: int | None = None,
    db: Session = Depends(get_db)
):
    rows = (
        db.query(
            Loja.loja_id,
            Loja.organizacao_id,
            Loja.estado_id,
            Organizacao.nmorganizacao,
            Loja.nmloja,
            Loja.endloja,
            Loja.nrceploja,
            Loja.nrendeloja,
            Loja.aberto24x7,
            Loja.idvalidadeprod,
            Loja.nrtelloja,
            Loja.urllogoloja,
            Loja.urlfachadaloja,
            Loja.vrtaxaprod,
            Loja.vrtaxaing,
            Loja.vrtaxaminimaingresso,
            Loja.permiteentrega,
        )
        .join(Organizacao, Organizacao.organizacao_id == Loja.organizacao_id)
        .filter(Loja.sitloja == "ATIVA")
    )

    if cidade_id is not None:
        rows = rows.filter(Loja.cidade_id == cidade_id)

    lojas = rows.order_by(Loja.nmloja.asc()).all()
    
    base_url = str(request.base_url).rstrip("/")

    return [
        {
            "loja_id": r.loja_id,
            "organizacao_id": r.organizacao_id,
            "estado_id": r.estado_id,
            "nmorganizacao": r.nmorganizacao,
            "nmloja": r.nmloja,
            "endloja": r.endloja,
            "nrceploja": r.nrceploja,
            "nrendeloja": r.nrendeloja,
            "aberto24x7": r.aberto24x7,
            "idvalidadeprod": r.idvalidadeprod,
            "nrtelloja": r.nrtelloja,
            "urllogoloja": f"{r.urllogoloja}" if r.urllogoloja else None,
            "urlfachadaloja": r.urlfachadaloja,
            "vrtaxaprod": float(r.vrtaxaprod or 0),
            "vrtaxaing": float(r.vrtaxaing or 0),
            "vrtaxaminimaingresso": float(r.vrtaxaminimaingresso or 0),

        }
        for r in lojas
    ]

@router.get("/cidades")
def listar_lojas_cidade(
    request: Request,
    cidade_id: int | None = None,
    db: Session = Depends(get_db)
):
    rows = (
        db.query(
            Loja.loja_id,
            Loja.organizacao_id,
            Loja.estado_id,
            Organizacao.nmorganizacao,
            Loja.nmloja,
            Loja.endloja,
            Loja.nrceploja,
            Loja.nrendeloja,
            Loja.aberto24x7,
            Loja.idvalidadeprod,
            Loja.nrtelloja,
            Loja.urllogoloja,
            Loja.urlfachadaloja,
            Loja.vrtaxaprod,
            Loja.vrtaxaing,
            Loja.vrtaxaminimaingresso,

        )
        .join(Organizacao, Organizacao.organizacao_id == Loja.organizacao_id)
        .filter(Loja.sitloja == "ATIVA")
    )

    if cidade_id is not None:
        rows = rows.filter(Loja.cidade_id == cidade_id)

    lojas = rows.order_by(Loja.nmloja.asc()).all()
    base_url = str(request.base_url).rstrip("/")

    return [
        {
            "loja_id": r.loja_id,
            "organizacao_id": r.organizacao_id,
            "estado_id": r.estado_id,
            "nmorganizacao": r.nmorganizacao,
            "nmloja": r.nmloja,
            "endloja": r.endloja,
            "nrceploja": r.nrceploja,
            "nrendeloja": r.nrendeloja,
            "aberto24x7": r.aberto24x7,
            "idvalidadeprod": r.idvalidadeprod,
            "nrtelloja": r.nrtelloja,
            "urllogoloja": f"{r.urllogoloja}" if r.urllogoloja else None,
            "urlfachadaloja": r.urlfachadaloja,
            "vrtaxaprod": float(r.vrtaxaprod or 0),
            "vrtaxaing": float(r.vrtaxaing or 0),
            "vrtaxaminimaingresso": float(r.vrtaxaminimaingresso or 0),

        }
        for r in lojas
    ]


@router.get("/dados_loja/{loja_id}")
def dados_loja(loja_id: int, request: Request, db: Session = Depends(get_db)):
    row = (
        db.query(
            Loja.loja_id,
            Loja.organizacao_id,
            Loja.estado_id,
            Organizacao.nmorganizacao,
            Organizacao.emailorganizacao,
            Organizacao.telorganizacao,
            Cidade.nmcidade,
            Loja.nmloja,
            Loja.endloja,
            Loja.nrceploja,
            Loja.nrendeloja,
            Loja.dsbairroloja,
            Loja.aberto24x7,
            Loja.atendimentofisico,
            Loja.vendaprodutos,
            CashbackConfig.exibemensagemcompra,
            Loja.idvalidadeprod,
            Loja.nrtelloja,
            Loja.dsinstaloja,
            Loja.dsrefeloja,
            Loja.complementoloja,
            Loja.cidade_id,
            Loja.urllogoloja,
            Loja.urlfachadaloja,
            Loja.vrtaxaprod,
            Loja.vrtaxaing,
            Loja.vrtaxaminimaingresso,
            Loja.permiteentrega,
        )
        .join(Organizacao, Organizacao.organizacao_id == Loja.organizacao_id)
        .outerjoin(
            LeadEstabelecimento,
            LeadEstabelecimento.leadestabelecimento_id == Loja.leadestabelecimento_id,
        )
        .outerjoin(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .outerjoin(
            CashbackConfig,
            (CashbackConfig.loja_id == Loja.loja_id)
            & (CashbackConfig.organizacao_id == Loja.organizacao_id),
        )
        .filter(Loja.loja_id == loja_id)
        .first()
    )

    if not row:
        raise HTTPException(status_code=404, detail="Loja não encontrada")

    base_url = str(request.base_url).rstrip("/")

    return {
        "loja_id": row.loja_id,
        "organizacao_id": row.organizacao_id,
        "estado_id": row.estado_id,
        "nmorganizacao": row.nmorganizacao,
        "nmloja": row.nmloja,
        "endloja": row.endloja,
        "nrceploja": row.nrceploja,
        "nrendeloja": row.nrendeloja,
        "dsbairroloja": row.dsbairroloja,
        "aberto24x7": row.aberto24x7,
        "atendimentofisico": row.atendimentofisico,
        "vendaprodutos": row.vendaprodutos,
        "exibemensagemcompra": bool(row.exibemensagemcompra),
        "idvalidadeprod": row.idvalidadeprod,
        "nrtelloja": row.nrtelloja,
        "emailcontato": (row.emailorganizacao or "").strip(),
        "whatsapp": (row.telorganizacao or "").strip(),
        "dsinstaloja": row.dsinstaloja,
        "dsrefeloja": row.dsrefeloja,
        "complementoloja": row.complementoloja,
        "cidade_id": row.cidade_id,
        "nmcidade": row.nmcidade,
        "urllogoloja": f"{row.urllogoloja}" if row.urllogoloja else None,
        "urlfachadaloja": row.urlfachadaloja,
        "vrtaxaprod": float(row.vrtaxaprod or 0),
        "vrtaxaing": float(row.vrtaxaing or 0),
        "vrtaxaminimaingresso": float(row.vrtaxaminimaingresso or 0),
        "permiteentrega": row.permiteentrega,

    }


@router.post("")
def criar_loja(
    _: dict = Depends(get_usuario_logado),
):
    raise HTTPException(
        status_code=403,
        detail="Novos estabelecimentos só podem ser criados pela conversão de um lead com contrato aceito.",
    )


@router.get("/organizacoes/{organizacao_id}/lojas_todas")
def listar_lojas_por_organizacao_todas(
    organizacao_id: int,
    request: Request,
    db: Session = Depends(get_db),
    payload: dict = Depends(get_usuario_logado),
):
    validar_gerenciamento_organizacao(payload, organizacao_id)
    consulta = db.query(Loja).filter(Loja.organizacao_id == organizacao_id)
    loja_usuario = payload.get("loja_id")
    if loja_usuario is not None:
        consulta = consulta.filter(Loja.loja_id == int(loja_usuario))
    lojas = (
        consulta
        .order_by(Loja.nmloja.asc())
        .all()
    )
    configs = {c.loja_id: c for c in db.query(CashbackConfig).filter(CashbackConfig.organizacao_id == organizacao_id).all()}

    base_url = str(request.base_url).rstrip("/")

    resultado = []
    for loja in lojas:
        estilos = estilos_da_loja(db, loja.loja_id)
        resultado.append({
            "loja_id": loja.loja_id,
            "organizacao_id": loja.organizacao_id,
            "estado_id": loja.estado_id,
            "cidade_id": loja.cidade_id,
            "nmloja": loja.nmloja,
            "cpfcnpjloja": loja.cpfcnpjloja,
            "cnpjraiz": loja.cnpjraiz,
            "tipoestabelecimento": loja.tipoestabelecimento,
            "nmrazaosocial": loja.nmrazaosocial,
            "titularfinanceiro_id": loja.titularfinanceiro_id,
            "tipoloja": loja.tipoloja,
            "vendaprodutos": loja.vendaprodutos,
            "vendaingressos": loja.vendaingressos,
            "permiteentrega": loja.permiteentrega,
            "dsbairroloja": loja.dsbairroloja,
            "endloja": loja.endloja,
            "nrceploja": loja.nrceploja,
            "nrendeloja": loja.nrendeloja,
            "complementoloja": loja.complementoloja,
            "dsinstaloja": loja.dsinstaloja,
            "nrtelloja": loja.nrtelloja,
            "aberto24x7": loja.aberto24x7,
            "nrdiavalidade": loja.nrdiavalidade,
            "idvalidadeprod": loja.idvalidadeprod,
            "sitloja": loja.sitloja,
            "urllogoloja": f"{loja.urllogoloja}" if loja.urllogoloja else None,
            "urlfachadaloja": loja.urlfachadaloja,
            "vrtaxaprod": float(loja.vrtaxaprod or 0),
            "vrtaxaing": float(loja.vrtaxaing or 0),
            "vrtaxaminimaingresso": float(loja.vrtaxaminimaingresso or 0),
            "vranuidade": float(loja.vranuidade) if loja.vranuidade is not None else None,
            "vrmensalidade": float(loja.vrmensalidade) if loja.vrmensalidade is not None else None,
            "prazo_anuidade_meses": loja.prazo_anuidade_meses,
            "prazo_mensalidade_meses": loja.prazo_mensalidade_meses,
            "prazo_taxa_produtos_meses": loja.prazo_taxa_produtos_meses,
            "dtinicio_anuidade": loja.dtinicio_anuidade,
            "dtinicio_mensalidade": loja.dtinicio_mensalidade,
            "dtinicio_taxa_produtos": loja.dtinicio_taxa_produtos,
            "qtcpdloja": loja.qtcpdloja,
            "usacashback": "S" if configs.get(loja.loja_id) and configs[loja.loja_id].sitcashback == "ATIVO" else "N",
            "pccashback": float(configs[loja.loja_id].pccashback) if configs.get(loja.loja_id) else 0.0,
            "estilos": estilos,
        })
    return resultado


@router.put("/{loja_id}")
def atualizar_loja(
    loja_id: int,
    organizacao_id: int | None = Form(None),
    estado_id: int | None = Form(None),
    cidade_id: int | None = Form(None),
    nmloja: str | None = Form(None),
    cpfcnpjloja: str | None = Form(None),
    tipoestabelecimento: str | None = Form(None),
    nmrazaosocial: str | None = Form(None),
    titularfinanceiro_id: int | None = Form(None),
    dsbairroloja: str | None = Form(None),
    endloja: str | None = Form(None),
    nrceploja: str | None = Form(None),
    nrendeloja: str | None = Form(None),
    complementoloja: str | None = Form(None),
    dsinstaloja: str | None = Form(None),
    nrtelloja: str | None = Form(None),
    aberto24x7: str | None = Form(None),
    nrdiavalidade: int | None = Form(None),
    idvalidadeprod: str | None = Form(None),
    vrtaxaprod: float | None = Form(None),
    vrtaxaing: float | None = Form(None),
    urllogoloja: UploadFile | None = File(None),
    urlfachadaloja: UploadFile | None = File(None),
    qtcpdloja: int | None = Form(None),
    usacashback: str | None = Form(None),
    pccashback: float | None = Form(None),
    permiteentrega: str | None = Form(None),
    estilos_ids: str | None = Form(None),
    db: Session = Depends(get_db),
    payload: dict = Depends(get_usuario_logado),
):
    try:

        loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()

        if not loja:
            raise HTTPException(status_code=404, detail="Loja não encontrada")

        validar_permissao_mutacao_loja(
            payload, organizacao_id=loja.organizacao_id, loja_id=loja_id
        )

        if organizacao_id is not None and organizacao_id != loja.organizacao_id:
            raise HTTPException(
                status_code=403,
                detail="Não é permitido transferir a loja para outra organização.",
            )

        if organizacao_id is not None:
            loja.organizacao_id = organizacao_id

        estado_id_final = estado_id if estado_id is not None else loja.estado_id
        cidade_id_final = cidade_id if cidade_id is not None else loja.cidade_id
        validar_localidade(db, estado_id_final, cidade_id_final)

        if estado_id is not None:
            loja.estado_id = estado_id

        if cidade_id is not None:
            loja.cidade_id = cidade_id

        if nmloja is not None:
            loja.nmloja = nmloja

        if cpfcnpjloja is not None:
            try:
                documento = validar_documento_acesso(cpfcnpjloja)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if documento != loja.cpfcnpjloja:
                raise HTTPException(409, "O CPF/CNPJ do estabelecimento deve ser corrigido pela equipe Clubbar no cadastro do lead.")

        if tipoestabelecimento is not None:
            tipo_fiscal = tipoestabelecimento.strip().upper()
            if tipo_fiscal not in {"MATRIZ", "FILIAL"}:
                raise HTTPException(422, "Tipo fiscal deve ser MATRIZ ou FILIAL")
            if len(loja.cpfcnpjloja or "") != 14:
                raise HTTPException(422, "Matriz ou filial só pode ser informado para CNPJ")
            if tipo_fiscal != loja.tipoestabelecimento:
                raise HTTPException(409, "A identidade fiscal deve ser corrigida pela equipe Clubbar.")

        if nmrazaosocial is not None:
            razao = nmrazaosocial.strip()
            if not razao:
                raise HTTPException(422, "Razão social não pode ficar vazia")
            if razao != (loja.nmrazaosocial or ""):
                raise HTTPException(409, "A identidade fiscal deve ser corrigida pela equipe Clubbar.")

        if titularfinanceiro_id is not None:
            if titularfinanceiro_id != loja.titularfinanceiro_id:
                raise HTTPException(409, 'Altere o titular junto com o provedor na tela Recebimentos.')
            titular = db.query(TitularFinanceiro).filter(
                TitularFinanceiro.titularfinanceiro_id == titularfinanceiro_id,
                TitularFinanceiro.organizacao_id == loja.organizacao_id,
            ).first()
            if not titular:
                raise HTTPException(422, "Titular financeiro não pertence à organização")
            if str(titular.sittitular or "ATIVO").upper() != "ATIVO":
                raise HTTPException(422, "O titular financeiro está inativo e não pode ser vinculado à loja")
            loja.titularfinanceiro_id = titularfinanceiro_id
            sincronizar_integracao_asaas_da_loja(db, loja, titular)

        if dsbairroloja is not None:
            loja.dsbairroloja = dsbairroloja

        if endloja is not None:
            loja.endloja = endloja

        if nrceploja is not None:
            loja.nrceploja = validar_campo_endereco(
                nrceploja,
                "nrceploja",
                9,
                obrigatorio=True,
            )

        if nrendeloja is not None:
            loja.nrendeloja = validar_campo_endereco(
                nrendeloja,
                "nrendeloja",
                20,
                obrigatorio=True,
            )

        if complementoloja is not None:
            complemento = complementoloja.strip()
            if len(complemento) > 120:
                raise HTTPException(status_code=422, detail="O complemento pode ter no máximo 120 caracteres.")
            loja.complementoloja = complemento or None

        if dsinstaloja is not None:
            loja.dsinstaloja = dsinstaloja

        if nrtelloja is not None:
            loja.nrtelloja = nrtelloja

        if aberto24x7 is not None:
            loja.aberto24x7 = validar_aberto24x7(aberto24x7)

        controle_validade = (
            idvalidadeprod
            if idvalidadeprod is not None
            else loja.idvalidadeprod
        )
        dias_validade = (
            nrdiavalidade
            if nrdiavalidade is not None
            else loja.nrdiavalidade
        )
        controle_validade, dias_validade = validar_configuracao_validade(
            controle_validade,
            dias_validade,
        )
        loja.idvalidadeprod = controle_validade

        if nrdiavalidade is not None:
            loja.nrdiavalidade = dias_validade
        
        if vrtaxaprod is not None:
            loja.vrtaxaprod = vrtaxaprod

        if vrtaxaing is not None:
            loja.vrtaxaing = vrtaxaing
        if qtcpdloja is not None:
            if qtcpdloja <= 0:
                raise HTTPException(status_code=422, detail="A capacidade da loja deve ser maior que zero")
            loja.qtcpdloja = qtcpdloja
        if permiteentrega is not None:
            permite = permiteentrega.strip().upper()
            if permite not in {"S", "N"}:
                raise HTTPException(422, "Configuração de delivery inválida")
            loja.permiteentrega = permite

        if urllogoloja is not None and urllogoloja.filename:
            nova_url_logo = salvar_logo_loja(urllogoloja)
            loja.urllogoloja = nova_url_logo
            print("nova_url_logo:", nova_url_logo)

        if urlfachadaloja is not None and urlfachadaloja.filename:
            loja.urlfachadaloja = salvar_logo_loja(urlfachadaloja)

        config = obter_ou_criar_config(db, loja.organizacao_id, loja.loja_id)
        if usacashback is not None:
            config.sitcashback = "ATIVO" if usacashback.strip().upper() == "S" else "INATIVO"
        if pccashback is not None:
            if pccashback < 0 or pccashback > 100:
                raise HTTPException(422, "Percentual de cashback inválido")
            config.pccashback = pccashback
        if config.sitcashback == "ATIVO" and float(config.pccashback or 0) <= 0:
            raise HTTPException(422, "Cashback ativo exige percentual maior que zero")

        salvar_estilos_da_loja(db, loja, estilos_ids)

        db.commit()
        db.refresh(loja)

        print("url final no banco:", loja.urllogoloja)

        return {
            "mensagem": "Loja atualizada com sucesso",
            "loja": {
                "loja_id": loja.loja_id,
                "organizacao_id": loja.organizacao_id,
                "estado_id": loja.estado_id,
                "cidade_id": loja.cidade_id,
                "nmloja": loja.nmloja,
                "cpfcnpjloja": loja.cpfcnpjloja,
                "cnpjraiz": loja.cnpjraiz,
                "tipoestabelecimento": loja.tipoestabelecimento,
                "nmrazaosocial": loja.nmrazaosocial,
                "titularfinanceiro_id": loja.titularfinanceiro_id,
                "dsbairroloja": loja.dsbairroloja,
                "endloja": loja.endloja,
                "nrceploja": loja.nrceploja,
                "nrendeloja": loja.nrendeloja,
                "complementoloja": loja.complementoloja,
                "dsinstaloja": loja.dsinstaloja,
                "nrtelloja": loja.nrtelloja,
                "aberto24x7": loja.aberto24x7,
                "nrdiavalidade": loja.nrdiavalidade,
                "idvalidadeprod": loja.idvalidadeprod,
                "sitloja": loja.sitloja,
                "usacashback": "S" if config.sitcashback == "ATIVO" else "N",
                "pccashback": float(config.pccashback or 0),
                "permiteentrega": loja.permiteentrega,
                "urllogoloja": loja.urllogoloja,
                "urlfachadaloja": loja.urlfachadaloja,
                "qtcpdloja": loja.qtcpdloja,
                "estilos": estilos_da_loja(db, loja.loja_id),
            }
        }

    except HTTPException:
        raise

    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Erro ao atualizar loja: {str(e)}")


@router.delete("/{loja_id}")
def deletar_loja(loja_id: int, db: Session = Depends(get_db), payload: dict = Depends(get_usuario_logado)):
    try:
        loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()

        if not loja:
            raise HTTPException(status_code=404, detail="Loja não encontrada")

        validar_permissao_mutacao_loja(
            payload, organizacao_id=loja.organizacao_id, loja_id=loja_id
        )

        db.delete(loja)
        db.commit()

        return {"mensagem": "Loja deletada com sucesso"}

    except HTTPException:
        raise

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "Não é possível excluir este estabelecimento porque existem "
                "dados relacionados a ele. Mantenha-o inativo para preservar "
                "o histórico de vendas, produtos e eventos."
            ),
        )

    except Exception as e:
        db.rollback()
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Erro ao deletar loja: {str(e)}"
        )


@router.patch("/{loja_id}/inativar")
def inativar_loja(loja_id: int, db: Session = Depends(get_db), payload: dict = Depends(get_usuario_logado)):
    loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()

    if not loja:
        raise HTTPException(status_code=404, detail="Loja não encontrada")

    validar_permissao_mutacao_loja(
        payload, organizacao_id=loja.organizacao_id, loja_id=loja_id
    )
    pendencias = _pendencias_cancelamento(db, loja_id)
    if pendencias:
        raise HTTPException(409, 'Este estabelecimento não pode ser inativado pois possui tickets não retirados ou ingressos para shows que ainda não aconteceram.')

    loja.sitloja = "INATIVA"
    db.commit()
    db.refresh(loja)

    return {"mensagem": "Loja inativada com sucesso"}


@router.patch("/{loja_id}/reativar")
def reativar_loja(loja_id: int, db: Session = Depends(get_db), payload: dict = Depends(get_usuario_logado)):
    loja = db.query(Loja).filter(Loja.loja_id == loja_id).first()

    if not loja:
        raise HTTPException(status_code=404, detail="Loja não encontrada")

    validar_permissao_mutacao_loja(
        payload, organizacao_id=loja.organizacao_id, loja_id=loja_id
    )

    loja.sitloja = "ATIVA"
    db.commit()
    db.refresh(loja)

    return {"mensagem": "Loja reativada com sucesso"}
