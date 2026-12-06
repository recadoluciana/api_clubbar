"""Vínculo do comprador à conta do vendedor; nenhum dado de cartão é armazenado."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, UniqueConstraint, func

from app.database import Base


class ClienteMercadoPago(Base):
    __tablename__ = 'cliente_mercadopago'

    cliente_id = Column(BigInteger, ForeignKey('cliente.cliente_id'), primary_key=True)
    lojamercadopago_id = Column(BigInteger, ForeignKey('lojamercadopago.lojamercadopago_id'), primary_key=True)
    customer_id = Column(String(128), nullable=False)
    dtcriacao = Column(DateTime, nullable=False, server_default=func.current_timestamp())
    __table_args__ = (UniqueConstraint('lojamercadopago_id', 'customer_id', name='uq_cliente_mp_customer'),)
