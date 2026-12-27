import os
import logging
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

import app.models as app_models
from app.core.config import APP_ENV, UPLOAD_DIR
from app.core.responses import ClubbarJSONResponse
from app.database import SessionLocal, engine
from app.models.caixa_point import CaixaTerminalPoint, CaixaTerminalPointHistorico
from app.models.contratopadrao import ContratoPadrao
from app.models.campanha_doacao import CampanhaDoacao
from app.models.checkout_asaas_doacao import CheckoutAsaasDoacao
from app.models.lojamercadopago import LojaMercadoPago
from app.models.checkout_mercadopago import CheckoutMercadoPago
from app.models.clienteidentidadesocial import ClienteIdentidadeSocial
from app.models.cliente_email_confirmacao import ClienteEmailConfirmacao
from app.models.mercado_pago_dados_cartao import MercadoPagoDadosCartao
from app.models.politicacompra import PoliticaCompra
from app.models.compra_evento import CompraEvento, CompraEventoItem
from app.middleware.auditoria import AuditoriaMiddleware
from app.services import caixa_impressao_point
from app.services.auditoria_service import registrar_eventos_auditoria
from app.services.storage_service import obter_arquivo

from app.routers import cidades
from app.routers import localidades
from app.routers import auth
from app.routers import organizacao
from app.routers import lojas
from app.routers import lojahorarios
from app.routers import produtos
from app.routers import categoria
from app.routers import categorias_organizacao
from app.routers import carrinho
from app.routers import compras
from app.routers import pagamentos
from app.routers import entregas
from app.routers import eventos
from app.routers import eventolotes
from app.routers import usuarios
from app.routers import clisenha
from app.routers import clientes
from app.routers import leadparceiro
from app.routers import superadmin
from app.routers import asaas_webhook
from app.routers import portalparceiro
from app.routers import painel_gerencial
from app.routers import lojaasaas
from app.routers import lojamercadopago
from app.routers import mercado_pago_cartoes_teste
from app.routers import mercado_pago_cartoes
from app.routers import mercado_pago_cartoes_globais
from app.routers import mercado_pago_webhook
from app.routers import operadores
from app.routers import atracoes
from app.routers import agenda
from app.routers import lojaperfil
from app.routers import lojaperfil
from app.routers import financeiro
from app.routers import caixa
from app.routers import reservas_ingressos
from app.routers import cashback
from app.routers import titularfinanceiro
from app.routers import leadatendimento
from app.routers import contratolead
from app.routers import contratopadrao
from app.routers import cardapios
from app.routers import receitas
from app.routers import unidades_medida
from app.routers import auditoria
from app.routers import eventosetores
from app.routers import eventomodelos
from app.routers import acompanhamento_vendas
from app.routers import cora
from app.routers import taxapadrao
from app.routers import manuais
from app.routers import politicas
from app.routers import catalogo_ingressos
from app.routers import campanhas_doacao
from app.routers import relatorio_split_mercado_pago
from app.routers import reconciliacao_cancelamentos
from app.routers import ingresso_publico
from app.routers import produto_publico
from app.routers import beneficios_produtos
from app.routers import consentimento_promocao
from app.models.consentimento_promocao import ConsentimentoPromocao
from app.routers import campanhas_promocionais
from app.routers import lembretes_fichas
from app.models.campanha_promocional import CampanhaPromocional
from app.routers import dispositivos_promocao
from app.routers import stripe_connect_piloto
from app.routers import stripe_apple_pay, stripe_connect
from app.models.stripe_connect import CheckoutStripe, LojaStripe
from app.models.envio_campanha_promocional import EnvioCampanhaPromocional
from app.models.dispositivo_promocao import DispositivoPromocao


app = FastAPI(title="clubbar API", default_response_class=ClubbarJSONResponse)

registrar_eventos_auditoria()
app.add_middleware(AuditoriaMiddleware)

logger = logging.getLogger(__name__)

origins = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3001",
    "http://localhost:3002",
    "http://127.0.0.1:3002",
    "http://localhost:5500",
    "http://127.0.0.1:5500",

    # Ambiente de desenvolvimento
    "https://clubbaradmin-desenvolvimento.up.railway.app",
    "https://clubbarclient-desenvolvimento.up.railway.app",
    "https://dev-app.clubbar.com.br",

    "https://clubbar.com.br",
    "https://www.clubbar.com.br",
    "https://app.clubbar.com.br",
    "https://admin.clubbar.com.br",
    "https://api.clubbar.com.br",
    "https://parceiro.clubbar.com.br",

    # manter por enquanto durante a transição
    "https://clubbarsite-production.up.railway.app",
    "https://clubbarclient-production.up.railway.app",
    "https://clubbaradmin-production.up.railway.app",
    "https://clubbarpartner-production.up.railway.app",
    "https://bitbeer-production.up.railway.app",

    # manter por enquanto durante a transição
    "https://clubbarsite-desenvolvimento.up.railway.app",
    "https://clubbarclient-desenvolvimento.up.railway.app",
    "https://clubbaradmin-desenvolvimento.up.railway.app",
    "https://apiclubbar-desenvolvimento.up.railway.app",
    "https://clubbarpartner-desenvolvimento.up.railway.app",
]

origens_configuradas = [
    origem.strip().rstrip("/")
    for origem in os.getenv("CORS_ORIGINS", "").split(",")
    if origem.strip()
]
origins.extend(
    origem for origem in origens_configuradas if origem not in origins
)

# Aceita portas variáveis do Flutter Web, subdomínios oficiais e variações
# geradas pelo Railway somente para serviços do ecossistema Clubbar.
cors_origin_regex = (
    r"^(?:"
    r"http://(?:localhost|127\.0\.0\.1):\d+"
    r"|https://(?:[a-z0-9-]+\.)?clubbar\.com\.br"
    r"|https://(?:clubbar[a-z0-9-]*|bitbeer[a-z0-9-]*)\.up\.railway\.app"
    r")$"
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

logger.info("Diretório de uploads publicado em /uploads: %s", UPLOAD_DIR)

os.makedirs("app/static", exist_ok=True)
os.makedirs("app/static/assets", exist_ok=True)

app.mount("/assets", StaticFiles(directory="app/static/assets"), name="assets")
app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(cidades.router)
app.include_router(localidades.router)
app.include_router(auth.router)
app.include_router(organizacao.router)
app.include_router(lojas.router)
app.include_router(lojahorarios.router)
app.include_router(produtos.router)
app.include_router(categoria.router)
app.include_router(categorias_organizacao.router)
app.include_router(carrinho.router)
app.include_router(compras.router)
app.include_router(pagamentos.router)
app.include_router(entregas.router)
app.include_router(eventos.router)
app.include_router(eventomodelos.router)
app.include_router(eventolotes.router)
app.include_router(usuarios.router)
app.include_router(clisenha.router)
app.include_router(clientes.router)
app.include_router(leadparceiro.router)
app.include_router(superadmin.router)
app.include_router(asaas_webhook.router)
app.include_router(portalparceiro.router)
app.include_router(painel_gerencial.router)
app.include_router(lojaasaas.router)
app.include_router(lojamercadopago.router)
app.include_router(mercado_pago_cartoes_teste.router)
app.include_router(mercado_pago_cartoes.router)
app.include_router(mercado_pago_cartoes_globais.router)
app.include_router(mercado_pago_webhook.router)
app.include_router(operadores.router)
app.include_router(atracoes.router)
app.include_router(agenda.router)
app.include_router(lojaperfil.router)
app.include_router(lojaperfil.router)
app.include_router(financeiro.router)
app.include_router(caixa.router)
app.include_router(reservas_ingressos.router)
app.include_router(cashback.router)
app.include_router(titularfinanceiro.router)
app.include_router(leadatendimento.router)
app.include_router(contratolead.router)
app.include_router(contratolead.portal_router)
app.include_router(contratopadrao.router)
app.include_router(cardapios.router)
app.include_router(receitas.router)
app.include_router(unidades_medida.router)
app.include_router(auditoria.router)
app.include_router(eventosetores.router)
app.include_router(acompanhamento_vendas.router)
app.include_router(cora.router)
app.include_router(taxapadrao.router)
app.include_router(manuais.router)
app.include_router(politicas.router)
app.include_router(catalogo_ingressos.router)
app.include_router(campanhas_doacao.router)
app.include_router(reconciliacao_cancelamentos.router)
app.include_router(relatorio_split_mercado_pago.router)
app.include_router(ingresso_publico.router)
app.include_router(produto_publico.router)
app.include_router(beneficios_produtos.router)
app.include_router(consentimento_promocao.router)
app.include_router(campanhas_promocionais.router)
app.include_router(lembretes_fichas.router)
app.add_event_handler('startup', lembretes_fichas.iniciar)
app.add_event_handler('shutdown', lembretes_fichas.encerrar)
from app.services import narracao_evento_worker
app.add_event_handler('startup', narracao_evento_worker.iniciar)
app.add_event_handler('shutdown', narracao_evento_worker.encerrar)
app.add_event_handler('startup', caixa_impressao_point.iniciar)
app.add_event_handler('shutdown', caixa_impressao_point.encerrar)
app.include_router(dispositivos_promocao.router)
app.include_router(stripe_connect_piloto.router)
app.include_router(stripe_connect.router)
app.include_router(stripe_apple_pay.router)


@app.on_event("startup")
def garantir_validade_ticket_grupo():
    if engine.dialect.name != "mysql":
        return
    inspector = inspect(engine)
    if "beneficioprodutogrupo" not in inspector.get_table_names():
        return
    colunas = {coluna["name"] for coluna in inspector.get_columns("beneficioprodutogrupo")}
    if "validade_ticket_dias" not in colunas:
        with engine.begin() as conexao:
            conexao.execute(text("ALTER TABLE beneficioprodutogrupo ADD COLUMN validade_ticket_dias INT NULL"))


@app.on_event("startup")
def garantir_nome_retirada_controle_bar():
    if engine.dialect.name != "mysql":
        return
    inspector = inspect(engine)
    if "itvenda" not in inspector.get_table_names():
        return
    colunas = {coluna["name"] for coluna in inspector.get_columns("itvenda")}
    if "nmretiradacontrolebar" not in colunas:
        with engine.begin() as conexao:
            conexao.execute(text("ALTER TABLE itvenda ADD COLUMN nmretiradacontrolebar VARCHAR(150) NULL"))


@app.on_event("startup")
def criar_tabela_consentimento_promocao():
    if engine.dialect.name == "mysql":
        colunas_cliente = {item["name"] for item in inspect(engine).get_columns("cliente")}
        faltantes = {
            "recebe_email_promocoes": "ALTER TABLE cliente ADD COLUMN recebe_email_promocoes BOOLEAN NOT NULL DEFAULT TRUE",
            "recebe_push_promocoes": "ALTER TABLE cliente ADD COLUMN recebe_push_promocoes BOOLEAN NOT NULL DEFAULT TRUE",
            "recebe_novidades_email": "ALTER TABLE cliente ADD COLUMN recebe_novidades_email BOOLEAN NOT NULL DEFAULT TRUE",
        }
        for coluna, ddl in faltantes.items():
            if coluna not in colunas_cliente:
                with engine.begin() as conexao:
                    conexao.execute(text(ddl))
    ConsentimentoPromocao.__table__.create(bind=engine, checkfirst=True)
    if engine.dialect.name == "mysql":
        colunas = {item["name"] for item in inspect(engine).get_columns("consentimento_promocao")}
        if "email" not in colunas:
            with engine.begin() as conexao:
                conexao.execute(text("ALTER TABLE consentimento_promocao ADD COLUMN email BOOLEAN NOT NULL DEFAULT FALSE AFTER push"))
        if "email" in colunas and "whatsapp" in colunas:
            with engine.begin() as conexao:
                conexao.execute(text("UPDATE consentimento_promocao SET email = TRUE WHERE whatsapp = TRUE AND email = FALSE"))
    CampanhaPromocional.__table__.create(bind=engine, checkfirst=True)
    DispositivoPromocao.__table__.create(bind=engine, checkfirst=True)
    EnvioCampanhaPromocional.__table__.create(bind=engine, checkfirst=True)
    if engine.dialect.name == 'mysql':
        colunas_envio = {item['name'] for item in inspect(engine).get_columns('envio_campanha_promocional')}
        if 'clicado_em' not in colunas_envio:
            with engine.begin() as conexao:
                conexao.execute(text('ALTER TABLE envio_campanha_promocional ADD COLUMN clicado_em DATETIME NULL'))


@app.on_event("startup")
def permitir_contatos_compartilhados_lead() -> None:
    """Nome, e-mail e telefone podem pertencer a mais de um cadastro."""
    if engine.dialect.name != "mysql":
        return
    insp = inspect(engine)
    if "leadparceiro" not in insp.get_table_names():
        return
    nomes = {item["name"] for item in insp.get_indexes("leadparceiro") if item.get("unique")}
    nomes.update(item["name"] for item in insp.get_unique_constraints("leadparceiro") if item.get("name"))
    permitidos = {"uq_leadparceiro_nmorganizacao", "uq_leadparceiro_email", "uq_leadparceiro_telefone", "uq_leadparceiro_email_telefone"}
    with engine.begin() as conexao:
        for nome in sorted(nomes & permitidos):
            conexao.execute(text(f"ALTER TABLE leadparceiro DROP INDEX `{nome}`"))


@app.on_event("startup")
def garantir_tabela_codigo_portal() -> None:
    from app.models.leadacesso import LeadCodigoAcesso
    LeadCodigoAcesso.__table__.create(bind=engine, checkfirst=True)


@app.on_event("startup")
def garantir_preco_padrao_produto() -> None:
    """Mantém um preço padrão válido para cada produto mestre."""
    try:
        inspector = inspect(engine)
        if "produto" not in inspector.get_table_names():
            return
        colunas = {coluna["name"] for coluna in inspector.get_columns("produto")}
        with engine.begin() as conexao:
            if "vrprecopadrao" not in colunas:
                conexao.execute(
                    text(
                        "ALTER TABLE produto "
                        "ADD COLUMN vrprecopadrao DECIMAL(10,2) NOT NULL DEFAULT 5.00"
                    )
                )
            conexao.execute(text(
                "UPDATE produto SET vrprecopadrao = 5.00 "
                "WHERE vrprecopadrao IS NULL OR vrprecopadrao <= 0"
            ))
            conexao.execute(text(
                "ALTER TABLE produto ALTER COLUMN vrprecopadrao SET DEFAULT 5.00"
            ))
        logger.info("Preço padrão dos produtos verificado.")
    except Exception:
        logger.exception("Não foi possível criar o campo de preço padrão do produto")
        raise


@app.on_event("startup")
def permitir_campanhas_sem_data_fim() -> None:
    """Permite campanhas contínuas sem alterar as campanhas já programadas."""
    try:
        if engine.dialect.name != "mysql":
            return
        inspector = inspect(engine)
        if "beneficioprodutocampanha" not in inspector.get_table_names():
            return
        colunas = {
            coluna["name"]: coluna
            for coluna in inspector.get_columns("beneficioprodutocampanha")
        }
        if "dthrfim" in colunas and not colunas["dthrfim"].get("nullable", False):
            with engine.begin() as conexao:
                conexao.execute(text(
                    "ALTER TABLE beneficioprodutocampanha MODIFY dthrfim DATETIME NULL"
                ))
        logger.info("Período opcional das campanhas de produto verificado.")
    except Exception:
        logger.exception("Não foi possível preparar o período das campanhas de produto")
        raise


@app.on_event("startup")
def garantir_classificacao_etaria_evento() -> None:
    """Adiciona a classificação etária sem exigir execução manual de SQL."""
    try:
        inspector = inspect(engine)
        tabelas = set(inspector.get_table_names())
        with engine.begin() as conexao:
            for tabela in ("eventomodelo", "evento"):
                if tabela not in tabelas:
                    continue
                colunas = {
                    coluna["name"] for coluna in inspector.get_columns(tabela)
                }
                if "classificacaoetaria" not in colunas:
                    conexao.execute(
                        text(
                            f"ALTER TABLE `{tabela}` ADD COLUMN "
                            "`classificacaoetaria` VARCHAR(80) NOT NULL "
                            "DEFAULT 'Livre'"
                        )
                    )
        logger.info("Classificação etária dos eventos verificada.")
    except Exception:
        logger.exception("Não foi possível garantir a classificação etária dos eventos.")
        raise


@app.on_event("startup")
def garantir_grupo_reserva_ingresso() -> None:
    """Remove o agrupador legado substituído por compra_evento_id."""
    try:
        inspector = inspect(engine)
        colunas = {coluna["name"] for coluna in inspector.get_columns("reserva_ingresso")}
        indices = {indice["name"] for indice in inspector.get_indexes("reserva_ingresso")}
        if "grupo_reserva_id" in colunas:
            with engine.begin() as conexao:
                if "ix_reserva_ingresso_grupo_reserva_id" in indices:
                    conexao.execute(text(
                        "DROP INDEX ix_reserva_ingresso_grupo_reserva_id "
                        "ON reserva_ingresso"
                    ))
                conexao.execute(text(
                    "ALTER TABLE reserva_ingresso DROP COLUMN grupo_reserva_id"
                ))
        logger.info("Agrupador legado de reserva removido; compra_evento_id é o único agrupador.")
    except Exception:
        logger.exception("Não foi possível garantir o grupo de reserva de ingressos.")
        raise


@app.on_event("startup")
def garantir_compra_evento() -> None:
    """Cria a compra temporária de evento sem tocar no carrinho de produtos."""
    try:
        CompraEvento.__table__.create(bind=engine, checkfirst=True)
        CompraEventoItem.__table__.create(bind=engine, checkfirst=True)
        colunas = {coluna["name"] for coluna in inspect(engine).get_columns("reserva_ingresso")}
        if "compra_evento_id" not in colunas:
            with engine.begin() as conexao:
                conexao.execute(text(
                    "ALTER TABLE reserva_ingresso ADD COLUMN compra_evento_id BIGINT NULL"
                ))
                conexao.execute(text(
                    "CREATE INDEX ix_reserva_ingresso_compra_evento_id ON reserva_ingresso (compra_evento_id)"
                ))
                conexao.execute(text(
                    "ALTER TABLE reserva_ingresso ADD CONSTRAINT fk_reserva_compra_evento "
                    "FOREIGN KEY (compra_evento_id) REFERENCES compra_evento(compra_evento_id)"
                ))
        logger.info("Compra temporária de evento verificada.")
    except Exception:
        logger.exception("Não foi possível garantir a compra temporária de evento.")
        raise


@app.on_event("startup")
def garantir_estrutura_campanhas_doacao() -> None:
    """Cria a estrutura idempotente das campanhas e seus snapshots financeiros."""
    CampanhaDoacao.__table__.create(bind=engine, checkfirst=True)
    CheckoutAsaasDoacao.__table__.create(bind=engine, checkfirst=True)
    with engine.begin() as conexao:
        colunas = {coluna["name"] for coluna in inspect(engine).get_columns("campanha_doacao")}
        if "urllogocampanha" not in colunas:
            conexao.execute(
                text(
                    "ALTER TABLE campanha_doacao "
                    "ADD COLUMN urllogocampanha VARCHAR(500) NULL AFTER nmbeficiario"
                )
            )
        novas_colunas = {
            "asaas_account_id": "VARCHAR(100) NULL AFTER asaas_wallet_id",
            "asaas_api_key_criptografada": "TEXT NULL AFTER asaas_account_id",
            "status_asaas": "VARCHAR(32) NULL AFTER asaas_api_key_criptografada",
            "onboarding_url": "VARCHAR(1000) NULL AFTER status_asaas",
        }
        for nome, definicao in novas_colunas.items():
            if nome not in colunas:
                conexao.execute(
                    text(
                        "ALTER TABLE campanha_doacao "
                        f"ADD COLUMN {nome} {definicao}"
                    )
                )


@app.on_event("startup")
def garantir_catalogo_ingressos() -> None:
    """Cria e relaciona o catálogo dinâmico sem descartar ingressos existentes."""
    try:
        with engine.begin() as conexao:
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS modalidadeingresso (
                  modalidade_id BIGINT AUTO_INCREMENT PRIMARY KEY,
                  organizacao_id BIGINT NULL, cdmodalidade VARCHAR(40) NOT NULL,
                  nmmodalidade VARCHAR(100) NOT NULL, tipomodalidade VARCHAR(20) NOT NULL DEFAULT 'COMERCIAL',
                  aplicacotalegal BOOLEAN NOT NULL DEFAULT FALSE, exigebeneficio BOOLEAN NOT NULL DEFAULT FALSE,
                  exigecomprovante BOOLEAN NOT NULL DEFAULT FALSE, permitepersonalizarnome BOOLEAN NOT NULL DEFAULT TRUE,
                  situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO', nrordem INT NOT NULL DEFAULT 1,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                  UNIQUE KEY uk_modalidadeingresso_codigo (cdmodalidade),
                  INDEX idx_modalidadeingresso_organizacao (organizacao_id, situacao, nrordem),
                  CONSTRAINT fk_modalidadeingresso_organizacao FOREIGN KEY (organizacao_id)
                    REFERENCES organizacao(organizacao_id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS beneficioingresso (
                  beneficio_id BIGINT AUTO_INCREMENT PRIMARY KEY, organizacao_id BIGINT NULL, cdbeneficio VARCHAR(40) NOT NULL,
                  nmbeneficio VARCHAR(100) NOT NULL, exigecomprovante BOOLEAN NOT NULL DEFAULT TRUE,
                  situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO', nrordem INT NOT NULL DEFAULT 1,
                  dtiniciovigencia DATETIME NULL, dtfimvigencia DATETIME NULL,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                  UNIQUE KEY uk_beneficioingresso_codigo (cdbeneficio)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS eventomodelomodalidade (
                  eventomodelo_id BIGINT NOT NULL, modalidade_id BIGINT NOT NULL,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                  PRIMARY KEY (eventomodelo_id, modalidade_id),
                  CONSTRAINT fk_eventomodelomodalidade_modelo FOREIGN KEY (eventomodelo_id)
                    REFERENCES eventomodelo(eventomodelo_id) ON DELETE CASCADE,
                  CONSTRAINT fk_eventomodelomodalidade_modalidade FOREIGN KEY (modalidade_id)
                    REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS eventomodelomodalidadebeneficio (
                  eventomodelo_id BIGINT NOT NULL, modalidade_id BIGINT NOT NULL, beneficio_id BIGINT NOT NULL,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                  PRIMARY KEY (eventomodelo_id, modalidade_id, beneficio_id),
                  CONSTRAINT fk_emmb_modelo FOREIGN KEY (eventomodelo_id)
                    REFERENCES eventomodelo(eventomodelo_id) ON DELETE CASCADE,
                  CONSTRAINT fk_emmb_modalidade FOREIGN KEY (modalidade_id)
                    REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT,
                  CONSTRAINT fk_emmb_beneficio FOREIGN KEY (beneficio_id)
                    REFERENCES beneficioingresso(beneficio_id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS eventomodalidade (
                  evento_id BIGINT NOT NULL, modalidade_id BIGINT NOT NULL,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                  PRIMARY KEY (evento_id, modalidade_id),
                  CONSTRAINT fk_eventomodalidade_evento FOREIGN KEY (evento_id)
                    REFERENCES evento(evento_id) ON DELETE CASCADE,
                  CONSTRAINT fk_eventomodalidade_modalidade FOREIGN KEY (modalidade_id)
                    REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS eventomodalidadebeneficio (
                  evento_id BIGINT NOT NULL, modalidade_id BIGINT NOT NULL, beneficio_id BIGINT NOT NULL,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                  PRIMARY KEY (evento_id, modalidade_id, beneficio_id),
                  CONSTRAINT fk_emb_evento FOREIGN KEY (evento_id)
                    REFERENCES evento(evento_id) ON DELETE CASCADE,
                  CONSTRAINT fk_emb_modalidade FOREIGN KEY (modalidade_id)
                    REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT,
                  CONSTRAINT fk_emb_beneficio FOREIGN KEY (beneficio_id)
                    REFERENCES beneficioingresso(beneficio_id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                CREATE TABLE IF NOT EXISTS modalidadebeneficio (
                  modalidade_id BIGINT NOT NULL, beneficio_id BIGINT NOT NULL,
                  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                  PRIMARY KEY (modalidade_id, beneficio_id),
                  CONSTRAINT fk_modalidadebeneficio_modalidade FOREIGN KEY (modalidade_id)
                    REFERENCES modalidadeingresso(modalidade_id) ON DELETE CASCADE,
                  CONSTRAINT fk_modalidadebeneficio_beneficio FOREIGN KEY (beneficio_id)
                    REFERENCES beneficioingresso(beneficio_id) ON DELETE RESTRICT
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """))
            conexao.execute(text("""
                INSERT INTO beneficioingresso (cdbeneficio,nmbeneficio,exigecomprovante,nrordem) VALUES
                  ('ESTUDANTE','Estudante',TRUE,1),('JOVEM_BAIXA_RENDA','Jovem de baixa renda',TRUE,2),
                  ('PCD','Pessoa com deficiência',TRUE,3),('ACOMPANHANTE_PCD','Acompanhante de PcD',TRUE,4),
                  ('IDOSO','Meia-entrada (idosos, professores e outros)',TRUE,5)
                ON DUPLICATE KEY UPDATE nmbeneficio=VALUES(nmbeneficio)
            """))
            conexao.execute(text("""
                INSERT INTO modalidadeingresso
                  (cdmodalidade,nmmodalidade,tipomodalidade,aplicacotalegal,exigebeneficio,exigecomprovante,permitepersonalizarnome,nrordem) VALUES
                  ('INTEIRA','Inteira','PADRAO',FALSE,FALSE,FALSE,FALSE,1),
                  ('MEIA_LEGAL','Meia-entrada (estudantes, PCD e jovens de baixa renda)','LEGAL',TRUE,TRUE,TRUE,FALSE,2),
                  ('MEIA_IDOSO','Meia-entrada (idosos, professores e outros)','LEGAL',FALSE,TRUE,TRUE,FALSE,3),
                  ('SOCIAL','Ingresso social','COMERCIAL',FALSE,FALSE,TRUE,TRUE,4),
                  ('CORTESIA','Cortesia','COMERCIAL',FALSE,FALSE,FALSE,TRUE,5),
                  ('OUTRO','Outra modalidade','COMERCIAL',FALSE,FALSE,FALSE,TRUE,6)
                ON DUPLICATE KEY UPDATE nmmodalidade=VALUES(nmmodalidade)
            """))
            conexao.execute(text("""
                INSERT IGNORE INTO modalidadebeneficio (modalidade_id, beneficio_id)
                SELECT m.modalidade_id, b.beneficio_id FROM modalidadeingresso m
                JOIN beneficioingresso b ON
                  (m.cdmodalidade='MEIA_LEGAL' AND b.cdbeneficio IN ('ESTUDANTE','JOVEM_BAIXA_RENDA','PCD','ACOMPANHANTE_PCD'))
                  OR (m.cdmodalidade='MEIA_IDOSO' AND b.cdbeneficio='IDOSO')
            """))

        inspector = inspect(engine)
        with engine.begin() as conexao:
            def adicionar_coluna(tabela: str, coluna: str, definicao: str) -> None:
                atuais = {c["name"] for c in inspect(engine).get_columns(tabela)}
                if coluna not in atuais:
                    conexao.execute(text(f"ALTER TABLE `{tabela}` ADD COLUMN `{coluna}` {definicao}"))

            adicionar_coluna("beneficioingresso", "organizacao_id", "BIGINT NULL AFTER beneficio_id")
            beneficio_fks = {fk.get("name") for fk in inspect(engine).get_foreign_keys("beneficioingresso")}
            if "fk_beneficioingresso_organizacao" not in beneficio_fks:
                conexao.execute(text(
                    "ALTER TABLE beneficioingresso ADD CONSTRAINT fk_beneficioingresso_organizacao "
                    "FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id) ON DELETE RESTRICT"
                ))

            if "eventolotesetorpreco" in inspector.get_table_names():
                adicionar_coluna("eventolotesetorpreco", "modalidade_id", "BIGINT NULL AFTER lote_id")
                adicionar_coluna("eventolotesetorpreco", "qtlimitemodalidade", "BIGINT NULL AFTER vrpreco")
                adicionar_coluna("eventolotesetorpreco", "nrminutosaposinicio", "INT NULL AFTER qtlimitemodalidade")
                adicionar_coluna("eventolotesetorpreco", "travarentradaaposlimite", "TINYINT(1) NOT NULL DEFAULT 0 AFTER nrminutosaposinicio")
                conexao.execute(text("""
                    UPDATE eventolotesetorpreco p JOIN modalidadeingresso m ON m.cdmodalidade=p.tipopreco
                    SET p.modalidade_id=m.modalidade_id WHERE p.modalidade_id IS NULL
                """))
                conexao.execute(text("""
                    UPDATE eventolotesetorpreco
                    SET nmpreco='Meia-entrada (idosos, professores e outros)'
                    WHERE tipopreco='MEIA_IDOSO' AND nmpreco='Pessoa idosa'
                """))
                conexao.execute(text("""
                    UPDATE eventolotesetorpreco
                    SET nmpreco='Meia-entrada (estudantes, PCD e jovens de baixa renda)'
                    WHERE tipopreco='MEIA_LEGAL' AND nmpreco='Meia-entrada'
                """))
                conexao.execute(text("ALTER TABLE eventolotesetorpreco MODIFY modalidade_id BIGINT NOT NULL"))
                fks = {fk.get("name") for fk in inspect(engine).get_foreign_keys("eventolotesetorpreco")}
                if "fk_eventolotesetorpreco_modalidade" not in fks:
                    conexao.execute(text("ALTER TABLE eventolotesetorpreco ADD CONSTRAINT fk_eventolotesetorpreco_modalidade FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT"))
            for tabela in ("reserva_ingresso", "itvenda"):
                if tabela in inspector.get_table_names():
                    adicionar_coluna(tabela, "beneficio_id", "BIGINT NULL")
                    adicionar_coluna(tabela, "nmbeneficiosnapshot", "VARCHAR(100) NULL")
                    conexao.execute(text(f"""
                        UPDATE {tabela} destino
                        JOIN beneficioingresso beneficio ON beneficio.cdbeneficio=destino.tipobeneficio
                        SET destino.beneficio_id=beneficio.beneficio_id,
                            destino.nmbeneficiosnapshot=COALESCE(destino.nmbeneficiosnapshot, beneficio.nmbeneficio)
                        WHERE destino.beneficio_id IS NULL AND destino.tipobeneficio IS NOT NULL
                    """))
            if "itvenda" in inspector.get_table_names():
                adicionar_coluna("itvenda", "modalidade_id", "BIGINT NULL")
                adicionar_coluna("itvenda", "nmmodalidadesnapshot", "VARCHAR(100) NULL")
                conexao.execute(text("""
                    UPDATE itvenda item
                    JOIN eventolotesetorpreco preco ON preco.lotepreco_id=item.lotepreco_id
                    SET item.modalidade_id=preco.modalidade_id,
                        item.nmmodalidadesnapshot=COALESCE(item.nmmodalidadesnapshot, preco.nmpreco)
                    WHERE item.modalidade_id IS NULL AND item.lotepreco_id IS NOT NULL
                """))

        inspector = inspect(engine)
        with engine.begin() as conexao:
            referencias = (
                ("reserva_ingresso", "beneficio_id", "beneficioingresso", "beneficio_id", "fk_reserva_beneficio"),
                ("itvenda", "beneficio_id", "beneficioingresso", "beneficio_id", "fk_itvenda_beneficio"),
                ("itvenda", "modalidade_id", "modalidadeingresso", "modalidade_id", "fk_itvenda_modalidade"),
            )
            for tabela, coluna, tabela_ref, coluna_ref, nome in referencias:
                if tabela not in inspector.get_table_names():
                    continue
                existentes = {fk.get("name") for fk in inspect(engine).get_foreign_keys(tabela)}
                if nome not in existentes:
                    conexao.execute(text(
                        f"ALTER TABLE `{tabela}` ADD CONSTRAINT `{nome}` "
                        f"FOREIGN KEY (`{coluna}`) REFERENCES `{tabela_ref}` (`{coluna_ref}`) ON DELETE RESTRICT"
                    ))
        logger.info("Catálogo dinâmico de modalidades e benefícios verificado.")
    except Exception:
        logger.exception("Não foi possível preparar o catálogo de ingressos")
        raise


@app.on_event("startup")
def garantir_descontos_por_cardapio() -> None:
    """Permite promoções diferentes para o mesmo produto em cada cardápio."""
    try:
        inspector = inspect(engine)
        if "cardapioitem" not in inspector.get_table_names():
            return
        colunas = {coluna["name"] for coluna in inspector.get_columns("cardapioitem")}
        with engine.begin() as conexao:
            if "tipodesconto" not in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem ADD COLUMN tipodesconto "
                    "ENUM('NENHUM','PERCENTUAL','VALOR') NOT NULL DEFAULT 'NENHUM' "
                    "AFTER vrpreco"
                ))
            if "vrdesconto" not in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem ADD COLUMN vrdesconto DECIMAL(10,2) "
                    "NOT NULL DEFAULT 0.00 AFTER tipodesconto"
                ))
            if "dtinidesconto" not in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem ADD COLUMN dtinidesconto DATETIME NULL "
                    "AFTER vrdesconto"
                ))
            if "dtfimdesconto" not in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem ADD COLUMN dtfimdesconto DATETIME NULL "
                    "AFTER dtinidesconto"
                ))
        logger.info("Descontos por item de cardápio verificados.")
    except Exception:
        logger.exception("Não foi possível preparar descontos por cardápio")
        raise


@app.on_event("startup")
def remover_cortesias_legadas_do_cardapio() -> None:
    """Remove apenas a configuração legada, preservando os produtos do cardápio."""
    try:
        inspector = inspect(engine)
        if "cardapioitem" not in inspector.get_table_names():
            return
        colunas = {
            coluna["name"] for coluna in inspector.get_columns("cardapioitem")
        }
        with engine.begin() as conexao:
            # Benefícios são definidos somente nas campanhas. Para preservar o
            # cardápio, os preços legados zerados recebem o valor padrão mínimo
            # e descontos integrais são removidos, sem mexer nas vendas.
            conexao.execute(text(
                "UPDATE cardapioitem SET vrpreco = 5.00 "
                "WHERE vrpreco IS NULL OR vrpreco <= 0"
            ))
            conexao.execute(text(
                "UPDATE cardapioitem "
                "SET tipodesconto = 'NENHUM', vrdesconto = 0.00, "
                "dtinidesconto = NULL, dtfimdesconto = NULL "
                "WHERE (tipodesconto = 'PERCENTUAL' AND vrdesconto >= 100) "
                "OR (tipodesconto = 'VALOR' AND vrdesconto >= vrpreco)"
            ))
            if "qtcortesia" in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem DROP COLUMN qtcortesia"
                ))
            if "dtinicortesia" in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem DROP COLUMN dtinicortesia"
                ))
            if "dtfimcortesia" in colunas:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem DROP COLUMN dtfimcortesia"
                ))
        logger.info("Cortesias legadas por item de cardápio removidas.")
    except Exception:
        logger.exception("Não foi possível remover cortesias legadas do cardápio")
        raise


@app.on_event("startup")
def garantir_cardapios_compartilhados() -> None:
    """Prepara cardápios reutilizáveis e a associação independente por loja."""
    try:
        inspector = inspect(engine)
        tabelas = set(inspector.get_table_names())
        if "cardapio" not in tabelas:
            return
        colunas_item = {coluna["name"] for coluna in inspector.get_columns("cardapioitem")}
        colunas_programacao = (
            {coluna["name"] for coluna in inspector.get_columns("cardapioprogramacao")}
            if "cardapioprogramacao" in tabelas else set()
        )
        with engine.begin() as conexao:
            conexao.execute(text(
                "CREATE TABLE IF NOT EXISTS cardapioloja ("
                "cardapioloja_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, "
                "cardapio_id BIGINT NOT NULL, loja_id BIGINT NOT NULL, "
                "sitassociacao ENUM('ATIVA','INATIVA') NOT NULL DEFAULT 'ATIVA', "
                "vendas_habilitadas TINYINT(1) NOT NULL DEFAULT 1, "
                "dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                "dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP, "
                "UNIQUE KEY uk_cardapioloja_cardapio_loja (cardapio_id, loja_id), "
                "KEY ix_cardapioloja_cardapio (cardapio_id), KEY ix_cardapioloja_loja (loja_id), "
                "CONSTRAINT fk_cardapioloja_cardapio FOREIGN KEY (cardapio_id) "
                "REFERENCES cardapio(cardapio_id) ON DELETE CASCADE, "
                "CONSTRAINT fk_cardapioloja_loja FOREIGN KEY (loja_id) "
                "REFERENCES loja(loja_id))"
            ))
            if "pccashback" not in colunas_item:
                conexao.execute(text(
                    "ALTER TABLE cardapioitem ADD COLUMN pccashback DECIMAL(5,2) NULL "
                    "AFTER dtfimdesconto"
                ))
            if "cardapioloja_id" not in colunas_programacao:
                conexao.execute(text(
                    "ALTER TABLE cardapioprogramacao MODIFY cardapio_id BIGINT NULL"
                ))
            colunas_cardapioloja = {
                coluna["name"] for coluna in inspector.get_columns("cardapioloja")
            }
            if "vendas_habilitadas" not in colunas_cardapioloja:
                conexao.execute(text(
                    "ALTER TABLE cardapioloja "
                    "ADD COLUMN vendas_habilitadas TINYINT(1) NOT NULL DEFAULT 1 "
                    "AFTER sitassociacao"
                ))
            if "beneficioprodutocampanha" in tabelas:
                colunas_campanha = {
                    coluna["name"]
                    for coluna in inspector.get_columns("beneficioprodutocampanha")
                }
                if "qtitenspacote" not in colunas_campanha:
                    conexao.execute(text(
                        "ALTER TABLE beneficioprodutocampanha "
                        "ADD COLUMN qtitenspacote INT NULL AFTER limite_cliente_dia"
                    ))
                if "vrpacote" not in colunas_campanha:
                    conexao.execute(text(
                        "ALTER TABLE beneficioprodutocampanha "
                        "ADD COLUMN vrpacote DECIMAL(10,2) NULL AFTER qtitenspacote"
                    ))
            if "beneficioprodutoresgate" in tabelas:
                colunas_resgate = {coluna["name"] for coluna in inspector.get_columns("beneficioprodutoresgate")}
                if "carrinho_id" not in colunas_resgate:
                    conexao.execute(text("ALTER TABLE beneficioprodutoresgate ADD COLUMN carrinho_id BIGINT NULL"))
                if "origem_giro" not in colunas_resgate:
                    conexao.execute(text("ALTER TABLE beneficioprodutoresgate ADD COLUMN origem_giro VARCHAR(20) NULL"))
                indices_resgate = {indice["name"] for indice in inspect(conexao).get_indexes("beneficioprodutoresgate")}
                if "uk_roleta_carrinho_produto_origem" not in indices_resgate:
                    conexao.execute(text("ALTER TABLE beneficioprodutoresgate ADD UNIQUE KEY uk_roleta_carrinho_produto_origem (carrinho_id, produto_id, origem_giro)"))
            if "checkout_asaas_item" in tabelas:
                colunas_checkout_item = {coluna["name"] for coluna in inspector.get_columns("checkout_asaas_item")}
                if "beneficioprodutoresgate_id" not in colunas_checkout_item:
                    conexao.execute(text("ALTER TABLE checkout_asaas_item ADD COLUMN beneficioprodutoresgate_id BIGINT NULL"))
            if "itcarrinho" in tabelas:
                colunas_itcarrinho = {
                    coluna["name"] for coluna in inspector.get_columns("itcarrinho")
                }
                if "vrpreco_original" not in colunas_itcarrinho:
                    conexao.execute(text("ALTER TABLE itcarrinho ADD COLUMN vrpreco_original DECIMAL(10,2) NULL"))
                if "vrpreco_antes_revisao" not in colunas_itcarrinho:
                    conexao.execute(text("ALTER TABLE itcarrinho ADD COLUMN vrpreco_antes_revisao DECIMAL(10,2) NULL"))
                if "beneficioprodutocampanha_id" not in colunas_itcarrinho:
                    conexao.execute(text(
                        "ALTER TABLE itcarrinho "
                        "ADD COLUMN beneficioprodutocampanha_id BIGINT NULL, "
                        "ADD KEY ix_itcarrinho_campanha (beneficioprodutocampanha_id), "
                        "ADD CONSTRAINT fk_itcarrinho_campanha FOREIGN KEY "
                        "(beneficioprodutocampanha_id) REFERENCES beneficioprodutocampanha "
                        "(beneficioprodutocampanha_id)"
                    ))
            if "prioridade" in colunas_cardapioloja:
                conexao.execute(
                    text("ALTER TABLE cardapioloja DROP COLUMN `prioridade`")
                )
            colunas_checkout = {coluna["name"] for coluna in inspector.get_columns("checkout_asaas_item")}
            if "cardapioitem_id" not in colunas_checkout:
                conexao.execute(text(
                    "ALTER TABLE checkout_asaas_item ADD COLUMN cardapioitem_id BIGINT NULL, "
                    "ADD KEY ix_checkout_asaas_item_cardapioitem (cardapioitem_id), "
                    "ADD CONSTRAINT fk_checkout_asaas_item_cardapioitem FOREIGN KEY (cardapioitem_id) "
                    "REFERENCES cardapioitem(cardapioitem_id) ON DELETE SET NULL"
                ))
            colunas_itvenda = {coluna["name"] for coluna in inspector.get_columns("itvenda")}
            if "cardapioitem_id" not in colunas_itvenda:
                conexao.execute(text(
                    "ALTER TABLE itvenda ADD COLUMN cardapioitem_id BIGINT NULL, "
                    "ADD KEY ix_itvenda_cardapioitem (cardapioitem_id), "
                    "ADD CONSTRAINT fk_itvenda_cardapioitem FOREIGN KEY (cardapioitem_id) "
                    "REFERENCES cardapioitem(cardapioitem_id) ON DELETE SET NULL"
                ))
            if "beneficioprodutocampanha_id" not in colunas_itvenda:
                conexao.execute(text(
                    "ALTER TABLE itvenda "
                    "ADD COLUMN beneficioprodutocampanha_id BIGINT NULL, "
                    "ADD KEY ix_itvenda_campanha (beneficioprodutocampanha_id), "
                    "ADD CONSTRAINT fk_itvenda_campanha FOREIGN KEY "
                    "(beneficioprodutocampanha_id) REFERENCES beneficioprodutocampanha "
                    "(beneficioprodutocampanha_id)"
                ))
            if "beneficioprodutocampanha_id" not in colunas_checkout:
                conexao.execute(text(
                    "ALTER TABLE checkout_asaas_item "
                    "ADD COLUMN beneficioprodutocampanha_id BIGINT NULL, "
                    "ADD KEY ix_checkout_asaas_item_campanha "
                    "(beneficioprodutocampanha_id), "
                    "ADD CONSTRAINT fk_checkout_asaas_item_campanha FOREIGN KEY "
                    "(beneficioprodutocampanha_id) REFERENCES beneficioprodutocampanha "
                    "(beneficioprodutocampanha_id)"
                ))
                conexao.execute(text(
                    "ALTER TABLE cardapioprogramacao ADD COLUMN cardapioloja_id BIGINT NULL "
                    "AFTER cardapio_id, ADD KEY ix_cardapioprogramacao_cardapioloja (cardapioloja_id), "
                    "ADD CONSTRAINT fk_cardapioprogramacao_cardapioloja "
                    "FOREIGN KEY (cardapioloja_id) REFERENCES cardapioloja(cardapioloja_id) ON DELETE CASCADE"
                ))
        logger.info("Cardápios compartilhados e associações por loja verificados.")
    except Exception:
        logger.exception("Não foi possível preparar os cardápios compartilhados")
        raise


@app.on_event("startup")
def remover_modelo_legado_de_cardapio() -> None:
    """Remove o antigo modelo de cardápio e seus vínculos, já substituídos.

    Cardápio é agora um catálogo compartilhável da empresa, associado às
    lojas somente por ``cardapioloja``.
    """
    try:
        inspector = inspect(engine)
        tabelas = set(inspector.get_table_names())
        with engine.begin() as conexao:
            if "cardapio" in tabelas:
                colunas = {
                    coluna["name"] for coluna in inspector.get_columns("cardapio")
                }
                # A versão antiga tinha uma chave única gerada a partir da
                # loja principal. Ela precisa sair antes da coluna fonte.
                if "principal_loja_id" in colunas:
                    indices_principais = [
                        indice.get("name")
                        for indice in inspector.get_indexes("cardapio")
                        if "principal_loja_id" in indice.get("column_names", [])
                    ]
                    indices_principais.extend(
                        indice.get("name")
                        for indice in inspector.get_unique_constraints("cardapio")
                        if "principal_loja_id" in indice.get("column_names", [])
                    )
                    for indice in {
                        indice for indice in indices_principais if indice
                    }:
                        conexao.execute(
                            text(f"ALTER TABLE cardapio DROP INDEX `{indice}`")
                        )
                    conexao.execute(
                        text("ALTER TABLE cardapio DROP COLUMN `principal_loja_id`")
                    )
                for coluna in ("cardapiomodelo_id", "loja_id"):
                    if coluna not in colunas:
                        continue
                    for chave in inspector.get_foreign_keys("cardapio"):
                        if coluna in chave.get("constrained_columns", []) and chave.get("name"):
                            conexao.execute(
                                text(f"ALTER TABLE cardapio DROP FOREIGN KEY `{chave['name']}`")
                            )
                    indices = [
                        indice.get("name")
                        for indice in inspector.get_indexes("cardapio")
                        if coluna in indice.get("column_names", [])
                    ]
                    indices.extend(
                        indice.get("name")
                        for indice in inspector.get_unique_constraints("cardapio")
                        if coluna in indice.get("column_names", [])
                    )
                    for indice in {indice for indice in indices if indice}:
                        conexao.execute(text(f"ALTER TABLE cardapio DROP INDEX `{indice}`"))
                    conexao.execute(text(f"ALTER TABLE cardapio DROP COLUMN `{coluna}`"))

                # A prioridade é definida por loja em ``cardapioloja``. No
                # catálogo compartilhado ela é redundante e podia confundir.
                if "prioridade" in colunas:
                    conexao.execute(
                        text("ALTER TABLE cardapio DROP COLUMN `prioridade`")
                    )

            # A ordem respeita as chaves estrangeiras do modelo substituído.
            for tabela in (
                "cardapiomodeloproduto",
                "cardapiomodelocategoria",
                "cardapiomodelo",
            ):
                conexao.execute(text(f"DROP TABLE IF EXISTS `{tabela}`"))
        logger.warning("Modelo legado de cardápios removido.")
    except Exception:
        logger.exception("Não foi possível remover o modelo legado de cardápios")
        raise


@app.on_event("startup")
def remover_condicoes_comerciais_do_produto() -> None:
    """Produto mestre é catálogo; preço, promoções e cashback são do cardápio."""
    try:
        inspector = inspect(engine)
        if "produto" not in inspector.get_table_names():
            return
        colunas = {coluna["name"] for coluna in inspector.get_columns("produto")}
        obsoletas = (
            "vrprecoprod",
            "tipodesconto",
            "vrdesconto",
            "pccashback",
            "dtinidesconto",
            "dtfimdesconto",
        )
        existentes = [coluna for coluna in obsoletas if coluna in colunas]
        if existentes:
            with engine.begin() as conexao:
                for coluna in existentes:
                    conexao.execute(text(f"ALTER TABLE produto DROP COLUMN `{coluna}`"))
            logger.warning(
                "Configurações comerciais removidas do cadastro mestre de produto: %s",
                ", ".join(existentes),
            )
    except Exception:
        logger.exception("Não foi possível separar as condições comerciais do produto")
        raise


@app.on_event("startup")
def garantir_politica_compra_inicial() -> None:
    """Garante uma política vigente de ingresso e outra de produto."""
    PoliticaCompra.__table__.create(bind=engine, checkfirst=True)

    db = SessionLocal()
    try:
        politicas = (
            ("INGRESSO", "Política de compra de ingresso", 7, 48, 1, 24),
            ("PRODUTO", "Política de compra de produto", 7, None, None, None),
        )
        for tipo, titulo, dias, horas_cancelamento, alteracoes, horas_alteracao in politicas:
            existe_vigente = db.query(PoliticaCompra).filter(
                PoliticaCompra.sitpolitica == "VIGENTE",
                PoliticaCompra.tipopolitica == tipo,
            ).first()
            if existe_vigente:
                continue
            db.add(PoliticaCompra(
                versao="1.0",
                tipopolitica=tipo,
                titulo=titulo,
                conteudo="Texto gerado a partir dos parâmetros da política.",
                qtd_dias_cancelamento=dias,
                qtd_horas_antecedencia_cancelamento=horas_cancelamento,
                qtd_alteracoes_participante=alteracoes,
                qtd_horas_antecedencia_alteracao=horas_alteracao,
                sitpolitica="VIGENTE",
                dtiniciovigencia=datetime.now(),
            ))
        db.commit()
        logger.info("Políticas de compra iniciais verificadas.")
    except Exception:
        db.rollback()
        logger.exception("Não foi possível preparar a política de compra inicial")
        raise
    finally:
        db.close()


@app.on_event("startup")
def garantir_aviso_previo_no_contrato_padrao() -> None:
    """Inclui a redação aprovada na cláusula 11 dos modelos ainda vigentes."""
    texto_anterior = (
        "Este contrato vigora por prazo indeterminado e pode ser encerrado por "
        "qualquer parte, sem prejuízo das obrigações já constituídas."
    )
    texto_atualizado = f"{texto_anterior} Com aviso prévio de 30 dias."
    db = SessionLocal()
    try:
        contratos = db.query(ContratoPadrao).filter(
            ContratoPadrao.sitcontrato == "ATIVO",
            ContratoPadrao.conteudomodelo.contains(texto_anterior),
            ~ContratoPadrao.conteudomodelo.contains("Com aviso prévio de 30 dias."),
        ).all()
        for contrato in contratos:
            contrato.conteudomodelo = contrato.conteudomodelo.replace(
                texto_anterior, texto_atualizado
            )
        if contratos:
            db.commit()
            logger.info("Aviso prévio de 30 dias incluído no contrato padrão ativo.")
    except Exception:
        db.rollback()
        logger.exception("Não foi possível atualizar o aviso prévio do contrato padrão")
    finally:
        db.close()


@app.on_event("startup")
def remover_inicio_relativo_das_atracoes_padrao() -> None:
    """Remove a coluna obsoleta após a publicação da programação sequencial."""
    try:
        inspector = inspect(engine)
        if "eventomodeloatracao" not in inspector.get_table_names():
            return
        colunas = {
            coluna["name"]
            for coluna in inspector.get_columns("eventomodeloatracao")
        }
        if "nrminutoinicio" not in colunas:
            return

        verificacoes = inspector.get_check_constraints("eventomodeloatracao")
        with engine.begin() as conexao:
            for verificacao in verificacoes:
                expressao = (verificacao.get("sqltext") or "").lower()
                nome = verificacao.get("name")
                if nome and "nrminutoinicio" in expressao:
                    nome_seguro = nome.replace("`", "``")
                    conexao.execute(
                        text(
                            "ALTER TABLE eventomodeloatracao "
                            f"DROP CHECK `{nome_seguro}`"
                        )
                    )
            conexao.execute(
                text(
                    "ALTER TABLE eventomodeloatracao "
                    "DROP COLUMN nrminutoinicio"
                )
            )
        logger.info("Campo de início relativo removido das atrações padrão.")
    except Exception:
        logger.exception(
            "Não foi possível remover o campo de início relativo das atrações padrão"
        )


@app.on_event("startup")
def garantir_capacidade_evento_agendado() -> None:
    """Aplica a migração obrigatória antes de expor o novo controle de lotação."""
    try:
        inspector = inspect(engine)
        if "evento" not in inspector.get_table_names():
            return
        colunas = {coluna["name"] for coluna in inspector.get_columns("evento")}
        with engine.begin() as conexao:
            if "qtcapacidadeevento" not in colunas:
                conexao.execute(
                    text(
                        "ALTER TABLE evento "
                        "ADD COLUMN qtcapacidadeevento INT NULL AFTER dtfimevento"
                    )
                )
            if "qtreservainterna" not in colunas:
                conexao.execute(
                    text(
                        "ALTER TABLE evento "
                        "ADD COLUMN qtreservainterna INT NOT NULL DEFAULT 0 "
                        "AFTER qtcapacidadeevento"
                    )
                )

            verificacoes = {
                verificacao.get("name")
                for verificacao in inspect(engine).get_check_constraints("evento")
            }
            if "chk_evento_capacidade" not in verificacoes:
                conexao.execute(
                    text(
                        "ALTER TABLE evento "
                        "ADD CONSTRAINT chk_evento_capacidade "
                        "CHECK (qtcapacidadeevento IS NULL OR qtcapacidadeevento > 0)"
                    )
                )

            conexao.execute(
                text(
                    """
                    UPDATE evento e
                    LEFT JOIN (
                      SELECT evento_id, SUM(qtcapacidade) AS capacidade_setores
                      FROM eventosetor
                      WHERE sitsetor = 'ATIVO'
                      GROUP BY evento_id
                    ) setores ON setores.evento_id = e.evento_id
                    SET e.qtcapacidadeevento = setores.capacidade_setores
                    WHERE e.qtcapacidadeevento IS NULL
                      AND COALESCE(setores.capacidade_setores, 0) > 0
                    """
                )
            )
            # Dados anteriores podiam ter uma diferença implícita entre a
            # lotação do evento e os setores. Essa diferença torna-se uma
            # reserva interna explícita. Caso setores já ultrapassem o teto
            # antigo, preservamos as vagas configuradas e corrigimos o teto.
            conexao.execute(
                text(
                    """
                    UPDATE evento e
                    LEFT JOIN (
                      SELECT evento_id, SUM(qtcapacidade) AS capacidade_setores
                      FROM eventosetor
                      WHERE sitsetor = 'ATIVO'
                      GROUP BY evento_id
                    ) setores ON setores.evento_id = e.evento_id
                    SET e.qtcapacidadeevento = GREATEST(
                        COALESCE(e.qtcapacidadeevento, 0),
                        COALESCE(setores.capacidade_setores, 0)
                    )
                    WHERE COALESCE(e.qtcapacidadeevento, 0) > 0
                       OR COALESCE(setores.capacidade_setores, 0) > 0
                    """
                )
            )
            conexao.execute(
                text(
                    """
                    UPDATE evento e
                    LEFT JOIN (
                      SELECT evento_id, SUM(qtcapacidade) AS capacidade_setores
                      FROM eventosetor
                      WHERE sitsetor = 'ATIVO'
                      GROUP BY evento_id
                    ) setores ON setores.evento_id = e.evento_id
                    SET e.qtreservainterna = GREATEST(
                        COALESCE(e.qtcapacidadeevento, 0)
                        - COALESCE(setores.capacidade_setores, 0),
                        0
                    )
                    WHERE COALESCE(e.qtcapacidadeevento, 0) > 0
                       OR COALESCE(setores.capacidade_setores, 0) > 0
                    """
                )
            )
        logger.info("Capacidade dos eventos agendados verificada.")
    except Exception:
        logger.exception("Não foi possível preparar a capacidade dos eventos agendados")
        raise


@app.on_event("startup")
def reconstruir_lotes_globais() -> None:
    """Substitui o modelo legado de lote por lote global + setor.

    Esta implantação foi deliberadamente aprovada sem migração de dados: os
    registros de reservas e vendas de ingresso anteriores são descartados,
    preservando produtos e os demais dados operacionais da plataforma.
    """
    try:
        inspector = inspect(engine)
        tabelas = set(inspector.get_table_names())
        novas_tabelas = {"eventoloteglobal", "eventolotesetor", "eventolotesetorpreco"}
        if novas_tabelas.issubset(tabelas):
            return
        if not ({"eventolote", "eventolotepreco"} & tabelas) and not (novas_tabelas & tabelas):
            return

        def ident(nome: str) -> str:
            return "`" + nome.replace("`", "``") + "`"

        with engine.begin() as conexao:
            conexao.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            try:
                # Reservas, checkouts e vendas exclusivamente de ingresso não
                # pertencem ao novo modelo. Itens de produtos não são tocados.
                if "checkout_asaas_item" in tabelas:
                    conexao.execute(text("DELETE FROM checkout_asaas_item WHERE lote_id IS NOT NULL"))
                if "checkout_asaas_pagador" in tabelas and "checkout_asaas" in tabelas:
                    conexao.execute(text(
                        "DELETE pagador FROM checkout_asaas_pagador pagador "
                        "INNER JOIN checkout_asaas checkout_ ON "
                        "checkout_.checkout_asaas_id = pagador.checkout_asaas_id "
                        "WHERE checkout_.reserva_ingresso_id IS NOT NULL"
                    ))
                if "checkout_asaas" in tabelas:
                    conexao.execute(text("DELETE FROM checkout_asaas WHERE reserva_ingresso_id IS NOT NULL"))
                if "reserva_ingresso_participante" in tabelas:
                    conexao.execute(text("DELETE FROM reserva_ingresso_participante"))
                if "reserva_ingresso" in tabelas:
                    conexao.execute(text("DELETE FROM reserva_ingresso"))
                if "itvendaparticipantehistorico" in tabelas and "itvenda" in tabelas:
                    conexao.execute(text(
                        "DELETE historico FROM itvendaparticipantehistorico historico "
                        "INNER JOIN itvenda item ON item.itvenda_id = historico.itvenda_id "
                        "WHERE item.tipoitem = 'INGRESSO'"
                    ))
                if "pagvenda" in tabelas and "venda" in tabelas:
                    conexao.execute(text(
                        "DELETE pagamento FROM pagvenda pagamento "
                        "INNER JOIN venda venda_ ON venda_.venda_id = pagamento.venda_id "
                        "WHERE venda_.tipovenda = 'INGRESSO'"
                    ))
                if "itvenda" in tabelas:
                    conexao.execute(text("DELETE FROM itvenda WHERE tipoitem = 'INGRESSO'"))
                if "venda" in tabelas:
                    conexao.execute(text("DELETE FROM venda WHERE tipovenda = 'INGRESSO'"))

                # Remove qualquer chave estrangeira ainda apontando para as
                # tabelas antigas (ou uma tentativa parcial da nova estrutura)
                # antes de apagá-las.
                for tabela in tabelas:
                    for chave in inspector.get_foreign_keys(tabela):
                        if chave.get("referred_table") not in {
                            "eventolote", "eventolotepreco", "eventoloteglobal",
                            "eventolotesetor", "eventolotesetorpreco",
                        }:
                            continue
                        nome = chave.get("name")
                        if nome:
                            conexao.execute(text(
                                f"ALTER TABLE {ident(tabela)} DROP FOREIGN KEY {ident(nome)}"
                            ))

                conexao.execute(text("DROP TABLE IF EXISTS eventolotesetorpreco"))
                conexao.execute(text("DROP TABLE IF EXISTS eventolotesetor"))
                conexao.execute(text("DROP TABLE IF EXISTS eventoloteglobal"))
                conexao.execute(text("DROP TABLE IF EXISTS eventolotepreco"))
                conexao.execute(text("DROP TABLE IF EXISTS eventolote"))
                conexao.execute(text("""
                    CREATE TABLE eventoloteglobal (
                      loteglobal_id BIGINT AUTO_INCREMENT PRIMARY KEY,
                      organizacao_id BIGINT NOT NULL,
                      loja_id BIGINT NOT NULL,
                      evento_id BIGINT NOT NULL,
                      nrlote INT NOT NULL,
                      nmlote VARCHAR(80) NOT NULL,
                      dtiniciovenda DATETIME NULL,
                      dtfimvenda DATETIME NULL,
                      gatilhovirada ENUM('DATA','ESGOTAMENTO','HIBRIDO') NOT NULL DEFAULT 'HIBRIDO',
                      situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
                      dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                      dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                      UNIQUE KEY uk_eventoloteglobal_evento_numero (evento_id, nrlote),
                      INDEX idx_eventoloteglobal_evento (evento_id, situacao, nrlote),
                      CONSTRAINT fk_eventoloteglobal_evento FOREIGN KEY (evento_id)
                        REFERENCES evento(evento_id) ON DELETE CASCADE ON UPDATE CASCADE,
                      CONSTRAINT fk_eventoloteglobal_loja FOREIGN KEY (loja_id)
                        REFERENCES loja(loja_id) ON DELETE RESTRICT ON UPDATE CASCADE,
                      CHECK (dtfimvenda IS NULL OR dtiniciovenda IS NULL OR dtfimvenda > dtiniciovenda)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """))
                conexao.execute(text("""
                    CREATE TABLE eventolotesetor (
                      lote_id BIGINT AUTO_INCREMENT PRIMARY KEY,
                      loteglobal_id BIGINT NOT NULL,
                      eventosetor_id BIGINT NOT NULL,
                      qtlimite INT NOT NULL,
                      qtvendidalote INT NOT NULL DEFAULT 0,
                      situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
                      dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                      dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                      UNIQUE KEY uk_eventolotesetor_global_setor (loteglobal_id, eventosetor_id),
                      INDEX idx_eventolotesetor_setor (eventosetor_id, situacao),
                      CONSTRAINT fk_eventolotesetor_global FOREIGN KEY (loteglobal_id)
                        REFERENCES eventoloteglobal(loteglobal_id) ON DELETE CASCADE,
                      CONSTRAINT fk_eventolotesetor_setor FOREIGN KEY (eventosetor_id)
                        REFERENCES eventosetor(eventosetor_id) ON DELETE RESTRICT ON UPDATE CASCADE,
                      CHECK (qtlimite > 0), CHECK (qtvendidalote >= 0), CHECK (qtvendidalote <= qtlimite)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """))
                conexao.execute(text("""
                    CREATE TABLE eventolotesetorpreco (
                      lotepreco_id BIGINT AUTO_INCREMENT PRIMARY KEY,
                      lote_id BIGINT NOT NULL,
                      modalidade_id BIGINT NOT NULL,
                      nmpreco VARCHAR(100) NOT NULL,
                      tipopreco VARCHAR(30) NOT NULL,
                      vrpreco DECIMAL(10,2) NOT NULL,
                      qtlimitemodalidade BIGINT NULL,
                      nrminutosaposinicio INT NULL,
                      travarentradaaposlimite BOOLEAN NOT NULL DEFAULT FALSE,
                      aplicacotalegal BOOLEAN NOT NULL DEFAULT FALSE,
                      exigecomprovante BOOLEAN NOT NULL DEFAULT FALSE,
                      situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
                      nrordem INT NOT NULL DEFAULT 1,
                      dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                      dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
                      UNIQUE KEY uk_eventolotesetorpreco_tipo (lote_id, tipopreco),
                      CONSTRAINT fk_eventolotesetorpreco_lote FOREIGN KEY (lote_id)
                        REFERENCES eventolotesetor(lote_id) ON DELETE CASCADE,
                      CONSTRAINT fk_eventolotesetorpreco_modalidade FOREIGN KEY (modalidade_id)
                        REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT,
                      CHECK (vrpreco >= 0)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """))

                for tabela, coluna, referencia, nome in (
                    ("itvenda", "lote_id", "eventolotesetor(lote_id)", "fk_itvenda_lote"),
                    ("itvenda", "lotepreco_id", "eventolotesetorpreco(lotepreco_id)", "fk_itvenda_lotepreco"),
                    ("itcarrinho", "lote_id", "eventolotesetor(lote_id)", "fk_itcarrinho_lote"),
                    ("reserva_ingresso", "lote_id", "eventolotesetor(lote_id)", "fk_reserva_lote"),
                    ("reserva_ingresso", "lotepreco_id", "eventolotesetorpreco(lotepreco_id)", "fk_reserva_lotepreco"),
                    ("checkout_asaas_item", "lote_id", "eventolotesetor(lote_id)", "fk_checkout_asaas_item_lote"),
                ):
                    if tabela in tabelas:
                        conexao.execute(text(
                            f"ALTER TABLE {ident(tabela)} ADD CONSTRAINT {ident(nome)} "
                            f"FOREIGN KEY ({ident(coluna)}) REFERENCES {referencia}"
                        ))
            finally:
                conexao.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        logger.warning("Modelo legado de lotes substituído pelo modelo global por setor.")
    except Exception:
        logger.exception("Não foi possível reconstruir o modelo de lotes globais")
        raise


@app.on_event("startup")
def normalizar_capacidade_por_setor_nos_lotes() -> None:
    """Converte o antigo "saldo restante" em limites explícitos por setor.

    Cada etapa comercial continua reaproveitando apenas o estoque não vendido
    do mesmo setor. Este ajuste é idempotente e também corrige configurações
    antigas que ultrapassavam a capacidade física do próprio setor.
    """
    try:
        inspector = inspect(engine)
        if not {"eventolotesetor", "eventosetor"}.issubset(
            set(inspector.get_table_names())
        ):
            return

        with engine.begin() as conexao:
            conexao.execute(
                text(
                    """
                    UPDATE eventolotesetor lote
                    INNER JOIN eventosetor setor
                      ON setor.eventosetor_id = lote.eventosetor_id
                    SET lote.qtlimite = setor.qtcapacidade
                    WHERE lote.qtlimite IS NULL
                       OR (
                         lote.qtlimite > setor.qtcapacidade
                         AND COALESCE(lote.qtvendidalote, 0) <= setor.qtcapacidade
                       )
                    """
                )
            )

            coluna_limite = next(
                (
                    coluna
                    for coluna in inspector.get_columns("eventolotesetor")
                    if coluna["name"] == "qtlimite"
                ),
                None,
            )
            if coluna_limite and coluna_limite.get("nullable", True):
                conexao.execute(
                    text("ALTER TABLE eventolotesetor MODIFY qtlimite INT NOT NULL")
                )
        logger.info("Capacidades dos lotes normalizadas por setor.")
    except Exception:
        logger.exception("Não foi possível normalizar as capacidades por setor")
        raise


# A conexão Mercado Pago é independente da estrutura legada do Asaas. A
# migração abaixo é aditiva e mantém ASAAS como escolha das lojas existentes.
@app.on_event("startup")
def garantir_estrutura_mercado_pago() -> None:
    try:
        LojaMercadoPago.__table__.create(bind=engine, checkfirst=True)
        CheckoutMercadoPago.__table__.create(bind=engine, checkfirst=True)
        inspector = inspect(engine)
        tabelas = set(inspector.get_table_names())
        if {'lojamercadopago', 'titularfinanceiro'}.issubset(tabelas):
            colunas_mp = {coluna['name']: coluna for coluna in inspector.get_columns('lojamercadopago')}
            with engine.begin() as conexao:
                if not colunas_mp['loja_id']['nullable']:
                    conexao.execute(text('ALTER TABLE lojamercadopago MODIFY COLUMN loja_id BIGINT NULL'))
                if 'titularfinanceiro_id' not in colunas_mp:
                    conexao.execute(text('ALTER TABLE lojamercadopago ADD COLUMN titularfinanceiro_id BIGINT NULL'))
                indices_mp = {indice['name'] for indice in inspector.get_indexes('lojamercadopago')}
                if 'idx_lojamercadopago_titular_ambiente' not in indices_mp:
                    conexao.execute(text('ALTER TABLE lojamercadopago ADD INDEX idx_lojamercadopago_titular_ambiente (titularfinanceiro_id, ambiente)'))
                if 'uq_lojamercadopago_titular_ambiente_usuario' not in indices_mp:
                    conexao.execute(text('ALTER TABLE lojamercadopago ADD UNIQUE KEY uq_lojamercadopago_titular_ambiente_usuario (titularfinanceiro_id, ambiente, mercadopago_user_id)'))
                fks_mp = {fk['name'] for fk in inspector.get_foreign_keys('lojamercadopago')}
                if 'fk_lojamercadopago_titular_org' not in fks_mp:
                    conexao.execute(text('ALTER TABLE lojamercadopago ADD CONSTRAINT fk_lojamercadopago_titular_org FOREIGN KEY (organizacao_id, titularfinanceiro_id) REFERENCES titularfinanceiro (organizacao_id, titularfinanceiro_id)'))
            from app.models.titularmercadopago_pendente import TitularMercadoPagoPendente
            TitularMercadoPagoPendente.__table__.create(bind=engine, checkfirst=True)
        if "checkout_mercadopago" in tabelas:
            colunas_checkout_mp = {
                coluna["name"]
                for coluna in inspector.get_columns("checkout_mercadopago")
            }
            if "dtemailconfirmacao" not in colunas_checkout_mp:
                with engine.begin() as conexao:
                    conexao.execute(
                        text(
                            "ALTER TABLE checkout_mercadopago "
                            "ADD COLUMN dtemailconfirmacao DATETIME NULL "
                            "AFTER dtconfirmacao"
                        )
                    )
        if "loja" not in inspector.get_table_names():
            return
        colunas = {coluna["name"] for coluna in inspector.get_columns("loja")}
        if "provedor_pagamento" not in colunas:
            with engine.begin() as conexao:
                conexao.execute(
                    text(
                        "ALTER TABLE loja ADD COLUMN provedor_pagamento "
                        "VARCHAR(20) NOT NULL DEFAULT 'ASAAS'"
                    )
                )
        logger.info("Estrutura de integração Mercado Pago verificada.")
    except Exception:
        logger.exception("Não foi possível preparar a integração Mercado Pago")
        raise


# Uma cortesia confirmada é uma venda paga por R$ 0,00, sem gateway externo.
# Esta correção é idempotente e recupera registros criados antes de o fluxo de
# campanhas preencher a PagVenda como PAGO.
@app.on_event("startup")
def normalizar_pagamentos_de_cortesia() -> None:
    try:
        inspector = inspect(engine)
        tabelas = set(inspector.get_table_names())
        if not {"venda", "pagvenda"}.issubset(tabelas):
            return
        with engine.begin() as conexao:
            resultado = conexao.execute(
                text(
                    """
                    UPDATE pagvenda AS pag
                    INNER JOIN venda AS venda ON venda.venda_id = pag.venda_id
                    SET pag.dsmetodopag = 'CORTESIA',
                        pag.provedor = 'CORTESIA',
                        pag.vrpagvenda = 0.00,
                        pag.sitpagvenda = 'PAGO',
                        pag.idtransacaopagvenda = COALESCE(
                            NULLIF(pag.idtransacaopagvenda, ''),
                            CONCAT('CORTESIA-', pag.venda_id)
                        ),
                        pag.dtconftranspagvenda = COALESCE(
                            pag.dtconftranspagvenda,
                            venda.dtultatu,
                            venda.dtcriacao,
                            NOW()
                        )
                    WHERE venda.sitvenda = 'PAGA'
                      AND COALESCE(venda.totalvenda, 0) = 0
                      AND (
                        UPPER(COALESCE(pag.dsmetodopag, '')) = 'CORTESIA'
                        OR UPPER(COALESCE(pag.provedor, '')) = 'CORTESIA'
                      )
                    """
                )
            )
        if resultado.rowcount:
            logger.info("%s pagamento(s) de cortesia normalizado(s).", resultado.rowcount)
    except Exception:
        logger.exception("Não foi possível normalizar os pagamentos de cortesia")
        raise


@app.on_event('startup')
def garantir_tabela_identidade_social_cliente() -> None:
    """Mantém a tabela de vínculos Google/Apple disponível em todos os ambientes."""
    try:
        ClienteIdentidadeSocial.__table__.create(bind=engine, checkfirst=True)
    except Exception:
        logger.exception('Não foi possível criar a tabela clienteidentidadesocial')
        raise


# As verificações de esquema abaixo são compatíveis com instância única, mas
# algumas delas também atualizam dados legados. Em réplicas, executá-las ao
# mesmo tempo poderia causar deadlock no MySQL durante uma inicialização.
@app.on_event("startup")
def garantir_tabela_confirmacao_email_cliente() -> None:
    ClienteEmailConfirmacao.__table__.create(bind=engine, checkfirst=True)


@app.on_event("startup")
def garantir_tabela_dados_cartao() -> None:
    MercadoPagoDadosCartao.__table__.create(bind=engine, checkfirst=True)


@app.on_event("startup")
def garantir_confirmacao_mercado_pago():
    from app.models.lojamercadopago import LojaMercadoPagoPendente
    LojaMercadoPagoPendente.__table__.create(bind=engine, checkfirst=True)


@app.on_event("startup")
def garantir_campos_atracao() -> None:
    if engine.dialect.name != "mysql":
        return
    with engine.begin() as conexao:
        atuais = {coluna["name"] for coluna in inspect(conexao).get_columns("atracao")}
        for coluna, definicao in (
            ("urlfoto2atracao", "VARCHAR(255) NULL"),
            ("urlfoto3atracao", "VARCHAR(255) NULL"),
            ("instagram", "VARCHAR(255) NULL"),
            ("telefone_contato", "VARCHAR(30) NULL"),
            ("video_instagram", "VARCHAR(500) NULL"),
            ("video_youtube", "VARCHAR(500) NULL"),
        ):
            if coluna not in atuais:
                conexao.execute(text(f"ALTER TABLE atracao ADD COLUMN `{coluna}` {definicao}"))


@app.on_event('startup')
def criar_tabelas_stripe_connect():
    LojaStripe.__table__.create(bind=engine, checkfirst=True)
    CheckoutStripe.__table__.create(bind=engine, checkfirst=True)
    with engine.begin() as conexao:
        colunas = {coluna['name'] for coluna in inspect(conexao).get_columns('checkout_stripe')}
        if 'vrcashbackusado' not in colunas:
            conexao.execute(text('ALTER TABLE checkout_stripe ADD COLUMN vrcashbackusado DECIMAL(10,2) NOT NULL DEFAULT 0'))
        if 'dadosentrega' not in colunas:
            conexao.execute(text('ALTER TABLE checkout_stripe ADD COLUMN dadosentrega TEXT NULL'))
        if 'metodo' not in colunas:
            conexao.execute(text("ALTER TABLE checkout_stripe ADD COLUMN metodo VARCHAR(20) NOT NULL DEFAULT 'APPLE_PAY'"))


@app.on_event("startup")
def garantir_preferencia_mensagem_cashback() -> None:
    with engine.begin() as conexao:
        inspector = inspect(conexao)
        if not inspector.has_table("cashback_config"):
            return
        colunas = {coluna["name"] for coluna in inspector.get_columns("cashback_config")}
        if "exibemensagemcompra" not in colunas:
            conexao.execute(text(
                "ALTER TABLE cashback_config ADD COLUMN exibemensagemcompra BOOLEAN NOT NULL DEFAULT 0"
            ))


@app.on_event("startup")
def garantir_historico_terminal_point() -> None:
    if not inspect(engine).has_table(CaixaTerminalPoint.__tablename__):
        return
    try:
        CaixaTerminalPointHistorico.__table__.create(bind=engine, checkfirst=True)
    except SQLAlchemyError:
        logger.exception("Não foi possível criar a tabela de histórico do terminal Point")


_startup_handlers_originais = list(app.router.on_startup)
app.router.on_startup.clear()


def executar_inicializacao_serializada() -> None:
    if engine.dialect.name != "mysql":
        for handler in _startup_handlers_originais:
            handler()
        return

    with engine.connect() as conexao_bloqueio:
        bloqueado = conexao_bloqueio.execute(
            text("SELECT GET_LOCK('clubbar_startup_schema', 120)")
        ).scalar()
        if bloqueado != 1:
            raise RuntimeError("Não foi possível obter o bloqueio de inicialização do banco.")
        try:
            from scripts.database.migrations.preparar_identificacoes_operacionais import (
                preparar_identificacoes,
            )

            preparar_identificacoes()
            for handler in _startup_handlers_originais:
                handler()
        finally:
            conexao_bloqueio.execute(text("SELECT RELEASE_LOCK('clubbar_startup_schema')"))


app.add_event_handler("startup", executar_inicializacao_serializada)


@app.get("/health")
def health():
    banco_online = False
    try:
        with engine.connect() as conexao:
            conexao.execute(text("SELECT 1"))
        banco_online = True
    except Exception:
        logging.exception("Falha no health check do banco de dados")

    producao = APP_ENV in {"production", "prod"}
    return {
        "status": "ok" if banco_online else "degraded",
        "api": "online",
        "database": "online" if banco_online else "offline",
        "environment": "P" if producao else "D",
    }


@app.get("/")
def serve_flutter():
    return FileResponse("app/static/index.html")


@app.get("/favicon.png")
def serve_favicon():
    return FileResponse("app/static/favicon.png")


@app.head("/uploads/{chave:path}")
@app.get("/uploads/{chave:path}")
def servir_upload(chave: str, request: Request):
    try:
        arquivo = obter_arquivo(chave)
    except ValueError:
        return JSONResponse(status_code=404, content={"detail": "Arquivo não encontrado."})
    if arquivo is None:
        return JSONResponse(status_code=404, content={"detail": "Arquivo não encontrado."})
    conteudo, content_type = arquivo
    if chave.startswith('eventos/audio/'):
        total = len(conteudo)
        headers = {'Cache-Control': 'public, max-age=86400', 'Accept-Ranges': 'bytes'}
        faixa = request.headers.get('range')
        if faixa:
            import re
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', faixa.strip())
            if not match or not any(match.groups()) or total == 0:
                return Response(status_code=416, headers={**headers, 'Content-Range': f'bytes */{total}'})
            inicio_txt, fim_txt = match.groups()
            if not inicio_txt:
                tamanho = int(fim_txt)
                inicio, fim = max(total - tamanho, 0), total - 1
            else:
                inicio = int(inicio_txt)
                fim = min(int(fim_txt), total - 1) if fim_txt else total - 1
            if inicio >= total or inicio > fim:
                return Response(status_code=416, headers={**headers, 'Content-Range': f'bytes */{total}'})
            headers.update({'Content-Range': f'bytes {inicio}-{fim}/{total}', 'Content-Length': str(fim - inicio + 1)})
            return Response(content=b'' if request.method == 'HEAD' else conteudo[inicio:fim + 1], status_code=206, media_type=content_type, headers=headers)
        headers['Content-Length'] = str(total)
        return Response(content=b'' if request.method == 'HEAD' else conteudo, media_type=content_type, headers=headers)
    return Response(
        content=conteudo,
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )

@app.get("/.well-known/assetlinks.json")
def assetlinks():
    return FileResponse("app/static/.well-known/assetlinks.json")

@app.get("/{full_path:path}")
def serve_flutter_routes(full_path: str):
    if (
        full_path.startswith("uploads")
        or full_path.startswith("assets")
        or full_path.startswith(".well-known")
        or full_path == "health"
        or full_path.startswith("docs")
        or full_path.startswith("redoc")
        or full_path.startswith("openapi.json")
    ):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    return FileResponse("app/static/index.html")
