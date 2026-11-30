from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, Numeric, String
from sqlalchemy.sql import func

from app.database import Base


class ReembolsoProduto(Base):
    """Estado durável de um reembolso de item, inclusive durante falhas de rede."""
    __tablename__ = 'reembolso_produto'

    itvenda_id = Column(BigInteger, ForeignKey('itvenda.itvenda_id'), primary_key=True)
    venda_id = Column(BigInteger, ForeignKey('venda.venda_id'), nullable=False, index=True)
    pagamento_id = Column(String(120), nullable=False)
    situacao = Column(String(20), nullable=False, server_default='SOLICITADO')
    tentativa = Column(Integer, nullable=False, server_default='1')
    valor_gateway = Column(Numeric(10, 2), nullable=False)
    valor_cashback_usado = Column(Numeric(10, 2), nullable=False, server_default='0')
    valor_cashback_gerado = Column(Numeric(10, 2), nullable=False, server_default='0')
    id_reembolso_gateway = Column(String(120), nullable=True)
    dtcriacao = Column(DateTime, nullable=False, server_default=func.current_timestamp())
    dtconclusao = Column(DateTime, nullable=True)
