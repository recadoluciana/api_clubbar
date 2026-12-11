from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, String
from app.database import Base


class LembreteFichaConfig(Base):
    __tablename__ = 'lembrete_ficha_config'
    loja_id = Column(BigInteger, ForeignKey('loja.loja_id'), primary_key=True)
    email = Column(Boolean, nullable=False, default=False)
    push = Column(Boolean, nullable=False, default=False)
    ativado_em = Column(DateTime, nullable=True)


class LembreteFichaTentativa(Base):
    __tablename__ = 'lembrete_ficha_tentativa'
    loja_id = Column(BigInteger, ForeignKey('loja.loja_id'), primary_key=True)
    cliente_id = Column(BigInteger, ForeignKey('cliente.cliente_id'), primary_key=True)
    canal = Column(String(10), primary_key=True)
    tentado_em = Column(DateTime, nullable=False)
    situacao = Column(String(20), nullable=False)
