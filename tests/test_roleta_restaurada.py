from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.models.beneficio_produto import BeneficioProdutoCampanha, BeneficioProdutoResgate
from app.models.venda import Venda
from app.routers import beneficios_produtos as router
from app.services.venda_service import adicionar_itens_produto_venda


def test_campanha_roleta_coexiste_com_percentual_sem_prazo_final():
    campanha = router.CampanhaIn(organizacao_id=1, loja_id=2, produto_id=3,
        tipo="ROLETA", nmcampanha="Gire a roleta", dthrinicio=datetime(2026, 1, 1))
    assert campanha.dthrfim is None
    assert campanha.percentual_desconto is None


@pytest.mark.parametrize('possui_cortesia', [True, False])
def test_oferta_esgotada_permanece_visivel_para_quem_tem_cortesia(possui_cortesia):
    campanha = SimpleNamespace(beneficioprodutocampanha_id=1, produto_id=3,
                               tipo='CORTESIA', qtlimite=1)
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [campanha]
    with patch.object(router, 'exigir_cliente_autenticado'), \
         patch.object(router, '_total_resgates_validos', return_value=1), \
         patch.object(router, '_cortesia_ja_resgatada', return_value=possui_cortesia), \
         patch.object(router, '_tem_cortesia_pendente', return_value=possui_cortesia), \
         patch.object(router, '_campanha_out', return_value={'produto_id': 3, 'restantes': 0}):
        ofertas = router.ofertas_ativas(loja_id=2, cliente_id=4, usuario={'role': 'cliente'}, db=db)
    if possui_cortesia:
        assert ofertas == [{'produto_id': 3, 'restantes': 0, 'disponivel_para_cliente': False,
            'cortesia_na_carteira': True,
            'motivo_indisponibilidade': 'Você já possui essa cortesia em sua carteira.'}]
    else:
        assert ofertas == []


def test_roleta_do_carrinho_desativada_sem_alterar_carrinho():
    with patch.object(router, "exigir_cliente_autenticado"):
        with pytest.raises(HTTPException) as erro:
            router.girar_roleta(1, router.GiroIn(cliente_id=4, carrinho_id=5), {})
        assert erro.value.status_code == 410
        with pytest.raises(HTTPException) as erro:
            router.roletas_do_carrinho(5, 4, {})
        assert erro.value.status_code == 410


def test_premio_expirado_nao_e_aceito_no_fechamento():
    db = MagicMock()
    venda = SimpleNamespace(cliente_id=4)
    premio = SimpleNamespace(cliente_id=4, produto_id=3, campanha_id=1, carrinho_id=None, situacao="DISPONIVEL",
        dtexpiracao=datetime(2000, 1, 1))
    def query(model):
        consulta = MagicMock()
        if model is Venda:
            consulta.filter.return_value.first.return_value = venda
        if model is BeneficioProdutoResgate:
            consulta.filter.return_value.with_for_update.return_value.first.return_value = premio
        if model is BeneficioProdutoCampanha:
            consulta.filter.return_value.all.return_value = []
            consulta.filter.return_value.first.return_value = SimpleNamespace(tipo="PERCENTUAL")
        return consulta
    db.query.side_effect = query
    with pytest.raises(HTTPException) as erro:
        adicionar_itens_produto_venda(db, venda_id=5, itens=[{"produto_id": 3, "beneficio_resgate_id": 99}])
    assert erro.value.status_code == 409
    db.add.assert_not_called()


@pytest.mark.parametrize("percentual", [0, 10, 20])
def test_giro_persiste_ate_pagamento_e_pode_ser_recolocado_no_carrinho(monkeypatch, percentual):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.cardapio import Cardapio, CardapioItem, CardapioLoja, CardapioPrecoLoja, CardapioVersao, CardapioVersaoPrecoLoja
    from app.models.carrinho import Carrinho
    from app.models.itcarrinho import ItCarrinho
    from app.models.itvenda import ItVenda
    from app.models.reserva_compre_ganhe import ReservaCompreGanhe
    import main  # Registra os relacionamentos.
    from app.models.produto import Produto
    from app.models.evento import Evento
    from app.routers.carrinho import adicionar_item
    from app.schemas.carrinho import AddItemIn

    @compiles(BigInteger, "sqlite")
    def sqlite_integer(tipo, compiler, **kw):
        return "INTEGER"

    engine = create_engine("sqlite://")
    for modelo in (Evento, Produto, Cardapio, CardapioLoja, CardapioVersao, CardapioItem, CardapioPrecoLoja, CardapioVersaoPrecoLoja,
                   Carrinho, ItCarrinho, Venda, ItVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate, ReservaCompreGanhe):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        db.add_all([
            Produto(produto_id=3, organizacao_id=1, nmproduto="Suco"),
            Cardapio(cardapio_id=8, organizacao_id=1, nmcardapio="Bar"),
            CardapioLoja(loja_id=2, cardapio_id=8),
            CardapioVersao(cardapioversao_id=9, cardapio_id=8, nrversao=1, statusversao="PUBLICADA"),
            CardapioItem(cardapioitem_id=10, cardapioversao_id=9, cardapioversaocategoria_id=7, produto_id=3, vrpreco=10, tipodesconto="PERCENTUAL", vrdesconto=30),
            BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1, loja_id=2,
                produto_id=3, nmcampanha="Suco", tipo="ROLETA", dthrinicio=datetime(2020, 1, 1)),
        ])
        db.commit()
        cliente = {"role": "cliente", "sub": "4"}
        dados = router.GiroProdutoIn(cliente_id=4, produto_id=3, loja_id=2, cardapioitem_id=10)
        monkeypatch.setattr(router.secrets, "choice", lambda opcoes: percentual)
        giro = router.sortear_produto(1, dados, cliente, db)
        resgate = giro["resgate_id"]
        assert giro["percentual_desconto"] == percentual
        assert router.dispensar_premio_roleta(1, resgate, dados, cliente, db)["resultado_preservado"]
        assert router.sortear_produto(1, dados, cliente, db)["resgate_id"] == resgate
        outro_cliente = dados.model_copy(update={"cliente_id": 5})
        outro_giro = router.sortear_produto(1, outro_cliente, {"role": "cliente", "sub": "5"}, db)
        assert outro_giro["resgate_id"] != resgate
        oferta = router.ofertas_ativas(loja_id=2, cliente_id=4, usuario=cliente, db=db)[0]
        assert oferta["resultado_roleta"] == {"resgate_id": resgate, "percentual_desconto": percentual}
        outra_oferta = router.ofertas_ativas(loja_id=2, cliente_id=5, usuario={"role": "cliente", "sub": "5"}, db=db)[0]
        assert outra_oferta["resultado_roleta"]["resgate_id"] == outro_giro["resgate_id"]
        assert "resultado_roleta" not in router.ofertas_ativas(loja_id=2, cliente_id=None, usuario=None, db=db)[0]
        confirmar = router.ConfirmacaoGiroIn(**dados.model_dump(), preco_confirmado=10 * (100-percentual) / 100)
        with pytest.raises(HTTPException):
            router.confirmar_giro(1, resgate, confirmar, {"role": "cliente", "sub": "5"}, db)
        with pytest.raises(HTTPException):
            router.confirmar_giro(1, resgate, confirmar.model_copy(update={"produto_id": 99}), cliente, db)
        with pytest.raises(HTTPException, match="preço mudou"):
            router.confirmar_giro(1, resgate, confirmar.model_copy(update={"preco_confirmado": 1}), cliente, db)
        db.rollback()
        assert router.confirmar_giro(1, resgate, confirmar, cliente, db) == {"ok": True}
        assert router.confirmar_giro(1, resgate, confirmar, cliente, db) == {"ok": True}
        assert db.query(ItCarrinho).count() == 1
        db.delete(db.query(ItCarrinho).one())
        db.commit()
        assert router.sortear_produto(1, dados, cliente, db)["resgate_id"] == resgate
        venda_pendente = Venda(venda_id=9, cliente_id=4, organizacao_id=1, loja_id=2,
                               tipovenda="PRODUTO", sitvenda="PENDENTE")
        db.add(venda_pendente)
        db.add(ItVenda(venda_id=9, tipoitem="PRODUTO", produto_id=3, beneficioprodutoresgate_id=resgate,
                       qtitvenda=1, vrunititvenda=10, qrtokenitvenda="pendente"))
        db.commit()
        with pytest.raises(HTTPException, match="pagamento pendente"):
            router.confirmar_giro(1, resgate, confirmar, cliente, db)
        assert router.sortear_produto(1, dados, cliente, db)["resgate_id"] == resgate
        venda_pendente.sitvenda = "CANCELADA"
        db.commit()
        # A compra normal deve preservar o prêmio e não herdar suas condições.
        normal = AddItemIn(cliente_id=4, organizacao_id=1, loja_id=2, idtipoproduto="P",
                           produto_id=3, cardapioitem_id=10, qt=1,
                           ignorar_beneficio_automatico=True)
        adicionar_item(normal, db, cliente)
        item_normal = db.query(ItCarrinho).one()
        assert float(item_normal.vrunitario) == 7
        assert item_normal.beneficioprodutoresgate_id is None
        assert item_normal.beneficioprodutocampanha_id is None
        assert db.get(BeneficioProdutoResgate, resgate).situacao == "DISPONIVEL"
        db.delete(item_normal)
        db.commit()
        inclusao = AddItemIn(cliente_id=4, organizacao_id=1, loja_id=2, idtipoproduto="P",
                             produto_id=3, cardapioitem_id=10, qt=3)
        adicionar_item(inclusao, db, cliente)
        linhas = db.query(ItCarrinho).order_by(ItCarrinho.itcarrinho_id).all()
        assert [float(item.vrunitario) for item in linhas] == [10 * (100-percentual) / 100, 7, 7]
        assert [item.beneficioprodutoresgate_id for item in linhas] == [resgate, None, None]
        premio = db.get(BeneficioProdutoResgate, resgate)
        premio.situacao = "USADO"
        db.commit()
        assert router.sortear_produto(1, dados, cliente, db)["resgate_id"] != resgate



@pytest.mark.parametrize("percentual", [0, 10])
@pytest.mark.parametrize("beneficio_ligado", [False, True])
def test_giro_somente_libera_depois_de_pagamento_do_produto(monkeypatch, percentual, beneficio_ligado):
    from sqlalchemy import BigInteger, create_engine
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from app.models.itvenda import ItVenda
    from app.models.pagvenda import PagVenda
    from app.models.loja import Loja
    from app.services.pagamento_status_service import set_venda_como_paga
    import main

    @compiles(BigInteger, "sqlite")
    def sqlite_integer(tipo, compiler, **kw):
        return "INTEGER"

    engine = create_engine("sqlite://")
    for modelo in (Loja, Venda, ItVenda, PagVenda, BeneficioProdutoCampanha, BeneficioProdutoResgate):
        modelo.__table__.create(engine)
    with Session(engine, autoflush=False) as db:
        inicio = datetime(2020, 1, 1)
        momento = datetime(2026, 1, 1, 12, 0)
        db.add(BeneficioProdutoCampanha(beneficioprodutocampanha_id=1, organizacao_id=1,
            loja_id=2, produto_id=3, tipo="ROLETA", nmcampanha="Giro", dthrinicio=inicio))
        db.add(BeneficioProdutoResgate(beneficioprodutoresgate_id=11, campanha_id=1,
            cliente_id=4, produto_id=3, percentual_desconto=percentual, situacao="DISPONIVEL",
            dtresgate=momento))
        db.add(Venda(venda_id=7, organizacao_id=1, loja_id=2, cliente_id=4,
            tipovenda="PRODUTO", sitvenda="PENDENTE", dtcriacao=momento + timedelta(seconds=1)))
        db.add(ItVenda(venda_id=7, tipoitem="PRODUTO", produto_id=3, vrunititvenda=10,
            qrtokenitvenda="teste", beneficioprodutoresgate_id=11 if beneficio_ligado else None))
        db.add(PagVenda(venda_id=7, dsmetodopag="PIX", vrpagvenda=10, sitpagvenda="PENDENTE"))
        db.commit()
        monkeypatch.setattr("app.services.pagamento_status_service.validar_cortesias_da_venda", lambda *args: None)
        premio = db.get(BeneficioProdutoResgate, 11)
        assert premio.situacao == "DISPONIVEL"
        set_venda_como_paga(db, venda_id=7, gateway="MERCADO_PAGO", finalizar_carrinho=False)
        db.commit()
        db.expire_all()
        assert db.get(BeneficioProdutoResgate, 11).situacao == "USADO"
        assert db.get(BeneficioProdutoResgate, 11).venda_id == 7
        dados = router.GiroProdutoIn(cliente_id=4, produto_id=3, loja_id=2, cardapioitem_id=10)
        monkeypatch.setattr(router.secrets, "choice", lambda _: 20)
        proximo = router.sortear_produto(1, dados, {"role": "cliente", "sub": "4"}, db)
        assert proximo["resgate_id"] != 11


def test_nao_pode_duplicar_item_premiado_no_carrinho(monkeypatch):
    from app.routers.carrinho import adicionar_um_item_carrinho
    monkeypatch.setattr('app.routers.carrinho._autorizar_item', lambda *_: None)
    db = MagicMock()
    db.execute.return_value.first.return_value = SimpleNamespace(
        vrunitario=8, beneficioprodutoresgate_id=99)
    with pytest.raises(HTTPException) as erro:
        adicionar_um_item_carrinho(1, db, {'role': 'cliente', 'sub': '4'})
    assert erro.value.status_code == 422
    db.commit.assert_not_called()


def test_mesmo_premio_nao_pode_ser_incluido_duas_vezes_na_venda():
    db = MagicMock()
    itens = [{"produto_id": 3, "beneficio_resgate_id": 99},
             {"produto_id": 4, "beneficio_resgate_id": 99}]
    with pytest.raises(HTTPException) as erro:
        adicionar_itens_produto_venda(db, venda_id=5, itens=itens)
    assert erro.value.status_code == 409
    db.add.assert_not_called()


def test_economia_legada_e_exibida_apenas_quando_exata():
    from app.routers.carrinho import _economia_roleta_legada
    assert _economia_roleta_legada(19.80, 10) == 2.20
    assert _economia_roleta_legada(0.05, 10) is None

def test_descartar_premio_preserva_o_resgate():
    db = MagicMock()
    premio = SimpleNamespace(situacao="DISPONIVEL")
    db.query.return_value.join.return_value.filter.return_value.with_for_update.return_value.first.return_value = premio
    db.query.return_value.join.return_value.filter.return_value.first.return_value = None
    with patch.object(router, "exigir_cliente_autenticado"):
        assert router.dispensar_premio_roleta(1, 99, router.GiroIn(cliente_id=4), {}, db) == {"ok": True, "resultado_preservado": True}
    assert premio.situacao == "DISPONIVEL"
    db.commit.assert_not_called()
