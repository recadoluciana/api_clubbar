from fastapi import HTTPException
import re
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.evento import Evento
from app.models.eventolote import EventoLote
from app.models.itvenda import ItVenda
from app.models.venda import Venda
from app.models.cliente import Cliente
from app.utils.documento import validar_cpf_responsavel


def validar_titular_cortesia(db: Session, *, cliente_id: int, nome: str, cpf: str) -> None:
    cliente = db.query(Cliente).filter(Cliente.cliente_id == cliente_id).with_for_update().first()
    if not cliente:
        raise HTTPException(404, 'Cliente não encontrado.')
    try:
        cpf_cadastro = validar_cpf_responsavel(cliente.nrcpfcliente or '')
    except ValueError:
        raise HTTPException(422, 'Cadastre um CPF válido em seus dados pessoais para resgatar a cortesia.')
    nome_cadastro = ' '.join((cliente.nmcliente or '').split())
    if len(nome_cadastro) < 3:
        raise HTTPException(422, 'Complete seu nome nos dados pessoais para resgatar a cortesia.')
    if re.sub(r'\D', '', cpf or '') != cpf_cadastro or ' '.join((nome or '').split()).casefold() != nome_cadastro.casefold():
        raise HTTPException(422, 'A cortesia só pode ser resgatada no nome e CPF do cliente logado.')


def bloquear_evento_para_cortesia(db: Session, evento_id: int) -> None:
    """Serializa resgates e transferências de cortesias do mesmo evento."""
    db.query(Evento.evento_id).filter(
        Evento.evento_id == evento_id,
    ).with_for_update().first()


def buscar_cortesia_existente(
    db: Session,
    *,
    evento_id: int,
    cpf: str,
    ignorar_itvenda_id: int | None = None,
    cliente_id: int | None = None,
    bloquear: bool = False,
):
    """Consulta a mesma regra usada para bloquear um novo resgate."""
    cpf_normalizado = re.sub(r"\D", "", cpf or "")
    query = (
        db.query(ItVenda.itvenda_id, Cliente.nmcliente)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .outerjoin(Cliente, Cliente.cliente_id == Venda.cliente_id)
        .join(EventoLote, EventoLote.lote_id == ItVenda.lote_id)
        .filter(
            EventoLote.evento_id == evento_id,
            or_(
                func.replace(func.replace(func.replace(ItVenda.cpfparticipante, ".", ""), "-", ""), " ", "") == cpf_normalizado if cpf_normalizado else False,
                Venda.cliente_id == cliente_id if cliente_id is not None else False,
            ),
            ItVenda.tipoitem == "INGRESSO",
            ItVenda.sititvenda.in_(["ATIVO", "CANCELAMENTO_SOLICITADO"]),
            Venda.sitvenda == "PAGA",
            ItVenda.vrunititvenda == 0,
        )
    )
    if ignorar_itvenda_id is not None:
        query = query.filter(ItVenda.itvenda_id != ignorar_itvenda_id)
    return (query.with_for_update() if bloquear else query).first()


def validar_cortesia_unica_por_cpf(db: Session, *, evento_id: int, cpf: str,
                                    ignorar_itvenda_id: int | None = None,
                                    cliente_id: int | None = None) -> None:
    # Leitura atual sob o lock do evento, inclusive em REPEATABLE READ.
    ingresso = buscar_cortesia_existente(db, evento_id=evento_id, cpf=cpf,
        ignorar_itvenda_id=ignorar_itvenda_id, cliente_id=cliente_id, bloquear=True)
    if ingresso:
        nome = (ingresso.nmcliente or '').strip().split()
        identificacao = nome[0] if nome else None
        mensagem = 'Este CPF já resgatou uma cortesia deste evento.'
        if identificacao:
            mensagem += f' O resgate foi feito pela conta {identificacao}.'
        raise HTTPException(
            409,
            mensagem,
        )
