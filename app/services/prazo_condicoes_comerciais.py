from calendar import monthrange
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.loja import Loja
from app.models.pagvenda import PagVenda
from app.models.venda import Venda


def data_inicio_operacao(db: Session, estabelecimento_id: int) -> date | None:
    data = db.scalar(
        select(func.min(func.coalesce(PagVenda.dtconftranspagvenda, Venda.dtcriacao)))
        .select_from(Loja)
        .join(Venda, (Venda.loja_id == Loja.loja_id) & (Venda.organizacao_id == Loja.organizacao_id))
        .join(PagVenda, PagVenda.venda_id == Venda.venda_id)
        .where(
            Loja.leadestabelecimento_id == estabelecimento_id,
            Venda.sitvenda == "PAGA",
            Venda.totalvenda > 0,
            PagVenda.sitpagvenda == "PAGO",
            PagVenda.vrpagvenda > 0,
        )
    )
    return data.date() if data is not None else None


def fim_prazo_meses(inicio: datetime, meses: int) -> datetime:
    indice = inicio.year * 12 + inicio.month - 1 + meses
    ano, mes = divmod(indice, 12)
    mes += 1
    return inicio.replace(year=ano, month=mes, day=min(inicio.day, monthrange(ano, mes)[1]))


def inicios_condicoes(contratos):
    """Reconstrói o início de cada condição a partir dos instrumentos aceitos."""
    inicios = {'anuidade': None, 'mensalidade': None, 'produtos': None}
    anterior = None
    for contrato in contratos:
        data = contrato.dtaceite
        for nome, valor, prazo in (
            ('anuidade', 'vranuidade', 'prazo_anuidade_meses'),
            ('mensalidade', 'vrmensalidade', 'prazo_mensalidade_meses'),
            ('produtos', 'vrtaxaprod', 'prazo_taxa_produtos_meses'),
        ):
            alterou = anterior is None or getattr(anterior, valor) != getattr(contrato, valor) or getattr(anterior, prazo) != getattr(contrato, prazo)
            if getattr(contrato, f'renova_{"taxa_produtos" if nome == "produtos" else nome}', False):
                alterou = True
            if alterou:
                inicios[nome] = data
        anterior = contrato
    return inicios
