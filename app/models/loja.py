from sqlalchemy import CheckConstraint, Column, BigInteger, String, DateTime, ForeignKey, ForeignKeyConstraint, UniqueConstraint, CHAR,Numeric,Integer
from sqlalchemy.sql import func
from app.database import Base

class Loja(Base):
    __tablename__ = "loja"

    loja_id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    organizacao_id = Column(BigInteger, ForeignKey("organizacao.organizacao_id"), nullable=False, index=True)
    leadestabelecimento_id = Column(
        BigInteger,
        ForeignKey("leadestabelecimento.leadestabelecimento_id"),
        nullable=True,
        unique=True,
        index=True,
    )
    titularfinanceiro_id = Column(
        BigInteger,
        ForeignKey("titularfinanceiro.titularfinanceiro_id"),
        nullable=True,
        index=True,
    )

    nmloja = Column(String(120), nullable=False)
    cpfcnpjloja = Column(String(14), nullable=False, index=True)
    cnpjraiz = Column(String(8), nullable=True, index=True)
    tipoestabelecimento = Column(String(10), nullable=True)
    nmrazaosocial = Column(String(160), nullable=True)
    endloja = Column(String(255))
    nrceploja = Column(String(9), nullable=True)
    nrendeloja = Column(String(20), nullable=True)
    complementoloja = Column(String(120), nullable=True)
    dsbairroloja = Column(String(120))
    dsinstaloja = Column(String(255))
    sitloja = Column(String(15), nullable=False, default="ATIVA")
    
    dsrefeloja = Column(String(255))

    nrdiavalidade = Column(BigInteger,nullable=False, default=90)
    idvalidadeprod = Column(CHAR(1), nullable=False, default="S")

    aberto24x7 = Column(CHAR(1), nullable=False, default="N")
    nrtelloja = Column(String(25))
    qtcpdloja = Column(Integer, nullable=True)

    dtcriacao = Column(DateTime, server_default=func.now(), nullable=False)

    cidade_id = Column(BigInteger, ForeignKey("cidade.cidade_id"), nullable=True)
    estado_id = Column(BigInteger, ForeignKey("estado.estado_id"), nullable=True)

    tipoloja = Column(String(30), nullable=True)
    atendimentofisico = Column(CHAR(1), nullable=False, default="S")
    vendaprodutos = Column(CHAR(1), nullable=False, default="S")
    vendaingressos = Column(CHAR(1), nullable=False, default="S")
    permiteentrega = Column(CHAR(1), nullable=False, default="N")
    
    dtultatu = Column(DateTime, onupdate=func.now())

    urllogoloja = Column(String(255), nullable=True)
    urlfachadaloja = Column(String(255), nullable=True)

    vrtaxaprod = Column(Numeric(10, 2), nullable=False, default=5)
    vrtaxaing = Column(Numeric(10, 2), nullable=False, default=10)
    vrtaxaminimaingresso = Column(Numeric(10, 2), nullable=False, default=2.99)
    vranuidade = Column(Numeric(10, 2), nullable=True)
    vrmensalidade = Column(Numeric(10, 2), nullable=True)
    prazo_anuidade_meses = Column(Integer, nullable=True)
    prazo_mensalidade_meses = Column(Integer, nullable=True)
    prazo_taxa_produtos_meses = Column(Integer, nullable=True)
    dtinicio_anuidade = Column(DateTime, nullable=True)
    dtinicio_mensalidade = Column(DateTime, nullable=True)
    dtinicio_taxa_produtos = Column(DateTime, nullable=True)
    # Novos estabelecimentos utilizam Mercado Pago como provedor padrão.
    # O recebimento continua condicionado à conexão do titular financeiro.
    provedor_pagamento = Column(String(20), nullable=False, default="MERCADO_PAGO", server_default="MERCADO_PAGO")
    
    __table_args__ = (
        CheckConstraint("length(trim(cpfcnpjloja)) > 0", name="ck_loja_cpfcnpj_preenchido"),
        UniqueConstraint("organizacao_id", "loja_id", name="uq_loja_org_loja"),
        ForeignKeyConstraint(
            ["organizacao_id", "titularfinanceiro_id"],
            [
                "titularfinanceiro.organizacao_id",
                "titularfinanceiro.titularfinanceiro_id",
            ],
            name="fk_loja_titular_org",
        ),
    )
