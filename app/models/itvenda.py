# app/models/itvenda.py
from sqlalchemy import (
    BigInteger, Column, DateTime, Enum, ForeignKey, Integer, Numeric, String, Date, Time
)
from sqlalchemy.sql import func

from datetime import datetime, timedelta

from app.database import Base


class ItVenda(Base):
    __tablename__ = "itvenda"

    itvenda_id = Column(BigInteger, primary_key=True, autoincrement=True)

    venda_id = Column(BigInteger, ForeignKey("venda.venda_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=False)
    tipoitem = Column(Enum("PRODUTO", "INGRESSO", name="tipoitemvenda_enum"), nullable=False)
    produto_id = Column(BigInteger, ForeignKey("produto.produto_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=True)
    cardapioitem_id = Column(BigInteger, ForeignKey("cardapioitem.cardapioitem_id", ondelete="SET NULL"), nullable=True)
    beneficioprodutoresgate_id = Column(BigInteger, ForeignKey("beneficioprodutoresgate.beneficioprodutoresgate_id"), nullable=True, index=True)
    beneficioprodutocampanha_id = Column(
        BigInteger,
        ForeignKey("beneficioprodutocampanha.beneficioprodutocampanha_id"),
        nullable=True,
        index=True,
    )

    grupo_compre_ganhe = Column(String(36), nullable=True, index=True)
    grupoitem_id = Column(BigInteger, ForeignKey('beneficioprodutogrupoitem.grupoitem_id'), nullable=True, index=True)
    qtitvenda = Column(Integer, nullable=False, server_default="1")
    vrunititvenda = Column(Numeric(10, 2), nullable=False)

    identregaitvenda = Column(Enum("SIM", "NAO", name="identregaitvenda_enum"), nullable=False, server_default="NAO")
    dtentregaitvenda = Column(DateTime, nullable=True)

    # Controle operacional do bar. Este fluxo é independente da baixa
    # tradicional de retirada (identregaitvenda), que continua preservada.
    idcontrolebar = Column(
        Enum("PENDENTE", "EM_PRODUCAO", "ENTREGUE", name="idcontrolebar_enum"),
        nullable=False,
        server_default="PENDENTE",
    )
    nrmesa = Column(String(50), nullable=True)
    nmretiradacontrolebar = Column(String(150), nullable=True)

    userentregaitvenda = Column(BigInteger, ForeignKey("usuario.usuario_id", ondelete="RESTRICT", onupdate="RESTRICT"), nullable=True)
    nmuserentregaitvenda = Column(String(100), nullable=True)

    dsobsitvenda = Column(String(255), nullable=True)
    qrtokenitvenda = Column(String(120), nullable=False, unique=True)

    dtcriacao = Column(DateTime, nullable=False, server_default=func.current_timestamp())

    dtexpiraitvenda = Column(Date, nullable=True)
    dtexpiraevento = Column(DateTime, nullable=True)
    evento_produto_id = Column(BigInteger, ForeignKey("evento.evento_id", ondelete="RESTRICT"), nullable=True)
    consumo_inicio = Column(Time, nullable=True)
    consumo_fim = Column(Time, nullable=True)
    consumo_dias = Column(String(13), nullable=True)
    
    nmparticipante = Column(String(150), nullable=True)
    cpfparticipante = Column(String(11), nullable=True)
    lote_id = Column(BigInteger, ForeignKey("eventolotesetor.lote_id"), nullable=True)
    lotepreco_id = Column(BigInteger, ForeignKey("eventolotesetorpreco.lotepreco_id"), nullable=True)
    modalidade_id = Column(BigInteger, ForeignKey("modalidadeingresso.modalidade_id", ondelete="RESTRICT"), nullable=True)
    beneficio_id = Column(BigInteger, ForeignKey("beneficioingresso.beneficio_id", ondelete="RESTRICT"), nullable=True)
    tipobeneficio = Column(String(30), nullable=True)
    nmmodalidadesnapshot = Column(String(100), nullable=True)
    nmbeneficiosnapshot = Column(String(100), nullable=True)

    pctaxaitvenda = Column(Numeric(5, 2), default=0)
    vrtaxaitvenda = Column(Numeric(10, 2), default=0)
    sititvenda = Column(
        Enum("ATIVO", "CANCELAMENTO_SOLICITADO", "CANCELADO", name="sititvenda_enum"),
        nullable=False,
        server_default="ATIVO",
    )
    dtcancelamento = Column(DateTime, nullable=True)
    vrreembolso = Column(Numeric(10, 2), nullable=True)
    idreembolso = Column(String(120), nullable=True)
    dtultatu = Column(DateTime, nullable=True, onupdate=func.current_timestamp())
