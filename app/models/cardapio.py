from sqlalchemy import BigInteger, Boolean, CHAR, Column, Date, DateTime, Enum, ForeignKey, Integer, Numeric, String, Time, UniqueConstraint, text

from app.database import Base


class CategoriaPadrao(Base):
    __tablename__ = "categoriapadrao"

    categoriapadrao_id = Column(BigInteger, primary_key=True, autoincrement=True)
    nmcategoria = Column(String(120), nullable=False, unique=True)
    nmcategoria_en = Column(String(120), nullable=True)
    dsicone = Column(String(50), nullable=True)
    sitcategoria = Column(String(10), nullable=False, server_default="ATIVA")
    idordcategoria = Column(BigInteger, nullable=False, server_default="1")
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))


class Cardapio(Base):
    __tablename__ = "cardapio"

    cardapio_id = Column(BigInteger, primary_key=True, autoincrement=True)
    organizacao_id = Column(BigInteger, nullable=False, index=True)
    evento_id = Column(BigInteger, ForeignKey("evento.evento_id", ondelete="RESTRICT"), nullable=True, unique=True)
    # O cardápio é um catálogo da empresa. A disponibilidade em cada loja é
    # registrada em CardapioLoja, para que um único catálogo possa ser
    # compartilhado sem copiar preços, promoções ou itens.
    nmcardapio = Column(String(120), nullable=False)
    tipocardapio = Column(Enum("PRINCIPAL", "ESPECIAL"), nullable=False, server_default="PRINCIPAL")
    sitcardapio = Column(Enum("ATIVO", "INATIVO"), nullable=False, server_default="ATIVO")
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))

class CardapioLoja(Base):
    __tablename__ = "cardapioloja"

    cardapioloja_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapio_id = Column(BigInteger, ForeignKey("cardapio.cardapio_id", ondelete="CASCADE"), nullable=False, index=True)
    loja_id = Column(BigInteger, ForeignKey("loja.loja_id"), nullable=False, index=True)
    sitassociacao = Column(Enum("ATIVA", "INATIVA"), nullable=False, server_default="ATIVA")
    vendas_habilitadas = Column(Boolean, nullable=False, server_default=text("1"))
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))

    __table_args__ = (UniqueConstraint("cardapio_id", "loja_id", name="uk_cardapioloja_cardapio_loja"),)


class CardapioPrecoLoja(Base):
    __tablename__ = "cardapioprecoloja"

    cardapioprecoloja_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapioloja_id = Column(BigInteger, ForeignKey("cardapioloja.cardapioloja_id", ondelete="CASCADE"), nullable=False, index=True)
    produto_id = Column(BigInteger, ForeignKey("produto.produto_id", ondelete="CASCADE"), nullable=False, index=True)
    vrpreco = Column(Numeric(10, 2), nullable=False)
    __table_args__ = (UniqueConstraint("cardapioloja_id", "produto_id", name="uk_cardapioprecoloja_produto"),)


class CardapioVersao(Base):
    __tablename__ = "cardapioversao"

    cardapioversao_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapio_id = Column(BigInteger, ForeignKey("cardapio.cardapio_id", ondelete="CASCADE"), nullable=False, index=True)
    nrversao = Column(Integer, nullable=False)
    statusversao = Column(Enum("RASCUNHO", "PROGRAMADA", "PUBLICADA", "SUBSTITUIDA", "CANCELADA"), nullable=False, server_default="RASCUNHO")
    dtiniciovigencia = Column(DateTime, nullable=True)
    dtfimvigencia = Column(DateTime, nullable=True)
    dtpublicacao = Column(DateTime, nullable=True)
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))

    __table_args__ = (UniqueConstraint("cardapio_id", "nrversao", name="uk_cardapioversao_numero"),)


class CardapioVersaoPrecoLoja(Base):
    __tablename__ = "cardapioversaoprecoloja"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapioversao_id = Column(BigInteger, ForeignKey("cardapioversao.cardapioversao_id", ondelete="CASCADE"), nullable=False)
    cardapioloja_id = Column(BigInteger, ForeignKey("cardapioloja.cardapioloja_id", ondelete="CASCADE"), nullable=False)
    produto_id = Column(BigInteger, ForeignKey("produto.produto_id", ondelete="CASCADE"), nullable=False)
    vrpreco = Column(Numeric(10, 2), nullable=False)
    __table_args__ = (UniqueConstraint("cardapioversao_id", "cardapioloja_id", "produto_id", name="uk_versao_loja_produto"),)


class CardapioVersaoCategoria(Base):
    __tablename__ = "cardapioversaocategoria"

    cardapioversaocategoria_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapioversao_id = Column(BigInteger, ForeignKey("cardapioversao.cardapioversao_id", ondelete="CASCADE"), nullable=False, index=True)
    categoria_id = Column(BigInteger, ForeignKey("categoriaorg.categoria_id"), nullable=False)
    idordcategoria = Column(Integer, nullable=False, server_default="1")

    __table_args__ = (UniqueConstraint("cardapioversao_id", "categoria_id", name="uk_cardapioversaocategoria"),)


class CardapioItem(Base):
    __tablename__ = "cardapioitem"

    cardapioitem_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapioversao_id = Column(BigInteger, ForeignKey("cardapioversao.cardapioversao_id", ondelete="CASCADE"), nullable=False, index=True)
    cardapioversaocategoria_id = Column(BigInteger, ForeignKey("cardapioversaocategoria.cardapioversaocategoria_id", ondelete="CASCADE"), nullable=False)
    produto_id = Column(BigInteger, ForeignKey("produto.produto_id"), nullable=False)
    vrpreco = Column(Numeric(10, 2), nullable=False)
    tipodesconto = Column(
        Enum("NENHUM", "PERCENTUAL", "VALOR", name="enum_tipodesconto_cardapioitem"),
        nullable=False,
        server_default="NENHUM",
    )
    vrdesconto = Column(Numeric(10, 2), nullable=False, server_default="0.00")
    dtinidesconto = Column(DateTime, nullable=True)
    dtfimdesconto = Column(DateTime, nullable=True)
    pccashback = Column(Numeric(5, 2), nullable=True)
    sititem = Column(Enum("ATIVO", "INATIVO"), nullable=False, server_default="ATIVO")
    idorditem = Column(Integer, nullable=False, server_default="1")
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))

    __table_args__ = (UniqueConstraint("cardapioversaocategoria_id", "produto_id", name="uk_cardapioitem_categoria_produto"),)


class CardapioProgramacao(Base):
    __tablename__ = "cardapioprogramacao"

    cardapioprogramacao_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapio_id = Column(BigInteger, ForeignKey("cardapio.cardapio_id", ondelete="CASCADE"), nullable=True, index=True)
    cardapioloja_id = Column(BigInteger, ForeignKey("cardapioloja.cardapioloja_id", ondelete="CASCADE"), nullable=True, index=True)
    diasemana = Column(Integer, nullable=True)
    dtinicio = Column(Date, nullable=True)
    dtfim = Column(Date, nullable=True)
    hrinicio = Column(Time, nullable=True)
    hrfim = Column(Time, nullable=True)
    sitprogramacao = Column(Enum("ATIVA", "INATIVA"), nullable=False, server_default="ATIVA")
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    dtultatu = Column(DateTime, nullable=True, server_onupdate=text("CURRENT_TIMESTAMP"))


class CardapioReajuste(Base):
    __tablename__ = "cardapioreajuste"

    cardapioreajuste_id = Column(BigInteger, primary_key=True, autoincrement=True)
    cardapioversao_id = Column(BigInteger, ForeignKey("cardapioversao.cardapioversao_id"), nullable=False, index=True)
    categoria_id = Column(BigInteger, ForeignKey("categoriaorg.categoria_id"), nullable=True)
    usuario_id = Column(BigInteger, ForeignKey("usuario.usuario_id"), nullable=False)
    tipoajuste = Column(Enum("PERCENTUAL", "VALOR"), nullable=False)
    operacao = Column(Enum("AUMENTO", "REDUCAO"), nullable=False)
    valorajuste = Column(Numeric(10, 2), nullable=False)
    arredondamento = Column(Integer, nullable=False, server_default="2")
    qtitensalterados = Column(Integer, nullable=False, server_default="0")
    dtcriacao = Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
