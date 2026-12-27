import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

import main  # Registra os modelos e relacionamentos da API.
from app.core.security import hash_senha
from app.database import Base
from app.models.loja import Loja
from app.models.organizacao import Organizacao
from app.models.usuario import Usuario
from app.routers.auth import esqueci_senha_usuario, loginuser
from app.routers.usuarios import (
    atualizar_usuario_por_organizacao,
    criar_usuario_por_organizacao,
)
from app.schemas.auth import EsqueciSenhaUsuarioRequest, UserLogin
from app.schemas.usuario import UsuarioCreate, UsuarioUpdate
from scripts.database.migrations.preparar_identificacoes_operacionais import (
    preencher_identificacoes,
)


@compiles(BigInteger, "sqlite")
def _bigint_sqlite(_tipo, _compiler, **_kwargs):
    return "INTEGER"


ADMIN = {"role": "usuario", "dscargo": "ADMIN", "organizacao_id": 10}
SENHA = "senha-teste"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine, tables=[Organizacao.__table__, Loja.__table__, Usuario.__table__],
    )
    with Session(engine) as sessao:
        sessao.add(Organizacao(
            organizacao_id=10, nmorganizacao="Empresa de teste",
            emailorganizacao="contato@example.com", telorganizacao="11900000000",
        ))
        sessao.add(Loja(
            loja_id=20, organizacao_id=10, nmloja="Oh! Madalena",
            cpfcnpjloja="12345678901234",
        ))
        sessao.commit()
        yield sessao
    engine.dispose()


@pytest.mark.parametrize("cargo", ["BARMAN", "WAITER", "CASHIER", "TICKETMAN", "MOTOBOY"])
def test_cria_e_autentica_operacional_sem_email(db, cargo):
    usuario = criar_usuario_por_organizacao(
        10, UsuarioCreate(nmusuario="Pessoa operadora", dscargo=cargo, loja_id=20, senha=SENHA),
        ADMIN, db,
    )
    identificacao = f"{cargo.lower()}-om-{usuario.usuario_id}"
    assert usuario.identificacao == identificacao
    assert usuario.emailuser is None

    entrada = UserLogin(identificacao=f" {identificacao.upper()} ", senha=SENHA)
    retorno = loginuser(entrada, db)
    assert retorno["usuario_id"] == usuario.usuario_id
    assert retorno["dscargo"] == cargo
    assert retorno["emailuser"] is None
    assert retorno["identificacao"] == identificacao
    with pytest.raises(HTTPException) as erro:
        loginuser(UserLogin(identificacao=identificacao, senha="senha-errada"), db)
    assert erro.value.status_code == 401


def test_perfil_administrativo_continua_exigindo_email(db):
    campos = {"nmusuario": "Pessoa gestora", "dscargo": "ADMIN", "senha": SENHA}
    with pytest.raises(HTTPException) as erro:
        criar_usuario_por_organizacao(10, UsuarioCreate(**campos), ADMIN, db)
    assert erro.value.status_code == 422

    usuario = criar_usuario_por_organizacao(
        10, UsuarioCreate(**campos, emailuser="gestora@example.com"), ADMIN, db,
    )
    assert usuario.identificacao is None
    assert loginuser(UserLogin(email="gestora@example.com", senha=SENHA), db)["dscargo"] == "ADMIN"


def test_migracao_preserva_senha_email_legado_e_identificacao(db, monkeypatch):
    usuario = Usuario(
        organizacao_id=10, loja_id=20, nmusuario="Pessoa operadora",
        emailuser="tk1@om.com", dscargo="TICKETMAN", senhahashuser=hash_senha(SENHA),
    )
    db.add(usuario)
    db.commit()
    assert preencher_identificacoes(db.connection()) == 1
    db.commit()
    identificacao = usuario.identificacao
    assert preencher_identificacoes(db.connection()) == 0
    assert identificacao == f"ticketman-om-{usuario.usuario_id}"
    for entrada in (
        UserLogin(identificacao=identificacao, senha=SENHA),
        UserLogin(email="tk1@om.com", senha=SENHA),
    ):
        assert loginuser(entrada, db)["usuario_id"] == usuario.usuario_id

    def nao_enviar(*_args):
        pytest.fail("Um endereço operacional antigo não deve receber recuperação.")

    monkeypatch.setattr("app.routers.auth.enviar_email_codigo", nao_enviar)
    resposta = esqueci_senha_usuario(EsqueciSenhaUsuarioRequest(email="tk1@om.com"), db)
    assert "message" in resposta

    atualizado = atualizar_usuario_por_organizacao(
        10, usuario.usuario_id, UsuarioUpdate(dscargo="WAITER", nmusuario="Novo nome"),
        ADMIN, db,
    )
    assert atualizado.identificacao == identificacao
    with pytest.raises(HTTPException) as erro:
        atualizar_usuario_por_organizacao(
            10, usuario.usuario_id, UsuarioUpdate(dscargo="ADMIN", loja_id=None),
            ADMIN, db,
        )
    assert erro.value.status_code == 422
    atualizado = atualizar_usuario_por_organizacao(
        10, usuario.usuario_id,
        UsuarioUpdate(dscargo="ADMIN", loja_id=None, emailuser="novo@example.com"),
        ADMIN, db,
    )
    assert atualizado.emailuser == "novo@example.com"
    assert atualizado.identificacao is None
