from sqlalchemy import BigInteger, Column, ForeignKey, String, Text

from app.database import Base


class MercadoPagoDadosCartao(Base):
    __tablename__ = 'mercado_pago_dados_cartao'

    cliente_id = Column(BigInteger, ForeignKey('cliente.cliente_id', ondelete='CASCADE'), primary_key=True)
    conta_mp_id = Column(String(100), primary_key=True)
    customer_id = Column(String(128), primary_key=True)
    cartao_id = Column(String(128), primary_key=True)
    dados_criptografados = Column(Text, nullable=False)
