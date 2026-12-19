from pydantic import BaseModel, Field, EmailStr
from typing import Optional


class ClientePerfilUpdate(BaseModel):
    nmcliente: str = Field(min_length=3, max_length=120)
    nrtelcliente: Optional[str] = Field(default=None, max_length=15)
    nrcpfcliente: Optional[str] = Field(default=None, max_length=15)
    endcliente: Optional[str] = Field(default=None, max_length=150)
    nrendcliente: Optional[str] = Field(default=None, max_length=20)
    complcliente: Optional[str] = Field(default=None, max_length=80)
    bairrocliente: Optional[str] = Field(default=None, max_length=80)
    cepcliente: Optional[str] = Field(default=None, max_length=10)
    cidadecliente: Optional[str] = Field(default=None, max_length=100)
    ufcliente: Optional[str] = Field(default=None, max_length=2)
    idcidadeibge: Optional[int] = None


class ClienteCpfInicial(BaseModel):
    nrcpfcliente: str = Field(pattern=r'^[0-9]{11}$')


class ClienteEnderecoCobrancaUpdate(BaseModel):
    endcliente: str = Field(min_length=2, max_length=150)
    nrendcliente: str = Field(min_length=1, max_length=20)
    complcliente: Optional[str] = Field(default=None, max_length=80)
    bairrocliente: str = Field(min_length=2, max_length=80)
    cepcliente: str = Field(min_length=8, max_length=10)
    cidadecliente: str = Field(min_length=2, max_length=100)
    ufcliente: str = Field(min_length=2, max_length=2)


class AlterarSenhaClienteRequest(BaseModel):
    senha_atual: str = Field(min_length=1)
    nova_senha: str = Field(min_length=6, max_length=100)


class ExcluirContaClienteRequest(BaseModel):
    primeiro_nome: Optional[str] = Field(default=None, min_length=1, max_length=120)
    senha_atual: Optional[str] = Field(default=None, min_length=1, max_length=100)


class EsqueciSenhaRequest(BaseModel):
    email: EmailStr
