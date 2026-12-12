from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.core.security import get_operador_logado, get_usuario_logado
from app.database import get_db
from app.models.cardapio import CategoriaPadrao
from app.models.categoria import Categoria
from app.models.cardapio_padrao import ProdutoCategoriaOrg


router = APIRouter(tags=["Categorias de cardápio"])


class SelecaoCategoriasIn(BaseModel):
    categorias_padrao_ids: list[int] = Field(default_factory=list)


class CategoriaPersonalizadaIn(BaseModel):
    nmcategoria: str = Field(min_length=2, max_length=120)
    nmcategoria_en: str | None = Field(default=None, max_length=120)
    dsicone: str | None = Field(default="more_horiz", max_length=50)


class CategoriaPadraoSituacaoIn(BaseModel):
    sitcategoria: str = Field(max_length=10)


class CategoriaPadraoCreateIn(BaseModel):
    nmcategoria: str = Field(min_length=2, max_length=120)
    nmcategoria_en: str | None = Field(default=None, max_length=120)
    dsicone: str = Field(default="more_horiz", min_length=2, max_length=50)


def _saida_padrao(item: CategoriaPadrao) -> dict:
    return {
        "categoriapadrao_id": item.categoriapadrao_id,
        "nmcategoria": item.nmcategoria,
        "nmcategoria_en": item.nmcategoria_en,
        "dsicone": item.dsicone,
        "sitcategoria": item.sitcategoria,
        "idordcategoria": item.idordcategoria,
    }


@router.get("/admin/categorias-padrao")
def admin_listar_categorias_padrao(
    _: dict = Depends(get_operador_logado), db: Session = Depends(get_db)
):
    itens = db.query(CategoriaPadrao).order_by(
        CategoriaPadrao.idordcategoria, CategoriaPadrao.nmcategoria
    ).all()
    return [_saida_padrao(item) for item in itens]


@router.post("/admin/categorias-padrao", status_code=201)
def admin_criar_categoria_padrao(
    dados: CategoriaPadraoCreateIn,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    maior_ordem = db.query(CategoriaPadrao.idordcategoria).order_by(
        CategoriaPadrao.idordcategoria.desc()
    ).first()
    item = CategoriaPadrao(
        nmcategoria=dados.nmcategoria.strip(),
        nmcategoria_en=(dados.nmcategoria_en or '').strip() or None,
        dsicone=dados.dsicone.strip(),
        sitcategoria="ATIVA",
        idordcategoria=(int(maior_ordem[0]) + 1 if maior_ordem else 1),
    )
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Já existe uma categoria com esse nome.")
    db.refresh(item)
    return _saida_padrao(item)


@router.patch("/admin/categorias-padrao/{categoria_id}/situacao")
def admin_alterar_situacao_categoria_padrao(
    categoria_id: int,
    dados: CategoriaPadraoSituacaoIn,
    _: dict = Depends(get_operador_logado),
    db: Session = Depends(get_db),
):
    item = db.get(CategoriaPadrao, categoria_id)
    if not item:
        raise HTTPException(404, "Categoria padrão não encontrada.")
    situacao = dados.sitcategoria.strip().upper()
    if situacao not in {"ATIVA", "INATIVA"}:
        raise HTTPException(422, "A situação deve ser ATIVA ou INATIVA.")
    item.sitcategoria = situacao
    db.commit()
    db.refresh(item)
    return _saida_padrao(item)


def _validar_organizacao(payload: dict, organizacao_id: int) -> None:
    try:
        organizacao_login = int(payload["organizacao_id"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(403, "Organização não identificada no login.")
    if organizacao_login != organizacao_id:
        raise HTTPException(403, "Acesso negado para esta organização.")


def _saida(item: Categoria) -> dict:
    return {
        "categoria_id": item.categoria_id,
        "organizacao_id": item.organizacao_id,
        "categoriapadrao_id": item.categoriapadrao_id,
        "nmcategoria": item.nmcategoria,
        "nmcategoria_en": item.nmcategoria_en,
        "dsicone": item.dsicone,
        "sitcategoria": item.sitcategoria,
        "idordcategoria": item.idordcategoria,
    }


@router.get("/categorias-padrao")
def listar_padrao(db: Session = Depends(get_db)):
    itens = db.query(CategoriaPadrao).filter(
        CategoriaPadrao.sitcategoria == "ATIVA"
    ).order_by(CategoriaPadrao.idordcategoria, CategoriaPadrao.nmcategoria).all()
    return [
        {
            "categoriapadrao_id": item.categoriapadrao_id,
            "nmcategoria": item.nmcategoria,
            "nmcategoria_en": item.nmcategoria_en,
            "dsicone": item.dsicone,
            "idordcategoria": item.idordcategoria,
        }
        for item in itens
    ]


@router.get("/organizacoes/{organizacao_id}/categorias")
def listar_organizacao(organizacao_id: int, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _validar_organizacao(payload, organizacao_id)
    itens = db.query(Categoria).filter(
        Categoria.organizacao_id == organizacao_id
    ).order_by(Categoria.idordcategoria, Categoria.nmcategoria).all()
    return [_saida(item) for item in itens]


@router.post("/organizacoes/{organizacao_id}/categorias/selecionar")
def selecionar_padrao(organizacao_id: int, dados: SelecaoCategoriasIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _validar_organizacao(payload, organizacao_id)
    ids = set(dados.categorias_padrao_ids)
    padroes = db.query(CategoriaPadrao).filter(
        CategoriaPadrao.categoriapadrao_id.in_(ids),
        CategoriaPadrao.sitcategoria == "ATIVA",
    ).all() if ids else []
    if len(padroes) != len(ids):
        raise HTTPException(422, "Uma ou mais categorias padrão são inválidas.")
    existentes = {
        item.categoriapadrao_id: item
        for item in db.query(Categoria).filter(
            Categoria.organizacao_id == organizacao_id,
            Categoria.categoriapadrao_id.isnot(None),
        ).all()
    }
    for item in existentes.values():
        item.sitcategoria = "ATIVA" if item.categoriapadrao_id in ids else "INATIVA"
    for padrao in padroes:
        if padrao.categoriapadrao_id not in existentes:
            db.add(Categoria(
                organizacao_id=organizacao_id,
                categoriapadrao_id=padrao.categoriapadrao_id,
                nmcategoria=padrao.nmcategoria,
                nmcategoria_en=padrao.nmcategoria_en,
                dsicone=padrao.dsicone,
                sitcategoria="ATIVA",
                idordcategoria=padrao.idordcategoria,
            ))
    db.commit()
    return listar_organizacao(organizacao_id, payload, db)


@router.post("/organizacoes/{organizacao_id}/categorias", status_code=201)
def criar_personalizada(organizacao_id: int, dados: CategoriaPersonalizadaIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _validar_organizacao(payload, organizacao_id)
    nome = dados.nmcategoria.strip()
    if db.query(Categoria).filter(
        Categoria.organizacao_id == organizacao_id,
        Categoria.nmcategoria == nome,
    ).first():
        raise HTTPException(409, "Já existe uma categoria com este nome na organização.")
    proxima_ordem = db.query(Categoria).filter(Categoria.organizacao_id == organizacao_id).count() + 1
    item = Categoria(
        organizacao_id=organizacao_id,
        nmcategoria=nome,
        nmcategoria_en=(dados.nmcategoria_en or '').strip() or None,
        dsicone=dados.dsicone or "more_horiz",
        sitcategoria="ATIVA",
        idordcategoria=proxima_ordem,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _saida(item)


@router.patch("/organizacoes/{organizacao_id}/categorias/{categoria_id}")
def editar_personalizada(
    organizacao_id: int,
    categoria_id: int,
    dados: CategoriaPersonalizadaIn,
    payload=Depends(get_usuario_logado),
    db: Session=Depends(get_db),
):
    _validar_organizacao(payload, organizacao_id)
    item = db.query(Categoria).filter(
        Categoria.organizacao_id == organizacao_id,
        Categoria.categoria_id == categoria_id,
    ).first()
    if item is None:
        raise HTTPException(404, "Categoria não encontrada nesta organização.")
    if item.categoriapadrao_id is not None:
        raise HTTPException(
            409,
            "Categorias importadas das padrão não podem ter nome ou ícone alterados.",
        )

    nome = dados.nmcategoria.strip()
    duplicada = db.query(Categoria).filter(
        Categoria.organizacao_id == organizacao_id,
        Categoria.nmcategoria == nome,
        Categoria.categoria_id != categoria_id,
    ).first()
    if duplicada:
        raise HTTPException(409, "Já existe uma categoria com este nome na organização.")

    item.nmcategoria = nome
    if 'nmcategoria_en' in dados.model_fields_set:
        item.nmcategoria_en = (dados.nmcategoria_en or '').strip() or None
    item.dsicone = (dados.dsicone or "more_horiz").strip()
    db.commit()
    db.refresh(item)
    return _saida(item)


@router.patch("/organizacoes/{organizacao_id}/categorias/{categoria_id}/situacao")
def alterar_situacao_categoria_organizacao(
    organizacao_id: int,
    categoria_id: int,
    dados: CategoriaPadraoSituacaoIn,
    payload=Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    _validar_organizacao(payload, organizacao_id)
    item = db.query(Categoria).filter(
        Categoria.organizacao_id == organizacao_id,
        Categoria.categoria_id == categoria_id,
    ).first()
    if item is None:
        raise HTTPException(404, "Categoria não encontrada nesta organização.")
    situacao = dados.sitcategoria.strip().upper()
    if situacao not in {"ATIVA", "INATIVA"}:
        raise HTTPException(422, "A situação deve ser ATIVA ou INATIVA.")
    item.sitcategoria = situacao
    db.commit()
    db.refresh(item)
    return _saida(item)


@router.delete("/organizacoes/{organizacao_id}/categorias/{categoria_id}")
def excluir_categoria_organizacao(
    organizacao_id: int,
    categoria_id: int,
    payload=Depends(get_usuario_logado),
    db: Session = Depends(get_db),
):
    _validar_organizacao(payload, organizacao_id)
    item = db.query(Categoria).filter(
        Categoria.organizacao_id == organizacao_id,
        Categoria.categoria_id == categoria_id,
    ).first()
    if not item:
        raise HTTPException(404, "Categoria não encontrada.")
    if db.query(ProdutoCategoriaOrg).filter(ProdutoCategoriaOrg.categoria_id == categoria_id).first():
        raise HTTPException(
            409,
            "Não é possível apagar esta categoria: existem produtos vinculados. "
            "Altere a categoria desses produtos antes de tentar novamente.",
        )
    try:
        db.delete(item)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Esta categoria está em uso e não pode ser apagada.")
    return {"mensagem": "Categoria apagada com sucesso."}
