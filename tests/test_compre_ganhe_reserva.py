from datetime import datetime
import pytest
from fastapi import HTTPException
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
import main
from app.models.beneficio_produto import BeneficioProdutoCampanha
from app.models.reserva_compre_ganhe import ReservaCompreGanhe
from app.models.carrinho import Carrinho
from app.models.itcarrinho import ItCarrinho
from app.models.produto import Produto
from app.services.compre_ganhe_reserva_service import reservar_para_pagamento, concluir_reserva, liberar_reserva

@compiles(BigInteger, 'sqlite')
def _bigint(_type, _compiler, **_kwargs): return 'INTEGER'

def test_limite_e_reserva_somente_ao_iniciar_pagamento():
    engine = create_engine('sqlite://')
    for modelo in (BeneficioProdutoCampanha, ReservaCompreGanhe, Carrinho, ItCarrinho, Produto):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
            produto_id=3, produto_brinde_id=4, tipo='COMPRE_GANHE', nmcampanha='Teste',
            dthrinicio=datetime(2020, 1, 1), situacao='ATIVA', qtlimite=2))
        db.add(Produto(produto_id=4, organizacao_id=1, nmproduto='Brinde', sitproduto='ATIVO'))
        for cid in range(1, 5):
            db.add(Carrinho(carrinho_id=cid, cliente_id=cid, organizacao_id=1, loja_id=2, sitcarrinho='ABERTO'))
            db.add(ItCarrinho(carrinho_id=cid, produto_id=3, produto_brinde_id=4,
                              beneficioprodutocampanha_id=1, vrunitario=5, qtitcarrinho=1))
        db.commit()
        item = {'campanha_id': 1, 'produto_id': 3, 'produto_brinde_id': 4, 'qtitcarrinho': 1}
        reservar_para_pagamento(db, itens=[item], carrinho_id=1, referencia='p1')
        reservar_para_pagamento(db, itens=[item], carrinho_id=1, referencia='p1')
        reservar_para_pagamento(db, itens=[item], carrinho_id=2, referencia='p2')
        with pytest.raises(HTTPException):
            reservar_para_pagamento(db, itens=[item], carrinho_id=3, referencia='p3')
        liberar_reserva(db, referencia='p2'); db.flush()
        reservar_para_pagamento(db, itens=[item], carrinho_id=3, referencia='p3')
        concluir_reserva(db, referencia='p1', venda_id=4); db.flush()
        concluir_reserva(db, referencia='p1', venda_id=4)
        with pytest.raises(HTTPException):
            reservar_para_pagamento(db, itens=[item], carrinho_id=4, referencia='p4')
    engine.dispose()
