from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Numeric, String, Text

from app.database import Base


class LojaStripe(Base):
    __tablename__ = 'loja_stripe'

    loja_id = Column(BigInteger, ForeignKey('loja.loja_id'), primary_key=True)
    titularfinanceiro_id = Column(BigInteger, ForeignKey('titularfinanceiro.titularfinanceiro_id'), nullable=False)
    conta = Column(String(64), nullable=False, index=True)
    producao = Column(Boolean, nullable=False)
    conectada = Column(Boolean, nullable=False)
    dominio_id = Column(String(64), nullable=True)


class CheckoutStripe(Base):
    __tablename__ = 'checkout_stripe'

    referencia = Column(String(36), primary_key=True)
    carrinho_id = Column(BigInteger, nullable=False, index=True)
    cliente_id = Column(BigInteger, nullable=False)
    loja_id = Column(BigInteger, nullable=False)
    titularfinanceiro_id = Column(BigInteger, nullable=False)
    conta = Column(String(64), nullable=False)
    producao = Column(Boolean, nullable=False)
    intent_id = Column(String(64), unique=True)
    metodo = Column(String(20), nullable=False, server_default='APPLE_PAY')
    status = Column(String(20), nullable=False)
    expira_em = Column(DateTime, nullable=False)
    itens_hash = Column(String(64), nullable=False)
    valor = Column(Numeric(10, 2), nullable=False)
    vrcashbackusado = Column(Numeric(10, 2), nullable=False, server_default='0')
    dadosentrega = Column(Text, nullable=True)
    percentual = Column(Numeric(10, 2), nullable=False)
    vrtaxaclubbar = Column(Numeric(10, 2), nullable=False)
    venda_id = Column(BigInteger, ForeignKey('venda.venda_id'), nullable=True)
