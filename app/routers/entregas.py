# app/routers/entregas.py
from fastapi import APIRouter, Depends, Query, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import func, select

from datetime import datetime, date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from app.utils.datetime_utils import formatar_data_br, iso_utc, iso_utc_de_horario_brasil
from sqlalchemy import and_, or_, case

from app.database import get_db
from app.core.security import get_usuario_logado
from app.core.cliente_auth import exigir_cliente_autenticado
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.produto import Produto
from app.models.loja import Loja
from app.models.cidade import Cidade
from app.models.estado import Estado
from app.models.cliente import Cliente
from app.models.usuario import Usuario
from app.models.evento import Evento
from app.models.eventoatracao import EventoAtracao
from app.models.eventolote import EventoLote
from app.models.eventoloteglobal import EventoLoteGlobal
from app.models.eventolotepreco import EventoLotePreco
from app.models.eventosetor import EventoSetor
from app.models.itvendaparticipantehistorico import ItVendaParticipanteHistorico
from app.models.politicacompra import PoliticaCompra
from app.models.pagvenda import PagVenda
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.cashback_movimento import CashbackMovimento
from app.models.cashback_saldo import CashbackSaldo
from app.models.reembolso_produto import ReembolsoProduto
from app.services.rateio_reembolso import calcular_reembolsos_por_item, ratear_cashback_por_item, validar_saldo_para_reverter_cashback_gerado
from app.models.pedidoentrega import PedidoEntrega
from app.services.asaas_service import estornar_pagamento_asaas, consultar_pagamento_asaas
from app.services.mercado_pago_service import obter_token_loja, estornar_pagamento_mercado_pago, consultar_reembolso_mercado_pago, ReembolsoRecusadoDefinitivo
from app.services.conciliacao_reembolso_parcial import reembolso_individual_confirmado
from app.services.asaas_split_service import obter_conta_asaas_da_loja
from app.services.cashback_service import (cancelar_cashback_da_venda, reservar_reversao_cashback_produto,
    concluir_reversao_cashback_produto, devolver_cashback_usado_produto)
from app.services.localidade_entrega_service import nome_localidade_entrega
from app.services.cortesia_evento_service import (
    bloquear_evento_para_cortesia,
    validar_cortesia_unica_por_cpf,
)
from app.core.config import ASAAS_CLUBBAR_WALLET_ID

from app.schemas.entregas import LojaRetiradaOut,AlterarParticipanteIn
router = APIRouter(prefix="/entregas", tags=["entregas"])
_FUSO_BRASIL = ZoneInfo("America/Sao_Paulo")


def _validar_horario_consumo(item, agora=None):
    """Valida a condição registrada na ficha, inclusive períodos que cruzam a meia-noite."""
    inicio = getattr(item, "consumo_inicio", None)
    fim = getattr(item, "consumo_fim", None)
    dias = getattr(item, "consumo_dias", None)
    if (inicio is None) != (fim is None) or (inicio is not None and inicio == fim):
        raise HTTPException(409, "Horário de consumo da ficha inválido. Procure o suporte.")
    instante = agora or _agora_brasil()
    limite_evento = getattr(item, 'dtexpiraevento', None)
    if limite_evento is not None and instante >= limite_evento:
        raise HTTPException(409, 'Esta ficha expirou com o encerramento do evento.')
    hora = instante.time()
    horario_valido = inicio is None or (inicio <= hora < fim if inicio < fim else hora >= inicio or hora < fim)
    permitidos = None
    if dias:
        try:
            permitidos = {int(d) for d in dias.split(',')}
            if not permitidos or not permitidos <= set(range(1, 8)):
                raise ValueError()
        except (ValueError, AttributeError):
            raise HTTPException(409, "Dias de consumo da ficha inválidos. Procure o suporte.")
        dia = instante.date()
        if inicio is not None and inicio > fim and hora < fim:
            dia -= timedelta(days=1)
        dia_valido = dia.isoweekday() in permitidos
    else:
        dia_valido = True

    if not horario_valido or not dia_valido:
        nomes = ['às segundas-feiras', 'às terças-feiras', 'às quartas-feiras',
                 'às quintas-feiras', 'às sextas-feiras', 'aos sábados', 'aos domingos']
        texto_dias = ', '.join(nomes[d - 1] for d in sorted(permitidos)) if permitidos and len(permitidos) < 7 else 'todos os dias'
        texto_horario = ''
        if inicio is not None:
            dia_seguinte = ' do dia seguinte' if inicio > fim else ''
            texto_horario = f', das {inicio:%H:%M} às {fim:%H:%M}{dia_seguinte}'
        raise HTTPException(
            409,
            f'Este produto pode ser retirado ou consumido somente {texto_dias}{texto_horario} (horário de Brasília).',
        )


def _conta_original_mercado_pago(db: Session, venda: Venda, pagamento: PagVenda, payment_id: str) -> int:
    # Estornos do piloto precisam da order original. Evite reservar um
    # cancelamento e enviar o ID alfanumérico à API legada de pagamentos.
    if payment_id.startswith("PAY") and str(getattr(pagamento, "reference_id", "")).startswith("MP-AP-"):
        raise HTTPException(409, "Para estornar esta compra do piloto Apple Pay, fale com o suporte do Clubbar.")
    if pagamento.lojamercadopago_id:
        return pagamento.lojamercadopago_id
    if not pagamento.reference_id:
        raise HTTPException(409, "A conta original desta venda não foi identificada. Procure o suporte antes de cancelar.")
    tabela = CheckoutMercadoPago.__table__
    conta_id = db.execute(select(tabela.c.lojamercadopago_id).where(
        tabela.c.venda_id == venda.venda_id,
        tabela.c.loja_id == venda.loja_id,
        tabela.c.payment_id == payment_id,
        tabela.c.external_reference == pagamento.reference_id,
        tabela.c.lojamercadopago_id.isnot(None),
    )).scalar_one_or_none()
    if not conta_id:
        raise HTTPException(409, "A conta original desta venda não foi identificada. Procure o suporte antes de cancelar.")
    pagamento.lojamercadopago_id = conta_id
    return pagamento.lojamercadopago_id


class AtualizarControleBarIn(BaseModel):
    """Atualiza o fluxo operacional do bar sem tocar na retirada legada."""

    situacao: str
    nrmesa: str | None = Field(default=None, max_length=50)
    observacao: str | None = Field(default=None, max_length=255)


class DadosControleBarIn(BaseModel):
    nrmesa: str = Field(max_length=50)
    nome: str = Field(max_length=150)
    observacao: str = Field(max_length=255)


class AtualizarSituacaoEntregaIn(BaseModel):
    situacao: str
    motivo_recusa: str | None = Field(default=None, max_length=255)


def _hoje_brasil() -> date:
    return datetime.now(_FUSO_BRASIL).date()


def _agora_brasil() -> datetime:
    """Horário de Brasília para colunas DateTime sem fuso no banco."""
    return datetime.now(_FUSO_BRASIL).replace(tzinfo=None)


def _filtro_ingresso_vigente(agora: datetime):
    """Expressão SQL única para carteira e badge de ingressos disponíveis."""
    fim_atracao = (
        select(func.max(EventoAtracao.dtfimatracao))
        .where(EventoAtracao.evento_id == Evento.evento_id)
        .correlate(Evento)
        .scalar_subquery()
    )
    return or_(
        Evento.dtfimevento > agora,
        and_(
            Evento.dtfimevento.is_(None),
            fim_atracao.is_not(None),
            fim_atracao > agora,
        ),
        and_(
            Evento.dtfimevento.is_(None),
            fim_atracao.is_(None),
            Evento.dtinicioevento >= agora - timedelta(hours=6),
        ),
    )


def _produto_pendente_e_valido() -> list:
    """Condições de retirada e validade de um produto ainda disponível."""
    return [
        ItVenda.identregaitvenda == "NAO",
        or_(
            ItVenda.dtexpiraitvenda.is_(None),
            ItVenda.dtexpiraitvenda >= _hoje_brasil(),
        ),
        or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > _agora_brasil()),
    ]


def _politica_vigente(db: Session, tipo: str) -> PoliticaCompra | None:
    return db.query(PoliticaCompra).filter(
        PoliticaCompra.sitpolitica == "VIGENTE",
        PoliticaCompra.tipopolitica == tipo,
    ).order_by(PoliticaCompra.politicacompra_id.desc()).first()


def _cancelamento_ingresso_permitido(
    data_compra: datetime,
    data_evento: datetime,
    dias: int = 7, horas: int = 48, agora: datetime | None = None,
) -> bool:
    momento_atual = agora or datetime.now()
    return (
        momento_atual <= data_compra + timedelta(days=dias)
        and momento_atual <= data_evento - timedelta(hours=horas)
    )


def _cancelamento_produto_permitido(
    data_compra: datetime,
    dias: int = 7, hoje: date | None = None,
) -> bool:
    """Produtos podem ser cancelados até o sétimo dia, por data civil."""
    return (hoje or _hoje_brasil()) <= data_compra.date() + timedelta(days=dias)


def _exige_estorno_asaas(valor_reembolso: float) -> bool:
    """Cobranças gratuitas não existem no Asaas e não devem ser estornadas."""
    return round(float(valor_reembolso or 0), 2) > 0


def _estornos_do_split_clubbar(
    pagamento_asaas: dict,
    valor_taxas_canceladas: float,
) -> list[dict]:
    """Devolve ao Clubbar a parcela de split ainda pendente de estorno."""
    if valor_taxas_canceladas <= 0 or not ASAAS_CLUBBAR_WALLET_ID:
        return []
    splits = pagamento_asaas.get("split") or pagamento_asaas.get("splits") or []
    if not isinstance(splits, list):
        return []
    for split in splits:
        if not isinstance(split, dict):
            continue
        if str(split.get("walletId") or split.get("wallet_id") or "") != ASAAS_CLUBBAR_WALLET_ID:
            continue
        split_id = str(split.get("id") or "").strip()
        if not split_id:
            return []

        # Cancelamentos anteriores podem ter debitado toda a devolucao da
        # conta da loja. Compensamos apenas o split que ainda nao foi devolvido.
        valor_ja_estornado = 0.0
        for estorno in pagamento_asaas.get("refunds") or []:
            for split_estornado in estorno.get("refundedSplits") or []:
                if str(split_estornado.get("id") or "") == split_id:
                    valor_ja_estornado += float(split_estornado.get("value") or 0)

        valor_a_estornar = round(
            max(0, float(valor_taxas_canceladas) - valor_ja_estornado),
            2,
        )
        if valor_a_estornar:
            return [{"id": split_id, "value": valor_a_estornar}]
    return []


def _saldo_disponivel_para_estorno(
    pagamento_asaas: dict,
    valor_original_fallback: float,
) -> float:
    """Calcula quanto ainda pode ser devolvido na cobrança do Asaas."""
    valor_original = float(
        pagamento_asaas.get("value") or valor_original_fallback or 0
    )
    valor_ja_estornado = 0.0
    for estorno in pagamento_asaas.get("refunds") or []:
        if str(estorno.get("status") or "").upper() == "CANCELLED":
            continue
        valor_ja_estornado += float(estorno.get("value") or 0)
    return round(max(0, valor_original - valor_ja_estornado), 2)


def _mensagem_amigavel_estorno_parcial(exc: HTTPException) -> str | None:
    """Traduz a restrição operacional do Asaas para uma orientação ao cliente."""
    detalhe = str(exc.detail or "").lower()
    if "estornada parcialmente no próximo dia" in detalhe:
        return (
            "Esta compra possui mais de um item. Para cancelar somente este item, "
            "tente novamente a partir do dia seguinte ao pagamento."
        )
    return None


def _validar_cargo_leitura_qr(cargo: str | None, idtipoproduto: str | None) -> None:
    cargo_normalizado = (cargo or "").strip().upper()
    tipo_normalizado = (idtipoproduto or "").strip().upper()

    if tipo_normalizado == "I":
        if cargo_normalizado != "TICKETMAN":
            raise HTTPException(
                status_code=403,
                detail="Somente o Ticketman pode validar e baixar ingressos.",
            )
        return

    if cargo_normalizado not in {"BARMAN", "WAITER"}:
        raise HTTPException(
            status_code=403,
            detail="Somente Barman ou Waiter podem validar e baixar produtos.",
        )


def _usuario_operacional_entrega(
    usuario_id: int,
    payload: dict,
    db: Session,
    loja_id: int | None = None,
) -> tuple[Usuario, int]:
    if str(payload.get("sub", "")) != str(usuario_id):
        raise HTTPException(status_code=403, detail="Usuário autenticado inválido.")
    usuario = db.query(Usuario).filter(Usuario.usuario_id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    if (usuario.dscargo or '').upper() not in {
        'SUPERADMIN', 'ADMIN', 'MANAGER', 'BARMAN', 'WAITER', 'MOTOBOY'
    }:
        raise HTTPException(status_code=403, detail="Este perfil não pode operar pedidos de entrega.")

    if usuario.loja_id:
        if loja_id is not None and loja_id != usuario.loja_id:
            raise HTTPException(
                status_code=403,
                detail="O usuário só pode operar o estabelecimento ao qual está vinculado.",
            )
        return usuario, int(usuario.loja_id)

    if (usuario.dscargo or '').upper() not in {'SUPERADMIN', 'ADMIN', 'MANAGER'}:
        raise HTTPException(
            status_code=403,
            detail="Vincule este usuário a um estabelecimento para operar pedidos de entrega.",
        )
    if loja_id is None:
        raise HTTPException(
            status_code=422,
            detail="Selecione um estabelecimento para consultar os pedidos de entrega.",
        )

    loja = db.query(Loja).filter(
        Loja.loja_id == loja_id,
        Loja.organizacao_id == usuario.organizacao_id,
    ).first()
    if not loja:
        raise HTTPException(
            status_code=403,
            detail="O estabelecimento selecionado não pertence à sua organização.",
        )
    return usuario, loja.loja_id


def _pedido_entrega_por_token(db: Session, token: str, *, bloquear: bool = False):
    query = (
        db.query(PedidoEntrega, Venda, Loja, Cliente)
        .join(Venda, Venda.venda_id == PedidoEntrega.venda_id)
        .join(Loja, Loja.loja_id == Venda.loja_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(PedidoEntrega.qrcode_token == token)
    )
    return (query.with_for_update() if bloquear else query).first()


def _validar_pagamento_para_entrega(pagamento: PagVenda | None, venda: Venda) -> bool:
    """Retorna se o pagamento pendente deve ser confirmado na entrega."""
    if not pagamento:
        raise HTTPException(409, 'Pagamento do pedido não encontrado.')
    status_pagamento = (pagamento.sitpagvenda or '').upper()
    if status_pagamento == 'PAGO' and venda.sitvenda == 'PAGA':
        return False
    if (status_pagamento == 'PENDENTE' and venda.sitvenda == 'PENDENTE'
            and (pagamento.dsmetodopag or '').upper() == 'PAGAMENTO_ENTREGA'
            and (pagamento.provedor or '').upper() == 'ENTREGA'):
        return True
    raise HTTPException(409, 'O pagamento do pedido não está confirmado. Verifique antes de concluir a entrega.')


def _resumo_pedido_entrega(db: Session, pedido: PedidoEntrega, venda: Venda, loja: Loja, cliente: Cliente) -> dict:
    itens = (
        db.query(ItVenda, Produto.nmproduto)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .filter(ItVenda.venda_id == venda.venda_id)
        .all()
    )
    descricao_itens = ', '.join(
        f"{item.qtitvenda or 1}x {nome or 'Produto'}" for item, nome in itens
    )
    itens_detalhados = [
        {
            'nome': nome or 'Produto',
            'quantidade': int(item.qtitvenda or 1),
        }
        for item, nome in itens
    ]
    cidade, estado = nome_localidade_entrega(
        db,
        cidade_id=pedido.cidade_id,
        estado_id=pedido.estado_id,
        cidade_legado=pedido.cidadeentrega,
        uf_legado=pedido.ufentrega,
    )
    endereco = ', '.join(parte for parte in [
        f"{pedido.enderecoentrega}, {pedido.numeroentrega}",
        pedido.complementoentrega,
        pedido.bairroentrega,
        f"{cidade}/{estado}",
    ] if parte)
    usuario_recebimento = (
        db.query(Usuario.nmusuario)
        .filter(Usuario.usuario_id == pedido.usuariorecebimento_id)
        .scalar()
        if pedido.usuariorecebimento_id
        else None
    )
    return {
        'pedidoentrega_id': pedido.pedidoentrega_id,
        'venda_id': venda.venda_id,
        'loja_id': loja.loja_id,
        'cidade_id': pedido.cidade_id,
        'estado_id': pedido.estado_id,
        'nmloja': loja.nmloja or '',
        'nmcliente': cliente.nmcliente or '',
        'situacao': pedido.situacaopedido,
        'total': float(venda.totalvenda or 0),
        'endereco': endereco,
        'cep': pedido.cepentrega,
        'observacao': pedido.observacaoentrega or '',
        'itens_resumo': descricao_itens,
        'itens': itens_detalhados,
        'dtaceite': iso_utc_de_horario_brasil(pedido.dtaceite),
        'dtdespacho': iso_utc_de_horario_brasil(pedido.dtdespacho),
        'dtrecebimento': iso_utc_de_horario_brasil(pedido.dtrecebimento),
        'dtrecebimento_fmt': (
            pedido.dtrecebimento.strftime('%d/%m/%Y às %H:%M')
            if pedido.dtrecebimento
            else None
        ),
        'nmusuariorecebimento': usuario_recebimento or '',
    }


@router.get('/pedidos-entrega')
def listar_pedidos_entrega(
    usuario_id: int,
    loja_id: int | None = Query(default=None, gt=0),
    situacao: str | None = Query(default=None),
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    _, loja_resolvida_id = _usuario_operacional_entrega(
        usuario_id, payload, db, loja_id,
    )
    consulta = (
        db.query(PedidoEntrega, Venda, Loja, Cliente)
        .join(Venda, Venda.venda_id == PedidoEntrega.venda_id)
        .join(Loja, Loja.loja_id == Venda.loja_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(Venda.loja_id == loja_resolvida_id)
    )
    if situacao:
        consulta = consulta.filter(PedidoEntrega.situacaopedido == situacao.strip().upper())
    return [
        _resumo_pedido_entrega(db, pedido, venda, loja, cliente)
        for pedido, venda, loja, cliente in consulta.order_by(PedidoEntrega.dtcriacao.desc()).all()
    ]


@router.get('/motoboy/entregas-pendentes')
def listar_entregas_pendentes_motoboy(
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Pedidos aceitos da loja, ordenados do maior para o menor tempo de espera."""
    usuario, loja_id = _usuario_operacional_entrega(usuario_id, payload, db)
    if (usuario.dscargo or '').upper() != 'MOTOBOY':
        raise HTTPException(
            status_code=403,
            detail='Esta consulta é exclusiva para o perfil Motoboy.',
        )

    pedidos = (
        db.query(PedidoEntrega, Venda, Loja, Cliente)
        .join(Venda, Venda.venda_id == PedidoEntrega.venda_id)
        .join(Loja, Loja.loja_id == Venda.loja_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(
            Venda.loja_id == loja_id,
            PedidoEntrega.situacaopedido.in_(['ACEITO', 'EM_ROTA']),
        )
        .order_by(
            func.coalesce(PedidoEntrega.dtaceite, PedidoEntrega.dtcriacao).asc(),
            PedidoEntrega.pedidoentrega_id.asc(),
        )
        .all()
    )
    agora = _agora_brasil()
    resultado = []
    for pedido, venda, loja, cliente in pedidos:
        inicio_espera = pedido.dtaceite or pedido.dtcriacao
        espera_minutos = max(
            0,
            int((agora - inicio_espera).total_seconds() // 60),
        )
        resumo = _resumo_pedido_entrega(db, pedido, venda, loja, cliente)
        resumo.update({
            'dtpedido_fmt': pedido.dtcriacao.strftime('%d/%m/%Y às %H:%M'),
            'dtaceite_fmt': (
                pedido.dtaceite.strftime('%d/%m/%Y às %H:%M')
                if pedido.dtaceite
                else None
            ),
            'tempo_espera_minutos': espera_minutos,
        })
        resultado.append(resumo)

    return {
        'total': len(resultado),
        'pedidos': resultado,
    }


@router.post('/pedidos-entrega/{pedidoentrega_id}/situacao')
def atualizar_situacao_pedido_entrega(
    pedidoentrega_id: int,
    dados: AtualizarSituacaoEntregaIn,
    usuario_id: int,
    loja_id: int | None = Query(default=None, gt=0),
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    usuario, loja_resolvida_id = _usuario_operacional_entrega(
        usuario_id, payload, db, loja_id,
    )
    resultado = (
        db.query(PedidoEntrega, Venda, Loja, Cliente)
        .join(Venda, Venda.venda_id == PedidoEntrega.venda_id)
        .join(Loja, Loja.loja_id == Venda.loja_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(PedidoEntrega.pedidoentrega_id == pedidoentrega_id)
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail='Pedido de entrega não encontrado.')
    pedido, venda, loja, cliente = resultado
    if venda.loja_id != loja_resolvida_id:
        raise HTTPException(status_code=403, detail='Este pedido pertence a outro estabelecimento.')

    nova_situacao = (dados.situacao or '').upper()
    transicoes = {
        'AGUARDANDO_ACEITE': {'ACEITO', 'RECUSADO', 'CANCELADO'},
        'ACEITO': {'EM_ROTA', 'CANCELADO'},
    }
    if nova_situacao not in transicoes.get(pedido.situacaopedido, set()):
        raise HTTPException(status_code=409, detail='Esta alteração de situação não é permitida.')
    if nova_situacao == 'EM_ROTA' and (usuario.dscargo or '').upper() == 'MOTOBOY':
        # Um motoboy pode iniciar a rota, mas não aceitar ou recusar o pedido.
        pass
    elif (usuario.dscargo or '').upper() == 'MOTOBOY':
        raise HTTPException(status_code=403, detail='O motoboy só pode iniciar a rota ou confirmar a entrega.')

    agora = _agora_brasil()
    pedido.situacaopedido = nova_situacao
    if nova_situacao == 'ACEITO':
        pedido.dtaceite = agora
        pedido.usuarioaceite_id = usuario.usuario_id
    elif nova_situacao == 'EM_ROTA':
        pedido.dtdespacho = agora
        pedido.usuariodespacho_id = usuario.usuario_id
    elif nova_situacao in {'RECUSADO', 'CANCELADO'}:
        pedido.dtrecusa = agora
        pedido.motivorecusa = (dados.motivo_recusa or '').strip() or None
    db.commit()
    db.refresh(pedido)
    return _resumo_pedido_entrega(db, pedido, venda, loja, cliente)


def _dados_visuais_ingresso(db: Session, lote_id: int | None) -> tuple[str, str]:
    if not lote_id:
        return "Ingresso", ""
    resultado = (
        db.query(Evento.nmtituloevento, Evento.urlbannerevento)
        .join(EventoLote, EventoLote.evento_id == Evento.evento_id)
        .filter(EventoLote.lote_id == lote_id)
        .first()
    )
    if not resultado:
        return "Ingresso", ""
    return resultado.nmtituloevento or "Ingresso", resultado.urlbannerevento or ""


def _fim_efetivo_evento(db: Session, evento: Evento | None) -> datetime | None:
    if not evento:
        return None
    if evento.dtfimevento:
        return evento.dtfimevento
    fim_atracao = (
        db.query(func.max(EventoAtracao.dtfimatracao))
        .filter(EventoAtracao.evento_id == evento.evento_id)
        .scalar()
    )
    if fim_atracao:
        return fim_atracao
    if evento.dtinicioevento:
        return evento.dtinicioevento + timedelta(hours=6)
    return None


def _validar_data_do_ingresso(db: Session, evento: Evento | None, item: ItVenda) -> None:
    """Impede a validação depois do término efetivo do evento."""
    if (item.tipoitem or "").upper() != "INGRESSO" or not evento:
        return
    if not evento.dtinicioevento:
        return

    agora = _agora_brasil()
    fim_evento = _fim_efetivo_evento(db, evento)
    if fim_evento is not None and agora >= fim_evento:
        raise HTTPException(
            status_code=409,
            detail="Este ingresso pertence a um evento já encerrado e não pode mais ser utilizado.",
        )

def _limite_entrada_cortesia(evento: Evento | None, preco: EventoLotePreco | None) -> datetime | None:
    if (
        not evento
        or not preco
        or (preco.tipopreco or "").upper() != "CORTESIA"
        or not preco.nrminutosaposinicio
        or not evento.dtinicioevento
    ):
        return None
    return evento.dtinicioevento + timedelta(minutes=int(preco.nrminutosaposinicio))


def _validar_horario_entrada_cortesia(db: Session, evento: Evento | None, item: ItVenda) -> None:
    if (item.tipoitem or "").upper() != "INGRESSO" or not item.lotepreco_id:
        return
    preco = db.query(EventoLotePreco).filter(
        EventoLotePreco.lotepreco_id == item.lotepreco_id
    ).first()
    limite = _limite_entrada_cortesia(evento, preco)
    if limite and preco and bool(preco.travarentradaaposlimite) and _agora_brasil() > limite:
        raise HTTPException(
            status_code=409,
            detail=(
                "Entrada não permitida. Ingresso válido apenas para entrada até as "
                f"{limite.strftime('%H:%M')} horas."
            ),
        )


def _formatar_endereco_estabelecimento(
    endereco: str | None,
    numero: str | None,
    complemento: str | None,
    bairro: str | None,
) -> str:
    """Monta o endereço da loja para eventos sem local próprio."""
    logradouro = " ".join(
        parte.strip()
        for parte in [endereco or "", numero or ""]
        if parte and parte.strip()
    )
    partes = [logradouro, complemento or "", bairro or ""]
    return ", ".join(parte.strip() for parte in partes if parte and parte.strip())


def _formatar_endereco_completo_estabelecimento(
    endereco: str | None,
    numero: str | None,
    complemento: str | None,
    bairro: str | None,
    cidade: str | None,
    estado: str | None,
) -> str:
    endereco_base = _formatar_endereco_estabelecimento(
        endereco, numero, complemento, bairro,
    )
    localidade = " / ".join(
        parte.strip() for parte in [cidade or "", estado or ""] if parte and parte.strip()
    )
    return " - ".join(parte for parte in [endereco_base, localidade] if parte)



def _descricao_tipo_ingresso(
    nome_setor: str | None,
    nome_preco: str | None,
    tipo_preco: str | None,
    nome_beneficio: str | None,
) -> str:
    """Descrição legível da modalidade adquirida, inclusive meia-entrada."""
    partes = [parte for parte in [nome_setor, nome_preco or "Ingresso"] if parte]
    descricao = " • ".join(partes)
    if nome_beneficio and nome_beneficio.lower() not in descricao.lower():
        descricao = f"{descricao} • {nome_beneficio}"
    return descricao


@router.get("/pendentes")
def listar_itens_nao_entregues(
    cliente_id: int = Query(...),
    loja_id: int = Query(...),
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """
    Lista itens de vendas PAGAS que ainda NÃO foram entregues
    loja_id = 0 -> todas as lojas
    """

    exigir_cliente_autenticado(usuario, cliente_id)
    hoje = _hoje_brasil()
    agora = _agora_brasil()

    query = (
        db.query(
            ItVenda.itvenda_id,
            ItVenda.venda_id,
            ItVenda.qrtokenitvenda,
            ItVenda.produto_id,
            func.coalesce(Produto.nmproduto, Evento.nmtituloevento).label("nmproduto"),
            Produto.dsproduto.label('dsproduto'),
            func.coalesce(Produto.urlfotoproduto, Evento.urlbannerevento).label("urlfotoproduto"),
            case((ItVenda.tipoitem == "INGRESSO", "I"), else_="P").label("idtipoproduto"),
            Loja.nmloja,
            Loja.urllogoloja,
            Loja.dsinstaloja,
            Loja.endloja,
            Loja.nrendeloja,
            Loja.complementoloja,
            Loja.dsbairroloja,
            Cliente.nmcliente,
            ItVenda.qtitvenda,
            ItVenda.vrunititvenda,
            ItVenda.vrtaxaitvenda,
            ItVenda.dsobsitvenda,
            ItVenda.dtexpiraitvenda,
            ItVenda.dtexpiraevento,
            ItVenda.consumo_inicio,
            ItVenda.consumo_fim,
            ItVenda.consumo_dias,
            ItVenda.nmparticipante,
            ItVenda.cpfparticipante,
            ItVenda.tipobeneficio,
            ItVenda.nmbeneficiosnapshot,
            Venda.dtcriacao,
            Venda.sitvenda.label('situacaovenda'),
            Venda.loja_id,
            PedidoEntrega.situacaopedido.label('situacaoentrega'),
            PedidoEntrega.dtcriacao.label('dtpedidoentrega'),
            PedidoEntrega.qrcode_token.label('qrcodeentrega'),
            PedidoEntrega.dtaceite.label('dtaceiteentrega'),
            PedidoEntrega.dtdespacho.label('dtdespachoentrega'),
            PedidoEntrega.dtrecebimento.label('dtrecebimentoentrega'),
            EventoLotePreco.nmpreco.label("nmprecoingresso"),
            EventoLotePreco.tipopreco.label("tipoprecoingresso"),
            EventoLotePreco.nrminutosaposinicio.label("nrminutosaposinicio"),
            EventoLotePreco.travarentradaaposlimite.label("travarentradaaposlimite"),
            EventoSetor.nmsetor.label("nmsetoringresso"),
        )
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .join(Loja, Loja.loja_id == Venda.loja_id)
        .outerjoin(Cidade, Cidade.cidade_id == Loja.cidade_id)
        .outerjoin(Estado, Estado.estado_id == Loja.estado_id)
        .outerjoin(PedidoEntrega, PedidoEntrega.venda_id == Venda.venda_id)
        .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .outerjoin(EventoLoteGlobal, EventoLoteGlobal.loteglobal_id == EventoLote.loteglobal_id)
        .outerjoin(EventoSetor, EventoSetor.eventosetor_id == EventoLote.eventosetor_id)
        .outerjoin(EventoLotePreco, EventoLotePreco.lotepreco_id == ItVenda.lotepreco_id)
        .outerjoin(Evento, Evento.evento_id == EventoLoteGlobal.evento_id)
        .filter(Venda.cliente_id == cliente_id)
        .filter(
            or_(
                Venda.sitvenda == "PAGA",
                PedidoEntrega.pedidoentrega_id.isnot(None),
            )
        )
        .filter(
            or_(
                PedidoEntrega.pedidoentrega_id.is_(None),
                PedidoEntrega.situacaopedido.in_([
                    'AGUARDANDO_ACEITE', 'ACEITO', 'EM_ROTA'
                ]),
            )
        )
        .filter(ItVenda.identregaitvenda == "NAO")
        .filter(ItVenda.sititvenda == "ATIVO")
        .filter(
            or_(
                (
                    (ItVenda.tipoitem == "PRODUTO")
                    & or_(
                        ItVenda.dtexpiraitvenda.is_(None),
                        ItVenda.dtexpiraitvenda >= hoje,
                    )
                    & or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > agora)
                ),
                (
                    (ItVenda.tipoitem == "INGRESSO")
                    & (Evento.dtinicioevento.isnot(None))
                    & _filtro_ingresso_vigente(agora)
                ),
            )
        )
        .add_columns(
            Evento.evento_id,
            Evento.nmtituloevento,
            Evento.dtinicioevento,
            Evento.nmlocalevento,
            Evento.dsendlocevento,
            Cidade.nmcidade.label("nmcidadeloja"),
            Estado.sgestado.label("sgestadoloja"),
            EventoLoteGlobal.nmlote.label("nmlote"),
            EventoLoteGlobal.nrlote.label("nrlote"),
        )
    )

    # 🔹 filtro opcional por loja
    if loja_id != 0:
        query = query.filter(Venda.loja_id == loja_id)

    itens = query.order_by(ItVenda.dtexpiraitvenda.asc()).all()
    ids_ingressos = [row.itvenda_id for row in itens if row.idtipoproduto == "I" and row.itvenda_id is not None]
    historicos_por_item = {}
    if ids_ingressos:
        historicos = (
            db.query(ItVendaParticipanteHistorico)
            .filter(ItVendaParticipanteHistorico.itvenda_id.in_(ids_ingressos))
            .order_by(ItVendaParticipanteHistorico.dttransferencia.asc(), ItVendaParticipanteHistorico.historico_id.asc())
            .all()
        )
        for historico in historicos:
            historicos_por_item.setdefault(historico.itvenda_id, []).append({
                "nmparticipanteanterior": historico.nmparticipanteanterior,
                "nmparticipantenovo": historico.nmparticipantenovo,
                "dttransferencia": formatar_data_br(historico.dttransferencia) if historico.dttransferencia else None,
            })


    return [
        {
            "itvenda_id": row.itvenda_id,
            "venda_id": row.venda_id,
            "produto_id": row.produto_id,
            "qrtokenitvenda": row.qrtokenitvenda or "",
            "qrcodeentrega": row.qrcodeentrega or "",
            "situacaoentrega": row.situacaoentrega,
            "dtpedidoentrega": iso_utc_de_horario_brasil(row.dtpedidoentrega),
            "dtaceiteentrega": iso_utc_de_horario_brasil(row.dtaceiteentrega),
            "dtdespachoentrega": iso_utc_de_horario_brasil(row.dtdespachoentrega),
            "dtrecebimentoentrega": iso_utc_de_horario_brasil(row.dtrecebimentoentrega),
            "tipo_operacao": "DELIVERY" if row.situacaoentrega else "RETIRADA",
            "situacaovenda": row.situacaovenda,
            "nmproduto": row.nmproduto,
            "dsproduto": row.dsproduto,
            "urlfotoproduto": row.urlfotoproduto,
            "idtipoproduto": row.idtipoproduto,
            "qtitvenda": row.qtitvenda,
            "vrunititvenda": float(row.vrunititvenda or 0.0),
            "vrtaxaitvenda": float(row.vrtaxaitvenda) if row.vrtaxaitvenda is not None else None,
            "dsobsitvenda": row.dsobsitvenda,
            "dtexpiraitvenda": row.dtexpiraitvenda,
            "dtexpiraevento": row.dtexpiraevento,
            "dtexpiraevento_restante_segundos": max(0, (row.dtexpiraevento - _agora_brasil()).total_seconds()) if row.dtexpiraevento else None,
            "dtexpiraitvenda_fmt": (
                row.dtexpiraevento.strftime("%d/%m/%Y às %H:%M")
                if row.dtexpiraevento and (not row.dtexpiraitvenda or row.dtexpiraitvenda >= row.dtexpiraevento.date())
                else row.dtexpiraitvenda.strftime("%d/%m/%Y") if row.dtexpiraitvenda else None
            ),
            "consumo_inicio": row.consumo_inicio.isoformat(timespec="minutes") if row.consumo_inicio else None,
            "consumo_fim": row.consumo_fim.isoformat(timespec="minutes") if row.consumo_fim else None,
            "consumo_dias": [int(d) for d in row.consumo_dias.split(',')] if row.consumo_dias else None,
            "dtcriacao": iso_utc(row.dtcriacao),
            "dtcriacao_fmt": formatar_data_br(row.dtcriacao) if row.dtcriacao else None,
            "evento_id": row.evento_id,
            "nmevento": row.nmtituloevento,
            "dtinicioevento": row.dtinicioevento,
            "dtinicioevento_fmt": row.dtinicioevento.strftime("%d/%m/%Y %H:%M") if row.dtinicioevento else None,
            "nmlocalevento": row.nmlocalevento or row.nmloja,
            "dsendlocevento": row.dsendlocevento or _formatar_endereco_estabelecimento(
                row.endloja,
                row.nrendeloja,
                row.complementoloja,
                row.dsbairroloja,
            ),
            "endereco_evento_completo": row.dsendlocevento or _formatar_endereco_completo_estabelecimento(
                row.endloja,
                row.nrendeloja,
                row.complementoloja,
                row.dsbairroloja,
                row.nmcidadeloja,
                row.sgestadoloja,
            ),
            "nmlote": row.nmlote,
            "nrlote": row.nrlote,
            "loja_id": row.loja_id,
            "nmloja" : row.nmloja,
            "urllogoloja": row.urllogoloja,
            "dsinstaloja": row.dsinstaloja,
            "endereco_estabelecimento": _formatar_endereco_estabelecimento(
                row.endloja,
                row.nrendeloja,
                row.complementoloja,
                row.dsbairroloja,
            ),
            "nmcliente" : row.nmcliente,
            "historico_participantes": historicos_por_item.get(row.itvenda_id, []),
            "nmparticipante": row.nmparticipante,
            "cpfparticipante": row.cpfparticipante,
            "tipopreco": row.tipoprecoingresso,
            "nmpreco": row.nmprecoingresso,
            "nmsetor": row.nmsetoringresso,
            "horariolimiteentradacortesia": (
                (row.dtinicioevento + timedelta(minutes=int(row.nrminutosaposinicio))).strftime("%H:%M")
                if row.tipoprecoingresso == "CORTESIA" and row.dtinicioevento and row.nrminutosaposinicio
                else None
            ),
            "travarentradaaposlimite": bool(row.travarentradaaposlimite),
            "tipobeneficio": row.tipobeneficio,
            "tipo_ingresso": _descricao_tipo_ingresso(
                row.nmsetoringresso,
                row.nmprecoingresso,
                row.tipoprecoingresso,
                row.nmbeneficiosnapshot,
            ) if row.idtipoproduto == "I" else None,
        }
        for row in itens
    ]


@router.post("/itvenda/{itvenda_id}/cancelar-ingresso")
async def cancelar_ingresso(
    itvenda_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    if payload.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso exclusivo do cliente.")

    raise HTTPException(
        status_code=410,
        detail=(
            "O cancelamento agora é feito por transação completa. "
            "Acesse Perfil > Cancelar transação e informe o número da venda."
        ),
    )

    resultado = (
        db.query(ItVenda, Venda, EventoLote, Evento, PagVenda)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .join(Evento, Evento.evento_id == EventoLote.evento_id)
        .join(PagVenda, PagVenda.venda_id == Venda.venda_id)
        .filter(ItVenda.itvenda_id == itvenda_id)
        .with_for_update()
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail="Ingresso não encontrado.")

    item, venda, lote, evento, pagamento = resultado
    if str(venda.cliente_id) != str(payload.get("sub")):
        raise HTTPException(status_code=403, detail="Este ingresso pertence a outro cliente.")
    if (item.tipoitem or "").upper() != "INGRESSO":
        raise HTTPException(status_code=400, detail="O item informado não é um ingresso.")
    if item.sititvenda == "CANCELADO":
        return {"ok": True, "cancelado": True, "itvenda_id": item.itvenda_id}
    if pagamento.sitpagvenda != "PAGO":
        raise HTTPException(status_code=409, detail="O pagamento da venda não está confirmado.")
    if item.sititvenda == "CANCELAMENTO_SOLICITADO":
        raise HTTPException(status_code=409, detail="Cancelamento já está sendo processado.")
    if (item.identregaitvenda or "NAO").upper() == "SIM":
        raise HTTPException(status_code=409, detail="Ingresso já utilizado não pode ser cancelado.")

    politica = _politica_vigente(db, "INGRESSO")
    dias_cancelamento = int(getattr(politica, "qtd_dias_cancelamento", None) or 7)
    horas_cancelamento = int(getattr(politica, "qtd_horas_antecedencia_cancelamento", None) or 48)
    if not _cancelamento_ingresso_permitido(
        venda.dtcriacao,
        evento.dtinicioevento,
        dias_cancelamento,
        horas_cancelamento,
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "Cancelamento não permitido. O ingresso só pode ser cancelado "
                f"em até {dias_cancelamento} dias após a compra e com no mínimo {horas_cancelamento} horas de "
                "antecedência do início do evento."
            ),
        )
    valor_reembolso = round(
        float(item.vrunititvenda or 0) * int(item.qtitvenda or 1)
        + float(item.vrtaxaitvenda or 0),
        2,
    )
    estorno = {}
    if _exige_estorno_asaas(valor_reembolso):
        payment_id = str(pagamento.idtransacaopagvenda or "").strip()
        if not payment_id:
            raise HTTPException(status_code=503, detail="Pagamento Asaas indisponível para estorno.")

        # As vendas com split são cobradas pela subconta do estabelecimento.
        # O estorno precisa ser solicitado com a chave da mesma conta que criou
        # a cobrança; a chave principal do Clubbar não possui acesso ao pagamento.
        api_key_estorno, _ = obter_conta_asaas_da_loja(db, venda.loja_id)
        item.sititvenda = "CANCELAMENTO_SOLICITADO"
        db.commit()
        try:
            estorno = await estornar_pagamento_asaas(
                payment_id=payment_id,
                valor=valor_reembolso,
                descricao=f"Cancelamento ingresso Clubbar item {item.itvenda_id}",
                api_key=api_key_estorno,
            )
        except HTTPException as exc:
            db.rollback()
            if exc.status_code < 500:
                item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).first()
                if item and item.sititvenda == "CANCELAMENTO_SOLICITADO":
                    item.sititvenda = "ATIVO"
                    db.commit()
            mensagem_amigavel = _mensagem_amigavel_estorno_parcial(exc)
            if mensagem_amigavel:
                raise HTTPException(status_code=409, detail=mensagem_amigavel) from exc
            raise
        except Exception as exc:
            db.rollback()
            raise HTTPException(
                status_code=502,
                detail=(
                    "O Asaas ainda não confirmou o cancelamento. A solicitação foi "
                    "mantida em processamento para evitar reembolso duplicado."
                ),
            ) from exc

    item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).first()
    lote = db.query(EventoLote).filter(EventoLote.lote_id == item.lote_id).first()
    item.sititvenda = "CANCELADO"
    item.dtcancelamento = datetime.now()
    item.vrreembolso = valor_reembolso
    item.idreembolso = str(estorno.get("id") or "") or None
    if lote and lote.qtvendidalote:
        lote.qtvendidalote = max(
            0,
            lote.qtvendidalote - int(item.qtitvenda or 1),
        )
    itens_ativos = (
        db.query(func.count(ItVenda.itvenda_id))
        .filter(
            ItVenda.venda_id == venda.venda_id,
            ItVenda.sititvenda != "CANCELADO",
        )
        .scalar()
        or 0
    )
    if itens_ativos == 0:
        venda.sitvenda = "CANCELADA"
        pagamento.sitpagvenda = "CANCELADO"
    db.commit()
    cortesia = not _exige_estorno_asaas(valor_reembolso)
    return {
        "ok": True,
        "cancelado": True,
        "itvenda_id": item.itvenda_id,
        "valor_reembolso": valor_reembolso,
        "cortesia": cortesia,
        "mensagem": (
            "Ingresso de cortesia cancelado."
            if cortesia
            else "Ingresso cancelado. O reembolso deste item foi solicitado com sucesso."
        ),
    }


@router.get("/itvenda/{itvenda_id}/cancelamento-produto")
def consultar_cancelamento_produto(
    itvenda_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Calcula a divisão para confirmação, sem iniciar o estorno."""
    if payload.get('role') != 'cliente':
        raise HTTPException(403, 'Acesso exclusivo do cliente.')
    resultado = (db.query(ItVenda, Venda, PagVenda)
                 .join(Venda, Venda.venda_id == ItVenda.venda_id)
                 .join(PagVenda, PagVenda.venda_id == Venda.venda_id)
                 .filter(ItVenda.itvenda_id == itvenda_id)
                 .order_by(PagVenda.pagvenda_id.desc()).first())
    if not resultado:
        raise HTTPException(404, 'Produto não encontrado.')
    item, venda, pagamento = resultado
    if str(venda.cliente_id) != str(payload.get('sub')):
        raise HTTPException(403, 'Este produto pertence a outro cliente.')
    if (getattr(pagamento, 'dsmetodopag', None) or '').upper() == 'CORTESIA':
        raise HTTPException(409, 'Cortesias resgatadas não podem ser canceladas.')
    if getattr(item, 'grupo_compre_ganhe', None):
        raise HTTPException(409, 'Esta promoção não pode ser cancelada automaticamente. Procure o suporte.')
    if (item.tipoitem or '').upper() != 'PRODUTO':
        raise HTTPException(400, 'O item informado não é um produto.')
    if item.sititvenda == 'CANCELAMENTO_SOLICITADO':
        operacao = db.query(ReembolsoProduto).filter(
            ReembolsoProduto.itvenda_id == itvenda_id,
            ReembolsoProduto.situacao == 'SOLICITADO',
        ).first()
        if not operacao:
            raise HTTPException(409, 'Cancelamento precisa de análise pelo suporte.')
        return {'valor_gateway': float(operacao.valor_gateway),
                'valor_cashback_usado': float(operacao.valor_cashback_usado),
                'valor_cashback_gerado': float(operacao.valor_cashback_gerado),
                'processando': True}
    if item.sititvenda != 'ATIVO' or venda.sitvenda != 'PAGA' or pagamento.sitpagvenda != 'PAGO':
        raise HTTPException(409, 'Este produto não está disponível para cancelamento.')
    if (item.identregaitvenda or 'NAO').upper() == 'SIM' or (item.idcontrolebar or 'PENDENTE').upper() in {'EM_PRODUCAO', 'ENTREGUE'}:
        raise HTTPException(409, 'Produto já utilizado ou em preparação não pode ser cancelado.')
    if str(pagamento.provedor or '').upper() != 'MERCADO_PAGO':
        raise HTTPException(409, 'O cancelamento individual está disponível para pagamentos pelo Mercado Pago.')
    politica = _politica_vigente(db, 'PRODUTO')
    dias = int(getattr(politica, 'qtd_dias_cancelamento', None) or 7)
    if not _cancelamento_produto_permitido(venda.dtcriacao, dias):
        raise HTTPException(409, f'O prazo de {dias} dias para cancelamento expirou.')
    checkout = (db.query(CheckoutMercadoPago)
                .filter(CheckoutMercadoPago.venda_id == venda.venda_id,
                        CheckoutMercadoPago.payment_id == str(pagamento.idtransacaopagvenda))
                .first())
    if not checkout:
        raise HTTPException(409, 'Dados originais do pagamento não encontrados. Procure o suporte.')
    itens = db.query(ItVenda).filter(ItVenda.venda_id == venda.venda_id).all()
    if any((linha.tipoitem or '').upper() != 'PRODUTO' for linha in itens):
        raise HTTPException(409, 'Esta compra precisa de análise pelo suporte.')
    if any(getattr(linha, 'sititvenda', None) == 'CANCELAMENTO_SOLICITADO' for linha in itens):
        raise HTTPException(409, 'Aguarde a conclusão do cancelamento em andamento.')
    valores = [(int(linha.itvenda_id), Decimal(str(linha.vrunititvenda or 0)) * int(linha.qtitvenda or 1)) for linha in itens]
    credito = (db.query(CashbackMovimento)
               .filter(CashbackMovimento.venda_origem_id == venda.venda_id,
                       CashbackMovimento.tipomovimento == 'CREDITO').first())
    try:
        rateio = calcular_reembolsos_por_item(
            valores, cashback_usado=Decimal(str(checkout.vrcashbackusado or 0)),
            valor_pago=Decimal(str(pagamento.vrpagvenda or 0)),
        )
        gerado = ratear_cashback_por_item(valores, Decimal(str(credito.vrcashback if credito else 0)))
        if credito:
            saldo = (db.query(CashbackSaldo)
                     .filter(CashbackSaldo.cliente_id == venda.cliente_id,
                             CashbackSaldo.loja_id == venda.loja_id).first())
            pendente = Decimal('0')
            if credito.sitcashback == 'PENDENTE':
                comprometido = db.query(func.coalesce(func.sum(CashbackMovimento.vrcashback), 0)).filter(
                    CashbackMovimento.cashback_movimento_origem_id == credito.cashback_movimento_id,
                    CashbackMovimento.tipomovimento == 'DEBITO',
                    CashbackMovimento.sitcashback.in_(['PENDENTE', 'UTILIZADO']),
                ).scalar() or 0
                pendente = min(
                    max(Decimal('0'), Decimal(str(credito.vrcashback or 0)) - Decimal(str(comprometido))),
                    Decimal(str(saldo.vrpendente if saldo else 0)),
                )
            validar_saldo_para_reverter_cashback_gerado(
                valor_a_reverter=gerado[itvenda_id],
                saldo_disponivel=Decimal(str(saldo.vrdisponivel if saldo else 0)),
                credito_ainda_pendente=pendente,
            )
    except ValueError as erro:
        detalhe = (str(erro)
                   if 'insuficiente' in str(erro) else 'Valores da compra precisam de análise pelo suporte.')
        raise HTTPException(409, detalhe) from erro
    valor_gateway, valor_usado = rateio[itvenda_id]
    return {'valor_gateway': float(valor_gateway), 'valor_cashback_usado': float(valor_usado),
            'valor_cashback_gerado': float(gerado[itvenda_id])}


@router.post("/itvenda/{itvenda_id}/cancelar-produto")
async def cancelar_produto(
    itvenda_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Estorna uma unidade mantendo reserva e chave idempotente até confirmação."""
    if payload.get('role') != 'cliente':
        raise HTTPException(403, 'Acesso exclusivo do cliente.')
    resultado = (db.query(ItVenda, Venda, PagVenda)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(PagVenda, PagVenda.venda_id == Venda.venda_id)
        .filter(ItVenda.itvenda_id == itvenda_id)
        .order_by(PagVenda.pagvenda_id.desc()).first())
    if not resultado:
        raise HTTPException(404, 'Produto não encontrado.')
    item, venda, pagamento = resultado
    if str(venda.cliente_id) != str(payload.get('sub')):
        raise HTTPException(403, 'Este produto pertence a outro cliente.')
    if getattr(item, 'grupo_compre_ganhe', None):
        raise HTTPException(409, 'Esta promoção não pode ser cancelada automaticamente. Procure o suporte.')
    if (getattr(pagamento, 'dsmetodopag', None) or '').upper() == 'CORTESIA':
        raise HTTPException(409, 'Cortesias resgatadas não podem ser canceladas.')
    if (pagamento.provedor or '').upper() != 'MERCADO_PAGO':
        raise HTTPException(409, 'Este pagamento não é do Mercado Pago.')
    payment_id = str(pagamento.idtransacaopagvenda or '').strip()
    if not payment_id:
        raise HTTPException(409, 'Pagamento indisponível para reembolso.')
    loja_id, venda_id, cliente_id = venda.loja_id, venda.venda_id, venda.cliente_id
    organizacao_id = venda.organizacao_id
    conta_id = _conta_original_mercado_pago(db, venda, pagamento, payment_id)
    # Renovar o token pode executar commit; os bloqueios devem ser adquiridos depois.
    token, _ = await obter_token_loja(db, loja_id, conta_id)
    venda = db.query(Venda).filter(Venda.venda_id == venda_id).with_for_update().first()
    item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).with_for_update().first()
    operacao = db.query(ReembolsoProduto).filter(ReembolsoProduto.itvenda_id == itvenda_id).with_for_update().first()
    if item.sititvenda == 'CANCELADO':
        return {'ok': True, 'cancelado': True, 'mensagem': 'Produto já cancelado.'}
    if operacao and operacao.situacao == 'SOLICITADO':
        if item.sititvenda != 'CANCELAMENTO_SOLICITADO' or operacao.pagamento_id != payment_id:
            raise HTTPException(409, 'Cancelamento precisa de análise pelo suporte.')
    else:
        resumo = consultar_cancelamento_produto(itvenda_id, payload, db)
        if operacao and operacao.situacao not in {'RECUSADO'}:
            raise HTTPException(409, 'Cancelamento precisa de análise pelo suporte.')
        if not operacao:
            operacao = ReembolsoProduto(itvenda_id=itvenda_id, venda_id=venda_id,
                pagamento_id=payment_id, valor_gateway=resumo['valor_gateway'],
                valor_cashback_usado=resumo['valor_cashback_usado'],
                valor_cashback_gerado=resumo['valor_cashback_gerado'], situacao='SOLICITADO')
            db.add(operacao)
        else:
            operacao.situacao = 'SOLICITADO'
            operacao.tentativa = int(operacao.tentativa or 1) + 1
            operacao.id_reembolso_gateway = None
            operacao.dtcriacao = _agora_brasil()
            operacao.valor_gateway = resumo['valor_gateway']
            operacao.valor_cashback_usado = resumo['valor_cashback_usado']
            operacao.valor_cashback_gerado = resumo['valor_cashback_gerado']
        try:
            reservar_reversao_cashback_produto(db, cliente_id=cliente_id,
                organizacao_id=organizacao_id, loja_id=loja_id, venda_id=venda_id,
                itvenda_id=itvenda_id, valor=operacao.valor_cashback_gerado)
        except ValueError as erro:
            db.rollback()
            raise HTTPException(409, str(erro)) from erro
        item.sititvenda = 'CANCELAMENTO_SOLICITADO'
        db.commit()
    valor_gateway = Decimal(str(operacao.valor_gateway))
    refund_id = operacao.id_reembolso_gateway
    tentativa = int(operacao.tentativa or 1)
    if valor_gateway > 0 and not refund_id and operacao.dtcriacao and _agora_brasil() - operacao.dtcriacao > timedelta(hours=12):
        raise HTTPException(409, 'Cancelamento pendente de conciliação. Procure o suporte antes de tentar novamente.')
    try:
        if valor_gateway <= 0:
            estorno = {}
        elif refund_id:
            estorno = await consultar_reembolso_mercado_pago(access_token=token, payment_id=payment_id, refund_id=refund_id)
        else:
            estorno = await estornar_pagamento_mercado_pago(access_token=token,
                payment_id=payment_id, venda_id=venda_id, valor=valor_gateway,
                itvenda_id=itvenda_id, tentativa=tentativa)
    except HTTPException as erro:
        db.rollback()
        if isinstance(erro, ReembolsoRecusadoDefinitivo):
            venda = db.query(Venda).filter(Venda.venda_id == venda_id).with_for_update().first()
            item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).with_for_update().first()
            operacao = db.query(ReembolsoProduto).filter(ReembolsoProduto.itvenda_id == itvenda_id).with_for_update().first()
            if operacao and operacao.situacao == 'SOLICITADO':
                concluir_reversao_cashback_produto(db, cliente_id=cliente_id, organizacao_id=organizacao_id,
                    loja_id=loja_id, itvenda_id=itvenda_id, confirmada=False)
                operacao.situacao = 'RECUSADO'
                item.sititvenda = 'ATIVO'
                db.commit()
        raise
    if valor_gateway > 0:
        refund_id = str(estorno.get('id') or '')
        if not refund_id or not reembolso_individual_confirmado(
            {**estorno, 'status': 'approved'}, identificador=refund_id,
            pagamento_id=payment_id, valor=valor_gateway,
        ):
            raise HTTPException(503, 'Reembolso não confirmado. Procure o suporte.')
        operacao = db.query(ReembolsoProduto).filter(ReembolsoProduto.itvenda_id == itvenda_id).with_for_update().first()
        if operacao.id_reembolso_gateway and operacao.id_reembolso_gateway != refund_id:
            raise HTTPException(409, 'Reembolso divergente. Procure o suporte.')
        operacao.id_reembolso_gateway = refund_id
        db.commit()
        if str(estorno.get('status') or '').lower() != 'approved':
            return {'ok': True, 'cancelado': False, 'processando': True,
                    'mensagem': 'Cancelamento em processamento. Verifique novamente mais tarde.'}
    venda = db.query(Venda).filter(Venda.venda_id == venda_id).with_for_update().first()
    item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).with_for_update().first()
    operacao = db.query(ReembolsoProduto).filter(ReembolsoProduto.itvenda_id == itvenda_id).with_for_update().first()
    if operacao.situacao == 'CONCLUIDO':
        return {'ok': True, 'cancelado': True, 'mensagem': 'Produto já cancelado.'}
    if operacao.situacao != 'SOLICITADO' or item.sititvenda != 'CANCELAMENTO_SOLICITADO':
        raise HTTPException(409, 'Reembolso confirmado; procure o suporte para concluir o cancelamento.')
    concluir_reversao_cashback_produto(db, cliente_id=cliente_id, organizacao_id=organizacao_id,
        loja_id=loja_id, itvenda_id=itvenda_id, confirmada=True)
    devolver_cashback_usado_produto(db, cliente_id=cliente_id, organizacao_id=organizacao_id,
        loja_id=loja_id, venda_id=venda_id, itvenda_id=itvenda_id, valor=operacao.valor_cashback_usado)
    operacao.situacao = 'CONCLUIDO'
    operacao.id_reembolso_gateway = str(estorno.get('id') or '') or None
    operacao.dtconclusao = _agora_brasil()
    item.sititvenda = 'CANCELADO'
    item.dtcancelamento = operacao.dtconclusao
    item.vrreembolso = operacao.valor_gateway
    item.idreembolso = operacao.id_reembolso_gateway
    db.flush()
    ativos = db.query(func.count(ItVenda.itvenda_id)).filter(ItVenda.venda_id == venda_id,
        ItVenda.sititvenda != 'CANCELADO').scalar() or 0
    if not ativos:
        venda.sitvenda = 'CANCELADA'
        pagamento = db.query(PagVenda).filter(PagVenda.venda_id == venda_id).order_by(PagVenda.pagvenda_id.desc()).first()
        pagamento.sitpagvenda = 'CANCELADO'
    db.commit()
    return {'ok': True, 'cancelado': True, 'valor_reembolso': float(operacao.valor_gateway),
        'valor_cashback': float(operacao.valor_cashback_usado),
        'mensagem': 'Produto cancelado e reembolso confirmado.'}


@router.get("/vendas/{venda_id}/cancelamento")
def consultar_cancelamento_transacao(
    venda_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Mostra ao cliente os itens que serão cancelados antes da confirmação."""
    if payload.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso exclusivo do cliente.")

    venda = db.query(Venda).filter(Venda.venda_id == venda_id).first()
    if not venda:
        raise HTTPException(status_code=404, detail="Transação não encontrada.")
    if str(venda.cliente_id) != str(payload.get("sub")):
        raise HTTPException(status_code=403, detail="Esta transação pertence a outro cliente.")
    if venda.sitvenda != "PAGA":
        raise HTTPException(status_code=409, detail="Esta transação não está disponível para cancelamento.")
    pagamento = (
        db.query(PagVenda)
        .filter(PagVenda.venda_id == venda_id, PagVenda.sitpagvenda == "PAGO")
        .order_by(PagVenda.pagvenda_id.desc())
        .first()
    )
    if not pagamento:
        raise HTTPException(status_code=409, detail="O pagamento desta transação não está confirmado.")

    if (getattr(pagamento, 'dsmetodopag', None) or '').upper() == 'CORTESIA':
        raise HTTPException(status_code=409, detail='Cortesias resgatadas não podem ser canceladas.')

    itens = (
        db.query(ItVenda, Produto, Evento)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
        .filter(ItVenda.venda_id == venda_id, ItVenda.sititvenda == "ATIVO")
        .order_by(ItVenda.itvenda_id)
        .all()
    )
    if not itens:
        raise HTTPException(status_code=409, detail="Esta transação não possui itens ativos para cancelar.")

    if any(getattr(item, 'grupo_compre_ganhe', None) for item, _, _ in itens):
        raise HTTPException(409, 'Esta compra contém promoção que não pode ser cancelada automaticamente. Procure o suporte.')
    precos_ingressos = [item.lotepreco_id for item, _, _ in itens if getattr(item, 'lotepreco_id', None)]
    if precos_ingressos and db.query(EventoLotePreco.lotepreco_id).filter(
        EventoLotePreco.lotepreco_id.in_(precos_ingressos),
        func.upper(EventoLotePreco.tipopreco) == 'CORTESIA',
    ).first():
        raise HTTPException(status_code=409, detail='Esta transação contém cortesia que não pode ser cancelada.')
    possui_utilizado = any((item.identregaitvenda or "NAO").upper() == "SIM" for item, _, _ in itens)
    return {
        "venda_id": venda.venda_id,
        "pode_cancelar": not possui_utilizado,
        "motivo_indisponibilidade": "Esta compra possui item já utilizado ou entregue e não pode ser cancelada." if possui_utilizado else None,
        "itens": [
            {
                "itvenda_id": item.itvenda_id,
                "tipo": item.tipoitem,
                "nome": produto.nmproduto if produto else (evento.nmtituloevento if evento else "Item Clubbar"),
                "quantidade": int(item.qtitvenda or 1),
                "utilizado": (item.identregaitvenda or "NAO").upper() == "SIM",
                "valor": round(float(item.vrunititvenda or 0) * int(item.qtitvenda or 1) + (float(item.vrtaxaitvenda or 0) if (item.tipoitem or "").upper() == "INGRESSO" else 0), 2),
            }
            for item, produto, evento in itens
        ],
        "valor_total": round(float(pagamento.vrpagvenda or venda.totalvenda or 0), 2),
    }


@router.post("/vendas/{venda_id}/cancelar")
async def cancelar_transacao(
    venda_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Cancela uma venda inteira e solicita um único estorno do seu total."""
    if payload.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso exclusivo do cliente.")

    resultado = (
        db.query(Venda, PagVenda)
        .join(PagVenda, PagVenda.venda_id == Venda.venda_id)
        .filter(Venda.venda_id == venda_id)
        .with_for_update()
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail="Transação não encontrada.")

    venda, pagamento = resultado
    if str(venda.cliente_id) != str(payload.get("sub")):
        raise HTTPException(status_code=403, detail="Esta transação pertence a outro cliente.")
    if venda.sitvenda == "CANCELADA":
        return {"ok": True, "cancelada": True, "venda_id": venda.venda_id}
    if pagamento.sitpagvenda != "PAGO":
        raise HTTPException(status_code=409, detail="O pagamento desta transação não está confirmado.")
    if (getattr(pagamento, 'dsmetodopag', None) or '').upper() == 'CORTESIA':
        raise HTTPException(status_code=409, detail='Cortesias resgatadas não podem ser canceladas.')

    itens = (
        db.query(ItVenda)
        .filter(ItVenda.venda_id == venda_id)
        .with_for_update()
        .all()
    )
    itens_ativos = [item for item in itens if item.sititvenda == "ATIVO"]
    if not itens_ativos:
        raise HTTPException(status_code=409, detail="Esta transação não possui itens ativos para cancelar.")
    if any(getattr(item, 'grupo_compre_ganhe', None) for item in itens_ativos):
        raise HTTPException(409, 'Esta compra contém promoção que não pode ser cancelada automaticamente. Procure o suporte.')
    precos_ingressos = [item.lotepreco_id for item in itens_ativos if getattr(item, 'lotepreco_id', None)]
    if precos_ingressos and db.query(EventoLotePreco.lotepreco_id).filter(
        EventoLotePreco.lotepreco_id.in_(precos_ingressos),
        func.upper(EventoLotePreco.tipopreco) == 'CORTESIA',
    ).first():
        raise HTTPException(status_code=409, detail='Esta transação contém cortesia que não pode ser cancelada.')
    if len(itens_ativos) != len(itens):
        raise HTTPException(
            status_code=409,
            detail="Esta transação já possui cancelamentos. Para manter o controle financeiro, procure o suporte.",
        )
    if any((item.identregaitvenda or "NAO").upper() == "SIM" for item in itens_ativos):
        raise HTTPException(status_code=409, detail="A transação possui item já utilizado ou entregue e não pode ser cancelada.")
    if any((item.idcontrolebar or "PENDENTE").upper() in {"EM_PRODUCAO", "ENTREGUE"} for item in itens_ativos):
        raise HTTPException(status_code=409, detail="A transação possui produto em preparação ou já entregue e não pode ser cancelada.")

    itens_produto = [item for item in itens_ativos if (item.tipoitem or "").upper() == "PRODUTO"]
    if itens_produto:
        politica_produto = _politica_vigente(db, "PRODUTO")
        dias_produto = int(getattr(politica_produto, "qtd_dias_cancelamento", None) or 7)
        if not _cancelamento_produto_permitido(venda.dtcriacao, dias_produto):
            raise HTTPException(
                status_code=409,
                detail=f"Esta transação não pode ser cancelada: a compra foi realizada há mais de {dias_produto} dias.",
            )

    itens_ingresso = [item for item in itens_ativos if (item.tipoitem or "").upper() == "INGRESSO"]
    if itens_ingresso:
        politica_ingresso = _politica_vigente(db, "INGRESSO")
        dias_ingresso = int(getattr(politica_ingresso, "qtd_dias_cancelamento", None) or 7)
        horas_ingresso = int(getattr(politica_ingresso, "qtd_horas_antecedencia_cancelamento", None) or 48)
        eventos_por_item = {
            item.itvenda_id: evento
            for item, evento in (
                db.query(ItVenda, Evento)
                .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
                .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
                .filter(ItVenda.itvenda_id.in_([item.itvenda_id for item in itens_ingresso]))
                .all()
            )
        }
        for item in itens_ingresso:
            evento = eventos_por_item.get(item.itvenda_id)
            if not evento or not evento.dtinicioevento or not _cancelamento_ingresso_permitido(
                venda.dtcriacao,
                evento.dtinicioevento,
                dias_ingresso,
                horas_ingresso,
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "A transação possui ingresso fora do prazo de cancelamento. "
                        f"O prazo é de até {dias_ingresso} dias após a compra e pelo menos {horas_ingresso} horas antes do evento."
                    ),
                )

    valor_reembolso = round(float(pagamento.vrpagvenda or venda.totalvenda or 0), 2)
    estorno = {}
    if _exige_estorno_asaas(valor_reembolso):
        payment_id = str(pagamento.idtransacaopagvenda or "").strip()
        if not payment_id:
            raise HTTPException(status_code=503, detail="Pagamento indisponível para estorno.")
        provedor = str(pagamento.provedor or "ASAAS").upper()
        if provedor == "MERCADO_PAGO":
            conta_id = _conta_original_mercado_pago(db, venda, pagamento, payment_id)
            api_key_estorno, _ = await obter_token_loja(db, venda.loja_id, conta_id)
        elif provedor == "ASAAS":
            api_key_estorno, _ = obter_conta_asaas_da_loja(db, venda.loja_id)
            pagamento_asaas = await consultar_pagamento_asaas(payment_id, api_key_estorno)
            saldo_disponivel = _saldo_disponivel_para_estorno(pagamento_asaas, valor_reembolso)
            if saldo_disponivel + 0.01 < valor_reembolso:
                raise HTTPException(409, "Esta transação possui um estorno anterior e não pode ser cancelada integralmente.")
            taxas = sum(float(item.vrtaxaitvenda or 0) for item in itens_ativos)
            split_refunds = _estornos_do_split_clubbar(pagamento_asaas, taxas)
        else:
            raise HTTPException(409, "Estorno indisponível para o provedor deste pagamento.")
        for item in itens_ativos:
            item.sititvenda = "CANCELAMENTO_SOLICITADO"
        db.commit()
        try:
            if provedor == "MERCADO_PAGO":
                estorno = await estornar_pagamento_mercado_pago(access_token=api_key_estorno, payment_id=payment_id, venda_id=venda_id)
            else:
                estorno = await estornar_pagamento_asaas(
                    payment_id=payment_id,
                    valor=valor_reembolso,
                    descricao=f"Cancelamento transação Clubbar venda {venda_id}",
                    api_key=api_key_estorno,
                    split_refunds=split_refunds,
                )
        except HTTPException as exc:
            db.rollback()
            if exc.status_code < 500:
                db.query(ItVenda).filter(
                    ItVenda.venda_id == venda_id,
                    ItVenda.sititvenda == "CANCELAMENTO_SOLICITADO",
                ).update({ItVenda.sititvenda: "ATIVO"}, synchronize_session=False)
                db.commit()
            raise
        except Exception as exc:
            db.rollback()
            raise HTTPException(
                status_code=502,
                detail="O Asaas ainda não confirmou o cancelamento. Tente novamente mais tarde.",
            ) from exc

    # Em pagamentos com valor, os itens foram bloqueados antes da chamada ao
    # Asaas para impedir um estorno duplicado. Cortesias são quitadas por R$ 0
    # e não usam gateway: seus itens ativos são cancelados diretamente.
    if _exige_estorno_asaas(valor_reembolso):
        itens = db.query(ItVenda).filter(
            ItVenda.venda_id == venda_id,
            ItVenda.sititvenda == "CANCELAMENTO_SOLICITADO",
        ).all()
    else:
        itens = itens_ativos
    saldo_a_distribuir = valor_reembolso
    lotes_cancelados: dict[int, int] = {}
    for indice, item in enumerate(itens):
        valor_item = round(float(item.vrunititvenda or 0) * int(item.qtitvenda or 1) + float(item.vrtaxaitvenda or 0), 2)
        reembolso_item = saldo_a_distribuir if indice == len(itens) - 1 else min(valor_item, saldo_a_distribuir)
        saldo_a_distribuir = round(max(0, saldo_a_distribuir - reembolso_item), 2)
        item.sititvenda = "CANCELADO"
        item.dtcancelamento = _agora_brasil()
        item.vrreembolso = reembolso_item
        item.idreembolso = str(estorno.get("id") or "") or None
        if item.lote_id:
            lotes_cancelados[item.lote_id] = lotes_cancelados.get(item.lote_id, 0) + int(item.qtitvenda or 1)

    for lote_id, quantidade in lotes_cancelados.items():
        lote = db.query(EventoLote).filter(EventoLote.lote_id == lote_id).first()
        if lote and lote.qtvendidalote:
            lote.qtvendidalote = max(0, int(lote.qtvendidalote) - quantidade)

    venda.sitvenda = "CANCELADA"
    pagamento.sitpagvenda = "CANCELADO"
    cancelar_cashback_da_venda(db, venda.venda_id)
    db.commit()
    return {
        "ok": True,
        "cancelada": True,
        "venda_id": venda.venda_id,
        "itens_cancelados": len(itens),
        "valor_reembolso": valor_reembolso,
        "mensagem": (
            "Cortesia cancelada com sucesso. Nenhum reembolso foi necessário."
            if not _exige_estorno_asaas(valor_reembolso)
            else "Transação cancelada. O reembolso total foi solicitado com sucesso."
        ),
    }


@router.post("/{itvenda_id}/entregarproduto")
def entregar_produto(
    itvenda_id: int,
    usuario_id: int,
    db: Session = Depends(get_db),
):

    usuario = (
        db.query(Usuario)
        .filter(Usuario.usuario_id == usuario_id)
        .first()
    )

    if not usuario:
        raise HTTPException(
            status_code=404,
            detail="Usuário não encontrado.",
        )

    item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item não encontrado.")
    _validar_horario_consumo(item)

    quantidade_atualizada = (
        db.query(ItVenda)
        .filter(ItVenda.itvenda_id == itvenda_id)
        .filter(ItVenda.identregaitvenda != "SIM")
        .filter(ItVenda.sititvenda == "ATIVO")
        .update(
            {
                ItVenda.identregaitvenda: "SIM",
                ItVenda.dtentregaitvenda: _agora_brasil(),
                ItVenda.userentregaitvenda: usuario.usuario_id,
                ItVenda.nmuserentregaitvenda: usuario.nmusuario,
            },
            synchronize_session=False,
        )
    )

    db.commit()

    if quantidade_atualizada == 0:
        raise HTTPException(
            status_code=409,
            detail="Este produto já foi utilizado.",
        )

    item = (
        db.query(ItVenda)
        .filter(ItVenda.itvenda_id == itvenda_id)
        .first()
    )

    return {
        "ok": True,
        "msg": "Produto entregue com sucesso.",
        "itvenda_id": item.itvenda_id,
        "dtentregaitvenda": item.dtentregaitvenda.isoformat(),
        "userentregaitvenda": item.userentregaitvenda,
        "nmuserentregaitvenda": item.nmuserentregaitvenda,
    }

@router.get("/{itvenda_id}/status")
def status_entrega(itvenda_id: int, db: Session = Depends(get_db)):
    
    item = db.query(ItVenda).filter(ItVenda.itvenda_id == itvenda_id).first()
    
    if not item:
        print("deu status_code 404, nao achou o item", itvenda_id)
        raise HTTPException(status_code=404, detail="Item não encontrado")

    entregue = (item.identregaitvenda == "SIM")

    return {
        "ok": True,
        "itvenda_id": itvenda_id,
        "entregue": entregue,
        "identregaitvenda": item.identregaitvenda,
        "dtentregaitvenda": item.dtentregaitvenda.isoformat() if item.dtentregaitvenda else None,
        "userentregaitvenda": item.userentregaitvenda,
        "nmuserentregaitvenda": item.nmuserentregaitvenda,
    }

@router.get("/entregues")
def listar_entregues_por_usuario(
    usuario_id: int = Query(...),
    organizacao_id: int = Query(...),
    loja_id: int = Query(...),
    horas: int = Query(24, ge=1, le=168),
    db: Session = Depends(get_db),
):
    """
    Lista itens entregues pelo usuário logado nas últimas X horas (padrão 24h),
    mais recentes primeiro.
    """

    desde = datetime.now() - timedelta(hours=horas)

    itens = (
        db.query(
            ItVenda.itvenda_id.label("itvenda_id"),
            ItVenda.venda_id.label("venda_id"),
            ItVenda.qtitvenda.label("qtitvenda"),
            ItVenda.vrunititvenda.label("vrunititvenda"),
            ItVenda.dsobsitvenda.label("dsobsitvenda"),
            ItVenda.dtentregaitvenda.label("dtentregaitvenda"),
            ItVenda.userentregaitvenda.label("userentregaitvenda"),
            ItVenda.nmuserentregaitvenda.label("nmuserentregaitvenda"),
            ItVenda.produto_id.label("produto_id"),
            func.coalesce(Produto.nmproduto, Evento.nmtituloevento).label("nmproduto"),
        )
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
        .filter(
            Venda.organizacao_id == organizacao_id,
            Venda.loja_id == loja_id,

            # entregue (você usa SIM / ENTREGUE em lugares diferentes — aceito ambos)
            or_(
                ItVenda.identregaitvenda == "SIM",
                ItVenda.identregaitvenda == "ENTREGUE",
            ),

            ItVenda.userentregaitvenda == usuario_id,
            ItVenda.dtentregaitvenda != None,
            ItVenda.dtentregaitvenda >= desde,
        )
        .order_by(ItVenda.dtentregaitvenda.desc())
        .all()
    )

    return [
        {
            "itvenda_id": r.itvenda_id,
            "venda_id": r.venda_id,
            "qtitvenda": int(r.qtitvenda or 0),
            "vrunititvenda": float(r.vrunititvenda or 0.0),
            "dsobsitvenda": r.dsobsitvenda,
            "dtentregaitvenda": r.dtentregaitvenda.isoformat() if r.dtentregaitvenda else None,
            "dtentregaitvenda_fmt": r.dtentregaitvenda.strftime("%d/%m/%Y %H:%M") if r.dtentregaitvenda else None,
            "userentregaitvenda": r.userentregaitvenda,
            "nmuserentregaitvenda": r.nmuserentregaitvenda,
            "produto_id": r.produto_id,
            "nmproduto": r.nmproduto,
        }
        for r in itens
    ]

@router.get("/get_carteira_qt")
def get_qt_itens_naoentregues(
    cliente_id: int = Query(...),
    loja_id: int = Query(0),
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """
    Retorna a quantidade de itens ainda não entregues na carteira do cliente.

    Regras:
    - identregaitvenda = 'NAO'
    - se loja_id = 0, soma todas as lojas
    - se loja_id > 0, filtra pela loja informada
    """
    exigir_cliente_autenticado(usuario, cliente_id)
    try:
        agora = _agora_brasil()
        query = (
            db.query(
                func.coalesce(func.sum(ItVenda.qtitvenda), 0).label("qt_total"),
                func.coalesce(
                    func.sum(ItVenda.qtitvenda * ItVenda.vrunititvenda),
                    0,
                ).label("valor_total"),
            )
            .join(Venda, Venda.venda_id == ItVenda.venda_id)
            .outerjoin(PedidoEntrega, PedidoEntrega.venda_id == Venda.venda_id)
            .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
            .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
            .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
            .filter(
                Venda.cliente_id == cliente_id,
                or_(
                    Venda.sitvenda == "PAGA",
                    PedidoEntrega.situacaopedido.in_([
                        'AGUARDANDO_ACEITE', 'ACEITO', 'EM_ROTA'
                    ]),
                ),
                ItVenda.identregaitvenda == "NAO",
                ItVenda.sititvenda == "ATIVO",
            )
            .filter(
                or_(
                    (
                        (ItVenda.tipoitem == "PRODUTO")
                        & or_(
                            ItVenda.dtexpiraitvenda.is_(None),
                            ItVenda.dtexpiraitvenda >= _hoje_brasil(),
                        )
                        & or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > _agora_brasil())
                    ),
                    (
                        (ItVenda.tipoitem == "INGRESSO")
                        & (Evento.dtinicioevento.isnot(None))
                        & _filtro_ingresso_vigente(agora)
                    ),
                )
            )
        )

        if loja_id != 0:
            query = query.filter(Venda.loja_id == loja_id)

        resultado = query.first()

        qt_total = int(resultado.qt_total or 0)
        valor_total = float(resultado.valor_total or 0)
        valor_total = round(valor_total, 2)
        valor_total_fmt = f"{valor_total:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

        return {
            "ok": True,
            "cliente_id": cliente_id,
            "loja_id": loja_id,
            "qt_total": qt_total,
            "valor_total": round(valor_total, 2),
            "valor_total_fmt": valor_total_fmt,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao buscar quantidade da carteira: {e}")


@router.get("/lojas", response_model=list[LojaRetiradaOut])
def listar_lojas_com_retirada_pendente(
    cliente_id: int,
    db: Session = Depends(get_db),
    usuario: dict = Depends(get_usuario_logado),
):
    """
    Retorna as lojas onde o cliente tem itens pendentes de retirada.
    """
    exigir_cliente_autenticado(usuario, cliente_id)
    agora = _agora_brasil()

    rows = (
        db.query(
            Loja.loja_id.label("loja_id"),
            Loja.nmloja.label("nmloja"),
            Loja.dsbairroloja.label("dsbairroloja"),
            func.count(ItVenda.itvenda_id).label("total_itens"),
        )
        .join(Venda, Venda.loja_id == Loja.loja_id)
        .join(ItVenda, ItVenda.venda_id == Venda.venda_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .outerjoin(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .outerjoin(Evento, Evento.evento_id == EventoLote.evento_id)
        .filter(Venda.cliente_id == cliente_id)
        .filter(Venda.sitvenda == "PAGA")
        .filter(ItVenda.identregaitvenda == "NAO")
        .filter(ItVenda.sititvenda == "ATIVO")
        .filter(
            or_(
                (
                    (ItVenda.tipoitem == "PRODUTO")
                    & or_(
                        ItVenda.dtexpiraitvenda.is_(None),
                        ItVenda.dtexpiraitvenda >= _hoje_brasil(),
                    )
                    & or_(ItVenda.dtexpiraevento.is_(None), ItVenda.dtexpiraevento > _agora_brasil())
                ),
                (
                    (ItVenda.tipoitem == "INGRESSO")
                    & (Evento.dtinicioevento.isnot(None))
                    & _filtro_ingresso_vigente(agora)
                ),
            )
        )
        .group_by(
            Loja.loja_id,
            Loja.nmloja,
            Loja.dsbairroloja,
        )
        .order_by(Loja.nmloja.asc())
        .all()
    )

    return [
        LojaRetiradaOut(
            loja_id=row.loja_id,
            nmloja=row.nmloja,
            dsbairroloja=row.dsbairroloja,
            total_itens=row.total_itens,
        )
        for row in rows
    ]

@router.get("/itvenda/{itvenda_id}/participante/elegibilidade")
def validar_elegibilidade_alteracao_participante_itvenda(
    itvenda_id: int,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Verifica se o cliente pode transferir o ingresso antes de abrir o formulário."""
    if usuario.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso exclusivo do cliente.")

    resultado = (
        db.query(ItVenda, Venda, Evento, EventoLotePreco)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .join(Evento, Evento.evento_id == EventoLote.evento_id)
        .outerjoin(EventoLotePreco, EventoLotePreco.lotepreco_id == ItVenda.lotepreco_id)
        .filter(ItVenda.itvenda_id == itvenda_id)
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail="Ingresso não encontrado.")

    item, venda, evento, preco = resultado
    if str(venda.cliente_id) != str(usuario.get("sub")):
        raise HTTPException(status_code=403, detail="Este ingresso pertence a outro cliente.")
    if (item.tipoitem or "").upper() != "INGRESSO":
        raise HTTPException(status_code=400, detail="O item informado não é um ingresso.")
    if item.sititvenda != "ATIVO" or (item.identregaitvenda or "NAO").upper() == "SIM":
        raise HTTPException(status_code=409, detail="Ingresso utilizado ou indisponível não pode ser transferido.")

    politica = _politica_vigente(db, "INGRESSO")
    horas_transferencia = int(getattr(politica, "qtd_horas_antecedencia_alteracao", None) or 24)
    maximo_transferencias = int(getattr(politica, "qtd_alteracoes_participante", None) or 1)
    if not evento.dtinicioevento or datetime.now() > evento.dtinicioevento - timedelta(hours=horas_transferencia):
        raise HTTPException(
            status_code=409,
            detail=f"A transferência só pode ser realizada até {horas_transferencia} horas antes do início do evento.",
        )

    transferencias_realizadas = db.query(
        func.count(ItVendaParticipanteHistorico.historico_id),
    ).filter(
        ItVendaParticipanteHistorico.itvenda_id == item.itvenda_id,
    ).scalar() or 0
    if transferencias_realizadas >= maximo_transferencias:
        raise HTTPException(
            status_code=409,
            detail=f"Este ingresso já atingiu o limite de {maximo_transferencias} alteração(ões) de participante.",
        )

    tipo_preco = (preco.tipopreco if preco else "") or ""
    return {
        "elegivel": True,
        "itvenda_id": item.itvenda_id,
        "alteracoes_realizadas": transferencias_realizadas,
        "limite_alteracoes": maximo_transferencias,
        "eh_meia_entrada": tipo_preco.upper().startswith("MEIA"),
    }


@router.put("/itvenda/{itvenda_id}/participante")
def alterar_participante_itvenda(
    itvenda_id: int,
    dados: AlterarParticipanteIn,
    usuario: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    if usuario.get("role") != "cliente":
        raise HTTPException(status_code=403, detail="Acesso exclusivo do cliente.")

    nome = dados.nmparticipante.strip()
    cpf = "".join(ch for ch in dados.cpfparticipante if ch.isdigit())

    if not nome:
        raise HTTPException(status_code=400, detail="Nome do participante obrigatório")

    if len(cpf) != 11:
        raise HTTPException(status_code=400, detail="CPF do participante inválido")

    resultado = (
        db.query(ItVenda, Venda, Evento, EventoLotePreco)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .join(Evento, Evento.evento_id == EventoLote.evento_id)
        .outerjoin(EventoLotePreco, EventoLotePreco.lotepreco_id == ItVenda.lotepreco_id)
        .filter(ItVenda.itvenda_id == itvenda_id)
        .with_for_update()
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail="Ingresso não encontrado.")

    item, venda, evento, preco = resultado
    if str(venda.cliente_id) != str(usuario.get("sub")):
        raise HTTPException(status_code=403, detail="Este ingresso pertence a outro cliente.")
    if (item.tipoitem or "").upper() != "INGRESSO":
        raise HTTPException(status_code=400, detail="O item informado não é um ingresso.")
    if item.sititvenda != "ATIVO" or (item.identregaitvenda or "NAO").upper() == "SIM":
        raise HTTPException(status_code=409, detail="Ingresso utilizado ou indisponível não pode ser transferido.")
    politica = _politica_vigente(db, "INGRESSO")
    horas_transferencia = int(getattr(politica, "qtd_horas_antecedencia_alteracao", None) or 24)
    maximo_transferencias = int(getattr(politica, "qtd_alteracoes_participante", None) or 1)
    if not evento.dtinicioevento or datetime.now() > evento.dtinicioevento - timedelta(hours=horas_transferencia):
        raise HTTPException(
            status_code=409,
            detail=f"A transferência só pode ser realizada até {horas_transferencia} horas antes do início do evento.",
        )

    transferencias_realizadas = db.query(func.count(ItVendaParticipanteHistorico.historico_id)).filter(
        ItVendaParticipanteHistorico.itvenda_id == item.itvenda_id
    ).scalar() or 0
    if transferencias_realizadas >= maximo_transferencias:
        raise HTTPException(
            status_code=409,
            detail=f"Este ingresso já atingiu o limite de {maximo_transferencias} alteração(ões) de participante.",
        )

    tipo_preco = (preco.tipopreco if preco else "") or ""
    eh_meia_entrada = tipo_preco.upper().startswith("MEIA")
    if eh_meia_entrada and not dados.confirmar_meia_entrada:
        raise HTTPException(
            status_code=422,
            detail=(
                "Este ingresso é de meia-entrada. A transferência só pode ser feita "
                "para quem também tem direito à meia-entrada e apresentará o comprovante na entrada."
            ),
        )

    if item.nmparticipante == nome and item.cpfparticipante == cpf:
        return {"ok": True, "alterado": False, "itvenda_id": item.itvenda_id}

    if item.vrunititvenda == 0:
        bloquear_evento_para_cortesia(db, evento.evento_id)
        validar_cortesia_unica_por_cpf(
            db,
            evento_id=evento.evento_id,
            cpf=cpf,
            ignorar_itvenda_id=item.itvenda_id,
        )

    db.add(ItVendaParticipanteHistorico(
        itvenda_id=item.itvenda_id,
        cliente_id=venda.cliente_id,
        nmparticipanteanterior=item.nmparticipante,
        cpfparticipanteanterior=item.cpfparticipante,
        nmparticipantenovo=nome,
        cpfparticipantenovo=cpf,
        tipopreco=tipo_preco or None,
        tipobeneficio=item.tipobeneficio,
        confirmoumeiaentrada=eh_meia_entrada and dados.confirmar_meia_entrada,
    ))

    item.nmparticipante = nome
    item.cpfparticipante = cpf

    db.commit()
    db.refresh(item)

    return {
        "ok": True,
        "tipo": "itvenda",
        "alterado": True,
        "itvenda_id": item.itvenda_id,
        "nmparticipante": item.nmparticipante,
        "cpfparticipante": item.cpfparticipante,
    }

def _usuario_barman_waiter(
    usuario_id: int,
    payload: dict,
    db: Session,
) -> Usuario:
    if str(payload.get("sub", "")) != str(usuario_id):
        raise HTTPException(status_code=403, detail="Usuário autenticado inválido.")

    usuario = db.query(Usuario).filter(Usuario.usuario_id == usuario_id).first()
    if not usuario:
        raise HTTPException(status_code=404, detail="Usuário responsável não encontrado.")
    if not usuario.loja_id:
        raise HTTPException(
            status_code=403,
            detail="O usuário não está vinculado a uma loja.",
        )

    _validar_cargo_leitura_qr(usuario.dscargo, "P")
    return usuario


@router.get("/controle-bar/resumo")
def resumo_controle_bar(
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Resume os produtos pendentes e em preparação do painel Barman/Waiter."""
    usuario = _usuario_barman_waiter(usuario_id, payload, db)
    pendente_e_valido = _produto_pendente_e_valido()
    resumo = (
        db.query(
            func.coalesce(
                func.sum(case((and_(*pendente_e_valido), 1), else_=0)),
                0,
            ).label("pendentes"),
            func.coalesce(
                func.sum(
                    case(
                        (ItVenda.idcontrolebar == "EM_PRODUCAO", 1),
                        else_=0,
                    ),
                ),
                0,
            ).label("em_preparacao"),
        )
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(
            Venda.loja_id == usuario.loja_id,
            Venda.tipovenda == "PRODUTO",
            Venda.sitvenda == "PAGA",
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.sititvenda != "CANCELADO",
        )
        .one()
    )
    return {
        "pendentes": int(resumo.pendentes or 0),
        "em_preparacao": int(resumo.em_preparacao or 0),
    }


@router.get("/controle-bar/produtos/{filtro}")
def listar_produtos_controle_bar(
    filtro: str,
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Lista produtos da loja conforme o status exibido no painel do bar."""
    usuario = _usuario_barman_waiter(usuario_id, payload, db)
    filtro_normalizado = filtro.strip().upper()
    filtros_validos = {
        "PENDENTES",
        "VENDIDOS",
        "VALIDADOS",
        "EM_PRODUCAO",
        "ENTREGUE",
    }
    if filtro_normalizado not in filtros_validos:
        raise HTTPException(status_code=400, detail="Filtro de produtos inválido.")

    pagamento_cortesia = db.query(PagVenda.pagvenda_id).filter(
        PagVenda.venda_id == ItVenda.venda_id,
        func.upper(PagVenda.dsmetodopag) == "CORTESIA",
    ).exists()
    consulta = (
        db.query(ItVenda, Produto, Cliente, pagamento_cortesia.label("eh_cortesia"))
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(
            Venda.loja_id == usuario.loja_id,
            Venda.tipovenda == "PRODUTO",
            Venda.sitvenda == "PAGA",
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.sititvenda != "CANCELADO",
        )
    )

    if filtro_normalizado == "PENDENTES":
        consulta = consulta.filter(*_produto_pendente_e_valido())
    elif filtro_normalizado == "VALIDADOS":
        consulta = consulta.filter(ItVenda.identregaitvenda == "SIM")
    elif filtro_normalizado == "EM_PRODUCAO":
        consulta = consulta.filter(ItVenda.idcontrolebar == "EM_PRODUCAO")
    elif filtro_normalizado == "ENTREGUE":
        consulta = consulta.filter(ItVenda.idcontrolebar == "ENTREGUE")

    if filtro_normalizado == "EM_PRODUCAO":
        # Quem entrou primeiro em preparação deve aparecer primeiro para o barman.
        itens = consulta.order_by(
            ItVenda.dtentregaitvenda.asc(),
            ItVenda.itvenda_id.asc(),
        ).all()
    else:
        itens = consulta.order_by(ItVenda.dtcriacao.asc(), ItVenda.itvenda_id.asc()).all()

    return {
        "itens": [
            {
                "itvenda_id": item.itvenda_id,
                "venda_id": item.venda_id,
                "nmproduto": produto.nmproduto if produto else "Produto Clubbar",
                "urlfotoproduto": produto.urlfotoproduto if produto else "",
                "dtcompra": item.dtcriacao,
                "dtvalidade": item.dtexpiraitvenda,
                "dtpreparacao": item.dtentregaitvenda,
                "nrmesa": item.nrmesa or "",
                "dsobsitvenda": item.dsobsitvenda or "",
                "nmcliente": cliente.nmcliente or "Não informado",
                "nome_retirada": item.nmretiradacontrolebar or "",
                "eh_cortesia": bool(eh_cortesia),
                "valor_unitario": float(item.vrunititvenda) if item.vrunititvenda is not None else None,
                "identregaitvenda": item.identregaitvenda or "NAO",
                "idcontrolebar": item.idcontrolebar or "PENDENTE",
                "nmuserentregaitvenda": item.nmuserentregaitvenda or "",
            }
            for item, produto, cliente, eh_cortesia in itens
        ]
    }


@router.get("/controle-bar/em-producao")
def listar_produtos_em_producao(
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Lista produtos em preparação que aguardam a entrega pelo bar."""
    usuario = _usuario_barman_waiter(usuario_id, payload, db)

    itens = (
        db.query(ItVenda, Produto, Cliente)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(
            Venda.loja_id == usuario.loja_id,
            Venda.sitvenda == "PAGA",
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.sititvenda == "ATIVO",
            ItVenda.idcontrolebar == "EM_PRODUCAO",
        )
        .order_by(ItVenda.dtentregaitvenda.asc(), ItVenda.itvenda_id.asc())
        .all()
    )

    return {
        "itens": [
            {
                "itvenda_id": item.itvenda_id,
                "nmproduto": produto.nmproduto if produto else "Produto Clubbar",
                "urlfotoproduto": produto.urlfotoproduto if produto else "",
                "nrmesa": item.nrmesa or "",
                "dsobsitvenda": item.dsobsitvenda or "",
                "nmcliente": cliente.nmcliente or "Não informado",
                "nome_retirada": item.nmretiradacontrolebar or "",
                "idcontrolebar": item.idcontrolebar or "PENDENTE",
                "dtpreparacao": item.dtentregaitvenda,
                "nmuserentregaitvenda": item.nmuserentregaitvenda or "",
            }
            for item, produto, cliente in itens
        ]
    }


@router.patch("/controle-bar/{itvenda_id}/dados")
def atualizar_dados_controle_bar(
    itvenda_id: int,
    dados: DadosControleBarIn,
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    usuario = _usuario_barman_waiter(usuario_id, payload, db)
    resultado = (
        db.query(ItVenda, Venda)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(ItVenda.itvenda_id == itvenda_id, ItVenda.tipoitem == 'PRODUTO',
                ItVenda.sititvenda == 'ATIVO')
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail='Produto não encontrado ou indisponível.')
    item, venda = resultado
    if venda.loja_id != usuario.loja_id:
        raise HTTPException(status_code=403, detail='Este produto pertence a outro estabelecimento.')
    if (item.idcontrolebar or '').upper() != 'EM_PRODUCAO':
        raise HTTPException(status_code=409, detail='O produto não está na etapa preparando/buscando.')
    item.nrmesa = dados.nrmesa.strip() or None
    item.nmretiradacontrolebar = dados.nome.strip() or None
    item.dsobsitvenda = dados.observacao.strip() or None
    db.commit()
    return {'ok': True, 'nrmesa': item.nrmesa or '',
            'nome_retirada': item.nmretiradacontrolebar or '',
            'dsobsitvenda': item.dsobsitvenda or ''}


@router.post("/controle-bar/{itvenda_id}")
def atualizar_controle_bar(
    itvenda_id: int,
    dados: AtualizarControleBarIn,
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    """Move um produto para preparação ou o marca como entregue pelo bar."""
    usuario = _usuario_barman_waiter(usuario_id, payload, db)
    situacao = dados.situacao.strip().upper()
    if situacao not in {"EM_PRODUCAO", "ENTREGUE"}:
        raise HTTPException(status_code=400, detail="Situação de controle do bar inválida.")

    resultado = (
        db.query(ItVenda, Produto, Venda, Cliente)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(Produto, Produto.produto_id == ItVenda.produto_id)
        .join(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .filter(
            ItVenda.itvenda_id == itvenda_id,
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.sititvenda == "ATIVO",
        )
        .first()
    )
    if not resultado:
        raise HTTPException(status_code=404, detail="Produto não encontrado ou indisponível.")

    item, produto, venda, cliente = resultado
    if venda.loja_id != usuario.loja_id:
        raise HTTPException(
            status_code=403,
            detail="Este QR Code pertence a outro bar/casa noturna.",
        )
    if (item.idcontrolebar or "PENDENTE").upper() == "ENTREGUE":
        raise HTTPException(status_code=409, detail="Este produto já foi entregue pelo bar.")

    _validar_horario_consumo(item)

    item.idcontrolebar = situacao
    # A leitura do QR valida o produto e o retira da carteira. A baixa legada
    # continua disponível para seus demais usos, mas é atualizada neste fluxo.
    item.identregaitvenda = "SIM"
    item.dtentregaitvenda = _agora_brasil()
    item.userentregaitvenda = usuario.usuario_id
    item.nmuserentregaitvenda = usuario.nmusuario
    if situacao == "EM_PRODUCAO":
        item.nrmesa = (dados.nrmesa or "").strip() or None
        # A observação do pedido é armazenada no próprio campo já existente.
        item.dsobsitvenda = (dados.observacao or "").strip() or None

    db.commit()
    db.refresh(item)

    return {
        "ok": True,
        "itvenda_id": item.itvenda_id,
        "idcontrolebar": item.idcontrolebar,
        "nrmesa": item.nrmesa or "",
        "dsobsitvenda": item.dsobsitvenda or "",
        "nmproduto": produto.nmproduto if produto else "Produto Clubbar",
        "nmcliente": cliente.nmcliente or "Não informado",
        "msg": (
            "Produto enviado para preparação."
            if situacao == "EM_PRODUCAO"
            else "Produto marcado como entregue."
        ),
    }


@router.get("/buscar-por-token/{token}")
def buscar_item_por_token(
    token: str,
    usuario_id: int,
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    token = token.strip()
    if str(payload.get("sub", "")) != str(usuario_id):
        raise HTTPException(status_code=403, detail="Usuário autenticado inválido.")

    if not token:
        raise HTTPException(
            status_code=400,
            detail="Token não informado.",
        )

    usuario = (
        db.query(Usuario)
        .filter(Usuario.usuario_id == usuario_id)
        .first()
    )

    if not usuario:
        raise HTTPException(
            status_code=404,
            detail="Usuário responsável não encontrado.",
        )

    if not usuario.loja_id:
        raise HTTPException(
            status_code=403,
            detail="O usuário não está vinculado a uma loja.",
        )

    pedido_resultado = _pedido_entrega_por_token(db, token)
    if pedido_resultado:
        pedido, venda_pedido, loja_pedido, cliente_pedido = pedido_resultado
        if (usuario.dscargo or '').upper() not in {'MOTOBOY', 'BARMAN', 'WAITER'}:
            raise HTTPException(status_code=403, detail='Somente o motoboy pode validar uma entrega.')
        if venda_pedido.loja_id != usuario.loja_id:
            raise HTTPException(status_code=403, detail='Este pedido pertence a outro estabelecimento.')
        resumo = _resumo_pedido_entrega(db, pedido, venda_pedido, loja_pedido, cliente_pedido)
        pagamento = (db.query(PagVenda).filter(PagVenda.venda_id == venda_pedido.venda_id)
                     .order_by(PagVenda.pagvenda_id.desc()).first())
        if pagamento and pagamento.sitpagvenda == 'PAGO' and venda_pedido.sitvenda == 'PAGA':
            mensagem_pagamento = 'Pagamento já realizado.'
        elif (pagamento and pagamento.sitpagvenda == 'PENDENTE'
              and pagamento.dsmetodopag == 'PAGAMENTO_ENTREGA' and pagamento.provedor == 'ENTREGA'):
            mensagem_pagamento = 'Pagamento na entrega: confira o recebimento antes de confirmar.'
        else:
            mensagem_pagamento = 'Pagamento ainda não confirmado.'
        return {
            **resumo,
            'itvenda_id': None,
            'produto_id': None,
            'idtipoproduto': 'P',
            'tipo_operacao': 'DELIVERY',
            'mensagem_pagamento': mensagem_pagamento,
            'qrcode_token': pedido.qrcode_token,
            'nmproduto': 'Pedido para entrega',
            'urlfotoproduto': loja_pedido.urllogoloja or '',
            'dsobsitvenda': pedido.observacaoentrega or '',
            'identregaitvenda': 'SIM' if pedido.situacaopedido == 'ENTREGUE' else 'NAO',
            'idcontrolebar': pedido.situacaopedido,
            'disponivel': pedido.situacaopedido == 'EM_ROTA',
        }

    resultado = (
        db.query(
            ItVenda,
            Produto,
            Venda,
            Loja,
            Cliente,
            Evento,
        )
        .outerjoin(
            Produto,
            Produto.produto_id == ItVenda.produto_id,
        )
        .join(
            Venda,
            Venda.venda_id == ItVenda.venda_id,
        )
        .join(
            Loja,
            Loja.loja_id == Venda.loja_id,
        )
        .join(
            Cliente,
            Cliente.cliente_id == Venda.cliente_id,
        )
        .outerjoin(
            EventoLote,
            EventoLote.lote_id == ItVenda.lote_id,
        )
        .outerjoin(
            Evento,
            Evento.evento_id == EventoLote.evento_id,
        )
        .filter(ItVenda.qrtokenitvenda == token)
        .first()
    )

    if not resultado:
        raise HTTPException(
            status_code=404,
            detail="Item não encontrado ou QR Code inválido.",
        )

    item, produto, venda, loja, cliente, evento = resultado

    nome_ingresso, imagem_ingresso = _dados_visuais_ingresso(db, item.lote_id)

    if item.sititvenda != "ATIVO":
        raise HTTPException(status_code=409, detail="Este ingresso foi cancelado.")

    # A identificação do tipo do QR só é mostrada para a própria loja.
    if venda.loja_id != usuario.loja_id:
        raise HTTPException(
            status_code=403,
            detail=(
                "Este QR Code pertence a outro bar/casa noturna. "
                "Retirada não permitida! Feche esta tela, verifique "
                "o estabelecimento correto e tente novamente."
            ),
        )

    entregue = (
        (item.identregaitvenda or "NAO")
        .strip()
        .upper()
        == "SIM"
    )

    lote = preco = setor = None
    if (item.tipoitem or "").upper() == "INGRESSO" and item.lote_id:
        dados_ingresso = (
            db.query(EventoLote, EventoLotePreco, EventoSetor)
            .select_from(EventoLote)
            .outerjoin(
                EventoLotePreco,
                EventoLotePreco.lotepreco_id == item.lotepreco_id,
            )
            .outerjoin(
                EventoSetor,
                EventoSetor.eventosetor_id == EventoLote.eventosetor_id,
            )
            .filter(EventoLote.lote_id == item.lote_id)
            .first()
        )
        if dados_ingresso:
            lote, preco, setor = dados_ingresso

    endereco_estabelecimento = _formatar_endereco_estabelecimento(
        loja.endloja,
        loja.nrendeloja,
        loja.complementoloja,
        loja.dsbairroloja,
    )

    return {
        "itvenda_id": item.itvenda_id,
        "produto_id": item.produto_id,
        "idtipoproduto": "I" if item.tipoitem == "INGRESSO" else "P",
        "loja_id": loja.loja_id,
        "evento_id": evento.evento_id if evento else None,

        "nmproduto": (
            produto.nmproduto
            if produto
            else nome_ingresso
        ),
        "urlfotoproduto": (
            produto.urlfotoproduto
            if produto
            else imagem_ingresso
        ),

        "nmloja": loja.nmloja or "",
        "nmcliente": cliente.nmcliente or "",
        "nmevento": evento.nmtituloevento if evento else nome_ingresso,
        "dtinicioevento": evento.dtinicioevento.isoformat() if evento and evento.dtinicioevento else None,
        "dtinicioevento_fmt": evento.dtinicioevento.strftime("%d/%m/%Y %H:%M") if evento and evento.dtinicioevento else "",
        "nmlocalevento": (evento.nmlocalevento if evento else "") or loja.nmloja or "",
        "dsendlocevento": (evento.dsendlocevento if evento else "") or endereco_estabelecimento,
        "endereco_estabelecimento": endereco_estabelecimento,
        "nmlote": lote.nmlote if lote else "",
        "nrlote": lote.nrlote if lote else None,
        "nmsetor": setor.nmsetor if setor else "",
        "nmpreco": preco.nmpreco if preco else "",
        "tipopreco": preco.tipopreco if preco else "",
        "horariolimiteentradacortesia": (
            _limite_entrada_cortesia(evento, preco).strftime("%H:%M")
            if _limite_entrada_cortesia(evento, preco) else None
        ),
        "travarentradaaposlimite": bool(preco.travarentradaaposlimite) if preco else False,

        "qtitvenda": item.qtitvenda or 1,
        "dsobsitvenda": item.dsobsitvenda or "",
        "nmparticipante": item.nmparticipante or "",
        "cpfparticipante": item.cpfparticipante or "",

        "identregaitvenda": item.identregaitvenda or "NAO",
        "idcontrolebar": item.idcontrolebar or "PENDENTE",
        "nrmesa": item.nrmesa or "",
        "dtentregaitvenda": (
            item.dtentregaitvenda.isoformat()
            if item.dtentregaitvenda
            else None
        ),
        "disponivel": not entregue,
    }

@router.post("/entregar-por-token/{token}")
def entregar_produto_por_token(
    token: str,
    usuario_id: int,
    evento_id: int | None = Query(default=None, gt=0),
    payload: dict = Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    token = token.strip()
    if str(payload.get("sub", "")) != str(usuario_id):
        raise HTTPException(status_code=403, detail="Usuário autenticado inválido.")

    if not token:
        raise HTTPException(
            status_code=400,
            detail="Token não informado.",
        )

    usuario = (
        db.query(Usuario)
        .filter(Usuario.usuario_id == usuario_id)
        .first()
    )

    if not usuario:
        raise HTTPException(
            status_code=404,
            detail="Usuário responsável não encontrado.",
        )

    if not usuario.loja_id:
        raise HTTPException(
            status_code=403,
            detail="O usuário não está vinculado a uma loja.",
        )

    pedido_resultado = _pedido_entrega_por_token(db, token, bloquear=True)
    if pedido_resultado:
        pedido, venda_pedido, loja_pedido, cliente_pedido = pedido_resultado
        if (usuario.dscargo or '').upper() not in {'MOTOBOY', 'BARMAN', 'WAITER'}:
            raise HTTPException(status_code=403, detail='Somente o motoboy pode confirmar a entrega.')
        if venda_pedido.loja_id != usuario.loja_id:
            raise HTTPException(status_code=403, detail='Este pedido pertence a outro estabelecimento.')
        if pedido.situacaopedido != 'EM_ROTA':
            raise HTTPException(
                status_code=409,
                detail='O pedido precisa estar em rota antes da confirmação de entrega.',
            )

        pagamento = (
            db.query(PagVenda)
            .filter(PagVenda.venda_id == venda_pedido.venda_id)
            .order_by(PagVenda.pagvenda_id.desc())
            .with_for_update()
            .first()
        )
        confirmar_pagamento_na_entrega = _validar_pagamento_para_entrega(
            pagamento, venda_pedido
        )

        agora = _agora_brasil()
        itens_pedido = db.query(ItVenda).filter(
            ItVenda.venda_id == venda_pedido.venda_id,
            ItVenda.sititvenda == 'ATIVO',
        ).all()
        for item_pedido in itens_pedido:
            _validar_horario_consumo(item_pedido, agora)
        pedido.situacaopedido = 'ENTREGUE'
        pedido.dtrecebimento = agora
        pedido.usuariorecebimento_id = usuario.usuario_id
        (
            db.query(ItVenda)
            .filter(ItVenda.venda_id == venda_pedido.venda_id)
            .filter(ItVenda.sititvenda == 'ATIVO')
            .update({
                ItVenda.identregaitvenda: 'SIM',
                ItVenda.dtentregaitvenda: agora,
                ItVenda.userentregaitvenda: usuario.usuario_id,
                ItVenda.nmuserentregaitvenda: usuario.nmusuario,
                ItVenda.idcontrolebar: 'ENTREGUE',
            }, synchronize_session=False)
        )
        if confirmar_pagamento_na_entrega:
            pagamento.sitpagvenda = 'PAGO'
            pagamento.dtconftranspagvenda = agora
            pagamento.idtransacaopagvenda = f'ENTREGA-{pedido.pedidoentrega_id}'
            venda_pedido.sitvenda = 'PAGA'
        db.commit()
        return {
            'ok': True,
            'msg': ('Entrega confirmada e pagamento na entrega registrado.'
                    if confirmar_pagamento_na_entrega else 'Entrega confirmada.'),
            **_resumo_pedido_entrega(db, pedido, venda_pedido, loja_pedido, cliente_pedido),
            'tipo_operacao': 'DELIVERY',
        }

    resultado = (
        db.query(
            ItVenda,
            Produto,
            Venda,
            Loja,
            Cliente,
            Evento,
        )
        .outerjoin(
            Produto,
            Produto.produto_id == ItVenda.produto_id,
        )
        .join(
            Venda,
            Venda.venda_id == ItVenda.venda_id,
        )
        .join(
            Loja,
            Loja.loja_id == Venda.loja_id,
        )
        .join(
            Cliente,
            Cliente.cliente_id == Venda.cliente_id,
        )
        .outerjoin(
            EventoLote,
            EventoLote.lote_id == ItVenda.lote_id,
        )
        .outerjoin(
            Evento,
            Evento.evento_id == EventoLote.evento_id,
        )
        .filter(ItVenda.qrtokenitvenda == token)
        .first()
    )

    if not resultado:
        raise HTTPException(
            status_code=404,
            detail="Item não encontrado ou QR Code inválido.",
        )

    item, produto, venda, loja, cliente, evento = resultado

    nome_ingresso, imagem_ingresso = _dados_visuais_ingresso(db, item.lote_id)

    _validar_cargo_leitura_qr(
        usuario.dscargo,
        "I" if item.tipoitem == "INGRESSO" else "P",
    )

    if item.sititvenda != "ATIVO":
        raise HTTPException(status_code=409, detail="Este ingresso foi cancelado.")

    # Segurança obrigatória antes da baixa
    if venda.loja_id != usuario.loja_id:
        raise HTTPException(
            status_code=403,
            detail=(
                "Este QR Code pertence a outro bar/casa noturna. "
                "Retirada não permitida! Feche esta tela, verifique "
                "o estabelecimento correto e tente novamente."
            ),
        )

    _validar_cargo_leitura_qr(
        usuario.dscargo,
        "I" if item.tipoitem == "INGRESSO" else "P",
    )
    _validar_data_do_ingresso(db, evento, item)
    _validar_horario_entrada_cortesia(db, evento, item)
    _validar_horario_consumo(item)
    if evento_id is not None and (evento is None or evento.evento_id != evento_id):
        raise HTTPException(
            status_code=409,
            detail="Este ingresso pertence a outro evento. Selecione o evento correto antes de validar.",
        )

    atualizacoes = {
        ItVenda.identregaitvenda: "SIM",
        ItVenda.dtentregaitvenda: _agora_brasil(),
        ItVenda.userentregaitvenda: usuario.usuario_id,
        ItVenda.nmuserentregaitvenda: usuario.nmusuario,
    }
    if item.tipoitem == "PRODUTO":
        atualizacoes[ItVenda.idcontrolebar] = "ENTREGUE"

    quantidade_atualizada = (
        db.query(ItVenda)
        .filter(ItVenda.itvenda_id == item.itvenda_id)
        .filter(ItVenda.sititvenda == "ATIVO")
        .filter(
            (ItVenda.identregaitvenda.is_(None))
            | (ItVenda.identregaitvenda != "SIM")
        )
        .update(
            atualizacoes,
            synchronize_session=False,
        )
    )

    if quantidade_atualizada == 0:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Este produto já foi utilizado.",
        )

    db.commit()
    db.refresh(item)

    return {
        "ok": True,
        "msg": "Produto entregue com sucesso.",

        "itvenda_id": item.itvenda_id,
        "produto_id": item.produto_id,
        "idtipoproduto": "I" if item.tipoitem == "INGRESSO" else "P",
        "loja_id": loja.loja_id,

        "nmproduto": (
            produto.nmproduto
            if produto
            else nome_ingresso
        ),
        "urlfotoproduto": (
            produto.urlfotoproduto
            if produto
            else imagem_ingresso
        ),
        "nmloja": loja.nmloja or "",
        "nmcliente": cliente.nmcliente or "",
        "dsobsitvenda": item.dsobsitvenda or "",

        "dtentregaitvenda": (
            item.dtentregaitvenda.isoformat()
            if item.dtentregaitvenda
            else None
        ),
        "nmuserentregaitvenda": item.nmuserentregaitvenda or "",
    }
