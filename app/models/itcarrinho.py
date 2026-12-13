from sqlalchemy import Column, BigInteger, Integer, String, DateTime, ForeignKey, Numeric, Boolean
from sqlalchemy.sql import func
from app.database import Base

class ItCarrinho(Base):
    __tablename__ = "itcarrinho"

    itcarrinho_id = Column(BigInteger, primary_key=True, autoincrement=True)
    carrinho_id = Column(BigInteger, ForeignKey("carrinho.carrinho_id"), nullable=False, index=True)
    produto_id = Column(BigInteger, ForeignKey("produto.produto_id"), nullable=False, index=True)
    cardapioitem_id = Column(
        BigInteger,
        ForeignKey("cardapioitem.cardapioitem_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    beneficioprodutoresgate_id = Column(BigInteger, ForeignKey("beneficioprodutoresgate.beneficioprodutoresgate_id"), nullable=True, index=True)
    beneficioprodutocampanha_id = Column(
        BigInteger,
        ForeignKey("beneficioprodutocampanha.beneficioprodutocampanha_id"),
        nullable=True,
        index=True,
    )
    produto_brinde_id = Column(BigInteger, ForeignKey("produto.produto_id"), nullable=True)
    grupoitem_id = Column(BigInteger, ForeignKey('beneficioprodutogrupoitem.grupoitem_id'), nullable=True, index=True)
    vrpreco_original = Column(Numeric(10, 2), nullable=True)
    vrpreco_antes_revisao = Column(Numeric(10, 2), nullable=True)
    preco_normal = Column(Boolean, nullable=False, server_default='0')
    vrunitario = Column(Numeric(10, 2), nullable=False)
    qtitcarrinho = Column(Integer, nullable=False, default=1)
    dsobsitcar = Column(String(255), nullable=True)
    dtcriacao = Column(DateTime, server_default=func.current_timestamp(), nullable=False)
    dtultatu = Column(DateTime, onupdate=func.current_timestamp(), nullable=True)
    lote_id = Column(BigInteger, ForeignKey("eventolotesetor.lote_id"), nullable=True)
    nmparticipante = Column(String(150), nullable=True)
    cpfparticipante = Column(String(11), nullable=True)
