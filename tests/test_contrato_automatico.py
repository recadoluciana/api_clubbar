import asyncio
import unittest
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
from hashlib import sha256
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from fastapi import HTTPException
from starlette.requests import Request
from app.models.titularfinanceiro import TitularFinanceiro
from app.models.leadmensagem import LeadMensagem
from app.models.loja import Loja
from app.models.pagvenda import PagVenda
from app.models.venda import Venda
from app.models.usuario import Usuario
from app.models.organizacao import Organizacao
from app.models.taxapadrao import TaxaPadrao
from app.services.contrato_automatico import (
    Cidade, Estado, ContratoPadrao, LeadParceiro, LeadEstabelecimento,
    LeadEstabelecimentoContrato, garantir_contrato, preencher_contrato_portal,
)
from app.routers.contratolead import EnderecoContratoPortal, LeadEstabelecimentoContratoCreate, RetificacaoContratoIn, aceitar_contrato, atualizar_endereco_contrato_portal, criar_contrato, criar_retificacao, cancelar_retificacao, previsualizar_contrato, previsualizar_retificacao
from app.routers.contratolead import (
    ContratoSubstitutivoIn, cancelar_contrato_substitutivo, contrato_pdf_admin,
    disponibilizar_contrato_substitutivo,
)
from app.services.contrato_automatico import contrato_integral_vigente


@compiles(BigInteger, "sqlite")
def sqlite_integer(type_, compiler, **kw):
    return "INTEGER"


class ContratoAutomaticoTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        for model in [Estado, Cidade, LeadParceiro, Organizacao, TitularFinanceiro, LeadEstabelecimento, ContratoPadrao, TaxaPadrao, LeadEstabelecimentoContrato, LeadMensagem, Loja, Usuario, Venda, PagVenda]:
            model.__table__.create(self.engine)
        self.db = Session(self.engine)
        self.db.add_all([
            Estado(estado_id=1, pais_id=1, sgestado="MG", nmestado="Minas Gerais"),
            Cidade(cidade_id=1, pais_id=1, estado_id=1, nmcidade="Teste"),
            LeadParceiro(leadparceiro_id=1, nmresponsavel="Pessoa", telefone="11999990000", email="teste@example.com"),
            ContratoPadrao(contratopadrao_id=1, versao="v1", titulo="Contrato", conteudomodelo="Clubbar: {{NOME_ESTABELECIMENTO}}; {{CPF_CNPJ}}; {{TAXA_PRODUTOS}}; {{ENDERECO}}", vrimplantacao=10, sitcontrato="ATIVO"),
            TaxaPadrao(taxapadrao_id=1, nrversao=1, pctaxaproduto=5, pctaxaingresso=10, vrtaxaminimaingresso=2.99, sittaxapadrao="VIGENTE"),
        ])
        self.est = LeadEstabelecimento(leadestabelecimento_id=1, leadparceiro_id=1, nmestabelecimento="Clubbar", tipo="BAR", estado_id=1, cidade_id=1, cpfcnpj="11144477735")
        self.db.add(self.est)
        self.db.commit()
        async def conversao_simulada(db, lead, estabelecimento):
            db.commit()
        self.conversao_patch = patch("app.routers.contratolead._converter_apos_assinatura", side_effect=conversao_simulada)
        self.conversao_patch.start()
        self.addCleanup(self.conversao_patch.stop)
        self.email_patch = patch('app.routers.contratolead.enviar_aviso_retificacao')
        self.email = self.email_patch.start()
        self.addCleanup(self.email_patch.stop)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_mesmo_documento_em_estabelecimentos_da_conta(self):
        self.est.cpfcnpj = "52998224725"
        self.db.commit()
        self.db.add(LeadEstabelecimento(leadparceiro_id=1, nmestabelecimento="Outra", tipo="BAR", cpfcnpj="52998224725"))
        self.db.commit()
        self.assertEqual(2, self.db.query(LeadEstabelecimento).filter_by(cpfcnpj="52998224725").count())

    def test_banco_rejeita_documento_ausente_ou_vazio(self):
        from sqlalchemy.exc import IntegrityError
        for documento in (None, '', '   '):
            with self.subTest(documento=documento):
                self.db.add(LeadEstabelecimento(
                    leadparceiro_id=1, nmestabelecimento="Sem documento",
                    tipo="BAR", cpfcnpj=documento,
                ))
                with self.assertRaises(IntegrityError):
                    self.db.commit()
                self.db.rollback()

    def test_falha_na_conversao_reverte_assinatura(self):
        contrato = garantir_contrato(self.db, self.est)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.completar_endereco(contrato.leadestabelecimentocontrato_id)
        self.db.commit()
        self.db.autoflush = False
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with patch("app.routers.contratolead._converter_apos_assinatura", side_effect=HTTPException(409, "Conflito")):
            with self.assertRaises(HTTPException):
                asyncio.run(aceitar_contrato(contrato.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        self.db.refresh(contrato)
        self.assertNotEqual("ACEITO", contrato.status)

    def test_email_existente_permite_assinar_sem_conceder_acesso(self):
        from app.routers.leadparceiro import EmailResponsavelJaCadastrado
        contrato = garantir_contrato(self.db, self.est)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.completar_endereco(contrato.leadestabelecimentocontrato_id)
        self.db.autoflush = False
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with patch("app.routers.contratolead._converter_apos_assinatura", side_effect=EmailResponsavelJaCadastrado()):
            resposta = asyncio.run(aceitar_contrato(contrato.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
            self.db.expire_all()
            self.assertEqual("ACEITO", self.db.get(LeadEstabelecimentoContrato, contrato.leadestabelecimentocontrato_id).status)
            self.assertEqual("ACEITOU_PARCERIA", self.db.get(LeadEstabelecimento, 1).status.value)
            self.assertTrue(resposta["ativacao_pendente"])
            self.assertEqual(0, self.db.query(Organizacao).count())
            resposta = asyncio.run(aceitar_contrato(contrato.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
            self.assertTrue(resposta["ativacao_pendente"])

    def test_email_existente_na_conversao_real_registra_assinatura(self):
        from app.models.usuario import Usuario
        Usuario.__table__.create(self.engine, checkfirst=True)
        self.db.add(Organizacao(organizacao_id=2, nmorganizacao="Empresa existente",
                                emailorganizacao="teste@example.com", telorganizacao="11999999999"))
        self.db.add(Usuario(usuario_id=5, organizacao_id=2, nmusuario="Responsável",
                            emailuser="teste@example.com", senhahashuser="hash",
                            dscargo="SUPERADMIN", situsuario="ATIVO"))
        self.est.documento_conferido = self.est.cpfcnpj
        self.est.nome_titular_conferido = "Titular"
        self.db.get(LeadParceiro, 1).nmorganizacao = "Empresa nova"
        self.db.commit()
        contrato = garantir_contrato(self.db, self.est)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.completar_endereco(contrato.leadestabelecimentocontrato_id)
        self.conversao_patch.stop()
        self.db.autoflush = False
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        resultado = asyncio.run(aceitar_contrato(contrato.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual("ACEITO", resultado["status"])
        self.assertTrue(resultado["ativacao_pendente"])
        self.assertEqual(2, self.db.get(Usuario, 5).organizacao_id)
        self.assertEqual(0, self.db.query(Loja).count())
        from app.models.cardapio import CategoriaPadrao
        from app.models.categoria import Categoria
        from app.models.cobrancaimplantacao import CobrancaImplantacao
        from app.routers.leadparceiro import converter_lead_em_parceiro
        from app.schemas.leadparceiro import ConverterLeadParceiroIn
        for model in (CategoriaPadrao, Categoria, CobrancaImplantacao):
            model.__table__.create(self.engine, checkfirst=True)
        dados = ConverterLeadParceiroIn(
            leadestabelecimento_id=1, tipo_loja="BAR",
            email_responsavel="teste@example.com", organizacao_id_destino=2,
        )
        destino_incorreto = dados.model_copy(update={"organizacao_id_destino": 999})
        with self.assertRaises(HTTPException) as erro:
            asyncio.run(converter_lead_em_parceiro(1, destino_incorreto, {}, self.db))
        self.assertEqual(409, erro.exception.status_code)
        self.assertEqual(0, self.db.query(Loja).count())
        resultado = asyncio.run(converter_lead_em_parceiro(1, dados, {}, self.db))
        loja = self.db.query(Loja).filter_by(leadestabelecimento_id=1).one()
        self.assertEqual(2, loja.organizacao_id)
        self.assertEqual(5, resultado["superadmin"]["usuario_id"])
        self.assertEqual("hash", self.db.get(Usuario, 5).senhahashuser)
        self.assertEqual("CONVERTIDO", getattr(self.est.status, "value", self.est.status))
        self.assertEqual(Decimal("2.99"), loja.vrtaxaminimaingresso)
        with self.assertRaises(HTTPException):
            asyncio.run(converter_lead_em_parceiro(1, dados, {}, self.db))
        self.assertEqual(1, self.db.query(Loja).filter_by(leadestabelecimento_id=1).count())

    def test_assinatura_cria_parceiro_automaticamente(self):
        from app.models.cardapio import CategoriaPadrao
        from app.models.categoria import Categoria
        from app.models.usuario import Usuario
        from app.models.cobrancaimplantacao import CobrancaImplantacao
        for model in [CategoriaPadrao, Categoria, Usuario, CobrancaImplantacao]:
            model.__table__.create(self.engine, checkfirst=True)
        self.conversao_patch.stop()
        lead = self.db.get(LeadParceiro, 1)
        lead.nmorganizacao = "Empresa Exemplo"
        self.db.get(TaxaPadrao, 1).vranuidade = Decimal('690.00')
        self.db.get(TaxaPadrao, 1).vrmensalidade = Decimal('0.00')
        self.est.cpfcnpj = "52998224725"
        self.est.documento_conferido = "52998224725"
        self.est.nome_titular_conferido = "Titular conferido"
        from scripts.database.seed.seed_contrato_padrao import CONTRATO_V1, gerar_modelo_comercial
        self.db.get(ContratoPadrao, 1).conteudomodelo = gerar_modelo_comercial(CONTRATO_V1)
        contrato = garantir_contrato(self.db, self.est)
        self.est.vrtaxaprod = Decimal('2.00')
        self.est.prazo_mensalidade_meses = 1
        self.est.prazo_taxa_produtos_meses = 1
        from app.services.contrato_automatico import atualizar_contrato_pendente
        atualizar_contrato_pendente(self.db, self.est)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.assertNotIn('primeiros três meses', contrato.conteudocontrato)
        self.assertTrue(contrato.conteudocontrato.startswith("PRÉ-CONTRATO DE PARCERIA COMERCIAL CLUBBAR"))
        self.assertIn('Anuidade: R$ 690,00, sem prazo determinado', contrato.conteudocontrato)
        self.assertIn('Mensalidade: R$ 0,00 (isenção) durante 1 mês', contrato.conteudocontrato)
        self.assertIn('Taxa de produtos: 2,00% durante 1 mês', contrato.conteudocontrato)
        self.assertIn('Mensalidade: entre R$ 190,00 e R$ 390,00', contrato.conteudocontrato)
        self.assertIn('a partir do segundo mês', contrato.conteudocontrato)
        self.assertIn('ou isenção, conforme o volume de vendas de ingressos', contrato.conteudocontrato)
        self.completar_endereco(contrato.leadestabelecimentocontrato_id)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        # Reproduz SessionLocal de produção, que desativa o autoflush.
        self.db.autoflush = False
        with patch("app.routers.leadparceiro.enviar_convite_parceiro"):
            asyncio.run(aceitar_contrato(contrato.leadestabelecimentocontrato_id, req, lead, self.db))
        self.assertEqual("ACEITO", contrato.status)
        self.assertEqual("CONVERTIDO", getattr(self.est.status, "value", self.est.status))
        self.assertEqual(1, self.db.query(Loja).count())
        loja = self.db.query(Loja).one()
        self.assertEqual(Decimal('690.00'), loja.vranuidade)
        self.assertEqual(Decimal('0.00'), loja.vrmensalidade)
        self.assertEqual(1, loja.prazo_mensalidade_meses)
        self.assertEqual(1, loja.prazo_taxa_produtos_meses)
        self.assertEqual(contrato.dtaceite, loja.dtinicio_taxa_produtos)
        self.assertEqual((2, 10, 2.99), tuple(float(v) for v in (loja.vrtaxaprod, loja.vrtaxaing, loja.vrtaxaminimaingresso)))
        self.assertEqual(1, self.db.query(Organizacao).count())
        self.assertGreater(self.db.query(Usuario).count(), 0)
        usuarios = self.db.query(Usuario).count()
        with patch("app.routers.leadparceiro.enviar_convite_parceiro") as convite:
            asyncio.run(aceitar_contrato(contrato.leadestabelecimentocontrato_id, req, lead, self.db))
        self.assertEqual(1, self.db.query(Loja).count())
        self.assertEqual(usuarios, self.db.query(Usuario).count())
        convite.assert_not_called()

    def test_modalidades_geram_condicoes_e_taxas_consistentes(self):
        from scripts.database.seed.seed_contrato_padrao import CONTRATO_V1, gerar_modelo_comercial
        modelo = self.db.get(ContratoPadrao, 1)
        modelo.conteudomodelo = gerar_modelo_comercial(CONTRATO_V1)
        taxa = self.db.get(TaxaPadrao, 1)
        taxa.vranuidade = Decimal('100.00')
        taxa.vrmensalidade = Decimal('49.90')
        contrato = garantir_contrato(self.db, self.est)
        self.assertEqual((5, 10, 2.99), tuple(float(v) for v in (contrato.vrtaxaprod, contrato.vrtaxaing, contrato.vrtaxaminimaingresso)))
        self.assertEqual(Decimal('100.00'), contrato.vranuidade)
        self.assertEqual(Decimal('49.90'), contrato.vrmensalidade)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.assertIsNone(contrato.modalidade_comercial)
        self.assertIn("R$ 49,90", contrato.conteudocontrato)
        self.assertNotIn("{{CONDICOES_COMERCIAIS}}", contrato.conteudocontrato)
        self.completar_endereco(contrato.leadestabelecimentocontrato_id)
        self.assertIn("R$ 49,90", contrato.conteudocontrato)
        self.assertIn("10%", contrato.conteudocontrato)
        self.assertIn("Anuidade: R$ 100,00", contrato.conteudocontrato)

    def test_admin_edita_minimo_do_ingresso_no_contrato_pendente(self):
        from app.routers.leadparceiro import atualizar_estabelecimento
        from app.schemas.leadparceiro import LeadEstabelecimentoOut, LeadEstabelecimentoUpdate

        # Modelo comercial já cadastrado antes de o mínimo ser editável no Admin.
        modelo = self.db.get(ContratoPadrao, 1)
        modelo.conteudomodelo = (
            "{{CONDICOES_COMERCIAIS}}\nTaxa de conveniência de "
            "8% sobre o preço do ingresso, sem valor mínimo."
        )
        contrato = garantir_contrato(self.db, self.est)
        cadastro = dict(nmestabelecimento="Clubbar", tipo="BAR", cpfcnpj=self.est.cpfcnpj,
                        estado_id=1, cidade_id=1)

        def salvar(**condicoes):
            dados = LeadEstabelecimentoUpdate(**cadastro, **condicoes)
            resposta = atualizar_estabelecimento(1, 1, dados, {}, self.db)
            return LeadEstabelecimentoOut.model_validate(resposta).vrtaxaminimaingresso

        self.assertEqual(salvar(vrtaxaminimaingresso="125.49"), 125.49)
        self.assertEqual(salvar(vranuidade="150.00", vrmensalidade="0.00"), 125.49)
        self.assertEqual(contrato.vranuidade, Decimal('150.00'))
        self.assertEqual(contrato.vrmensalidade, Decimal('0.00'))
        self.assertEqual(salvar(), 125.49)
        self.assertEqual(contrato.vranuidade, Decimal('150.00'))
        self.assertEqual(contrato.vrtaxaminimaingresso, Decimal("125.49"))
        self.assertIn("mínimo de R$ 125,49 por ingresso", contrato.conteudocontrato)
        self.assertNotIn("sem valor mínimo", contrato.conteudocontrato)
        self.assertEqual(salvar(vrtaxaminimaingresso="0.00"), 0)
        self.assertIn("sem valor mínimo", contrato.conteudocontrato)
        contrato.status = "ACEITO"
        self.db.commit()
        with self.assertRaises(HTTPException) as bloqueio:
            salvar(vrtaxaminimaingresso="3.00")
        self.assertEqual(bloqueio.exception.status_code, 409)
        self.assertEqual(contrato.vrtaxaminimaingresso, Decimal("0.00"))

    def test_contrato_novo_nao_impoe_tres_meses(self):
        from scripts.database.seed.seed_contrato_padrao import CONTRATO_V1, gerar_modelo_comercial
        self.db.get(ContratoPadrao, 1).conteudomodelo = gerar_modelo_comercial(CONTRATO_V1)
        contrato = garantir_contrato(self.db, self.est)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.assertNotIn("três meses", contrato.conteudocontrato)
        self.assertIn("Mensalidade: R$ 0,00 (isenção), sem prazo determinado", contrato.conteudocontrato)

    def test_previa_e_geracao_preservam_zeros_e_prazos_independentes(self):
        self.db.get(ContratoPadrao, 1).conteudomodelo = "{{CONDICOES_COMERCIAIS}}"
        taxa = self.db.get(TaxaPadrao, 1)
        taxa.vranuidade = Decimal("690.00")
        taxa.vrmensalidade = Decimal("99.00")
        self.est.vranuidade = Decimal("0.00")
        self.est.vrmensalidade = Decimal("0.00")
        self.est.vrtaxaprod = Decimal("0.00")
        self.est.tipovenda = "INGRESSOS"
        self.est.prazo_anuidade_meses = 4
        self.est.prazo_mensalidade_meses = 2
        self.est.prazo_taxa_produtos_meses = 6
        self.db.flush()
        dados = LeadEstabelecimentoContratoCreate(cpfcnpj=self.est.cpfcnpj, nmrazaosocial="Minha empresa")

        previa = previsualizar_contrato(1, dados, {}, self.db)["conteudocontrato"]
        contrato = criar_contrato(1, dados, {}, self.db)

        self.assertEqual(previa, contrato["conteudocontrato"])
        self.assertEqual((0, 0, 0), (contrato["vranuidade"], contrato["vrmensalidade"], contrato["vrtaxaprod"]))
        self.assertIn("Anuidade: R$ 0,00 (isenção) durante 4 meses", previa)
        self.assertIn("Mensalidade: R$ 0,00 (isenção) durante 2 meses", previa)
        self.assertIn("Taxa de produtos: 0,00% (isenção) durante 6 meses", previa)
        self.assertIn("Mensalidade: R$ 190,00 ou isenção", previa)
        self.assertIn("a partir do 3º mês", previa)
        self.assertIn("a partir do 7º mês", previa)
        self.assertNotIn("volume de vendas de produtos", previa)

    def test_resumo_usa_primeira_venda_confirmada_sem_alterar_contrato_assinado(self):
        from app.routers.leadparceiro import _serializar_estabelecimento

        self.est.prazo_mensalidade_meses = 1
        self.est.prazo_taxa_produtos_meses = 1
        contrato = garantir_contrato(self.db, self.est)
        contrato.status = "ACEITO"
        contrato.conteudocontrato = "Cláusula histórica assinada a partir da assinatura."
        contrato.hashdocumento = sha256(contrato.conteudocontrato.encode()).hexdigest()
        hash_assinado = contrato.hashdocumento
        self.db.add(Loja(
            loja_id=1, organizacao_id=1, leadestabelecimento_id=1,
            nmloja="Teste", cpfcnpjloja=self.est.cpfcnpj,
        ))
        for venda_id, status, valor in (
            (1, "CANCELADA", 25), (2, "PAGA", 0), (3, "PAGA", 25), (4, "PAGA", 50),
        ):
            self.db.add(Venda(
                venda_id=venda_id, loja_id=1, organizacao_id=1, tipovenda="PRODUTO",
                sitvenda=status, totalvenda=valor, dtcriacao=datetime(2026, 12, venda_id),
            ))
            self.db.add(PagVenda(
                venda_id=venda_id, dsmetodopag="PIX", sitpagvenda="PAGO",
                vrpagvenda=valor, dtconftranspagvenda=datetime(2026, 12, venda_id + 1),
            ))
        self.db.flush()

        resumo = _serializar_estabelecimento(self.db, self.est)
        self.assertEqual(date(2026, 12, 4), resumo["inicio_operacao"])
        self.assertTrue(resumo["condicoes_posteriores_propostas"])
        self.assertIn("de 3% a 6%", resumo["condicoes_posteriores"][1])
        self.assertEqual(hash_assinado, contrato.hashdocumento)

    def test_migracao_atualiza_so_pendentes_e_e_idempotente(self):
        from scripts.database.seed.seed_contrato_padrao import CONTRATO_V1
        from scripts.database.migrations import ativar_contrato_comercial
        self.db.get(ContratoPadrao, 1).conteudomodelo = CONTRATO_V1
        self.db.get(TaxaPadrao, 1).vrmensalidade = Decimal("75.00")
        contrato = garantir_contrato(self.db, self.est)
        # Simula um contrato anterior aos campos de anuidade e mensalidade.
        contrato.vranuidade = None
        contrato.vrmensalidade = None
        self.est.vranuidade = None
        self.est.vrmensalidade = None
        self.db.commit()
        contrato_id = contrato.leadestabelecimentocontrato_id
        with patch.object(ativar_contrato_comercial, "SessionLocal", return_value=self.db):
            ativar_contrato_comercial.main()
        contrato = self.db.get(LeadEstabelecimentoContrato, contrato_id)
        self.assertIn("{{CONDICOES_COMERCIAIS}}", contrato.conteudocontrato)
        preencher_contrato_portal(self.db, 1, contrato.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        with patch.object(ativar_contrato_comercial, "SessionLocal", return_value=self.db):
            ativar_contrato_comercial.main()
        contrato = self.db.get(LeadEstabelecimentoContrato, contrato_id)
        self.assertEqual("ENVIADO", contrato.status)
        self.assertIn("R$ 75,00", contrato.conteudocontrato)
        self.assertNotIn("três meses", contrato.conteudocontrato)

    def test_novo_contrato_nao_cobra_implantacao_mesmo_com_modelo_antigo(self):
        contrato = garantir_contrato(self.db, self.est)
        self.assertEqual(float(contrato.vrimplantacao), 0)

    def completar_endereco(self, contrato_id):
        dados = EnderecoContratoPortal(
            cep="30130000", endereco="Rua da Bahia", numero="100",
            bairro="Centro", estado_id=1, cidade_id=1,
        )
        return atualizar_endereco_contrato_portal(
            contrato_id, dados, self.db.get(LeadParceiro, 1), self.db,
        )

    def contrato_aceito(self):
        item = garantir_contrato(self.db, self.est)
        preencher_contrato_portal(self.db, 1, item.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.completar_endereco(item.leadestabelecimentocontrato_id)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(item.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(self.est.status.value, "ACEITOU_PARCERIA")
        self.assertEqual(self.est.dtaceite, item.dtaceite)
        return item

    def dados_retificacao(self, **alteracoes):
        dados = dict(
            motivo="Correção dos dados informados na assinatura original.",
            cpfcnpj="12345678901", nmrazaosocial="Minha empresa",
            cep="30130000", endereco="Rua da Bahia", numero="200",
            bairro="Centro", estado_id=1, cidade_id=1,
            vrtaxaprod="6.00", vrtaxaing="10.00", vrtaxaminimaingresso="2.00",
        )
        dados.update(alteracoes)
        return RetificacaoContratoIn(**dados)

    def test_contrato_integral_substitui_o_anterior_so_apos_aceite(self):
        original = self.contrato_aceito()
        id_original = original.leadestabelecimentocontrato_id
        texto_original, hash_original, aceite_original = original.conteudocontrato, original.hashdocumento, original.dtaceite
        termo = criar_retificacao(1, self.dados_retificacao(
            vrtaxaprod="2.00", vranuidade="690.00", vrmensalidade="0.00",
            prazo_taxa_produtos_meses=1, prazo_mensalidade_meses=1,
        ), {}, self.db)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(termo["leadestabelecimentocontrato_id"], req, self.db.get(LeadParceiro, 1), self.db))
        dados = ContratoSubstitutivoIn(
            contrato_vigente_id=id_original,
            conteudocontrato=texto_original + "\nO contrato passa a substituir a versão anterior somente após seu aceite.",
        )
        novo = disponibilizar_contrato_substitutivo(1, dados, {}, self.db)
        id_novo = novo["leadestabelecimentocontrato_id"]
        self.assertEqual(novo["status"], "ENVIADO")
        self.assertEqual(novo["tipoinstrumento"], "SUBSTITUICAO")
        self.assertEqual(novo["contratoorigem_id"], id_original)
        self.assertEqual(novo["vrtaxaprod"], 2)
        self.assertEqual(novo["prazo_mensalidade_meses"], 1)
        self.assertEqual(novo["conteudocontrato"], dados.conteudocontrato)
        self.assertEqual(contrato_integral_vigente(self.db, 1).leadestabelecimentocontrato_id, id_original)
        self.assertEqual(disponibilizar_contrato_substitutivo(1, dados, {}, self.db)["leadestabelecimentocontrato_id"], id_novo)
        with self.assertRaises(HTTPException) as pendente:
            criar_retificacao(1, self.dados_retificacao(), {}, self.db)
        self.assertEqual(pendente.exception.status_code, 409)

        outro = LeadParceiro(nmresponsavel="Outro", telefone="11999990001", email="outro@example.com")
        self.db.add(outro)
        self.db.commit()
        with self.assertRaises(HTTPException) as sem_acesso:
            asyncio.run(aceitar_contrato(id_novo, req, outro, self.db))
        self.assertEqual(sem_acesso.exception.status_code, 404)

        with patch("app.routers.contratolead._converter_apos_assinatura") as converter:
            resposta = asyncio.run(aceitar_contrato(id_novo, req, self.db.get(LeadParceiro, 1), self.db))
            self.assertEqual(resposta["status"], "ACEITO")
            self.assertEqual(asyncio.run(aceitar_contrato(id_novo, req, self.db.get(LeadParceiro, 1), self.db))["dtaceite"], resposta["dtaceite"])
        converter.assert_not_called()
        self.assertEqual(contrato_integral_vigente(self.db, 1).leadestabelecimentocontrato_id, id_novo)
        self.assertEqual((original.conteudocontrato, original.hashdocumento, original.dtaceite, original.status),
                         (texto_original, hash_original, aceite_original, "ACEITO"))
        self.assertEqual(self.est.dtaceite, aceite_original)
        self.assertEqual(contrato_pdf_admin(id_original, {}, self.db).media_type, "application/pdf")
        self.assertEqual(contrato_pdf_admin(id_novo, {}, self.db).media_type, "application/pdf")
        self.assertIn(f"Contrato nº {id_novo}", previsualizar_retificacao(1, self.dados_retificacao(), {}, self.db)["conteudocontrato"])

    def test_contrato_substitutivo_cancelado_preserva_o_vigente(self):
        original = self.contrato_aceito()
        dados = ContratoSubstitutivoIn(
            contrato_vigente_id=original.leadestabelecimentocontrato_id,
            conteudocontrato=original.conteudocontrato + "\nConsolidação do contrato da parceria para nova assinatura.",
        )
        novo = disponibilizar_contrato_substitutivo(1, dados, {}, self.db)
        id_novo = novo["leadestabelecimentocontrato_id"]
        self.assertEqual(cancelar_contrato_substitutivo(id_novo, {}, self.db)["status"], "CANCELADO")
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with self.assertRaises(HTTPException) as bloqueado:
            asyncio.run(aceitar_contrato(id_novo, req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(bloqueado.exception.status_code, 409)
        self.assertEqual(contrato_integral_vigente(self.db, 1).leadestabelecimentocontrato_id, dados.contrato_vigente_id)

    def test_retificacao_preserva_original_e_so_aplica_apos_novo_aceite(self):
        original = self.contrato_aceito()
        texto_original, hash_original = original.conteudocontrato, original.hashdocumento
        dados = self.dados_retificacao()
        previa = previsualizar_retificacao(1, dados, {}, self.db)
        self.assertIn("200", previa["conteudocontrato"])
        termo = criar_retificacao(1, dados, {}, self.db)
        self.assertTrue(termo['email_enviado'])
        self.email.assert_called_once_with('teste@example.com', 'Pessoa', 'Clubbar', 1)
        self.assertEqual(termo["nrretificacao"], 1)
        self.assertEqual(termo["contratoorigem_id"], original.leadestabelecimentocontrato_id)
        self.assertEqual(self.est.numero, "100")
        self.assertEqual(float(self.est.vrtaxaprod), 5)
        with self.assertRaises(HTTPException) as error:
            criar_retificacao(1, dados, {}, self.db)
        self.assertEqual(error.exception.status_code, 409)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(termo["leadestabelecimentocontrato_id"], req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(self.est.numero, "200")
        self.assertEqual(float(self.est.vrtaxaprod), 6)
        self.assertEqual(original.conteudocontrato, texto_original)
        self.assertEqual(original.hashdocumento, hash_original)
        self.assertEqual(original.status, "ACEITO")
        self.assertEqual(self.est.status.value, "ACEITOU_PARCERIA")
        self.assertEqual(self.db.get(LeadEstabelecimentoContrato, termo["leadestabelecimentocontrato_id"]).status, "ACEITO")

    def test_falha_no_email_mantem_retificacao_e_informa_admin(self):
        self.contrato_aceito()
        self.email.side_effect = RuntimeError('provedor indisponível')
        resultado = criar_retificacao(1, self.dados_retificacao(), {}, self.db)
        self.assertFalse(resultado['email_enviado'])
        self.assertEqual('ENVIADO', self.db.get(LeadEstabelecimentoContrato, resultado['leadestabelecimentocontrato_id']).status)
        self.assertTrue(self.db.query(LeadMensagem).filter(LeadMensagem.mensagem.contains('Retificação nº 1')).first())

    def test_previa_nao_envia_email(self):
        self.contrato_aceito()
        previsualizar_retificacao(1, self.dados_retificacao(), {}, self.db)
        self.email.assert_not_called()

    def test_reabertura_de_contrato_assinado_recupera_aceite_da_parceria(self):
        original = self.contrato_aceito()
        self.est.status = "NOVO"
        self.est.dtaceite = None
        self.db.commit()

        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(
            original.leadestabelecimentocontrato_id,
            req,
            self.db.get(LeadParceiro, 1),
            self.db,
        ))

        self.assertEqual(self.est.status.value, "ACEITOU_PARCERIA")
        self.assertEqual(self.est.dtaceite, original.dtaceite)

    def test_cpf_cnpj_alterado_exige_confirmacao_mesma_parte(self):
        self.contrato_aceito()
        with self.assertRaises(HTTPException) as error:
            previsualizar_retificacao(1, self.dados_retificacao(cpfcnpj="52998224725"), {}, self.db)
        self.assertEqual(error.exception.status_code, 422)
        termo = criar_retificacao(1, self.dados_retificacao(cpfcnpj="52998224725", confirma_mesma_parte=True), {}, self.db)
        self.assertEqual(termo["cpfcnpjcontratante"], "52998224725")
        cancelar_retificacao(termo["leadestabelecimentocontrato_id"], {}, self.db)
        self.assertEqual(self.est.cpfcnpj, "11144477735")

    def test_retificacao_de_taxas_nao_sobrescreve_documento_da_loja(self):
        self.contrato_aceito()
        self.db.add(LeadEstabelecimento(
            leadparceiro_id=1, nmestabelecimento="Outra loja", tipo="BAR",
            cpfcnpj="12345678901",
        ))
        self.db.commit()
        termo = criar_retificacao(1, self.dados_retificacao(), {}, self.db)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(termo["leadestabelecimentocontrato_id"], req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(self.est.cpfcnpj, "11144477735")
        self.assertEqual(self.est.vrtaxaprod, Decimal('6.00'))
        self.assertEqual(self.db.get(LeadEstabelecimentoContrato, termo["leadestabelecimentocontrato_id"]).status, "ACEITO")

    def test_novo_acordo_renova_somente_prazo_de_produtos_apos_aceite(self):
        original = self.contrato_aceito()
        inicio = original.dtaceite
        self.db.add(Loja(loja_id=1, organizacao_id=1, leadestabelecimento_id=1,
                         nmloja='Clubbar', cpfcnpjloja='11144477735',
                         vrtaxaprod=original.vrtaxaprod, vranuidade=original.vranuidade,
                         vrmensalidade=original.vrmensalidade, prazo_taxa_produtos_meses=1,
                         dtinicio_taxa_produtos=inicio, dtinicio_anuidade=inicio,
                         dtinicio_mensalidade=inicio))
        original.prazo_taxa_produtos_meses = 1
        self.db.commit()
        dados = self.dados_retificacao(vrtaxaprod='5.00', prazo_taxa_produtos_meses=1,
                                      renovar_taxa_produtos=True)
        termo = criar_retificacao(1, dados, {}, self.db)
        loja = self.db.get(Loja, 1)
        self.assertEqual(inicio, loja.dtinicio_taxa_produtos)
        req = Request({'type': 'http', 'client': ('127.0.0.1', 123)})
        asyncio.run(aceitar_contrato(termo['leadestabelecimentocontrato_id'], req,
                                   self.db.get(LeadParceiro, 1), self.db))
        assinado = self.db.get(LeadEstabelecimentoContrato, termo['leadestabelecimentocontrato_id'])
        self.assertEqual(assinado.dtaceite, loja.dtinicio_taxa_produtos)
        self.assertEqual(inicio, loja.dtinicio_mensalidade)

    def test_retificacao_de_contratante_nao_confunde_documento_de_outro_lead(self):
        self.contrato_aceito()
        self.db.add(LeadParceiro(leadparceiro_id=2, nmresponsavel="Outra", telefone="11999990000", email="outra@example.com"))
        self.db.add(LeadEstabelecimento(
            leadparceiro_id=2, nmestabelecimento="Outra loja", tipo="BAR",
            cpfcnpj="52998224725",
        ))
        self.db.commit()
        termo = criar_retificacao(1, self.dados_retificacao(cpfcnpj="52998224725", confirma_mesma_parte=True), {}, self.db)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(termo["leadestabelecimentocontrato_id"], req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(self.est.cpfcnpj, "11144477735")

    def test_retificacao_do_contratante_preserva_documento_do_estabelecimento(self):
        original = self.contrato_aceito()
        from app.models.leadestabelecimento import StatusLeadEstabelecimento
        self.est.status = StatusLeadEstabelecimento.CONVERTIDO
        self.db.commit()
        with self.assertRaises(HTTPException):
            criar_retificacao(1, self.dados_retificacao(cpfcnpj="12345678900", confirma_mesma_parte=True), {}, self.db)
        termo = criar_retificacao(1, self.dados_retificacao(cpfcnpj="52998224725", confirma_mesma_parte=True), {}, self.db)
        self.assertEqual(original.cpfcnpjcontratante, '12345678901')
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        asyncio.run(aceitar_contrato(termo["leadestabelecimentocontrato_id"], req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(self.est.cpfcnpj, "11144477735")
        self.assertEqual(self.db.get(LeadEstabelecimentoContrato, termo["leadestabelecimentocontrato_id"]).cpfcnpjcontratante, "52998224725")
        self.assertEqual(original.cpfcnpjcontratante, '12345678901')

    def test_correcao_documento_sincroniza_loja_e_preserva_titular_e_contrato(self):
        from app.routers.leadparceiro import corrigir_documento_estabelecimento, CorrecaoDocumentoEstabelecimentoIn
        original = self.contrato_aceito()
        texto, documento_contrato = original.conteudocontrato, original.cpfcnpjcontratante
        org = Organizacao(organizacao_id=1, nmorganizacao="Empresa", emailorganizacao="teste@example.com", telorganizacao="11999999999")
        titular = TitularFinanceiro(titularfinanceiro_id=1, organizacao_id=1, tipotitular="PJ", cpfcnpj="11222333000181", nmrazaosocial="Titular", email="titular@example.com", telefone="11999999999", cep="30130000", endereco="Rua", numero="1", bairro="Centro", cidade_id=1, estado_id=1)
        loja = Loja(loja_id=1, organizacao_id=1, leadestabelecimento_id=1, titularfinanceiro_id=1, nmloja="Nome público", cpfcnpjloja="11144477735")
        self.db.add_all([org, titular, loja])
        self.db.commit()
        dados = CorrecaoDocumentoEstabelecimentoIn(documento_atual="11144477735", novo_documento="52998224725", nome_titular="Titular conferido")
        corrigir_documento_estabelecimento(1, 1, dados, {}, self.db)
        self.assertEqual(self.est.cpfcnpj, "52998224725")
        self.assertEqual(loja.cpfcnpjloja, "52998224725")
        self.assertEqual(loja.nmloja, "Nome público")
        self.assertEqual(titular.cpfcnpj, "11222333000181")
        self.assertEqual(loja.titularfinanceiro_id, 1)
        self.assertEqual((original.conteudocontrato, original.cpfcnpjcontratante), (texto, documento_contrato))
        self.assertEqual(self.est.documento_conferido, "52998224725")

    def test_correcao_rejeita_documento_desatualizado_ou_de_outra_conta(self):
        from app.routers.leadparceiro import corrigir_documento_estabelecimento, CorrecaoDocumentoEstabelecimentoIn
        self.db.add(LeadParceiro(leadparceiro_id=2, nmresponsavel="Outro", telefone="11999990000", email="outro@example.com"))
        self.db.add(LeadEstabelecimento(leadparceiro_id=2, nmestabelecimento="Outra loja", tipo="BAR", cpfcnpj="52998224725"))
        self.db.commit()
        for atual, novo in (("52998224725", "11144477735"), ("11144477735", "52998224725")):
            with self.subTest(atual=atual):
                with self.assertRaises(HTTPException) as erro:
                    corrigir_documento_estabelecimento(1, 1, CorrecaoDocumentoEstabelecimentoIn(documento_atual=atual, novo_documento=novo, nome_titular="Titular"), {}, self.db)
                self.assertEqual(409, erro.exception.status_code)
        self.assertEqual(self.est.cpfcnpj, "11144477735")

    def test_conferencia_manual_registra_titular_e_exige_documento_atual(self):
        from app.routers.leadparceiro import conferir_documento_estabelecimento, ConferenciaDocumentoIn
        with self.assertRaises(HTTPException) as erro:
            conferir_documento_estabelecimento(1, 1, ConferenciaDocumentoIn(cpfcnpj="52998224725", nome_titular="Titular"), {}, self.db)
        self.assertEqual(409, erro.exception.status_code)
        conferir_documento_estabelecimento(1, 1, ConferenciaDocumentoIn(cpfcnpj="11144477735", nome_titular="Titular conferido"), {}, self.db)
        self.assertEqual(self.est.documento_conferido, self.est.cpfcnpj)
        self.assertEqual(self.est.nome_titular_conferido, "Titular conferido")
        self.assertIsNotNone(self.est.dtconferencia_documento)

    def test_retificacao_cancelada_nao_pode_ser_assinada(self):
        self.contrato_aceito()
        termo = criar_retificacao(1, self.dados_retificacao(), {}, self.db)
        cancelar_retificacao(termo["leadestabelecimentocontrato_id"], {}, self.db)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with self.assertRaises(HTTPException) as error:
            asyncio.run(aceitar_contrato(termo["leadestabelecimentocontrato_id"], req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.est.numero, "100")

    def test_cria_rascunho_sem_documento_e_nao_duplica(self):
        item = garantir_contrato(self.db, self.est)
        self.assertEqual(item.status, "RASCUNHO")
        self.assertEqual(float(item.vrtaxaminimaingresso), 2.99)
        self.assertEqual(float(self.est.vrtaxaminimaingresso), 2.99)
        self.assertIn("[CPF/CNPJ a preencher]", item.conteudocontrato)
        self.assertEqual(garantir_contrato(self.db, self.est).leadestabelecimentocontrato_id, item.leadestabelecimentocontrato_id)
        self.assertEqual(self.db.query(LeadEstabelecimentoContrato).count(), 1)

    def test_formata_atividade_e_modalidade_de_venda_no_contrato(self):
        self.est.tipo = "CASA_NOTURNA"
        self.est.tipovenda = "AMBOS"
        modelo = self.db.get(ContratoPadrao, 1)
        modelo.conteudomodelo = (
            "Atividade: {{ATIVIDADE}}\n"
            "Modalidade de venda: {{MODALIDADE_VENDA}}"
        )
        self.db.commit()

        item = garantir_contrato(self.db, self.est)

        self.assertIn("Atividade: Casa Noturna", item.conteudocontrato)
        self.assertIn(
            "Modalidade de venda: Venda de produtos e ingressos",
            item.conteudocontrato,
        )
        self.assertNotIn("CASA_NOTURNA", item.conteudocontrato)
        self.assertNotIn("AMBOS", item.conteudocontrato)

    def test_preenche_sem_alterar_clausulas_e_preserva_aceito(self):
        item = garantir_contrato(self.db, self.est)
        item = preencher_contrato_portal(self.db, 1, item.leadestabelecimentocontrato_id, "123.456.789-01", "Minha empresa")
        self.assertTrue(item.conteudocontrato.startswith("Clubbar: Minha empresa; 12345678901; 5.00"))
        self.assertEqual(item.status, "ENVIADO")
        self.assertEqual(item.hashdocumento, sha256(item.conteudocontrato.encode()).hexdigest())
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with self.assertRaises(HTTPException) as error:
            asyncio.run(aceitar_contrato(item.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(error.exception.status_code, 422)
        self.assertIn("CEP", error.exception.detail)
        self.completar_endereco(item.leadestabelecimentocontrato_id)
        self.assertIn("Rua da Bahia, 100", item.conteudocontrato)
        self.assertNotIn("não informado", item.conteudocontrato)
        self.assertEqual(item.hashdocumento, sha256(item.conteudocontrato.encode()).hexdigest())
        asyncio.run(aceitar_contrato(item.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        frozen = item.conteudocontrato
        with self.assertRaises(HTTPException) as error:
            preencher_contrato_portal(self.db, 1, item.leadestabelecimentocontrato_id, "12345678901", "Outro")
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(garantir_contrato(self.db, self.est).conteudocontrato, frozen)
        with self.assertRaises(HTTPException) as error:
            self.completar_endereco(item.leadestabelecimentocontrato_id)
        self.assertEqual(error.exception.status_code, 409)

    def test_nao_permite_outro_lead_nem_assinatura_de_rascunho(self):
        item = garantir_contrato(self.db, self.est)
        with self.assertRaises(HTTPException) as error:
            preencher_contrato_portal(self.db, 2, item.leadestabelecimentocontrato_id, "12345678901", "Outro")
        self.assertEqual(error.exception.status_code, 404)
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with self.assertRaises(HTTPException) as error:
            asyncio.run(aceitar_contrato(item.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(error.exception.status_code, 422)

    def test_documento_incompleto_nao_finaliza(self):
        item = garantir_contrato(self.db, self.est)
        with self.assertRaises(HTTPException):
            preencher_contrato_portal(self.db, 1, item.leadestabelecimentocontrato_id, "123", "Outro")
        self.assertEqual(item.status, "RASCUNHO")

    def test_endereco_so_pode_ser_corrigido_pelo_proprio_lead(self):
        item = garantir_contrato(self.db, self.est)
        dados = EnderecoContratoPortal(
            cep="30130000", endereco="Rua da Bahia", numero="100",
            bairro="Centro", estado_id=1, cidade_id=1,
        )
        outro_lead = LeadParceiro(leadparceiro_id=2, nmresponsavel="Outro", telefone="11988880000", email="outro@example.com")
        self.db.add(outro_lead)
        self.db.commit()
        with self.assertRaises(HTTPException) as error:
            atualizar_endereco_contrato_portal(item.leadestabelecimentocontrato_id, dados, outro_lead, self.db)
        self.assertEqual(error.exception.status_code, 404)
        self.assertIsNone(self.est.endereco)

    def test_assinatura_rejeita_endereco_divergente_do_contrato(self):
        item = garantir_contrato(self.db, self.est)
        preencher_contrato_portal(self.db, 1, item.leadestabelecimentocontrato_id, "12345678901", "Minha empresa")
        self.completar_endereco(item.leadestabelecimentocontrato_id)
        self.est.numero = "200"
        self.db.commit()
        req = Request({"type": "http", "client": ("127.0.0.1", 123)})
        with self.assertRaises(HTTPException) as error:
            asyncio.run(aceitar_contrato(item.leadestabelecimentocontrato_id, req, self.db.get(LeadParceiro, 1), self.db))
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(item.status, "ENVIADO")

    def test_cadastro_com_email_repetido_e_documento_novo_e_recusado(self):
        from app.routers.leadparceiro import criar_interesse_parceiro
        from app.schemas.leadparceiro import LeadParceiroCreate
        dados = LeadParceiroCreate(nmresponsavel="Pessoa", nmorganizacao="Outra Empresa", telefone="11999990000", email="teste@example.com", estabelecimentos=[dict(nmestabelecimento="Novo bar", tipo="BAR", cpfcnpj="52998224725", estado_id=1, cidade_id=1, cep="30130000", endereco="Rua da Bahia", numero="100", bairro="Centro")])
        with self.assertRaises(HTTPException) as erro:
            criar_interesse_parceiro(dados, self.db)
        self.assertEqual(erro.exception.status_code, 409)
        self.assertIn("e-mail", erro.exception.detail)

    def test_cadastro_rejeita_email_ja_usado_por_outra_organizacao(self):
        from app.routers.leadparceiro import criar_interesse_parceiro
        from app.schemas.leadparceiro import LeadParceiroCreate
        self.db.add(Organizacao(organizacao_id=2, nmorganizacao="Outra empresa", emailorganizacao="empresa@example.com", telorganizacao="11999999999"))
        self.db.add(Usuario(organizacao_id=2, nmusuario="Pessoa", emailuser="existente@example.com", senhahashuser="hash"))
        self.db.commit()
        dados = LeadParceiroCreate(nmresponsavel="Pessoa", nmorganizacao="Nova", telefone="11999990000", email="EXISTENTE@example.com", estabelecimentos=[dict(nmestabelecimento="Bar", tipo="BAR", cpfcnpj="52998224725", estado_id=1, cidade_id=1, cep="30130000", endereco="Rua da Bahia", numero="100", bairro="Centro")])
        with self.assertRaises(HTTPException) as erro:
            criar_interesse_parceiro(dados, self.db)
        self.assertEqual(409, erro.exception.status_code)
        self.assertIn("outra organização", erro.exception.detail)

    def test_validacao_permite_email_da_propria_organizacao(self):
        from app.routers.leadparceiro import _validar_email_organizacao
        self.db.add(Organizacao(organizacao_id=2, leadparceiro_id=1, nmorganizacao="Empresa", emailorganizacao="teste@example.com", telorganizacao="11999999999"))
        self.db.add(Usuario(organizacao_id=2, nmusuario="Pessoa", emailuser="teste@example.com", senhahashuser="hash"))
        self.db.commit()
        _validar_email_organizacao(self.db, " TESTE@example.com ", lead_id=1)
        with self.assertRaises(HTTPException):
            _validar_email_organizacao(self.db, "teste@example.com", lead_id=2)

    def test_cadastro_inicial_aceita_duas_lojas_com_mesmo_documento(self):
        from app.routers.leadparceiro import criar_interesse_parceiro
        from app.schemas.leadparceiro import LeadParceiroCreate
        base = dict(tipo="BAR", cpfcnpj="52998224725", estado_id=1, cidade_id=1,
                    cep="30130000", endereco="Rua da Bahia", numero="100", bairro="Centro")
        dados = LeadParceiroCreate(nmresponsavel="Pessoa", nmorganizacao="Empresa", telefone="11999990000",
                                   email="outro@example.com", estabelecimentos=[
                                       dict(nmestabelecimento="Primeiro", **base),
                                       dict(nmestabelecimento="Segundo", **base)])
        with patch("app.routers.leadparceiro.validar_cep_lead"), patch("app.routers.leadparceiro.enviar_confirmacao_cadastro_lead"), patch("app.routers.leadparceiro.enviar_notificacao_interesse_suporte"):
            resultado = criar_interesse_parceiro(dados, self.db)
        itens = self.db.query(LeadEstabelecimento).filter_by(leadparceiro_id=resultado['leadparceiro_id']).all()
        self.assertEqual(len(itens), 2)
        self.assertEqual({item.cpfcnpj for item in itens}, {'52998224725'})

    def test_cadastro_portal_disponibiliza_contrato_na_mesma_transacao(self):
        from app.routers.portalparceiro import cadastrar_estabelecimento
        from app.schemas.portalparceiro import PortalEstabelecimentoCreate
        dados = PortalEstabelecimentoCreate(nmestabelecimento="Novo bar", tipo="BAR", cpfcnpj="52998224725", estado_id=1, cidade_id=1, cep="30130000", endereco="Rua da Bahia", numero="100", bairro="Centro")
        with patch("app.routers.portalparceiro.validar_cep_lead"), patch("app.routers.portalparceiro.enviar_notificacao_interesse_suporte"):
            resultado = cadastrar_estabelecimento(dados, self.db.get(LeadParceiro, 1), self.db)
        contrato = self.db.query(LeadEstabelecimentoContrato).filter_by(
            leadestabelecimento_id=resultado["leadestabelecimento_id"]).one()
        self.assertEqual(contrato.status, "RASCUNHO")
        self.assertTrue(contrato.conteudocontrato)
        with patch("app.routers.portalparceiro.validar_cep_lead"), patch("app.routers.portalparceiro.enviar_notificacao_interesse_suporte"):
            segundo = cadastrar_estabelecimento(dados, self.db.get(LeadParceiro, 1), self.db)
        self.assertNotEqual(resultado['leadestabelecimento_id'], segundo['leadestabelecimento_id'])
        self.db.add(LeadParceiro(leadparceiro_id=2, nmresponsavel="Outra", telefone="11999990000", email="outra@example.com"))
        self.db.commit()
        with patch("app.routers.portalparceiro.validar_cep_lead"), self.assertRaises(HTTPException) as erro:
            cadastrar_estabelecimento(dados, self.db.get(LeadParceiro, 2), self.db)
        self.assertEqual(409, erro.exception.status_code)
