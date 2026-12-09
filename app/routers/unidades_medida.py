from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.security import get_usuario_logado
from app.database import get_db
from app.models.unidade_medida import UnidadeMedida

router = APIRouter(prefix='/unidades-medida', tags=['Unidades de medida'])


@router.get('')
def listar_unidades(payload=Depends(get_usuario_logado), db: Session = Depends(get_db)):
    unidades = db.query(UnidadeMedida).order_by(UnidadeMedida.grandeza, UnidadeMedida.nome).all()
    return [{'codigo': u.codigo, 'nome': u.nome, 'grandeza': u.grandeza} for u in unidades]
