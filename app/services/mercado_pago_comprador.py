"""Dados de cobrança do cadastro autenticado, no formato de cada API."""
import re

from fastapi import HTTPException
from pydantic import BaseModel, EmailStr, Field, TypeAdapter, ValidationError

from app.models.cliente import Cliente


def _texto(valor: str | None) -> str:
    return (valor or "").strip()


def _digitos(valor: str | None) -> str:
    return re.sub(r"[^0-9]", "", valor or "")


_email_cartao = TypeAdapter(EmailStr)


class DadosCartao(BaseModel):
    email: EmailStr = Field(max_length=160)
    cpf: str = Field(min_length=11, max_length=11, pattern=r'^[0-9]{11}$')


def dados_pagador_cartao(cliente: Cliente, email: str | None, documento: str | None) -> tuple[dict, bool]:
    email_cliente = _texto(cliente.emailcliente).lower()
    cpf_cliente = _digitos(cliente.nrcpfcliente)
    email = _texto(email)
    cpf = _digitos(documento)
    if email:
        try:
            email = _email_cartao.validate_python(email).lower()
        except ValidationError as exc:
            raise HTTPException(422, 'Confira o e-mail informado para o cartão.') from exc
    if cpf and len(cpf) != 11:
        raise HTTPException(422, 'Informe o CPF do titular do cartão com 11 dígitos.')

    mesmo_pagador = (not email or email == email_cliente) and (not cpf or cpf == cpf_cliente)
    if mesmo_pagador:
        return dados_basicos(cliente), True
    pagador = {'email': email or email_cliente}
    if not pagador['email']:
        raise HTTPException(422, 'Informe o e-mail do titular do cartão.')
    if cpf:
        pagador['identification'] = {'type': 'CPF', 'number': cpf}
    return pagador, False


def dados_basicos(
    cliente: Cliente, documento_informado: str | None = None, *, cpf_obrigatorio: bool = False,
) -> dict:
    email = _texto(cliente.emailcliente).lower()
    if not email:
        raise HTTPException(422, "Confira o e-mail no seu cadastro antes de pagar.")
    cpf = _digitos(cliente.nrcpfcliente)
    informado = _digitos(documento_informado)
    if cpf and informado and informado != cpf:
        raise HTTPException(422, "O CPF informado no pagamento precisa corresponder ao CPF do seu cadastro.")
    if (informado or cpf_obrigatorio) and len(cpf) != 11:
        raise HTTPException(422, "Complete o CPF do seu cadastro antes de pagar.")

    dados = {"email": email}
    if len(cpf) == 11:
        dados["identification"] = {"type": "CPF", "number": cpf}
    nomes = cliente.nmcliente.split() if cliente.nmcliente else []
    if nomes:
        dados["first_name"] = nomes[0][:64]
    if len(nomes) > 1:
        dados["last_name"] = " ".join(nomes[1:])[:64]
    return dados


def dados_contato(cliente: Cliente, *, orders: bool) -> dict:
    dados: dict = {}
    telefone = _digitos(cliente.nrtelcliente)
    if len(telefone) in (12, 13) and telefone.startswith("55"):
        telefone = telefone[2:]
    if re.fullmatch(r"[1-9][0-9]{9,10}", telefone):
        dados["phone"] = {"area_code": telefone[:2], "number": telefone[2:]}

    cep = _digitos(cliente.cepcliente)
    rua = _texto(cliente.endcliente)
    numero = _texto(cliente.nrendcliente)
    if not (len(cep) == 8 and rua and numero):
        return dados
    base = {"zip_code": cep, "street_name": rua[:100]}
    if not orders:
        if re.fullmatch(r"[0-9]{1,10}", numero):
            dados["address"] = {**base, "street_number": int(numero)}
        elif numero.upper().replace(" ", "") in {"SN", "S/N"}:
            dados["address"] = {**base, "street_number": "S/N"}
        return dados

    bairro = _texto(cliente.bairrocliente)
    cidade = _texto(cliente.cidadecliente)
    uf = _texto(cliente.ufcliente).upper()
    if bairro and cidade and len(numero) <= 10 and re.fullmatch(r"[A-Z]{2}", uf):
        endereco = {
            **base,
            "street_number": numero,
            "neighborhood": bairro[:55],
            "city": cidade[:40],
            "state": uf,
        }
        complemento = _texto(cliente.complcliente)
        if complemento:
            endereco["complement"] = complemento[:60]
        dados["address"] = endereco
    return dados
