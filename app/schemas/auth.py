# app/schemas/auth.py
from pydantic import BaseModel, EmailStr, Field, StringConstraints, model_validator
from typing import Annotated, Literal, Optional

class ClienteRegister(BaseModel):
    nmcliente   : str = Field(min_length=3, max_length=120)
    emailcliente: EmailStr
    senhahashcli: str = Field(min_length=6, max_length=72)
    nrtelcliente: Optional[str] = None
    # CPF é coletado na etapa de pagamento, quando for necessário para o PSP.
    nrcpfcliente: Optional[str] = Field(default=None, max_length=15)
    endcliente: Optional[str] = Field(default=None, max_length=150)
    nrendcliente: Optional[str] = Field(default=None, max_length=20)
    complcliente: Optional[str] = Field(default=None, max_length=80)
    bairrocliente: Optional[str] = Field(default=None, max_length=80)
    cepcliente: Optional[str] = Field(default=None, max_length=10)
    cidadecliente: Optional[str] = Field(default=None, max_length=100)
    ufcliente: Optional[str] = Field(default=None, max_length=2)

class ClienteLogin(BaseModel):
    email: EmailStr
    senha: str = Field(min_length=6, max_length=72)


class ClienteLoginSocial(BaseModel):
    provedor: Literal['google', 'apple']
    id_token: Optional[str] = Field(default=None, min_length=20, max_length=12000)
    access_token: Optional[str] = Field(default=None, min_length=20, max_length=12000)
    authorization_code: Optional[str] = Field(default=None, max_length=2000)

class UserLogin(BaseModel):
    email: EmailStr | None = None
    identificacao: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=64, pattern=r"^[a-zA-Z0-9]+-[a-zA-Z0-9]+-[0-9]+$"),
    ] | None = None
    senha: str = Field(min_length=4, max_length=72)

    @model_validator(mode="after")
    def validar_login(self):
        if (self.email is None) == (self.identificacao is None):
            raise ValueError("Informe o e-mail ou a identificação.")
        return self

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

class ClientePublic(BaseModel):
    cliente_id: int
    nmcliente: str
    emailcliente: EmailStr
    emailconf: str  # "S" / "N"
class EsqueciSenhaUsuarioRequest(BaseModel):
    email: EmailStr

class RedefinirSenhaUsuarioRequest(BaseModel):
    email: EmailStr
    codigo: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    nova_senha: str = Field(min_length=6, max_length=72)
