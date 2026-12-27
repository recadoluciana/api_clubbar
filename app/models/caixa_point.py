from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Integer, JSON, String
from sqlalchemy.dialects.mysql import DATETIME

from app.database import Base


class CaixaTerminalPoint(Base):
    __tablename__ = "caixa_terminal_point"

    loja_id = Column(BigInteger, ForeignKey("loja.loja_id"), primary_key=True)
    lojamercadopago_id = Column(BigInteger, ForeignKey("lojamercadopago.lojamercadopago_id"), nullable=False)
    terminal_id = Column(String(120), unique=True, nullable=False)
    mp_store_id = Column(String(40), nullable=False)
    mp_pos_id = Column(String(40), nullable=False)


class CaixaTerminalPointHistorico(Base):
    __tablename__ = "caixa_terminal_point_historico"
    __table_args__ = (
        Index("ix_point_historico_loja_fim", "loja_id", "dtfim"),
        Index("ix_point_historico_conta_fim", "lojamercadopago_id", "dtfim"),
        {"mysql_engine": "InnoDB"},
    )

    historico_id = Column(BigInteger, primary_key=True, autoincrement=True)
    loja_id = Column(BigInteger, ForeignKey("loja.loja_id"), nullable=False)
    lojamercadopago_id = Column(BigInteger, ForeignKey("lojamercadopago.lojamercadopago_id"), nullable=False)
    terminal_id = Column(String(120), nullable=False)
    mp_store_id = Column(String(40), nullable=False)
    mp_pos_id = Column(String(40), nullable=False)
    dtinicio = Column(DateTime().with_variant(DATETIME(fsp=6), "mysql"), nullable=True)
    dtfim = Column(DateTime().with_variant(DATETIME(fsp=6), "mysql"), nullable=True)


class CaixaEstoque(Base):
    __tablename__ = "caixa_estoque"

    loja_id = Column(BigInteger, ForeignKey("loja.loja_id"), primary_key=True)
    produto_id = Column(BigInteger, ForeignKey("produto.produto_id"), primary_key=True)
    saldo = Column(Integer, nullable=False)
    reservado = Column(Integer, nullable=False, server_default="0")


class CaixaPagamentoPoint(Base):
    __tablename__ = "caixa_pagamento_point"

    checkout_id = Column(
        BigInteger, ForeignKey("checkout_mercadopago.checkout_mercadopago_id"), primary_key=True,
    )
    usuario_id = Column(BigInteger, nullable=False, index=True)
    terminal_id = Column(String(120), nullable=False)
    ultimo_envio = Column(DateTime, nullable=False)
    itens = Column(JSON, nullable=False)


class CaixaImpressaoPoint(Base):
    __tablename__ = "caixa_impressao_point"
    __table_args__ = {"mysql_engine": "InnoDB"}

    itvenda_id = Column(BigInteger, ForeignKey("itvenda.itvenda_id"), primary_key=True)
    checkout_id = Column(
        BigInteger, ForeignKey("caixa_pagamento_point.checkout_id"), nullable=False,
    )
    nome_produto = Column(String(100), nullable=False)
    tentar_em = Column(DateTime, nullable=True, index=True)
    tentativas = Column(Integer, nullable=False, default=0)
    acao_id = Column(String(120), nullable=True)
