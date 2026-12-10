import enum

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, Enum, ForeignKey, Integer, Numeric, String, Text, text

from app.database import Base


class StatusLeadEstabelecimento(str, enum.Enum):
    NOVO = "NOVO"
    CONTATADO = "CONTATADO"
    NEGOCIANDO = "NEGOCIANDO"
    ACEITOU_PARCERIA = "ACEITOU_PARCERIA"
    CONVERTIDO = "CONVERTIDO"
    RECUSOU_PARCERIA = "RECUSOU_PARCERIA"


class LeadEstabelecimento(Base):
    __tablename__ = "leadestabelecimento"
    __table_args__ = (
        CheckConstraint("length(trim(cpfcnpj)) > 0", name="ck_leadestabelecimento_cpfcnpj_preenchido"),
    )

    leadestabelecimento_id = Column(BigInteger, primary_key=True, autoincrement=True)
    leadparceiro_id = Column(
        BigInteger,
        ForeignKey("leadparceiro.leadparceiro_id", ondelete="RESTRICT", onupdate="RESTRICT"),
        nullable=False,
        index=True,
    )
    nmestabelecimento = Column(String(160), nullable=False)
    nmresponsavel = Column(String(120), nullable=True)
    telefone_responsavel = Column(String(30), nullable=True)
    email_responsavel = Column(String(160), nullable=True)
    tipo = Column(String(30), nullable=False)
    tipovenda = Column(
        Enum("PRODUTOS", "INGRESSOS", "AMBOS", name="enum_leadestabelecimento_tipovenda"),
        nullable=False,
        server_default="AMBOS",
    )
    cpfcnpj = Column(String(14), nullable=False)
    documento_conferido = Column(String(14), nullable=True)
    nome_titular_conferido = Column(String(160), nullable=True)
    dtconferencia_documento = Column(DateTime, nullable=True)
    telefone = Column(String(30), nullable=True)
    email = Column(String(160), nullable=True)
    estado_id = Column(BigInteger, ForeignKey("estado.estado_id"), nullable=True)
    cidade_id = Column(BigInteger, ForeignKey("cidade.cidade_id"), nullable=True)
    cep = Column(String(9), nullable=True)
    endereco = Column(String(255), nullable=True)
    numero = Column(String(20), nullable=True)
    complemento = Column(String(120), nullable=True)
    bairro = Column(String(120), nullable=True)
    mensagem = Column(Text, nullable=True)
    status = Column(Enum(StatusLeadEstabelecimento), nullable=False, server_default=text("'NOVO'"), index=True)
    vrtaxaprod = Column(Numeric(10, 2), nullable=False, server_default="5")
    vrtaxaing = Column(Numeric(10, 2), nullable=False, server_default="10")
    vrtaxaminimaingresso = Column(Numeric(10, 2), nullable=False, server_default="2.99")
    vranuidade = Column(Numeric(10, 2), nullable=True)
    vrmensalidade = Column(Numeric(10, 2), nullable=True)
    prazo_anuidade_meses = Column(Integer, nullable=True)
    prazo_mensalidade_meses = Column(Integer, nullable=True)
    prazo_taxa_produtos_meses = Column(Integer, nullable=True)
    dtaceite = Column(DateTime, nullable=True)
    dtconversao = Column(DateTime, nullable=True)
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))
