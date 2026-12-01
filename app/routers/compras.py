from fastapi import APIRouter, Depends
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.security import get_usuario_logado
from app.core.cliente_auth import exigir_cliente_autenticado
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.produto import Produto
from app.models.loja import Loja
from app.models.eventolote import EventoLote
from app.models.eventolotepreco import EventoLotePreco
from app.models.eventosetor import EventoSetor
from app.models.evento import Evento
from app.models.itvendaparticipantehistorico import ItVendaParticipanteHistorico
from app.models.pedidoentrega import PedidoEntrega
from app.models.pagvenda import PagVenda
from app.services.localidade_entrega_service import nome_localidade_entrega

from app.utils.datetime_utils import formatar_data_br

router = APIRouter(prefix="/compras", tags=["compras"])


def _descricao_tipo_ingresso(
    nome_setor: str | None,
    nome_preco: str | None,
    tipo_preco: str | None,
    nome_beneficio: str | None,
) -> str:
    partes = [
        parte
        for parte in [nome_setor, nome_preco or "Ingresso"]
        if parte
    ]
    descricao = " • ".join(partes)
    if nome_beneficio and nome_beneficio.lower() not in descricao.lower():
        descricao = f"{descricao} • {nome_beneficio}"
    return descricao


@router.get("")
def listar_compras(
    cliente_id: int,
    incluir_itens: bool = True,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    exigir_cliente_autenticado(usuario, cliente_id)
    # 1) Vendas do cliente + nome da loja + logo da loja
    vendas = (
        db.query(Venda, Loja.nmloja, Loja.urllogoloja, PedidoEntrega)
        .join(
            Loja,
            (Loja.organizacao_id == Venda.organizacao_id)
            & (Loja.loja_id == Venda.loja_id),
        )
        .outerjoin(PedidoEntrega, PedidoEntrega.venda_id == Venda.venda_id)
        .filter(
            Venda.cliente_id == cliente_id,
            or_(
                Venda.sitvenda.in_(["PAGA", "CANCELADA"]),
                PedidoEntrega.pedidoentrega_id.isnot(None),
            ),
        )
        .order_by(Venda.dtcriacao.desc())
        .all()
    )

    if not vendas:
        return []

    if not incluir_itens:
        return [
            {
                "venda_id": v.venda_id,
                "organizacao_id": v.organizacao_id,
                "loja_id": v.loja_id,
                "nmloja": nmloja,
                "urllogoloja": urllogoloja,
                "cliente_id": v.cliente_id,
                "sitvenda": v.sitvenda,
                "totalvenda": float(v.totalvenda),
                "dtcriacao": formatar_data_br(v.dtcriacao),
                "carrinho_id": v.carrinho_id,
                "dsplataforma": v.dsplataforma,
                "entrega": {
                    "pedidoentrega_id": pedido.pedidoentrega_id,
                    "situacao": pedido.situacaopedido,
                    "qrcode_token": pedido.qrcode_token,
                } if pedido else None,
            }
            for v, nmloja, urllogoloja, pedido in vendas
        ]

    venda_ids = [v.venda_id for v, _, _, _ in vendas]
    provedores = {}
    cortesias_venda = set()
    for pagamento in (db.query(PagVenda).filter(PagVenda.venda_id.in_(venda_ids))
                      .order_by(PagVenda.pagvenda_id.desc()).all()):
        provedores.setdefault(pagamento.venda_id, str(pagamento.provedor or 'ASAAS').upper())
        if str(pagamento.dsmetodopag or '').upper() == 'CORTESIA':
            cortesias_venda.add(pagamento.venda_id)

    # 2) Itens + nome do produto + tipo do produto
    itens_rows = (
        db.query(
            ItVenda,
            Produto.nmproduto,
            Produto.urlfotoproduto,
            Evento.nmtituloevento,
            Evento.urlbannerevento,
            Evento.dtinicioevento,
            EventoLote.nmlote,
            EventoLote.nrlote,
            EventoLotePreco.nmpreco,
            EventoLotePreco.tipopreco,
            EventoSetor.nmsetor,
        )
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .outerjoin(EventoLotePreco, EventoLotePreco.lotepreco_id == ItVenda.lotepreco_id)
        .outerjoin(EventoSetor, EventoSetor.eventosetor_id == EventoLote.eventosetor_id)
        .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
        .filter(ItVenda.venda_id.in_(venda_ids))
        .all()
    )

    itvenda_ids = [it.itvenda_id for it, *_ in itens_rows]
    historicos_por_item = {}
    if itvenda_ids:
        historicos = (
            db.query(ItVendaParticipanteHistorico)
            .filter(ItVendaParticipanteHistorico.itvenda_id.in_(itvenda_ids))
            .order_by(ItVendaParticipanteHistorico.dttransferencia.asc())
            .all()
        )
        for historico in historicos:
            historicos_por_item.setdefault(historico.itvenda_id, []).append({
                "nmparticipanteanterior": historico.nmparticipanteanterior,
                "cpfparticipanteanterior": historico.cpfparticipanteanterior,
                "nmparticipantenovo": historico.nmparticipantenovo,
                "cpfparticipantenovo": historico.cpfparticipantenovo,
                "dttransferencia": formatar_data_br(historico.dttransferencia),
            })

    itens_por_venda = {}
    for (
        it,
        nmproduto,
        urlfotoproduto,
        nmevento,
        urlbannerevento,
        dtinicioevento,
        nmlote,
        nrlote,
        nmpreco,
        tipopreco,
        nmsetor,
    ) in itens_rows:
        itens_por_venda.setdefault(it.venda_id, []).append({
            "itvenda_id": getattr(it, "itvenda_id", None),
            "produto_id": getattr(it, "produto_id", None),
            "nmproduto": nmproduto or nmevento or "Ingresso",
            "nmevento": nmevento,
            "urlfotoproduto": urlfotoproduto,
            "urlbannerevento": urlbannerevento,
            "idtipoproduto": "I" if it.tipoitem == "INGRESSO" else "P",
            "eh_cortesia": it.venda_id in cortesias_venda or (
                it.tipoitem == "INGRESSO" and (tipopreco or "").upper() == "CORTESIA"
            ),
            "dtinicioevento": formatar_data_br(dtinicioevento)
            if dtinicioevento
            else None,
            "qtitvenda": it.qtitvenda,
            "vrunititvenda": float(it.vrunititvenda),
            "vrtaxaitvenda": float(it.vrtaxaitvenda) if it.vrtaxaitvenda is not None else 0.0,
            "identregaitvenda": it.identregaitvenda,
            "idcontrolebar": it.idcontrolebar,
            "dtentregaitvenda": formatar_data_br(it.dtentregaitvenda),
            "dtvalidade": it.dtexpiraitvenda.isoformat() if it.dtexpiraitvenda else None,
            "userentregaitvenda": it.userentregaitvenda,
            "nmuserentregaitvenda": it.nmuserentregaitvenda,
            "dsobsitvenda": it.dsobsitvenda,
            "sititvenda": it.sititvenda,
            "dtcancelamento": formatar_data_br(it.dtcancelamento),
            "vrreembolso": float(it.vrreembolso) if it.vrreembolso is not None else None,
            "idreembolso": it.idreembolso,
            "nmparticipante": it.nmparticipante,
            "cpfparticipante": it.cpfparticipante,
            "lote": nmlote or (f"Lote {nrlote}" if nrlote else None),
            "nmsetor": nmsetor,
            "nmpreco": nmpreco,
            "tipobeneficio": it.tipobeneficio,
            "nmbeneficiosnapshot": it.nmbeneficiosnapshot,
            "tipo_ingresso": _descricao_tipo_ingresso(
                nmsetor,
                nmpreco,
                tipopreco,
                it.nmbeneficiosnapshot,
            ) if it.tipoitem == "INGRESSO" else None,
            "historico_participantes": historicos_por_item.get(it.itvenda_id, []),
        })

    # 3) Resposta final
    resp = []
    for v, nmloja, urllogoloja, pedido in vendas:
        cidade_entrega, estado_entrega = nome_localidade_entrega(
            db,
            cidade_id=pedido.cidade_id if pedido else None,
            estado_id=pedido.estado_id if pedido else None,
            cidade_legado=pedido.cidadeentrega if pedido else None,
            uf_legado=pedido.ufentrega if pedido else None,
        )
        resp.append({
            "venda_id": v.venda_id,
            "organizacao_id": v.organizacao_id,
            "loja_id": v.loja_id,
            "nmloja": nmloja,
            "urllogoloja": urllogoloja,   # ✅ novo
            "cliente_id": v.cliente_id,
            "dsplataforma": v.dsplataforma,
            "sitvenda": v.sitvenda,
            "provedor_pagamento": provedores.get(v.venda_id),
            "totalvenda": float(v.totalvenda),
            "dtcriacao": formatar_data_br(v.dtcriacao),
            "dtultatu": formatar_data_br(v.dtultatu),
            "carrinho_id": v.carrinho_id,
            "entrega": {
                "pedidoentrega_id": pedido.pedidoentrega_id,
                "situacao": pedido.situacaopedido,
                "qrcode_token": pedido.qrcode_token,
                "endereco": ", ".join(
                    parte for parte in [
                        f"{pedido.enderecoentrega}, {pedido.numeroentrega}",
                        pedido.complementoentrega,
                        pedido.bairroentrega,
                        f"{cidade_entrega}/{estado_entrega}",
                    ] if parte
                ),
                "cep": pedido.cepentrega,
                "cidade_id": pedido.cidade_id,
                "estado_id": pedido.estado_id,
                "observacao": pedido.observacaoentrega,
                "dtaceite": formatar_data_br(pedido.dtaceite),
                "dtdespacho": formatar_data_br(pedido.dtdespacho),
                "dtrecebimento": formatar_data_br(pedido.dtrecebimento),
                "dtrecusa": formatar_data_br(pedido.dtrecusa),
                "motivorecusa": pedido.motivorecusa,
            } if pedido else None,
            "itens": itens_por_venda.get(v.venda_id, []),
        })

    return resp
