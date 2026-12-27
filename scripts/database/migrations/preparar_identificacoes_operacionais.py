"""Prepara os identificadores dos usuários operacionais."""

from sqlalchemy import bindparam, inspect, select, update
from sqlalchemy.engine import Connection

from app.database import engine
from app.models.loja import Loja
from app.models.usuario import Usuario
from app.services.usuarios_operacionais import (
    CARGOS_COM_IDENTIFICACAO,
    gerar_identificacao_operacional,
)


def preencher_identificacoes(conexao: Connection) -> int:
    usuarios = Usuario.__table__
    lojas = Loja.__table__
    pendentes = conexao.execute(
        select(usuarios.c.usuario_id, usuarios.c.dscargo, lojas.c.nmloja)
        .outerjoin(lojas, lojas.c.loja_id == usuarios.c.loja_id)
        .where(
            usuarios.c.dscargo.in_(CARGOS_COM_IDENTIFICACAO),
            usuarios.c.identificacao.is_(None),
        )
        .with_for_update()
    ).all()
    if pendentes:
        conexao.execute(
            update(usuarios)
            .where(usuarios.c.usuario_id == bindparam("id_operacional"))
            .values(identificacao=bindparam("identificacao_gerada")),
            [
                {
                    "id_operacional": usuario_id,
                    "identificacao_gerada": gerar_identificacao_operacional(
                        cargo, nome_loja or "", usuario_id,
                    ),
                }
                for usuario_id, cargo, nome_loja in pendentes
            ],
        )
    return len(pendentes)


def preparar_identificacoes() -> int:
    with engine.begin() as conexao:
        colunas = inspect(conexao).get_columns("usuario")
        if not any(coluna["name"] == "identificacao" for coluna in colunas):
            conexao.exec_driver_sql(
                "ALTER TABLE usuario MODIFY COLUMN emailuser VARCHAR(200) NULL, "
                "ADD COLUMN identificacao VARCHAR(64) NULL, "
                "ADD UNIQUE KEY uk_usuario_identificacao (identificacao)"
            )

    with engine.begin() as conexao:
        return preencher_identificacoes(conexao)


if __name__ == "__main__":
    print(f"Identificações geradas: {preparar_identificacoes()}")
