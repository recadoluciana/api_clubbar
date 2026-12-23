from __future__ import annotations

import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.cliente_auth import exigir_cliente_autenticado
from app.core.permissoes_loja import validar_mutacao_loja
from app.core.security import get_usuario_logado, get_usuario_opcional
from app.database import get_db
from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate, BeneficioProdutoGrupo, BeneficioProdutoGrupoItem
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.loja import Loja
from app.models.produto import Produto
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.venda import Venda
from app.models.itvenda import ItVenda
from app.models.cardapio import Cardapio, CardapioLoja, CardapioItem, CardapioVersao
from app.models.pagvenda import PagVenda
from app.routers.carrinho import _adicionar_item
from app.schemas.carrinho import AddItemIn
from app.services.venda_service import gerar_token_qr
from app.services.pagamento_status_service import set_venda_como_paga
from app.services.notificacao_produtos_service import enviar_confirmacao_produtos_sem_bloquear
from app.services.escopo_campanha import validar_cardapio_da_campanha as _validar_cardapio_da_campanha
from app.services.escopo_campanha import campanha_disponivel_hoje
from app.utils.datetime_utils import FUSO_BRASIL

router = APIRouter(prefix="/beneficios-produtos", tags=["Benefícios de produtos"])
PERCENTUAIS_ROLETA = (0, 10, 20)
JANELA_DESCONTO_DIAS = 10

def _agora() -> datetime:
    return datetime.now(FUSO_BRASIL).replace(tzinfo=None)


class CampanhaIn(BaseModel):
    organizacao_id: int
    loja_id: int
    produto_id: int
    tipo: str = Field(pattern="^(CORTESIA|PERCENTUAL|VALOR|PACOTE|ROLETA|COMPRE_GANHE)$")
    produto_brinde_id: int | None = Field(default=None, ge=1)
    cardapio_id: int | None = Field(default=None, ge=1)
    nmcampanha: str = Field(min_length=2, max_length=120)
    urlimagem: str | None = Field(default=None, max_length=255)
    dthrinicio: datetime
    dthrfim: datetime | None = None
    mostrar_fim_cardapio: bool = True
    validade_ticket_dias: int | None = Field(default=None, ge=1, le=36500)
    consumo_inicio: time | None = None
    consumo_fim: time | None = None
    consumo_dias: list[int] | None = None
    exibir_apenas_dias_consumo: bool = False
    qtlimite: int | None = Field(default=None, ge=1)
    limite_cliente_dia: int = Field(default=1, ge=1, le=10)
    permitir_novo_apos_retirada: bool = False
    qtitenspacote: int | None = Field(default=None, ge=2, le=99)
    vrpacote: Decimal | None = Field(
        default=None, gt=0, max_digits=10, decimal_places=2,
    )
    percentual_desconto: Decimal | None = Field(
        default=None, gt=0, lt=100, max_digits=5, decimal_places=2,
    )
    valor_desconto: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    situacao: str = Field(default="ATIVA", pattern="^(ATIVA|INATIVA)$")

    @model_validator(mode="after")
    def periodo_valido(self):
        _validar_imagem_campanha(self.urlimagem, self.loja_id)
        if self.consumo_dias is not None:
            if not self.consumo_dias or any(d < 1 or d > 7 for d in self.consumo_dias):
                raise ValueError("Selecione ao menos um dia válido da semana.")
            self.consumo_dias = sorted(set(self.consumo_dias))
        if self.exibir_apenas_dias_consumo and not self.consumo_dias:
            raise ValueError('Selecione os dias de consumo para limitar a exibição.')
        if (self.consumo_inicio is None) != (self.consumo_fim is None):
            raise ValueError("Informe os dois horários de consumo.")
        if any(h is not None and (h.tzinfo is not None or h.second or h.microsecond) for h in (self.consumo_inicio, self.consumo_fim)):
            raise ValueError("Informe os horários em horas e minutos no horário de Brasília.")
        if self.consumo_inicio is not None and self.consumo_inicio == self.consumo_fim:
            raise ValueError("Os horários de consumo devem ser diferentes.")
        if self.dthrfim is not None and self.dthrfim <= self.dthrinicio:
            raise ValueError("O fim da campanha deve ser posterior ao início.")
        if self.tipo == "COMPRE_GANHE" and self.produto_brinde_id is None:
            raise ValueError("Selecione o produto oferecido como brinde.")
        if self.tipo != "COMPRE_GANHE":
            self.produto_brinde_id = None
        if self.tipo == "PACOTE":
            if self.qtitenspacote is None or self.vrpacote is None:
                raise ValueError("Informe a quantidade e o preço da promoção em pacote.")
            self.percentual_desconto = None
        elif self.tipo == "PERCENTUAL":
            if self.percentual_desconto is None:
                raise ValueError("Informe o percentual de desconto da promoção.")
            self.qtitenspacote = None
            self.vrpacote = None
        elif self.tipo == "VALOR":
            if self.valor_desconto is None:
                raise ValueError("Informe o valor do desconto da promoção.")
            self.qtitenspacote = None
            self.vrpacote = None
            self.percentual_desconto = None
        else:
            self.qtitenspacote = None
            self.vrpacote = None
            self.percentual_desconto = None
        if self.tipo != "VALOR":
            self.valor_desconto = None
        return self


def _validar_imagem_campanha(url: str | None, loja_id: int):
    import re
    if url and not re.fullmatch(rf'/uploads/campanhas/{loja_id}/[0-9a-f]{{32}}\.(jpg|png)', url):
        raise ValueError('Imagem da campanha inválida para este estabelecimento.')


class GrupoItemIn(BaseModel):
    produto_id: int = Field(gt=0)
    preco_promocional: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)


class GrupoIn(BaseModel):
    organizacao_id: int = Field(gt=0)
    loja_id: int = Field(gt=0)
    cardapio_id: int | None = Field(default=None, gt=0)
    nome: str = Field(min_length=2, max_length=120)
    urlimagem: str | None = Field(default=None, max_length=255)
    inicio: datetime
    fim: datetime | None = None
    validade_ticket_dias: int | None = Field(default=None, ge=1, le=36500)
    situacao: str = Field(default='ATIVA', pattern='^(ATIVA|INATIVA)$')
    itens: list[GrupoItemIn] = Field(min_length=1, max_length=500)

    @model_validator(mode='after')
    def validar(self):
        _validar_imagem_campanha(self.urlimagem, self.loja_id)
        if self.fim and self.fim <= self.inicio:
            raise ValueError('O fim da campanha deve ser posterior ao início.')
        if len({i.produto_id for i in self.itens}) != len(self.itens):
            raise ValueError('Um produto não pode ser incluído duas vezes na campanha.')
        return self


class GiroIn(BaseModel):
    cliente_id: int
    carrinho_id: int | None = None
    cardapioitem_id: int | None = None


class SituacaoCampanhaIn(BaseModel):
    situacao: str = Field(pattern="^(ATIVA|INATIVA)$")


class GiroProdutoIn(GiroIn):
    loja_id: int
    produto_id: int
    cardapioitem_id: int


class ConfirmacaoGiroIn(GiroProdutoIn):
    preco_confirmado: Decimal = Field(ge=0, decimal_places=2)


def _status_periodo(item: BeneficioProdutoCampanha, agora: datetime | None = None) -> str:
    agora = agora or _agora()
    if item.situacao != "ATIVA":
        return "INATIVA"
    if item.dthrinicio > agora:
        return "AGENDADA"
    if item.dthrfim is not None and item.dthrfim < agora:
        return "ENCERRADA"
    return "ATIVA"


def _periodo_ativo(item: BeneficioProdutoCampanha, agora: datetime | None = None) -> bool:
    return _status_periodo(item, agora) == "ATIVA"


def _periodos_se_sobrepoem(
    inicio_a: datetime,
    fim_a: datetime | None,
    inicio_b: datetime,
    fim_b: datetime | None,
) -> bool:
    """Retorna se dois intervalos inclusivos de campanha se cruzam."""
    return (
        (fim_a is None or inicio_b <= fim_a)
        and (fim_b is None or inicio_a <= fim_b)
    )


def _validar_nao_sobrepoe_campanha(
    db: Session,
    dados: CampanhaIn,
    *,
    campanha_id_atual: int | None = None,
) -> None:
    """Evita que o Client receba duas ofertas equivalentes para o mesmo produto."""
    if dados.situacao != "ATIVA":
        return

    filtros = [
        BeneficioProdutoCampanha.organizacao_id == dados.organizacao_id,
        BeneficioProdutoCampanha.loja_id == dados.loja_id,
        BeneficioProdutoCampanha.produto_id == dados.produto_id,
        (BeneficioProdutoCampanha.tipo.in_(("PERCENTUAL", "VALOR"))
         if dados.tipo in ("PERCENTUAL", "VALOR") else BeneficioProdutoCampanha.tipo == dados.tipo),
        BeneficioProdutoCampanha.situacao == "ATIVA",
        or_(
            BeneficioProdutoCampanha.dthrfim.is_(None),
            BeneficioProdutoCampanha.dthrfim >= dados.dthrinicio,
        ),
    ]
    if dados.cardapio_id is not None:
        filtros.append(or_(BeneficioProdutoCampanha.cardapio_id.is_(None), BeneficioProdutoCampanha.cardapio_id == dados.cardapio_id))
    if dados.dthrfim is not None:
        filtros.append(BeneficioProdutoCampanha.dthrinicio <= dados.dthrfim)
    if campanha_id_atual is not None:
        filtros.append(
            BeneficioProdutoCampanha.beneficioprodutocampanha_id
            != campanha_id_atual
        )

    conflito = db.query(BeneficioProdutoCampanha).filter(*filtros).first()
    if not conflito:
        return

    tipos = {
        "CORTESIA": "cortesia",
        "PERCENTUAL": "promoção percentual",
        "VALOR": "promoção por valor",
        "PACOTE": "promoção por quantidade",
        "ROLETA": "roleta",
        "COMPRE_GANHE": "compre e ganhe",
    }
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"Já existe uma campanha de {tipos[dados.tipo]} ativa para este produto "
            "no período informado. Altere o período ou edite a campanha existente."
        ),
    )


def _campanha_out(item: BeneficioProdutoCampanha, *, resgates: int | None = None, nmproduto: str | None = None, nmproduto_brinde: str | None = None) -> dict:
    dados = {
        "campanha_id": int(item.beneficioprodutocampanha_id),
        "organizacao_id": int(item.organizacao_id), "loja_id": int(item.loja_id),
        "produto_id": int(item.produto_id), "tipo": item.tipo, "nmcampanha": item.nmcampanha,
        "urlimagem": item.urlimagem,
        "cardapio_id": int(item.cardapio_id) if item.cardapio_id is not None else None,
        "produto_brinde_id": int(item.produto_brinde_id) if item.produto_brinde_id is not None else None,
        "dthrinicio": item.dthrinicio, "dthrfim": item.dthrfim, "qtlimite": item.qtlimite,
        "validade_ticket_dias": item.validade_ticket_dias,
        "consumo_inicio": item.consumo_inicio.isoformat(timespec="minutes") if item.consumo_inicio else None,
        "consumo_fim": item.consumo_fim.isoformat(timespec="minutes") if item.consumo_fim else None,
        "consumo_dias": [int(d) for d in item.consumo_dias.split(',')] if item.consumo_dias else None,
        "exibir_apenas_dias_consumo": bool(getattr(item, 'exibir_apenas_dias_consumo', False)),
        "mostrar_fim_cardapio": bool(item.mostrar_fim_cardapio),
        "limite_cliente_dia": int(item.limite_cliente_dia or 1), "situacao": item.situacao,
        "permitir_novo_apos_retirada": bool(item.permitir_novo_apos_retirada),
        "status_periodo": _status_periodo(item),
        "qtitenspacote": int(item.qtitenspacote) if item.qtitenspacote else None,
        "vrpacote": float(item.vrpacote) if item.vrpacote is not None else None,
        "percentual_desconto": (
            float(item.percentual_desconto)
            if item.percentual_desconto is not None
            else None
        ),
        "valor_desconto": float(item.valor_desconto) if item.valor_desconto is not None else None,
    }
    if resgates is not None:
        dados["resgates"] = resgates
        dados["restantes"] = None if item.qtlimite is None else max(0, int(item.qtlimite) - resgates)
    if nmproduto is not None:
        dados["nmproduto"] = nmproduto
    if nmproduto_brinde is not None:
        dados["nmproduto_brinde"] = nmproduto_brinde
    return dados


def _total_reservas_compre_ganhe(db: Session, campanha_id: int) -> int:
    return int(db.query(func.coalesce(func.sum(ReservaCompreGanhe.quantidade), 0)).filter(
        ReservaCompreGanhe.campanha_id == campanha_id,
        ReservaCompreGanhe.situacao.in_(("RESERVADA", "CONSUMIDA")),
    ).scalar() or 0)


def _total_resgates_validos(db: Session, campanha_id: int) -> int:
    """Conta somente benefícios que ainda podem ser usados ou já foram usados.

    Um giro ainda não pago também reserva sua participação na campanha.
    """
    return int(
        db.query(func.count(BeneficioProdutoResgate.beneficioprodutoresgate_id))
        .filter(
            BeneficioProdutoResgate.campanha_id == campanha_id,
            BeneficioProdutoResgate.situacao.in_(("SORTEADO", "DISPONIVEL", "USADO")),
        )
        .scalar()
        or 0
    )


def _total_roletas_utilizadas(db: Session, campanha_id: int) -> int:
    return int(db.query(func.count(BeneficioProdutoResgate.beneficioprodutoresgate_id))
        .filter(BeneficioProdutoResgate.campanha_id == campanha_id,
                BeneficioProdutoResgate.situacao == "USADO").scalar() or 0)


def _total_pacotes_vendidos(
    db: Session, campanha: BeneficioProdutoCampanha,
) -> int:
    """Cada pacote gera uma ficha por unidade; conta os pacotes, não fichas."""
    unidades = int(campanha.qtitenspacote or 1)
    fichas = int(
        db.query(func.count(ItVenda.itvenda_id))
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(
            ItVenda.beneficioprodutocampanha_id
            == campanha.beneficioprodutocampanha_id,
            ItVenda.sititvenda == "ATIVO",
            Venda.sitvenda.in_(("PENDENTE", "PAGA")),
        )
        .scalar()
        or 0
    )
    return fichas // unidades


def _total_unidades_promocionais(
    db: Session, campanha: BeneficioProdutoCampanha,
) -> int:
    """Conta unidades já vendidas em campanhas percentuais."""
    return int(
        db.query(func.count(ItVenda.itvenda_id))
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(
            ItVenda.beneficioprodutocampanha_id
            == campanha.beneficioprodutocampanha_id,
            ItVenda.sititvenda == "ATIVO",
            Venda.sitvenda.in_(("PENDENTE", "PAGA")),
        )
        .scalar()
        or 0
    )


def _total_utilizacoes_confirmadas(db: Session, campanha: BeneficioProdutoCampanha) -> int:
    """Conta resgates ou compras concluídas, sem ocupar reservas pendentes."""
    campanha_id = int(campanha.beneficioprodutocampanha_id)
    if campanha.tipo == "COMPRE_GANHE":
        return int(db.query(func.coalesce(func.sum(ReservaCompreGanhe.quantidade), 0)).filter(
            ReservaCompreGanhe.campanha_id == campanha_id,
            ReservaCompreGanhe.situacao == "CONSUMIDA",
        ).scalar() or 0)
    if campanha.tipo in ("CORTESIA", "ROLETA"):
        situacoes = ("DISPONIVEL", "USADO") if campanha.tipo == "CORTESIA" else ("USADO",)
        return int(db.query(func.count(BeneficioProdutoResgate.beneficioprodutoresgate_id)).filter(
            BeneficioProdutoResgate.campanha_id == campanha_id,
            BeneficioProdutoResgate.situacao.in_(situacoes),
        ).scalar() or 0)
    if campanha.tipo in ("PACOTE", "PERCENTUAL", "VALOR"):
        unidades = int(db.query(func.count(ItVenda.itvenda_id)).join(
            Venda, Venda.venda_id == ItVenda.venda_id,
        ).filter(
            ItVenda.beneficioprodutocampanha_id == campanha_id,
            ItVenda.sititvenda == "ATIVO",
            Venda.sitvenda == "PAGA",
        ).scalar() or 0)
        return unidades // int(campanha.qtitenspacote or 1) if campanha.tipo == "PACOTE" else unidades
    return 0


def _cortesia_ja_resgatada(db: Session, *, cliente_id: int, campanha_id: int, bloquear: bool = False) -> bool:
    consulta = db.query(BeneficioProdutoResgate.beneficioprodutoresgate_id).filter(
        BeneficioProdutoResgate.cliente_id == cliente_id,
        BeneficioProdutoResgate.campanha_id == campanha_id,
        BeneficioProdutoResgate.venda_id.isnot(None),
    )
    if bloquear:
        consulta = consulta.with_for_update()
    return consulta.first() is not None


def _cortesia_bloqueada(db: Session, *, cliente_id: int, campanha, bloquear: bool = False) -> bool:
    campanha_id = int(campanha.beneficioprodutocampanha_id)
    if not getattr(campanha, 'permitir_novo_apos_retirada', False):
        return _cortesia_ja_resgatada(db, cliente_id=cliente_id, campanha_id=campanha_id, bloquear=bloquear)
    # Uma ficha expirada ou cancelada não equivale a uma retirada confirmada.
    consulta = (db.query(BeneficioProdutoResgate.beneficioprodutoresgate_id, ItVenda.identregaitvenda)
        .outerjoin(ItVenda, ItVenda.beneficioprodutoresgate_id == BeneficioProdutoResgate.beneficioprodutoresgate_id)
        .filter(BeneficioProdutoResgate.cliente_id == cliente_id,
                BeneficioProdutoResgate.campanha_id == campanha_id,
                BeneficioProdutoResgate.venda_id.isnot(None))
        .order_by(BeneficioProdutoResgate.beneficioprodutoresgate_id.desc()))
    if bloquear:
        consulta = consulta.with_for_update()
    ultimo = consulta.first()
    return ultimo is not None and (ultimo.identregaitvenda or '').upper() != 'SIM'


def _tem_cortesia_pendente(db: Session, *, cliente_id: int, produto_id: int, campanha_id: int | None = None) -> bool:
    """Cortesia válida, já emitida e ainda não retirada para o mesmo produto."""
    hoje = _agora().date()
    consulta = (
        db.query(ItVenda.itvenda_id)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(
            Venda.cliente_id == cliente_id,
            Venda.sitvenda == "PAGA",
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.produto_id == produto_id,
            ItVenda.sititvenda == "ATIVO",
            ItVenda.identregaitvenda == "NAO",
            ItVenda.vrunititvenda <= 0,
            (ItVenda.dtexpiraitvenda.is_(None) | (ItVenda.dtexpiraitvenda >= hoje)),
            (ItVenda.dtexpiraevento.is_(None) | (ItVenda.dtexpiraevento > _agora())),
        )
    )
    if campanha_id is not None:
        consulta = consulta.join(BeneficioProdutoResgate, BeneficioProdutoResgate.beneficioprodutoresgate_id == ItVenda.beneficioprodutoresgate_id).filter(BeneficioProdutoResgate.campanha_id == campanha_id)
    return consulta.first() is not None


def _tem_desconto_recente(db: Session, *, cliente_id: int, produto_id: int, agora: datetime) -> bool:
    """Verifica em itvenda uma compra paga com desconto da roleta nos últimos 10 dias."""
    return (
        db.query(ItVenda.itvenda_id)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .join(
            BeneficioProdutoResgate,
            BeneficioProdutoResgate.beneficioprodutoresgate_id
            == ItVenda.beneficioprodutoresgate_id,
        )
        .filter(
            Venda.cliente_id == cliente_id,
            Venda.sitvenda == "PAGA",
            ItVenda.tipoitem == "PRODUTO",
            ItVenda.produto_id == produto_id,
            ItVenda.sititvenda == "ATIVO",
            ItVenda.dtcriacao >= agora - timedelta(days=JANELA_DESCONTO_DIAS),
            BeneficioProdutoResgate.percentual_desconto > 0,
            BeneficioProdutoResgate.percentual_desconto < 100,
        )
        .first()
        is not None
    )


def _texto_tempo_restante(data_final: datetime, agora: datetime) -> str:
    segundos = max(0, int((data_final - agora).total_seconds()))
    horas, restante = divmod(segundos, 3600)
    minutos, segundos = divmod(restante, 60)
    return f"{horas:02}h {minutos:02}min {segundos:02}s"


def _validar_escopo(db: Session, dados: CampanhaIn, usuario: dict) -> None:
    loja = db.query(Loja).filter(Loja.loja_id == dados.loja_id, Loja.organizacao_id == dados.organizacao_id).first()
    produto = db.query(Produto).filter(Produto.produto_id == dados.produto_id, Produto.organizacao_id == dados.organizacao_id, Produto.sitproduto == "ATIVO").first()
    if not loja or not produto:
        raise HTTPException(404, "Loja ou produto não encontrado.")
    validar_mutacao_loja(usuario, dados.organizacao_id, dados.loja_id)
    if dados.cardapio_id is not None:
        vinculo = db.query(Cardapio).join(CardapioLoja, CardapioLoja.cardapio_id == Cardapio.cardapio_id).filter(
            Cardapio.cardapio_id == dados.cardapio_id,
            Cardapio.organizacao_id == dados.organizacao_id,
            CardapioLoja.loja_id == dados.loja_id,
            CardapioLoja.sitassociacao == 'ATIVA',
        ).first()
        if not vinculo:
            raise HTTPException(404, "Cardápio não associado a esta loja.")
        produto_no_cardapio = db.query(CardapioItem.cardapioitem_id).join(
            CardapioVersao, CardapioVersao.cardapioversao_id == CardapioItem.cardapioversao_id,
        ).filter(CardapioVersao.cardapio_id == dados.cardapio_id,
                 CardapioVersao.statusversao.in_(['RASCUNHO', 'PUBLICADA', 'PROGRAMADA']),
                 CardapioItem.produto_id == dados.produto_id,
                 CardapioItem.sititem == 'ATIVO').first()
        if not produto_no_cardapio:
            raise HTTPException(409, "O produto não está neste cardápio.")
    if dados.tipo == "COMPRE_GANHE":
        brinde = db.query(Produto).filter(
            Produto.produto_id == dados.produto_brinde_id,
            Produto.organizacao_id == dados.organizacao_id,
            Produto.sitproduto == "ATIVO",
        ).first()
        if not brinde:
            raise HTTPException(404, "Produto do brinde não encontrado ou inativo.")


@router.get("/lojas/{loja_id}")
def listar_campanhas(loja_id: int, organizacao_id: int, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db), incluir_inativas: bool = False):
    validar_mutacao_loja(usuario, organizacao_id, loja_id)
    consulta = db.query(BeneficioProdutoCampanha).filter(
        BeneficioProdutoCampanha.loja_id == loja_id,
        BeneficioProdutoCampanha.organizacao_id == organizacao_id,
    )
    if not incluir_inativas:
        consulta = consulta.filter(BeneficioProdutoCampanha.situacao == "ATIVA")
    itens = consulta.order_by(BeneficioProdutoCampanha.dthrinicio.desc()).all()
    ids_produtos = {int(i.produto_id) for i in itens}
    ids_produtos.update(int(i.produto_brinde_id) for i in itens if i.produto_brinde_id is not None)
    produtos = {int(p.produto_id): p.nmproduto for p in db.query(Produto).filter(Produto.produto_id.in_(ids_produtos or {-1})).all()}
    resultado = []
    for i in itens:
        ocupadas = (
                _total_reservas_compre_ganhe(db, int(i.beneficioprodutocampanha_id))
                if i.tipo == "COMPRE_GANHE"
                else _total_pacotes_vendidos(db, i)
                if i.tipo == "PACOTE"
                else _total_unidades_promocionais(db, i)
                if i.tipo in ("PERCENTUAL", "VALOR")
                else _total_roletas_utilizadas(db, int(i.beneficioprodutocampanha_id))
                if i.tipo == "ROLETA"
                else _total_resgates_validos(db, int(i.beneficioprodutocampanha_id))
        )
        confirmadas = _total_utilizacoes_confirmadas(db, i)
        dados = _campanha_out(
            i, resgates=ocupadas,
            nmproduto=produtos.get(int(i.produto_id), "Produto"),
            nmproduto_brinde=produtos.get(int(i.produto_brinde_id), "Produto") if i.produto_brinde_id is not None else None,
        )
        dados["utilizacoes_confirmadas"] = confirmadas
        dados["utilizacoes_pendentes"] = max(0, ocupadas - confirmadas)
        resultado.append(dados)
    return resultado


def _grupo_saida(db: Session, grupo: BeneficioProdutoGrupo) -> dict:
    itens = db.query(BeneficioProdutoGrupoItem, Produto).join(
        Produto, Produto.produto_id == BeneficioProdutoGrupoItem.produto_id
    ).filter(BeneficioProdutoGrupoItem.grupo_id == grupo.grupo_id,
             BeneficioProdutoGrupoItem.ativo.is_(True)).all()
    return {'grupo_id': grupo.grupo_id, 'organizacao_id': grupo.organizacao_id,
            'loja_id': grupo.loja_id, 'cardapio_id': grupo.cardapio_id, 'nome': grupo.nome,
            'urlimagem': grupo.urlimagem, 'inicio': grupo.inicio, 'fim': grupo.fim,
            'validade_ticket_dias': grupo.validade_ticket_dias,
            'situacao': grupo.situacao,
            'itens': [{'grupoitem_id': i.grupoitem_id, 'produto_id': i.produto_id,
                       'nmproduto': p.nmproduto,
                       'preco_promocional': float(i.preco_promocional) if i.preco_promocional is not None else None}
                      for i, p in itens if p.sitproduto == 'ATIVO']}


def _validar_grupo(db: Session, dados: GrupoIn, usuario: dict, grupo_atual: int | None = None):
    validar_mutacao_loja(usuario, dados.organizacao_id, dados.loja_id)
    loja = db.query(Loja).filter_by(loja_id=dados.loja_id, organizacao_id=dados.organizacao_id).with_for_update().first()
    if not loja:
        raise HTTPException(404, 'Estabelecimento não encontrado.')
    ids = {i.produto_id for i in dados.itens}
    if db.query(Produto).filter(Produto.produto_id.in_(ids), Produto.organizacao_id == dados.organizacao_id,
                                Produto.sitproduto == 'ATIVO').count() != len(ids):
        raise HTTPException(422, 'Um ou mais produtos não pertencem à empresa ou estão inativos.')
    if dados.cardapio_id is not None:
        vinculo = db.query(Cardapio).join(CardapioLoja, CardapioLoja.cardapio_id == Cardapio.cardapio_id).filter(
            Cardapio.cardapio_id == dados.cardapio_id, Cardapio.organizacao_id == dados.organizacao_id,
            CardapioLoja.loja_id == dados.loja_id, CardapioLoja.sitassociacao == 'ATIVA').first()
        if not vinculo:
            raise HTTPException(404, 'Cardápio não associado a esta loja.')
    if dados.situacao == 'ATIVA':
        q = db.query(BeneficioProdutoGrupoItem.produto_id).join(BeneficioProdutoGrupo).filter(
            BeneficioProdutoGrupo.loja_id == dados.loja_id, BeneficioProdutoGrupo.situacao == 'ATIVA',
            BeneficioProdutoGrupoItem.ativo.is_(True), BeneficioProdutoGrupoItem.produto_id.in_(ids),
            or_(BeneficioProdutoGrupo.fim.is_(None), BeneficioProdutoGrupo.fim >= dados.inicio))
        if dados.fim:
            q = q.filter(BeneficioProdutoGrupo.inicio <= dados.fim)
        if dados.cardapio_id is not None:
            q = q.filter(or_(BeneficioProdutoGrupo.cardapio_id.is_(None), BeneficioProdutoGrupo.cardapio_id == dados.cardapio_id))
        if grupo_atual is not None:
            q = q.filter(BeneficioProdutoGrupo.grupo_id != grupo_atual)
        if q.first():
            raise HTTPException(409, 'Um produto já participa de outra campanha de grupo nesse período.')


@router.get('/grupos/lojas/{loja_id}')
def listar_grupos(loja_id: int, organizacao_id: int, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    validar_mutacao_loja(usuario, organizacao_id, loja_id)
    return [_grupo_saida(db, g) for g in db.query(BeneficioProdutoGrupo).filter_by(loja_id=loja_id, organizacao_id=organizacao_id).order_by(BeneficioProdutoGrupo.grupo_id.desc()).all()]


@router.get('/grupos/lojas/{loja_id}/ativas')
def grupos_ativos(loja_id: int, cardapio_id: int | None = None, db: Session = Depends(get_db)):
    agora = _agora()
    grupos = db.query(BeneficioProdutoGrupo).filter(BeneficioProdutoGrupo.loja_id == loja_id,
        BeneficioProdutoGrupo.situacao == 'ATIVA', BeneficioProdutoGrupo.inicio <= agora,
        or_(BeneficioProdutoGrupo.fim.is_(None), BeneficioProdutoGrupo.fim >= agora),
        or_(BeneficioProdutoGrupo.cardapio_id.is_(None), BeneficioProdutoGrupo.cardapio_id == cardapio_id)).all()
    return [_grupo_saida(db, g) for g in grupos]


@router.post('/grupos', status_code=201)
def criar_grupo(dados: GrupoIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _validar_grupo(db, dados, usuario)
    grupo = BeneficioProdutoGrupo(**dados.model_dump(exclude={'itens'}))
    db.add(grupo); db.flush()
    for item in dados.itens:
        db.add(BeneficioProdutoGrupoItem(grupo_id=grupo.grupo_id, **item.model_dump()))
    db.commit(); db.refresh(grupo)
    return _grupo_saida(db, grupo)


@router.put('/grupos/{grupo_id}')
def editar_grupo(grupo_id: int, dados: GrupoIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    grupo = db.query(BeneficioProdutoGrupo).filter_by(grupo_id=grupo_id, organizacao_id=dados.organizacao_id, loja_id=dados.loja_id).with_for_update().first()
    if not grupo:
        raise HTTPException(404, 'Campanha não encontrada.')
    _validar_grupo(db, dados, usuario, grupo_id)
    valores = dados.model_dump(exclude={'itens'})
    if 'validade_ticket_dias' not in dados.model_fields_set:
        valores.pop('validade_ticket_dias', None)
    for key, value in valores.items(): setattr(grupo, key, value)
    antigos = {i.produto_id: i for i in db.query(BeneficioProdutoGrupoItem).filter_by(grupo_id=grupo_id).all()}
    selecionados = {i.produto_id for i in dados.itens}
    for item in antigos.values(): item.ativo = item.produto_id in selecionados
    for entrada in dados.itens:
        item = antigos.get(entrada.produto_id)
        if item is None:
            item = BeneficioProdutoGrupoItem(grupo_id=grupo_id, produto_id=entrada.produto_id)
            db.add(item)
        item.ativo = True; item.preco_promocional = entrada.preco_promocional
    db.commit(); db.refresh(grupo)
    return _grupo_saida(db, grupo)


@router.patch('/grupos/{grupo_id}/situacao')
def situacao_grupo(grupo_id: int, dados: SituacaoCampanhaIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    grupo = db.query(BeneficioProdutoGrupo).filter_by(grupo_id=grupo_id).with_for_update().first()
    if not grupo:
        raise HTTPException(404, 'Campanha não encontrada.')
    validar_mutacao_loja(usuario, grupo.organizacao_id, grupo.loja_id)
    if dados.situacao == 'ATIVA' and grupo.situacao != 'ATIVA':
        itens = db.query(BeneficioProdutoGrupoItem).filter_by(grupo_id=grupo_id, ativo=True).all()
        entrada = GrupoIn(organizacao_id=grupo.organizacao_id, loja_id=grupo.loja_id, cardapio_id=grupo.cardapio_id,
            nome=grupo.nome, urlimagem=grupo.urlimagem, inicio=grupo.inicio, fim=grupo.fim, situacao='ATIVA',
            itens=[GrupoItemIn(produto_id=i.produto_id, preco_promocional=i.preco_promocional) for i in itens])
        _validar_grupo(db, entrada, usuario, grupo_id)
    grupo.situacao = dados.situacao
    db.commit(); db.refresh(grupo)
    return _grupo_saida(db, grupo)


@router.post("", status_code=status.HTTP_201_CREATED)
def criar_campanha(dados: CampanhaIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    _validar_escopo(db, dados, usuario)
    _validar_nao_sobrepoe_campanha(db, dados)
    valores = dados.model_dump()
    if 'cardapio_id' not in dados.model_fields_set:
        valores.pop('cardapio_id', None)
    valores['consumo_dias'] = ','.join(map(str, dados.consumo_dias)) if dados.consumo_dias is not None else None
    item = BeneficioProdutoCampanha(**valores)
    db.add(item); db.commit(); db.refresh(item)
    return _campanha_out(item, resgates=0)


@router.put("/{campanha_id}")
def editar_campanha(campanha_id: int, dados: CampanhaIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    item = db.query(BeneficioProdutoCampanha).filter(BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id).first()
    if not item: raise HTTPException(404, "Campanha não encontrada.")
    if item.organizacao_id != dados.organizacao_id or item.loja_id != dados.loja_id:
        raise HTTPException(404, "Campanha não encontrada.")
    if 'cardapio_id' not in dados.model_fields_set:
        dados = dados.model_copy(update={'cardapio_id': item.cardapio_id})
    _validar_escopo(db, dados, usuario)
    _validar_nao_sobrepoe_campanha(
        db,
        dados,
        campanha_id_atual=campanha_id,
    )
    valores = dados.model_dump()
    if 'consumo_dias' in dados.model_fields_set:
        valores['consumo_dias'] = ','.join(map(str, dados.consumo_dias)) if dados.consumo_dias is not None else None
    else:
        valores.pop('consumo_dias', None)
    if 'exibir_apenas_dias_consumo' not in dados.model_fields_set:
        valores.pop('exibir_apenas_dias_consumo', None)
    if 'permitir_novo_apos_retirada' not in dados.model_fields_set:
        valores.pop('permitir_novo_apos_retirada', None)
    if valores.get('exibir_apenas_dias_consumo', item.exibir_apenas_dias_consumo) and not valores.get('consumo_dias', item.consumo_dias):
        raise HTTPException(422, 'Selecione os dias de consumo para limitar a exibição.')
    if "validade_ticket_dias" not in dados.model_fields_set:
        valores.pop("validade_ticket_dias", None)
    if "mostrar_fim_cardapio" not in dados.model_fields_set:
        valores.pop("mostrar_fim_cardapio", None)
    if "urlimagem" not in dados.model_fields_set:
        valores.pop("urlimagem", None)
    if "consumo_inicio" not in dados.model_fields_set and "consumo_fim" not in dados.model_fields_set:
        valores.pop("consumo_inicio", None)
        valores.pop("consumo_fim", None)
    for chave, valor in valores.items(): setattr(item, chave, valor)
    db.commit(); db.refresh(item)
    return _campanha_out(item)


@router.patch("/{campanha_id}/situacao")
def alterar_situacao_campanha(campanha_id: int, dados: SituacaoCampanhaIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    item = db.query(BeneficioProdutoCampanha).filter(
        BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id
    ).with_for_update().first()
    if not item:
        raise HTTPException(404, "Campanha não encontrada.")
    validar_mutacao_loja(usuario, int(item.organizacao_id), int(item.loja_id))
    if dados.situacao == "ATIVA" and item.situacao != "ATIVA":
        ativacao = SimpleNamespace(**{chave: getattr(item, chave) for chave in (
            'organizacao_id', 'loja_id', 'produto_id', 'produto_brinde_id',
            'tipo', 'dthrinicio', 'dthrfim', 'cardapio_id'
        )}, situacao="ATIVA")
        _validar_escopo(db, ativacao, usuario)
        _validar_nao_sobrepoe_campanha(db, ativacao, campanha_id_atual=campanha_id)
    item.situacao = dados.situacao
    db.commit()
    db.refresh(item)
    return _campanha_out(item)


@router.delete("/{campanha_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir_campanha(campanha_id: int, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    item = db.query(BeneficioProdutoCampanha).filter(BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id).first()
    if not item: raise HTTPException(404, "Campanha não encontrada.")
    validar_mutacao_loja(usuario, int(item.organizacao_id), int(item.loja_id))
    if item.tipo == "COMPRE_GANHE" and db.query(ReservaCompreGanhe.reserva_compre_ganhe_id).filter(ReservaCompreGanhe.campanha_id == campanha_id).first():
        item.situacao = "INATIVA"
        db.commit()
        return
    if db.query(BeneficioProdutoResgate.beneficioprodutoresgate_id).filter(BeneficioProdutoResgate.campanha_id == campanha_id).first():
        item.situacao = "INATIVA"
        db.commit()
        return
    db.delete(item); db.commit()


def _usos_da_oferta(db: Session, campanha: BeneficioProdutoCampanha) -> int:
    campanha_id = int(campanha.beneficioprodutocampanha_id)
    if campanha.tipo == "COMPRE_GANHE":
        return _total_reservas_compre_ganhe(db, campanha_id)
    if campanha.tipo == "PACOTE":
        return _total_pacotes_vendidos(db, campanha)
    if campanha.tipo in ("PERCENTUAL", "VALOR"):
        return _total_unidades_promocionais(db, campanha)
    if campanha.tipo == "ROLETA":
        return _total_roletas_utilizadas(db, campanha_id)
    return _total_resgates_validos(db, campanha_id)


@router.get("/home")
def ofertas_home(
    response: Response,
    cliente_id: int | None = None,
    usuario: dict | None = Depends(get_usuario_opcional),
    db: Session = Depends(get_db),
):
    from app.services.ofertas_home import listar_ofertas_home

    if cliente_id is not None:
        if usuario is None:
            raise HTTPException(403, "Não autenticado")
        exigir_cliente_autenticado(usuario, cliente_id)
    response.headers["Cache-Control"] = "private, no-store"

    def campanha_elegivel(campanha: BeneficioProdutoCampanha) -> bool:
        if campanha.tipo == "CORTESIA" and cliente_id is not None and _cortesia_bloqueada(
            db, cliente_id=cliente_id, campanha=campanha,
        ):
            return False
        if campanha.qtlimite is None:
            return True
        return _usos_da_oferta(db, campanha) < campanha.qtlimite

    return listar_ofertas_home(db, _agora(), campanha_elegivel)


@router.get("/lojas/{loja_id}/ofertas")
def ofertas_ativas(
    loja_id: int,
    cliente_id: int | None = None,
    usuario: dict | None = Depends(get_usuario_opcional),
    db: Session = Depends(get_db),
    cardapio_id: int | None = None,
):
    # As ofertas são públicas para que visitantes também as conheçam. A sessão
    # só é necessária para indicar se o próprio cliente já possui a cortesia.
    if cliente_id is not None:
        if usuario is None:
            raise HTTPException(status_code=403, detail="Não autenticado")
        exigir_cliente_autenticado(usuario, cliente_id)
    agora = _agora()
    itens = db.query(BeneficioProdutoCampanha).filter(
        BeneficioProdutoCampanha.loja_id == loja_id,
        BeneficioProdutoCampanha.situacao == "ATIVA",
        or_(BeneficioProdutoCampanha.cardapio_id.is_(None), BeneficioProdutoCampanha.cardapio_id == cardapio_id) if cardapio_id is not None else BeneficioProdutoCampanha.cardapio_id.is_(None),
        BeneficioProdutoCampanha.tipo.in_(("CORTESIA", "PERCENTUAL", "VALOR", "PACOTE", "ROLETA", "COMPRE_GANHE")),
        BeneficioProdutoCampanha.dthrinicio <= agora,
        or_(
            BeneficioProdutoCampanha.dthrfim.is_(None),
            BeneficioProdutoCampanha.dthrfim >= agora,
        ),
    ).all()
    retorno = []
    for item in itens:
        if not campanha_disponivel_hoje(item, agora):
            continue
        brinde = None
        if item.tipo == "COMPRE_GANHE":
            brinde = db.query(Produto).filter(
                Produto.produto_id == item.produto_brinde_id,
                Produto.organizacao_id == item.organizacao_id,
                Produto.sitproduto == "ATIVO",
            ).first()
            if not brinde:
                continue
        usados = _usos_da_oferta(db, item)
        ja_resgatada = (
            item.tipo == "CORTESIA" and cliente_id is not None
            and _cortesia_bloqueada(db, cliente_id=cliente_id, campanha=item)
        )
        cortesia_pendente = (
            item.tipo == "CORTESIA" and cliente_id is not None
            and ja_resgatada and _tem_cortesia_pendente(db, cliente_id=cliente_id, produto_id=int(item.produto_id), campanha_id=int(item.beneficioprodutocampanha_id))
        )
        resultado_roleta = None
        if item.tipo == "ROLETA" and cliente_id is not None:
            resultado_roleta = (db.query(BeneficioProdutoResgate)
                .filter(BeneficioProdutoResgate.campanha_id == item.beneficioprodutocampanha_id,
                        BeneficioProdutoResgate.cliente_id == cliente_id,
                        BeneficioProdutoResgate.produto_id == item.produto_id,
                        BeneficioProdutoResgate.situacao.in_(("SORTEADO", "DISPONIVEL")))
                .order_by(BeneficioProdutoResgate.beneficioprodutoresgate_id.desc()).first())
        if item.qtlimite is not None and usados >= item.qtlimite and not ja_resgatada and not resultado_roleta:
            continue
        oferta = _campanha_out(item, resgates=usados, nmproduto_brinde=brinde.nmproduto if brinde else None)
        if item.tipo == "CORTESIA":
            oferta["disponivel_para_cliente"] = not ja_resgatada
            oferta["cortesia_na_carteira"] = cortesia_pendente
            if ja_resgatada:
                oferta["motivo_indisponibilidade"] = (
                    "Você já possui essa cortesia em sua carteira." if cortesia_pendente
                    else "Você já resgatou sua cortesia nesta promoção."
                )
        if resultado_roleta:
            oferta["resultado_roleta"] = {
                "resgate_id": int(resultado_roleta.beneficioprodutoresgate_id),
                "percentual_desconto": int(resultado_roleta.percentual_desconto),
            }
        retorno.append(oferta)
    return retorno


@router.get("/carrinhos/{carrinho_id}/roletas")
def roletas_do_carrinho(carrinho_id: int, cliente_id: int,
                        usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, cliente_id)
    raise HTTPException(410, "A roleta do carrinho foi descontinuada. Gire a roleta do produto no cardápio.")


@router.post("/{campanha_id}/girar")
def girar_roleta(campanha_id: int, dados: GiroIn, usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, dados.cliente_id)
    raise HTTPException(410, "A roleta do carrinho foi descontinuada. Gire a roleta do produto no cardápio.")


@router.post("/{campanha_id}/girar-e-adicionar")
def girar_e_adicionar(campanha_id: int, dados: GiroProdutoIn,
                      usuario: dict = Depends(get_usuario_logado)):
    exigir_cliente_autenticado(usuario, dados.cliente_id)
    raise HTTPException(410, "Atualize o aplicativo para confirmar o produto depois do giro.")


def _campanha_do_giro(db: Session, campanha_id: int, dados: GiroProdutoIn):
    campanha = db.query(BeneficioProdutoCampanha).filter(
        BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id,
        BeneficioProdutoCampanha.tipo == "ROLETA",
        BeneficioProdutoCampanha.loja_id == dados.loja_id,
        BeneficioProdutoCampanha.produto_id == dados.produto_id,
    ).with_for_update().first()
    if not campanha:
        raise HTTPException(409, "Esta roleta não está disponível.")
    _validar_cardapio_da_campanha(db, campanha, dados.cardapioitem_id)
    return campanha


def _validar_giro_disponivel(db: Session, campanha: BeneficioProdutoCampanha):
    if not _periodo_ativo(campanha):
        raise HTTPException(409, "Esta roleta não está disponível.")
    if campanha.qtlimite is not None and _total_resgates_validos(db, campanha.beneficioprodutocampanha_id) >= campanha.qtlimite:
        raise HTTPException(409, "Esta campanha atingiu o limite de participações.")


@router.post("/{campanha_id}/sortear")
def sortear_produto(campanha_id: int, dados: GiroProdutoIn,
                    usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    exigir_cliente_autenticado(usuario, dados.cliente_id)
    campanha = _campanha_do_giro(db, campanha_id, dados)
    if not _periodo_ativo(campanha):
        raise HTTPException(409, "Esta roleta não está disponível.")
    premio_existente = (db.query(BeneficioProdutoResgate)
        .filter(BeneficioProdutoResgate.campanha_id == campanha_id,
                BeneficioProdutoResgate.cliente_id == dados.cliente_id,
                BeneficioProdutoResgate.produto_id == dados.produto_id,
                BeneficioProdutoResgate.situacao.in_(("SORTEADO", "DISPONIVEL")))
        .order_by(BeneficioProdutoResgate.beneficioprodutoresgate_id.desc())
        .with_for_update().first())
    if premio_existente:
        return {"resgate_id": premio_existente.beneficioprodutoresgate_id,
                "percentual_desconto": int(premio_existente.percentual_desconto),
                "resultado_existente": True}
    _validar_giro_disponivel(db, campanha)
    percentual = secrets.choice((0, 10, 20))
    premio = BeneficioProdutoResgate(
        campanha_id=campanha_id, cliente_id=dados.cliente_id, produto_id=dados.produto_id,
        percentual_desconto=percentual, situacao="SORTEADO",
    )
    db.add(premio)
    db.commit()
    return {"resgate_id": premio.beneficioprodutoresgate_id, "percentual_desconto": percentual}


@router.post("/{campanha_id}/premios/{resgate_id}/confirmar")
def confirmar_giro(campanha_id: int, resgate_id: int, dados: ConfirmacaoGiroIn,
                   usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    exigir_cliente_autenticado(usuario, dados.cliente_id)
    campanha = _campanha_do_giro(db, campanha_id, dados)
    premio = db.query(BeneficioProdutoResgate).filter_by(
        beneficioprodutoresgate_id=resgate_id, campanha_id=campanha_id,
        cliente_id=dados.cliente_id, produto_id=dados.produto_id,
    ).with_for_update().first()
    if premio is None or premio.situacao not in ("SORTEADO", "DISPONIVEL"):
        raise HTTPException(409, "Este giro não está mais disponível.")
    if not _periodo_ativo(campanha):
        raise HTTPException(409, "Esta roleta não está disponível.")
    em_carrinho = (db.query(ItCarrinho.itcarrinho_id)
        .join(Carrinho, Carrinho.carrinho_id == ItCarrinho.carrinho_id)
        .filter(ItCarrinho.beneficioprodutoresgate_id == resgate_id,
                Carrinho.sitcarrinho == "ABERTO").with_for_update().first())
    if em_carrinho:
        return {"ok": True}
    em_compra = (db.query(ItVenda.itvenda_id)
        .join(Venda, Venda.venda_id == ItVenda.venda_id)
        .filter(ItVenda.beneficioprodutoresgate_id == resgate_id,
                ItVenda.sititvenda == "ATIVO", Venda.sitvenda == "PENDENTE").with_for_update().first())
    if em_compra:
        raise HTTPException(409, "Este giro está vinculado a um pagamento pendente.")
    premio.carrinho_id = None
    inclusao = AddItemIn(cliente_id=dados.cliente_id, organizacao_id=campanha.organizacao_id,
                         loja_id=dados.loja_id, idtipoproduto="P", produto_id=dados.produto_id,
                         cardapioitem_id=dados.cardapioitem_id, beneficio_resgate_id=premio.beneficioprodutoresgate_id)
    premio.situacao = "DISPONIVEL"
    db.flush()
    _adicionar_item(inclusao, db, premio_do_giro=premio, preco_confirmado=dados.preco_confirmado)
    return {"ok": True}


@router.post("/{campanha_id}/premios/{resgate_id}/dispensar")
def dispensar_premio_roleta(campanha_id: int, resgate_id: int, dados: GiroIn,
                            usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    exigir_cliente_autenticado(usuario, dados.cliente_id)
    resgate = (db.query(BeneficioProdutoResgate)
        .join(BeneficioProdutoCampanha, BeneficioProdutoCampanha.beneficioprodutocampanha_id == BeneficioProdutoResgate.campanha_id)
        .filter(BeneficioProdutoResgate.beneficioprodutoresgate_id == resgate_id,
                BeneficioProdutoResgate.campanha_id == campanha_id,
                BeneficioProdutoResgate.cliente_id == dados.cliente_id,
                BeneficioProdutoCampanha.tipo == "ROLETA")
        .with_for_update().first())
    if not resgate:
        raise HTTPException(404, "Prêmio não encontrado.")
    if resgate.situacao in ("SORTEADO", "DISPONIVEL"):
        # O resultado pertence ao cliente até a compra ser paga ou a campanha acabar.
        return {"ok": True, "resultado_preservado": True}
    raise HTTPException(409, "Este giro já foi utilizado.")


@router.post("/{campanha_id}/resgatar-cortesia")
def resgatar_cortesia(campanha_id: int, dados: GiroIn, usuario: dict = Depends(get_usuario_logado), db: Session = Depends(get_db)):
    """Coloca a cortesia diretamente na carteira, sem transformar o preço do cardápio em zero."""
    exigir_cliente_autenticado(usuario, dados.cliente_id)
    agora = _agora()
    campanha = db.query(BeneficioProdutoCampanha).filter(BeneficioProdutoCampanha.beneficioprodutocampanha_id == campanha_id).with_for_update().first()
    if (
        not campanha
        or campanha.tipo != "CORTESIA"
        or not _periodo_ativo(campanha, agora)
    ):
        raise HTTPException(409, "Esta cortesia não está disponível agora.")
    _validar_cardapio_da_campanha(db, campanha, dados.cardapioitem_id)
    if dados.cardapioitem_id is not None:
        from app.routers.produtos import _itens_cardapio_em_exibicao
        cardapio_item = db.query(Cardapio.evento_id).join(CardapioVersao, CardapioVersao.cardapio_id == Cardapio.cardapio_id).join(CardapioItem, CardapioItem.cardapioversao_id == CardapioVersao.cardapioversao_id).filter(CardapioItem.cardapioitem_id == dados.cardapioitem_id).first()
        evento_id = cardapio_item[0] if cardapio_item else None
        if evento_id is not None and not any(int(item.cardapioitem_id) == dados.cardapioitem_id for item in _itens_cardapio_em_exibicao(db, campanha.loja_id, agora, evento_id=evento_id).values()):
            raise HTTPException(409, 'O cardápio deste evento não está disponível.')
    if _cortesia_bloqueada(db, cliente_id=dados.cliente_id, campanha=campanha, bloquear=True):
        raise HTTPException(409, "Você já resgatou sua cortesia nesta promoção.")
    total = _total_resgates_validos(db, campanha_id)
    if campanha.qtlimite is not None and total >= campanha.qtlimite: raise HTTPException(409, "As cortesias desta campanha terminaram.")
    resgate = BeneficioProdutoResgate(campanha_id=campanha_id, cliente_id=dados.cliente_id, produto_id=campanha.produto_id, percentual_desconto=100, situacao="DISPONIVEL")
    db.add(resgate); db.flush()
    loja = db.query(Loja).filter(
        Loja.loja_id == campanha.loja_id,
        Loja.organizacao_id == campanha.organizacao_id,
    ).first()
    dias_campanha = campanha.validade_ticket_dias
    dias_validade = int(getattr(loja, "nrdiavalidade", 0) or 0) if loja else 0
    controla_validade = (
        (getattr(loja, "idvalidadeprod", "S") or "S").upper() == "S"
        if loja
        else True
    )
    data_expira = (
        agora.date() + timedelta(days=dias_campanha or dias_validade)
        if dias_campanha or (controla_validade and dias_validade > 0)
        else None
    )
    carrinho = Carrinho(organizacao_id=campanha.organizacao_id, loja_id=campanha.loja_id, cliente_id=dados.cliente_id, sitcarrinho="ABERTO")
    db.add(carrinho); db.flush()
    venda = Venda(loja_id=campanha.loja_id, organizacao_id=campanha.organizacao_id, cliente_id=dados.cliente_id, carrinho_id=carrinho.carrinho_id, tipovenda="PRODUTO", dsplataforma="OUTROS", sitvenda="PENDENTE", totalvenda=0)
    db.add(venda); db.flush()
    from app.services.validade_evento_produto import evento_do_item
    evento_produto_id, fim_evento = evento_do_item(db, dados.cardapioitem_id)
    db.add(ItVenda(venda_id=venda.venda_id, tipoitem="PRODUTO", produto_id=campanha.produto_id, cardapioitem_id=dados.cardapioitem_id, beneficioprodutoresgate_id=resgate.beneficioprodutoresgate_id, qtitvenda=1, vrunititvenda=0, identregaitvenda="NAO", qrtokenitvenda=gerar_token_qr(), dtexpiraitvenda=data_expira, evento_produto_id=evento_produto_id, dtexpiraevento=fim_evento, consumo_inicio=campanha.consumo_inicio, consumo_fim=campanha.consumo_fim, consumo_dias=campanha.consumo_dias))
    # Cortesia não depende de gateway: é uma cobrança interna, já quitada e
    # de valor zero. Assim ela aparece corretamente na carteira e pode ser
    # cancelada sem consultar Asaas ou Mercado Pago.
    db.add(PagVenda(
        venda_id=venda.venda_id,
        dsmetodopag="CORTESIA",
        vrpagvenda=0,
        sitpagvenda="PAGO",
        idtransacaopagvenda=f"CORTESIA-{venda.venda_id}",
        dtconftranspagvenda=agora,
        reference_id=f"CORTESIA-{venda.venda_id}",
        provedor="CORTESIA",
    ))
    db.flush()
    # Não passa pela validação legada de cortesias do cardápio: esta campanha
    # tem vida própria e preserva o preço público do produto.
    venda.sitvenda = "PAGA"
    carrinho.sitcarrinho = "FECHADO"
    resgate.situacao = "USADO"
    resgate.venda_id = venda.venda_id
    db.commit()
    enviar_confirmacao_produtos_sem_bloquear(db, int(venda.venda_id))
    return {"ok": True, "venda_id": int(venda.venda_id), "mensagem": "Cortesia resgatada e disponível na sua carteira."}
