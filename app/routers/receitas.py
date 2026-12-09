from decimal import Decimal
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.core.permissoes_loja import validar_gerenciamento_organizacao
from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.produto import Produto
from app.models.organizacao import Organizacao
from app.models.receita import Receita, ReceitaIngrediente

router = APIRouter(prefix='/organizacoes/{organizacao_id}/receitas', tags=['Receitas'])


class ReceitaIn(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    tipo: Literal['GRUPO', 'RECEITA']
    pai_id: int | None = Field(default=None, gt=0)

    @model_validator(mode='after')
    def validar_nome(self):
        self.nome = self.nome.strip()
        if not self.nome:
            raise ValueError('Informe o nome.')
        return self


class IngredienteIn(BaseModel):
    produto_id: int | None = Field(default=None, gt=0)
    subreceita_id: int | None = Field(default=None, gt=0)
    quantidade: Decimal = Field(gt=0, max_digits=13, decimal_places=3)
    unidade: str = Field(min_length=1, max_length=30)

    @model_validator(mode='after')
    def validar_item(self):
        self.unidade = self.unidade.strip()
        if not self.unidade or ((self.produto_id is None) == (self.subreceita_id is None)):
            raise ValueError('Informe a unidade e um produto ou uma subreceita.')
        return self


class DetalhesReceitaIn(BaseModel):
    modo_preparo: str = Field(default='', max_length=20000)
    fotos: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode='after')
    def validar_fotos(self):
        if any(not foto.startswith('/uploads/produtos/produto_') or len(foto) > 255 for foto in self.fotos):
            raise ValueError('Foto inválida.')
        return self


def _autorizar(payload, organizacao_id):
    validar_gerenciamento_organizacao(payload, organizacao_id)
    if int(payload.get('organizacao_id') or 0) != organizacao_id:
        raise HTTPException(403, 'A organização não pertence ao usuário.')


def _item(db, organizacao_id, receita_id):
    item = db.query(Receita).filter_by(organizacao_id=organizacao_id, receita_id=receita_id).first()
    if item is None:
        raise HTTPException(404, 'Receita ou grupo não encontrado.')
    return item


def _serializar(item):
    return {'receita_id': item.receita_id, 'pai_id': item.pai_id, 'nome': item.nome, 'tipo': item.tipo,
            'modo_preparo': item.modo_preparo or '', 'fotos': json.loads(item.fotos_json or '[]')}


@router.patch('/{receita_id}/detalhes')
def alterar_detalhes(organizacao_id: int, receita_id: int, dados: DetalhesReceitaIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    item = _item(db, organizacao_id, receita_id)
    if item.tipo != 'RECEITA':
        raise HTTPException(422, 'Somente receitas possuem modo de preparo e fotos.')
    item.modo_preparo = dados.modo_preparo.strip()
    item.fotos_json = json.dumps(dados.fotos)
    db.commit()
    return _serializar(item)


def _bloquear_organizacao(db, organizacao_id):
    db.query(Organizacao).filter_by(organizacao_id=organizacao_id).with_for_update().first()


def _validar_pai(db, organizacao_id, pai_id, atual_id=None):
    visitados = set()
    while pai_id is not None:
        if pai_id == atual_id or pai_id in visitados:
            raise HTTPException(422, 'A árvore não pode conter ciclos.')
        visitados.add(pai_id)
        pai = _item(db, organizacao_id, pai_id)
        if pai.tipo != 'GRUPO':
            raise HTTPException(422, 'Somente grupos podem conter outros itens.')
        pai_id = pai.pai_id


@router.get('')
def listar(organizacao_id: int, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    return [_serializar(item) for item in db.query(Receita).filter_by(organizacao_id=organizacao_id).order_by(Receita.nome).all()]


@router.post('', status_code=201)
def criar(organizacao_id: int, dados: ReceitaIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    _bloquear_organizacao(db, organizacao_id)
    _validar_pai(db, organizacao_id, dados.pai_id)
    item = Receita(organizacao_id=organizacao_id, **dados.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return _serializar(item)


@router.put('/{receita_id}')
def alterar(organizacao_id: int, receita_id: int, dados: ReceitaIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    _bloquear_organizacao(db, organizacao_id)
    item = _item(db, organizacao_id, receita_id)
    if item.tipo != dados.tipo:
        raise HTTPException(422, 'O tipo não pode ser alterado.')
    _validar_pai(db, organizacao_id, dados.pai_id, receita_id)
    item.nome, item.pai_id = dados.nome, dados.pai_id
    db.commit()
    return _serializar(item)


@router.delete('/{receita_id}')
def excluir(organizacao_id: int, receita_id: int, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    _bloquear_organizacao(db, organizacao_id)
    item = _item(db, organizacao_id, receita_id)
    if db.query(Receita).filter_by(pai_id=receita_id).first():
        raise HTTPException(409, 'Remova primeiro os itens deste grupo.')
    if db.query(ReceitaIngrediente).filter_by(subreceita_id=receita_id).first():
        raise HTTPException(409, 'Esta receita é utilizada por outra receita.')
    db.query(ReceitaIngrediente).filter_by(receita_id=receita_id).delete(synchronize_session=False)
    db.delete(item)
    db.commit()
    return {'ok': True}


@router.get('/{receita_id}/ingredientes')
def ingredientes(organizacao_id: int, receita_id: int, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    if _item(db, organizacao_id, receita_id).tipo != 'RECEITA':
        raise HTTPException(422, 'Somente receitas possuem ingredientes.')
    itens = db.query(ReceitaIngrediente).filter_by(receita_id=receita_id).order_by(ReceitaIngrediente.ingrediente_id).all()
    produtos = {p.produto_id: p.nmproduto for p in db.query(Produto).filter_by(organizacao_id=organizacao_id).all()}
    receitas = {r.receita_id: r.nome for r in db.query(Receita).filter_by(organizacao_id=organizacao_id).all()}
    return [{'ingrediente_id': i.ingrediente_id, 'produto_id': i.produto_id, 'subreceita_id': i.subreceita_id,
             'nome': produtos.get(i.produto_id) if i.produto_id else receitas.get(i.subreceita_id),
             'quantidade': str(i.quantidade), 'unidade': i.unidade} for i in itens]


def _validar_composicao(db, organizacao_id, receita_id, dados, ignorar_id=None):
    # A linha da organização serializa alterações da composição entre processos.
    _bloquear_organizacao(db, organizacao_id)
    if _item(db, organizacao_id, receita_id).tipo != 'RECEITA':
        raise HTTPException(422, 'Somente receitas possuem ingredientes.')
    if dados.produto_id is not None:
        if not db.query(Produto).filter_by(organizacao_id=organizacao_id, produto_id=dados.produto_id).first():
            raise HTTPException(404, 'Produto não encontrado na organização.')
    else:
        sub = _item(db, organizacao_id, dados.subreceita_id)
        if sub.tipo != 'RECEITA':
            raise HTTPException(422, 'Selecione uma receita.')
        pendentes, visitados = [sub.receita_id], set()
        while pendentes:
            atual = pendentes.pop()
            if atual == receita_id:
                raise HTTPException(422, 'A composição não pode conter ciclos de subreceitas.')
            if atual in visitados:
                continue
            visitados.add(atual)
            pendentes.extend(i.subreceita_id for i in db.query(ReceitaIngrediente).filter_by(receita_id=atual).all() if i.subreceita_id is not None and i.ingrediente_id != ignorar_id)


@router.post('/{receita_id}/ingredientes', status_code=201)
def adicionar_ingrediente(organizacao_id: int, receita_id: int, dados: IngredienteIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    _validar_composicao(db, organizacao_id, receita_id, dados)
    item = ReceitaIngrediente(receita_id=receita_id, **dados.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return {'ingrediente_id': item.ingrediente_id}


@router.put('/{receita_id}/ingredientes/{ingrediente_id}')
def alterar_ingrediente(organizacao_id: int, receita_id: int, ingrediente_id: int, dados: IngredienteIn, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    _validar_composicao(db, organizacao_id, receita_id, dados, ignorar_id=ingrediente_id)
    item = db.query(ReceitaIngrediente).filter_by(receita_id=receita_id, ingrediente_id=ingrediente_id).first()
    if item is None:
        raise HTTPException(404, 'Ingrediente não encontrado.')
    for campo, valor in dados.model_dump().items():
        setattr(item, campo, valor)
    db.commit()
    return {'ingrediente_id': item.ingrediente_id}


@router.delete('/{receita_id}/ingredientes/{ingrediente_id}')
def remover_ingrediente(organizacao_id: int, receita_id: int, ingrediente_id: int, payload=Depends(get_usuario_logado), db: Session=Depends(get_db)):
    _autorizar(payload, organizacao_id)
    _item(db, organizacao_id, receita_id)
    item = db.query(ReceitaIngrediente).filter_by(receita_id=receita_id, ingrediente_id=ingrediente_id).first()
    if item is None:
        raise HTTPException(404, 'Ingrediente não encontrado.')
    db.delete(item)
    db.commit()
    return {'ok': True}
