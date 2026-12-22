from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    field_validator,
)
from app.utils.documento import normalizar_cpf_cnpj, validar_documento_acesso


TipoParceiro = Literal[
    "BAR",
    "CASA_NOTURNA",
    "PRODUTOR_EVENTOS",
    "CASA_EVENTOS",
    "RESTAURANTE",
    "CONVENIENCIA",
    "HAMBURGUERIA",
    "PIZZARIA",
    "LANCHONETE",
]


TipoVendaLead = Literal[
    "PRODUTOS",
    "INGRESSOS",
    "AMBOS",
]

StatusLeadEstabelecimentoSchema = Literal[
    "NOVO",
    "CONTATADO",
    "NEGOCIANDO",
    "ACEITOU_PARCERIA",
    "CONVERTIDO",
    "RECUSOU_PARCERIA",
]


class ConverterLeadParceiroIn(BaseModel):
    leadestabelecimento_id: int | None = Field(default=None, gt=0)
    organizacao_id_destino: int | None = Field(default=None, gt=0)
    tipo_loja: TipoParceiro
    email_responsavel: EmailStr
    taxa_produtos: float = Field(default=5, ge=0, le=100)
    taxa_ingressos: float = Field(default=10, ge=0, le=100)
    titularfinanceiro_id: int | None = Field(default=None, gt=0)


class LeadEstabelecimentoCreate(BaseModel):
    nmestabelecimento: str = Field(min_length=2, max_length=160)
    nmresponsavel: str | None = Field(default=None, max_length=120)
    telefone_responsavel: str | None = Field(default=None, max_length=30)
    email_responsavel: EmailStr | None = None
    tipo: TipoParceiro
    tipovenda: TipoVendaLead = "AMBOS"
    cpfcnpj: str = Field(min_length=11, max_length=18)
    telefone: str | None = Field(default=None, min_length=10, max_length=30)
    email: EmailStr | None = None
    estado_id: int = Field(gt=0)
    cidade_id: int = Field(gt=0)
    cep: str | None = Field(default=None, max_length=9)
    endereco: str | None = Field(default=None, max_length=255)
    numero: str | None = Field(default=None, max_length=20)
    complemento: str | None = Field(default=None, max_length=120)
    bairro: str | None = Field(default=None, max_length=120)
    mensagem: str | None = Field(default=None, max_length=1000)

    @field_validator("cpfcnpj")
    @classmethod
    def normalizar_documento_obrigatorio(cls, valor: str) -> str:
        try:
            documento = validar_documento_acesso(valor)
            if not documento:
                raise ValueError("Informe o CPF ou CNPJ do estabelecimento.")
            return documento
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("telefone", "telefone_responsavel", "cep")
    @classmethod
    def somente_numeros_opcional(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        numeros = "".join(caractere for caractere in valor if caractere.isdigit())
        return numeros or None

    @field_validator("email", "email_responsavel")
    @classmethod
    def normalizar_email_estabelecimento(cls, valor: EmailStr | None) -> str | None:
        return str(valor).strip().lower() if valor is not None else None


class LeadEstabelecimentoUpdate(LeadEstabelecimentoCreate):
    # As taxas podem ser negociadas por estabelecimento antes da assinatura.
    # Elas são opcionais para manter compatibilidade com as edições do portal,
    # que não alteram condições comerciais.
    vrtaxaprod: float | None = Field(default=None, ge=0, le=100)
    vrtaxaing: float | None = Field(default=None, ge=0, le=100)
    vrtaxaminimaingresso: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    vranuidade: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    vrmensalidade: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    prazo_anuidade_meses: int | None = Field(default=None, ge=1, le=1200)
    prazo_mensalidade_meses: int | None = Field(default=None, ge=1, le=1200)
    prazo_taxa_produtos_meses: int | None = Field(default=None, ge=1, le=1200)


class LeadEstabelecimentoOut(BaseModel):
    leadestabelecimento_id: int
    leadparceiro_id: int
    nmestabelecimento: str
    nmresponsavel: str | None = None
    telefone_responsavel: str | None = None
    email_responsavel: str | None = None
    tipo: TipoParceiro
    tipovenda: TipoVendaLead
    cpfcnpj: str | None = None
    documento_conferido: bool = False
    nome_titular_conferido: str | None = None
    telefone: str | None = None
    email: str | None = None
    estado_id: int | None = None
    cidade_id: int | None = None
    cep: str | None = None
    endereco: str | None = None
    numero: str | None = None
    complemento: str | None = None
    bairro: str | None = None
    mensagem: str | None = None
    status: StatusLeadEstabelecimentoSchema
    vrtaxaprod: float
    vrtaxaing: float
    vrtaxaminimaingresso: float
    vranuidade: float | None = None
    vrmensalidade: float | None = None
    prazo_anuidade_meses: int | None = None
    prazo_mensalidade_meses: int | None = None
    prazo_taxa_produtos_meses: int | None = None
    contrato_assinado: bool = False
    inicio_operacao: date | None = None
    regra_inicio_prazos: str | None = None
    condicoes_posteriores: list[str] = Field(default_factory=list)
    condicoes_posteriores_propostas: bool = False
    dtcriacao: datetime
    dtaceite: datetime | None = None
    dtconversao: datetime | None = None

    class Config:
        from_attributes = True

class LeadEstabelecimentoNovo(LeadEstabelecimentoCreate):
    estado_id: int = Field(gt=0)
    cidade_id: int = Field(gt=0)
    cep: str = Field(pattern=r"^\d{8}$")
    endereco: str = Field(min_length=1, max_length=255)
    numero: str = Field(min_length=1, max_length=20)
    bairro: str = Field(min_length=1, max_length=120)

    @field_validator("cep", mode="before")
    @classmethod
    def normalizar_cep_obrigatorio(cls, valor: str | None) -> str | None:
        return "".join(caractere for caractere in valor if caractere.isdigit()) if isinstance(valor, str) else valor


class LeadEstabelecimentoCadastro(LeadEstabelecimentoNovo):
    cpfcnpj: str = Field(min_length=11, max_length=18)

    @field_validator("cpfcnpj")
    @classmethod
    def documento_obrigatorio(cls, valor: str | None) -> str:
        try:
            documento = validar_documento_acesso(valor)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        if not documento:
            raise ValueError("Informe o CPF ou CNPJ do estabelecimento.")
        return documento


class LeadParceiroCreate(BaseModel):
    nmresponsavel: str = Field(
        ...,
        min_length=3,
        max_length=120,
    )

    nmorganizacao: str = Field(min_length=1, max_length=160)

    telefone: str = Field(
        ...,
        min_length=10,
        max_length=30,
    )

    email: EmailStr

    estabelecimentos: list[LeadEstabelecimentoCadastro] = Field(min_length=1, max_length=20)

    @field_validator(
        "nmresponsavel",
    )
    @classmethod
    def validar_textos_obrigatorios(
        cls,
        valor: str,
    ) -> str:
        texto = valor.strip()

        if not texto:
            raise ValueError(
                "O campo não pode ficar vazio."
            )

        return texto

    @field_validator("telefone")
    @classmethod
    def validar_telefone(
        cls,
        valor: str,
    ) -> str:
        numeros = "".join(
            caractere
            for caractere in valor
            if caractere.isdigit()
        )

        if len(numeros) not in (10, 11):
            raise ValueError(
                "Informe um telefone válido com DDD."
            )

        return numeros

    @field_validator("email")
    @classmethod
    def normalizar_email(
        cls,
        valor: EmailStr,
    ) -> str:
        return str(valor).strip().lower()

    @field_validator("nmorganizacao")
    @classmethod
    def normalizar_organizacao(cls, valor: str | None) -> str | None:
        if not valor or not valor.strip():
            raise ValueError("Informe o nome do grupo ou empresa.")
        return valor.strip()


class LeadParceiroUpdate(BaseModel):
    nmresponsavel: str | None = Field(
        default=None,
        min_length=3,
        max_length=120,
    )

    tipo: TipoParceiro | None = None

    tipovenda: TipoVendaLead | None = None

    telefone: str | None = Field(
        default=None,
        min_length=10,
        max_length=30,
    )

    email: EmailStr | None = None
    mensagem: str | None = Field(default=None, max_length=1000)

    @field_validator("nmresponsavel")
    @classmethod
    def normalizar_responsavel(
        cls,
        valor: str | None,
    ) -> str | None:
        if valor is None:
            return None

        texto = valor.strip()

        if not texto:
            raise ValueError(
                "Informe o nome do responsável."
            )

        return texto

    @field_validator("telefone")
    @classmethod
    def validar_telefone_update(
        cls,
        valor: str | None,
    ) -> str | None:
        if valor is None:
            return None

        numeros = "".join(
            caractere
            for caractere in valor
            if caractere.isdigit()
        )

        if len(numeros) not in (10, 11):
            raise ValueError(
                "Informe um telefone válido com DDD."
            )

        return numeros

    @field_validator("email")
    @classmethod
    def normalizar_email_update(
        cls,
        valor: EmailStr | None,
    ) -> str | None:
        if valor is None:
            return None

        return str(valor).strip().lower()


class LeadParceiroOut(BaseModel):
    leadparceiro_id: int

    nmresponsavel: str
    nmorganizacao: str | None = None
    nmestabelecimento: str

    tipo: TipoParceiro

    tipovenda: TipoVendaLead

    telefone: str
    email: str

    estado_id: int | None = None
    cidade_id: int | None = None

    nmestado: str
    sgestado: str
    nmcidade: str

    mensagem: str | None = None

    # Resumo calculado a partir dos estabelecimentos; nao e armazenado no lead.
    status: StatusLeadEstabelecimentoSchema

    dtcriacao: datetime
    dtultatu: datetime | None = None

    dias_espera: int
    aguardando_resposta: bool = False
    estabelecimentos: list[LeadEstabelecimentoOut] = Field(default_factory=list)

    class Config:
        from_attributes = True

class LeadParceiroCadastroOut(LeadParceiroOut):
    acesso_portal: str | None = None
