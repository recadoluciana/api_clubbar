-- CLUBBAR / BITBEER
-- Schema completo para MySQL 8.0.16 ou superior.
-- Execute este arquivo dentro de um banco de dados já selecionado com USE.

SET NAMES utf8mb4;

CREATE TABLE operador (
  operador_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  nmoperador VARCHAR(200) NOT NULL,
  emailoperador VARCHAR(200) NOT NULL,
  senhahashoperador VARCHAR(255) NOT NULL,
  perfil VARCHAR(30) NOT NULL DEFAULT 'ADMIN',
  sitoperador VARCHAR(15) NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_operador_email (emailoperador)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- CLUBBAR / BITBEER - SCHEMA CORRIGIDO

CREATE TABLE pais (
  pais_id     BIGINT AUTO_INCREMENT PRIMARY KEY,
  cdpais      BIGINT NOT NULL,
  nmpais      VARCHAR(120) NOT NULL,
  sgpais      VARCHAR(5) NULL,
  dtcriacao   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu    DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  UNIQUE KEY uk_pais_cdpais (cdpais),
  UNIQUE KEY uk_pais_nome (nmpais)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE estado (
  estado_id   BIGINT AUTO_INCREMENT PRIMARY KEY,
  pais_id     BIGINT NOT NULL,
  cdibgeest   BIGINT NULL,
  sgestado    VARCHAR(5) NOT NULL,
  nmestado    VARCHAR(120) NOT NULL,
  dtcriacao   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu    DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_estado_pais
    FOREIGN KEY (pais_id)
    REFERENCES pais(pais_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,

  UNIQUE KEY uk_estado_ibge (cdibgeest),
  UNIQUE KEY uk_estado_pais_sigla (pais_id, sgestado),
  UNIQUE KEY uk_estado_pais_estadoid (pais_id, estado_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE cidade (
  cidade_id   BIGINT AUTO_INCREMENT PRIMARY KEY,
  pais_id     BIGINT NOT NULL,
  estado_id   BIGINT NOT NULL,
  nmcidade    VARCHAR(120) NOT NULL,
  cdibgecid   BIGINT NULL,
  dtcriacao   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu    DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_cidade_estado_pais
    FOREIGN KEY (pais_id, estado_id)
    REFERENCES estado(pais_id, estado_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,

  UNIQUE KEY uk_cidade_estado_nome (estado_id, nmcidade),
  UNIQUE KEY uk_cidade_ibge (cdibgecid),
  UNIQUE KEY uk_cidade_pais_estado_id (
    pais_id,
    estado_id,
    cidade_id
  )

) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE bairro (
  bairro_id   BIGINT AUTO_INCREMENT PRIMARY KEY,
  cidade_id   BIGINT NOT NULL,
  nmbairro    VARCHAR(120) NOT NULL,
  dtcriacao   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu    DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_bairro_cidade
    FOREIGN KEY (cidade_id)
    REFERENCES cidade(cidade_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,

  UNIQUE KEY uk_bairro_cidade_nome (cidade_id, nmbairro),
  UNIQUE KEY uk_bairro_id_cidade (bairro_id, cidade_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;


CREATE TABLE leadparceiro (
  leadparceiro_id   BIGINT AUTO_INCREMENT PRIMARY KEY,
  nmresponsavel     VARCHAR(120) NOT NULL,
  nmorganizacao     VARCHAR(160) NULL,
  telefone          VARCHAR(30) NOT NULL,
  email             VARCHAR(160) NOT NULL,

  dtcriacao         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu          DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  INDEX idx_leadparceiro_email (email),
  INDEX idx_leadparceiro_dtcriacao (dtcriacao)
)
ENGINE = InnoDB
DEFAULT CHARACTER SET = utf8mb4
COLLATE = utf8mb4_unicode_ci;

CREATE TABLE leadestabelecimento (
  leadestabelecimento_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadparceiro_id BIGINT NOT NULL,
  nmestabelecimento VARCHAR(160) NOT NULL,
  nmresponsavel VARCHAR(120) NULL,
  telefone_responsavel VARCHAR(30) NULL,
  email_responsavel VARCHAR(160) NULL,
  tipo VARCHAR(30) NOT NULL,
  tipovenda ENUM('PRODUTOS','INGRESSOS','AMBOS') NOT NULL DEFAULT 'AMBOS',
  cpfcnpj VARCHAR(14) NOT NULL,
  documento_conferido VARCHAR(14) NULL,
  nome_titular_conferido VARCHAR(160) NULL,
  dtconferencia_documento DATETIME NULL,
  telefone VARCHAR(30) NULL,
  email VARCHAR(160) NULL,
  estado_id BIGINT NULL,
  cidade_id BIGINT NULL,
  cep VARCHAR(9) NULL,
  endereco VARCHAR(255) NULL,
  numero VARCHAR(20) NULL,
  complemento VARCHAR(120) NULL,
  bairro VARCHAR(120) NULL,
  mensagem TEXT NULL,
  status ENUM(
    'NOVO','CONTATADO','NEGOCIANDO','ACEITOU_PARCERIA',
    'CONVERTIDO','RECUSOU_PARCERIA'
  ) NOT NULL DEFAULT 'NOVO',
  vrtaxaprod DECIMAL(10,2) NOT NULL DEFAULT 5,
  vrtaxaing DECIMAL(10,2) NOT NULL DEFAULT 10,
  vrtaxaminimaingresso DECIMAL(10,2) NOT NULL DEFAULT 2.99,
  vrimplantacao DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  vranuidade DECIMAL(10,2) NULL,
  vrmensalidade DECIMAL(10,2) NULL,
  prazo_anuidade_meses INT NULL,
  prazo_mensalidade_meses INT NULL,
  prazo_taxa_produtos_meses INT NULL,
  dtaceite DATETIME NULL,
  dtconversao DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_leadestabelecimento_lead FOREIGN KEY (leadparceiro_id)
    REFERENCES leadparceiro(leadparceiro_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_leadestabelecimento_estado FOREIGN KEY (estado_id) REFERENCES estado(estado_id),
  CONSTRAINT fk_leadestabelecimento_cidade FOREIGN KEY (cidade_id) REFERENCES cidade(cidade_id),
  CONSTRAINT chk_leadestabelecimento_tipo CHECK (
    tipo IN ('BAR','CASA_NOTURNA','PRODUTOR_EVENTOS','CASA_EVENTOS','RESTAURANTE','CONVENIENCIA','HAMBURGUERIA','PIZZARIA','LANCHONETE')
  ),
  CONSTRAINT ck_leadestabelecimento_cpfcnpj_preenchido CHECK (CHAR_LENGTH(TRIM(cpfcnpj)) > 0),
  INDEX idx_leadestabelecimento_lead (leadparceiro_id),
  INDEX idx_leadestabelecimento_status (status),
  KEY idx_leadestabelecimento_documento (cpfcnpj)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE leadmensagem (
  leadmensagem_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadparceiro_id BIGINT NOT NULL,
  leadestabelecimento_id BIGINT NOT NULL,
  origem ENUM('CLUBBAR', 'LEAD') NOT NULL,
  mensagem TEXT NOT NULL,
  lida CHAR(1) NOT NULL DEFAULT 'N',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CONSTRAINT fk_leadmensagem_lead
    FOREIGN KEY (leadparceiro_id)
    REFERENCES leadparceiro(leadparceiro_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,
  CONSTRAINT fk_leadmensagem_estabelecimento FOREIGN KEY (leadestabelecimento_id)
    REFERENCES leadestabelecimento(leadestabelecimento_id),

  CONSTRAINT chk_leadmensagem_lida
    CHECK (lida IN ('S', 'N')),

  INDEX idx_leadmensagem_lead_data (
    leadparceiro_id,
    dtcriacao
  ),
  INDEX idx_leadmensagem_estabelecimento (leadestabelecimento_id)
) ENGINE=InnoDB
DEFAULT CHARACTER SET=utf8mb4
COLLATE=utf8mb4_unicode_ci;

CREATE TABLE leadagendamento (
  leadagendamento_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadparceiro_id BIGINT NOT NULL,
  leadestabelecimento_id BIGINT NOT NULL,

  tipo ENUM(
    'DEMONSTRACAO',
    'LIGACAO',
    'REUNIAO_ONLINE',
    'VISITA'
  ) NOT NULL,

  dtagendamento DATETIME NOT NULL,
  observacao VARCHAR(500) NULL,

  status ENUM(
    'PENDENTE',
    'CONFIRMADO',
    'RECUSADO',
    'REALIZADO',
    'CANCELADO'
  ) NOT NULL DEFAULT 'PENDENTE',

  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_leadagendamento_lead
    FOREIGN KEY (leadparceiro_id)
    REFERENCES leadparceiro(leadparceiro_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,
  CONSTRAINT fk_leadagendamento_estabelecimento FOREIGN KEY (leadestabelecimento_id)
    REFERENCES leadestabelecimento(leadestabelecimento_id),

  INDEX idx_leadagendamento_lead_data (
    leadparceiro_id,
    dtagendamento
  ),
  INDEX idx_leadagendamento_estabelecimento (leadestabelecimento_id)
) ENGINE=InnoDB
DEFAULT CHARACTER SET=utf8mb4
COLLATE=utf8mb4_unicode_ci;

CREATE TABLE leadmaterial (
  leadmaterial_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadparceiro_id BIGINT NOT NULL,
  leadestabelecimento_id BIGINT NOT NULL,

  titulo VARCHAR(160) NOT NULL,
  descricao VARCHAR(500) NULL,
  tipo ENUM(
    'APRESENTACAO',
    'PROPOSTA',
    'CONTRATO',
    'VIDEO',
    'OUTRO'
  ) NOT NULL,

  urlarquivo VARCHAR(500) NOT NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CONSTRAINT fk_leadmaterial_lead
    FOREIGN KEY (leadparceiro_id)
    REFERENCES leadparceiro(leadparceiro_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,
  CONSTRAINT fk_leadmaterial_estabelecimento FOREIGN KEY (leadestabelecimento_id)
    REFERENCES leadestabelecimento(leadestabelecimento_id),

  INDEX idx_leadmaterial_lead (
    leadparceiro_id,
    dtcriacao
  ),
  INDEX idx_leadmaterial_estabelecimento (leadestabelecimento_id)
) ENGINE=InnoDB
DEFAULT CHARACTER SET=utf8mb4
COLLATE=utf8mb4_unicode_ci;

CREATE TABLE leadcodigo_acesso (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadparceiro_id BIGINT NOT NULL,
  documento VARCHAR(14) NOT NULL,
  codigo_hash VARCHAR(255) NOT NULL,
  expiracao DATETIME NOT NULL,
  tentativas INT NOT NULL DEFAULT 0,
  usado CHAR(1) NOT NULL DEFAULT 'N',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX ix_leadcodigo_acesso_leadparceiro_id (leadparceiro_id),
  INDEX ix_leadcodigo_acesso_documento (documento),
  CONSTRAINT fk_leadcodigo_acesso_lead FOREIGN KEY (leadparceiro_id) REFERENCES leadparceiro(leadparceiro_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE leadacesso (
  leadacesso_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadparceiro_id BIGINT NOT NULL,

  tokenhash CHAR(64) NOT NULL,
  dtvalidade DATETIME NOT NULL,
  dtultimoacesso DATETIME NULL,
  revogado CHAR(1) NOT NULL DEFAULT 'N',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,

  UNIQUE KEY uk_leadacesso_tokenhash (tokenhash),

  CONSTRAINT fk_leadacesso_lead
    FOREIGN KEY (leadparceiro_id)
    REFERENCES leadparceiro(leadparceiro_id)
    ON DELETE RESTRICT
    ON UPDATE RESTRICT,

  CONSTRAINT chk_leadacesso_revogado
    CHECK (revogado IN ('S', 'N'))
) ENGINE=InnoDB
DEFAULT CHARACTER SET=utf8mb4
COLLATE=utf8mb4_unicode_ci;

CREATE TABLE organizacao (
    organizacao_id BIGINT NOT NULL AUTO_INCREMENT,

    -- Identificação
    nmorganizacao VARCHAR(120) NOT NULL,
    nmresponsavelprincipal VARCHAR(120) NULL,

    -- Contato administrativo
    emailorganizacao VARCHAR(255) NOT NULL,
    telorganizacao VARCHAR(25) NOT NULL,
    -- Controle
    sitorganizacao VARCHAR(15) NOT NULL DEFAULT 'ATIVA',
    leadparceiro_id BIGINT NULL,

    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dtultatu DATETIME NULL
        DEFAULT NULL
        ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (organizacao_id),

    UNIQUE KEY uk_organizacao_leadparceiro (
      leadparceiro_id
    ),

    KEY idx_organizacao_nome (
        nmorganizacao
    ),

    KEY idx_organizacao_situacao (
        sitorganizacao
    ),

    CONSTRAINT fk_organizacao_leadparceiro
        FOREIGN KEY (leadparceiro_id)
        REFERENCES leadparceiro(leadparceiro_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT chk_organizacao_situacao
        CHECK (
            sitorganizacao IN (
                'ATIVA',
                'INATIVA',
                'BLOQUEADA'
            )
        )
)
ENGINE = InnoDB
DEFAULT CHARACTER SET = utf8mb4
COLLATE = utf8mb4_unicode_ci;

CREATE TABLE loja (
  loja_id        BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  leadestabelecimento_id BIGINT NULL,
  titularfinanceiro_id BIGINT NULL,
  nmloja         VARCHAR(120) NOT NULL,
  cpfcnpjloja    VARCHAR(14) NOT NULL,
  cnpjraiz       VARCHAR(8) NULL,
  tipoestabelecimento VARCHAR(10) NULL,
  nmrazaosocial  VARCHAR(160) NULL,
  endloja        VARCHAR(255) NULL,
  nrceploja      VARCHAR(9) NULL,
  nrendeloja     VARCHAR(20) NULL,
  complementoloja VARCHAR(120) NULL,
  dsrefeloja     VARCHAR(255) NULL,
  dsinstaloja    VARCHAR(255) NULL,
  dsbairroloja   VARCHAR(120) NULL,
  sitloja        VARCHAR(15) NOT NULL DEFAULT 'ATIVA',
  aberto24x7     CHAR(1) NOT NULL DEFAULT 'N',
  nrtelloja      VARCHAR(25) NULL,
  qtcpdloja      INT NULL,
  nrdiavalidade  BIGINT NOT NULL DEFAULT 90,
  idvalidadeprod CHAR(1) NOT NULL DEFAULT 'S',
  estado_id      BIGINT NULL,
  cidade_id      BIGINT NULL,
  tipoloja       VARCHAR(30) NULL,
  atendimentofisico CHAR(1) NOT NULL DEFAULT 'S',
  vendaprodutos  CHAR(1) NOT NULL DEFAULT 'S',
  vendaingressos CHAR(1) NOT NULL DEFAULT 'S',
  permiteentrega CHAR(1) NOT NULL DEFAULT 'N',
  urllogoloja    VARCHAR(255) NULL,
  urlfachadaloja VARCHAR(255) NULL,
  vrtaxaprod     DECIMAL(10,2) NOT NULL DEFAULT 5,
  vrtaxaing      DECIMAL(10,2) NOT NULL DEFAULT 10,
  vrtaxaminimaingresso DECIMAL(10,2) NOT NULL DEFAULT 2.99,
  dtcriacao      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  vranuidade     DECIMAL(10,2) NULL,
  vrmensalidade  DECIMAL(10,2) NULL,
  prazo_anuidade_meses INT NULL,
  prazo_mensalidade_meses INT NULL,
  prazo_taxa_produtos_meses INT NULL,
  dtinicio_anuidade DATETIME NULL,
  dtinicio_mensalidade DATETIME NULL,
  dtinicio_taxa_produtos DATETIME NULL,
  dtultatu       DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_loja_org
    FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_loja_cidade
    FOREIGN KEY (cidade_id) REFERENCES cidade(cidade_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_loja_estado
    FOREIGN KEY (estado_id) REFERENCES estado(estado_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_loja_leadestabelecimento
    FOREIGN KEY (leadestabelecimento_id) REFERENCES leadestabelecimento(leadestabelecimento_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT ck_loja_cpfcnpj_preenchido CHECK (CHAR_LENGTH(TRIM(cpfcnpjloja)) > 0),
  UNIQUE KEY uk_loja_leadestabelecimento (leadestabelecimento_id),
  KEY idx_loja_cpfcnpj (cpfcnpjloja),
  KEY idx_loja_cnpjraiz (cnpjraiz)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_loja_org ON loja(organizacao_id);
CREATE INDEX idx_loja_estado ON loja(estado_id);
ALTER TABLE loja
  ADD UNIQUE KEY uk_loja_org_id (organizacao_id, loja_id);

ALTER TABLE loja
  ADD CONSTRAINT chk_aberto24x7 CHECK (aberto24x7 IN ('S', 'N'));

ALTER TABLE loja
  ADD CONSTRAINT chk_idvalidadeprod CHECK (idvalidadeprod IN ('S', 'N'));
ALTER TABLE loja
  ADD CONSTRAINT chk_loja_capacidade CHECK (qtcpdloja IS NULL OR qtcpdloja > 0);

ALTER TABLE loja
  ADD CONSTRAINT chk_loja_atendimento_fisico
    CHECK (atendimentofisico IN ('S', 'N')),
  ADD CONSTRAINT chk_loja_venda_produtos
    CHECK (vendaprodutos IN ('S', 'N')),
  ADD CONSTRAINT chk_loja_venda_ingressos
    CHECK (vendaingressos IN ('S', 'N'));

CREATE TABLE lojaconteudo (
  lojaconteudo_id BIGINT AUTO_INCREMENT PRIMARY KEY, loja_id BIGINT NOT NULL,
  dsdetalhadaloja TEXT NULL, fotos JSON NULL, publicacoes JSON NULL, videos JSON NULL, configuracoes JSON NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT uq_lojaconteudo_loja UNIQUE (loja_id),
  CONSTRAINT fk_lojaconteudo_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE lojapoliticaingresso (
  lojapoliticaingresso_id BIGINT AUTO_INCREMENT PRIMARY KEY, loja_id BIGINT NOT NULL,
  dspoliticaingresso TEXT NULL, urlmapaingressos VARCHAR(255) NULL, dsmapaingressos TEXT NULL,
  dsorientacoesacesso TEXT NULL, configuracoes JSON NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT uq_lojapoliticaingresso_loja UNIQUE (loja_id),
  CONSTRAINT fk_lojapoliticaingresso_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

-- MySQL 8+
-- Uma loja possui no máximo um horário para cada dia da semana.
-- dia_semana: 1 = segunda-feira ... 7 = domingo.

CREATE TABLE lojahorario (
    lojahorario_id BIGINT NOT NULL AUTO_INCREMENT,
    loja_id BIGINT NOT NULL,
    diasemana TINYINT UNSIGNED NOT NULL,
    fechado BOOLEAN NOT NULL DEFAULT FALSE,
    horaabertura TIME NULL,
    horafechamento TIME NULL,
    fechadiaseguinte BOOLEAN NOT NULL DEFAULT FALSE,
    dtcriacao TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dtalteracao TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (lojahorario_id),
    CONSTRAINT uq_lojahorario_dia UNIQUE (loja_id, diasemana),
    CONSTRAINT fk_lojahorario_loja
        FOREIGN KEY (loja_id) REFERENCES loja (loja_id)
        ON UPDATE CASCADE
        ON DELETE CASCADE,
    CONSTRAINT ck_lojahorario_dia
        CHECK (diasemana BETWEEN 1 AND 7),
    CONSTRAINT ck_lojahorario_campos
        CHECK (
            (fechado = TRUE
                AND horaabertura IS NULL
                AND horafechamento IS NULL
                AND fechadiaseguinte = FALSE)
            OR
            (fechado = FALSE
                AND horaabertura IS NOT NULL
                AND horafechamento IS NOT NULL
                AND horaabertura <> horafechamento)
        )
) ENGINE=InnoDB
  DEFAULT CHARACTER SET = utf8mb4
  COLLATE = utf8mb4_unicode_ci;

CREATE TABLE cliente (
  cliente_id     BIGINT AUTO_INCREMENT PRIMARY KEY,
  nmcliente      VARCHAR(120) NOT NULL,
  emailcliente   VARCHAR(160) NOT NULL,
  senhahashcli   VARCHAR(255) NOT NULL,

  sitcliente     VARCHAR(15) NOT NULL DEFAULT 'ATIVO',
  emailconf      CHAR(1) NOT NULL DEFAULT 'N',
  cliente_padrao CHAR(1) NOT NULL DEFAULT 'N',

  nrtelcliente   VARCHAR(25) NULL,
  nrcpfcliente   CHAR(11) NULL,

  endcliente     VARCHAR(150) NULL,
  nrendcliente   VARCHAR(20) NULL,
  complcliente   VARCHAR(80) NULL,
  bairrocliente  VARCHAR(80) NULL,
  cepcliente     VARCHAR(20) NULL,
  cidadecliente  VARCHAR(100) NULL,
  ufcliente      CHAR(2) NULL,
  idcidadeibge   INT NULL,

  dtnascimento   DATE NULL,

  pais_id        BIGINT NULL,
  estado_id      BIGINT NULL,
  cidade_id      BIGINT NULL,

  idclienteasaas VARCHAR(100) NULL,

  dtcriacao      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu       DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  UNIQUE KEY uk_cliente_email (emailcliente),

  UNIQUE KEY uk_cliente_cpf (nrcpfcliente),

  CONSTRAINT fk_cliente_estado_pais
    FOREIGN KEY (pais_id, estado_id)
    REFERENCES estado(pais_id, estado_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_cliente_cidade_estado_pais
    FOREIGN KEY (pais_id, estado_id, cidade_id)
    REFERENCES cidade(pais_id, estado_id, cidade_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT chk_cliente_emailconf
    CHECK (emailconf IN ('S', 'N')),

  CONSTRAINT chk_cliente_padrao
    CHECK (cliente_padrao IN ('S', 'N')),

  CONSTRAINT chk_cliente_localizacao
    CHECK (
      (pais_id IS NULL AND estado_id IS NULL AND cidade_id IS NULL)
      OR
      (pais_id IS NOT NULL AND estado_id IS NOT NULL AND cidade_id IS NOT NULL)
    )

) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_cliente_asaas       ON cliente(idclienteasaas);

CREATE TABLE IF NOT EXISTS clienteidentidadesocial (
  clienteidentidadesocial_id BIGINT NOT NULL AUTO_INCREMENT,
  cliente_id BIGINT NOT NULL,
  provedor VARCHAR(20) NOT NULL,
  subject VARCHAR(255) NOT NULL,
  email VARCHAR(160) NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (clienteidentidadesocial_id),
  KEY ix_clienteidentidadesocial_cliente_id (cliente_id),
  UNIQUE KEY uq_clienteidentidadesocial_provedor_subject (provedor, subject),
  CONSTRAINT fk_clienteidentidadesocial_cliente
    FOREIGN KEY (cliente_id) REFERENCES cliente (cliente_id)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE titularfinanceiro (
  titularfinanceiro_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  tipotitular ENUM('PF','PJ') NOT NULL,
  cpfcnpj VARCHAR(14) NOT NULL,
  nmrazaosocial VARCHAR(160) NOT NULL,
  nmfantasia VARCHAR(160) NULL,
  dtnascimento DATE NULL,
  email VARCHAR(255) NOT NULL,
  telefone VARCHAR(25) NOT NULL,
  cep VARCHAR(9) NOT NULL,
  endereco VARCHAR(255) NOT NULL,
  numero VARCHAR(20) NOT NULL,
  complemento VARCHAR(120) NULL,
  bairro VARCHAR(120) NOT NULL,
  cidade_id BIGINT NOT NULL,
  estado_id BIGINT NOT NULL,
  vrfaturamentomensal DECIMAL(12,2) NOT NULL DEFAULT 0,
  asaas_account_id VARCHAR(100) NULL,
  asaas_wallet_id VARCHAR(100) NULL,
  asaas_api_key_criptografada TEXT NULL,
  status_asaas VARCHAR(30) NOT NULL DEFAULT 'NAO_INICIADO',
  onboarding_url TEXT NULL,
  dtultimaverificacao DATETIME NULL,
  sittitular VARCHAR(15) NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  INDEX idx_titularfinanceiro_organizacao (organizacao_id),
  INDEX ix_titularfinanceiro_sittitular (sittitular),
  UNIQUE KEY uk_titularfinanceiro_org_cpfcnpj (organizacao_id, cpfcnpj),
  UNIQUE KEY uk_titularfinanceiro_asaas_account (asaas_account_id),
  UNIQUE KEY uk_titularfinanceiro_asaas_wallet (asaas_wallet_id),
  UNIQUE KEY uk_titularfinanceiro_org_id (organizacao_id, titularfinanceiro_id),
  CONSTRAINT fk_titularfinanceiro_organizacao FOREIGN KEY (organizacao_id)
    REFERENCES organizacao(organizacao_id) ON UPDATE CASCADE ON DELETE RESTRICT,
  CONSTRAINT fk_titularfinanceiro_cidade FOREIGN KEY (cidade_id) REFERENCES cidade(cidade_id),
  CONSTRAINT fk_titularfinanceiro_estado FOREIGN KEY (estado_id) REFERENCES estado(estado_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE loja
  ADD CONSTRAINT fk_loja_titularfinanceiro
    FOREIGN KEY (titularfinanceiro_id) REFERENCES titularfinanceiro(titularfinanceiro_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT;

CREATE INDEX idx_loja_titularfinanceiro ON loja(titularfinanceiro_id);

ALTER TABLE loja
  ADD KEY idx_loja_org_titular (organizacao_id, titularfinanceiro_id),
  ADD CONSTRAINT fk_loja_titular_org
    FOREIGN KEY (organizacao_id, titularfinanceiro_id)
    REFERENCES titularfinanceiro(organizacao_id, titularfinanceiro_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  ADD CONSTRAINT chk_loja_tipo_estabelecimento
    CHECK (tipoestabelecimento IS NULL OR tipoestabelecimento IN ('MATRIZ', 'FILIAL'));

CREATE TABLE contratopadrao (
  contratopadrao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  versao VARCHAR(30) NOT NULL,
  titulo VARCHAR(160) NOT NULL,
  conteudomodelo LONGTEXT NOT NULL,
  vrimplantacao DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  sitcontrato VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  operador_id BIGINT NULL,
  dtvigencia DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_contratopadrao_versao (versao),
  INDEX idx_contratopadrao_situacao (sitcontrato),
  CONSTRAINT ck_contratopadrao_situacao CHECK (sitcontrato IN ('ATIVO','INATIVO'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE taxapadrao (
  taxapadrao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  nrversao BIGINT NOT NULL,
  pctaxaproduto DECIMAL(10,2) NOT NULL,
  pctaxaingresso DECIMAL(10,2) NOT NULL,
  vrtaxaminimaingresso DECIMAL(10,2) NOT NULL DEFAULT 2.99,
  vranuidade DECIMAL(10,2) NOT NULL DEFAULT 0,
  vrmensalidade DECIMAL(10,2) NOT NULL DEFAULT 0,
  sittaxapadrao VARCHAR(15) NOT NULL DEFAULT 'RASCUNHO',
  dtiniciovigencia DATETIME NULL,
  dtfimvigencia DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_taxapadrao_versao (nrversao),
  INDEX idx_taxapadrao_situacao (sittaxapadrao)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE leadestabelecimentocontrato (
  leadestabelecimentocontrato_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  tipoinstrumento VARCHAR(20) NOT NULL DEFAULT 'ORIGINAL',
  contratoorigem_id BIGINT NULL,
  nrretificacao INT NULL,
  dsjustificativa VARCHAR(500) NULL,
  mesmaparteconfirmada CHAR(1) NULL,
  leadestabelecimento_id BIGINT NOT NULL,
  titularfinanceiro_id BIGINT NULL,
  contratopadrao_id BIGINT NULL,
  taxapadrao_id BIGINT NULL,
  versao VARCHAR(30) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'RASCUNHO',
  vrtaxaprod DECIMAL(10,2) NOT NULL DEFAULT 5,
  vrtaxaing DECIMAL(10,2) NOT NULL DEFAULT 10,
  vrtaxaminimaingresso DECIMAL(10,2) NOT NULL DEFAULT 2.99,
  vrimplantacao DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  modalidade_comercial VARCHAR(20) NULL,
  vranuidade DECIMAL(10,2) NULL,
  vrmensalidade DECIMAL(10,2) NULL,
  prazo_anuidade_meses INT NULL,
  prazo_mensalidade_meses INT NULL,
  prazo_taxa_produtos_meses INT NULL,
  mensalidade_acordada DECIMAL(10,2) NULL,
  renova_taxa_produtos BOOLEAN NOT NULL DEFAULT 0,
  renova_anuidade BOOLEAN NOT NULL DEFAULT 0,
  renova_mensalidade BOOLEAN NOT NULL DEFAULT 0,
  tipopessoa VARCHAR(2) NULL,
  cpfcnpjcontratante VARCHAR(14) NULL,
  nmrazaosocial VARCHAR(160) NULL,
  cepcontratante VARCHAR(9) NULL,
  enderecocontratante VARCHAR(255) NULL,
  numerocontratante VARCHAR(20) NULL,
  complementocontratante VARCHAR(120) NULL,
  bairrocontratante VARCHAR(120) NULL,
  estado_id_contratante BIGINT NULL,
  cidade_id_contratante BIGINT NULL,
  conteudocontrato TEXT NOT NULL,
  hashdocumento CHAR(64) NULL,
  nmsignatario VARCHAR(160) NULL,
  cpfcnpjsignatario VARCHAR(14) NULL,
  ipaceite VARCHAR(45) NULL,
  dtaceite DATETIME NULL,
  dtdisponibilizacao DATETIME NULL,
  dtinicio DATETIME NULL,
  dtfim DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_leadestabelecimentocontrato_estabelecimento FOREIGN KEY (leadestabelecimento_id)
    REFERENCES leadestabelecimento(leadestabelecimento_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_contrato_retificacao_origem FOREIGN KEY (contratoorigem_id)
    REFERENCES leadestabelecimentocontrato(leadestabelecimentocontrato_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_leadestabelecimentocontrato_titular FOREIGN KEY (titularfinanceiro_id)
    REFERENCES titularfinanceiro(titularfinanceiro_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_leadestabelecimentocontrato_padrao FOREIGN KEY (contratopadrao_id)
    REFERENCES contratopadrao(contratopadrao_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_leadestabelecimentocontrato_taxa FOREIGN KEY (taxapadrao_id)
    REFERENCES taxapadrao(taxapadrao_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT chk_leadestabelecimentocontrato_status CHECK (
    status IN ('RASCUNHO','ENVIADO','ACEITO','RECUSADO','CANCELADO','EXPIRADO')
  ),
  INDEX idx_leadestabelecimentocontrato_estabelecimento (leadestabelecimento_id),
  INDEX idx_leadestabelecimentocontrato_padrao (contratopadrao_id),
  INDEX idx_leadestabelecimentocontrato_status (status),
  UNIQUE KEY uk_contrato_retificacao_numero (contratoorigem_id, nrretificacao)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cobrancaimplantacao (
  cobrancaimplantacao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  leadestabelecimentocontrato_id BIGINT NOT NULL,
  leadestabelecimento_id BIGINT NOT NULL,
  organizacao_id BIGINT NULL,
  valor DECIMAL(10,2) NOT NULL,
  status VARCHAR(15) NOT NULL DEFAULT 'PENDENTE',
  asaas_checkout_id VARCHAR(100) NULL,
  asaas_payment_id VARCHAR(100) NULL,
  asaas_checkout_url TEXT NULL,
  billing_type VARCHAR(30) NULL,
  external_reference VARCHAR(100) NOT NULL,
  justificativaisencao VARCHAR(500) NULL,
  operadorisencao_id BIGINT NULL,
  dtvencimento DATETIME NULL,
  dtpagamento DATETIME NULL,
  dtisencao DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_cobrancaimplantacao_contrato (leadestabelecimentocontrato_id),
  UNIQUE KEY uk_cobrancaimplantacao_checkout (asaas_checkout_id),
  UNIQUE KEY uk_cobrancaimplantacao_payment (asaas_payment_id),
  UNIQUE KEY uk_cobrancaimplantacao_referencia (external_reference),
  INDEX idx_cobrancaimplantacao_estabelecimento (leadestabelecimento_id),
  INDEX idx_cobrancaimplantacao_organizacao (organizacao_id),
  INDEX idx_cobrancaimplantacao_status (status),
  CONSTRAINT fk_cobrancaimplantacao_contrato FOREIGN KEY (leadestabelecimentocontrato_id) REFERENCES leadestabelecimentocontrato(leadestabelecimentocontrato_id),
  CONSTRAINT fk_cobrancaimplantacao_estabelecimento FOREIGN KEY (leadestabelecimento_id) REFERENCES leadestabelecimento(leadestabelecimento_id),
  CONSTRAINT fk_cobrancaimplantacao_organizacao FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
  CONSTRAINT ck_cobrancaimplantacao_status CHECK (status IN ('PENDENTE','PAGA','VENCIDA','CANCELADA','ISENTA'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE lojaasaas (
  lojaasaas_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  venda_id BIGINT NULL,
  ambiente VARCHAR(20) NOT NULL,
  asaas_account_id VARCHAR(100) NULL,
  asaas_wallet_id VARCHAR(100) NOT NULL,
  asaas_api_key_criptografada TEXT NOT NULL,
  webhook_token_hash CHAR(64) NOT NULL,
  statusintegracao VARCHAR(20) NOT NULL DEFAULT 'ATIVA',
  dtcriacao TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtalteracao TIMESTAMP NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_lojaasaas_loja_ambiente (loja_id, ambiente),
  UNIQUE KEY uq_lojaasaas_webhook_token_hash (webhook_token_hash),
  CONSTRAINT fk_lojaasaas_organizacao FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
  CONSTRAINT fk_lojaasaas_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE lojamercadopago (
  lojamercadopago_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  loja_id BIGINT NULL,
  titularfinanceiro_id BIGINT NULL,
  ambiente VARCHAR(20) NOT NULL,
  mercadopago_user_id VARCHAR(100) NULL,
  mercadopago_nome VARCHAR(255) NULL,
  public_key VARCHAR(255) NULL,
  access_token_criptografado TEXT NULL,
  refresh_token_criptografado TEXT NULL,
  token_expira_em DATETIME NULL,
  oauth_state_hash CHAR(64) NULL,
  oauth_state_expira_em DATETIME NULL,
  statusintegracao VARCHAR(20) NOT NULL DEFAULT 'PENDENTE',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtalteracao DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_lojamercadopago_loja_ambiente (loja_id, ambiente),
  UNIQUE KEY uq_lojamercadopago_loja_ambiente_usuario (loja_id, ambiente, mercadopago_user_id),
  UNIQUE KEY uq_lojamercadopago_titular_ambiente_usuario (titularfinanceiro_id, ambiente, mercadopago_user_id),
  UNIQUE KEY uq_lojamercadopago_oauth_state (oauth_state_hash),
  KEY idx_lojamercadopago_organizacao (organizacao_id),
  KEY idx_lojamercadopago_titular_ambiente (titularfinanceiro_id, ambiente),
  KEY idx_lojamercadopago_user (mercadopago_user_id),
  CONSTRAINT fk_lojamercadopago_organizacao
    FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
  CONSTRAINT fk_lojamercadopago_loja
    FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE CASCADE,
  CONSTRAINT fk_lojamercadopago_titular_org
    FOREIGN KEY (organizacao_id, titularfinanceiro_id)
    REFERENCES titularfinanceiro (organizacao_id, titularfinanceiro_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE clienteasaas (
  clienteasaas_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  cliente_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  asaas_customer_id VARCHAR(100) NOT NULL,
  dtcriacao TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtalteracao TIMESTAMP NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_clienteasaas_cliente_loja (cliente_id, loja_id),
  CONSTRAINT fk_clienteasaas_cliente FOREIGN KEY (cliente_id) REFERENCES cliente(cliente_id) ON DELETE CASCADE,
  CONSTRAINT fk_clienteasaas_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE clisenha (
  clisenha_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  cliente_id BIGINT NOT NULL,
  codigo VARCHAR(10) NOT NULL,
  expiracao DATETIME NOT NULL,
  usado CHAR(1) NOT NULL DEFAULT 'N',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_clisenha
    FOREIGN KEY (cliente_id) REFERENCES cliente(cliente_id)
    ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE usuario (
  usuario_id      BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id  BIGINT NOT NULL,
  loja_id         BIGINT NULL,
  nmusuario       VARCHAR(200) NOT NULL,
  emailuser       VARCHAR(200) NULL,
  identificacao  VARCHAR(64) NULL,
  senhahashuser   VARCHAR(255) NOT NULL,
  dscargo         ENUM(
    'SUPERADMIN',
    'ADMIN',
    'MANAGER',
    'CASHIER',
    'TOTEM',
    'BARMAN',
    'WAITER',
    'TICKETMAN',
    'MOTOBOY'
  ) NOT NULL DEFAULT 'BARMAN',

  situsuario      VARCHAR(15) NOT NULL DEFAULT 'ATIVO',
  dtcriacao       DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu        DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_usuario_org
    FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_usuario_loja
    FOREIGN KEY (organizacao_id, loja_id)
    REFERENCES loja(organizacao_id, loja_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  UNIQUE KEY uk_usuario_email (emailuser),
  UNIQUE KEY uk_usuario_identificacao (identificacao),
  INDEX idx_usuario_loja (loja_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE auditoria (
  auditoria_id BIGINT NOT NULL AUTO_INCREMENT,
  organizacao_id BIGINT NULL,
  loja_id BIGINT NULL,
  tabela VARCHAR(100) NOT NULL,
  registro_id VARCHAR(255) NOT NULL,
  acao VARCHAR(15) NOT NULL,
  ator_tipo VARCHAR(20) NOT NULL DEFAULT 'SISTEMA',
  ator_id VARCHAR(100) NULL,
  usuario_id BIGINT NULL,
  operador_id BIGINT NULL,
  ator_nome VARCHAR(200) NOT NULL,
  ator_email VARCHAR(200) NULL,
  dados_anteriores JSON NULL,
  dados_novos JSON NULL,
  metodo_http VARCHAR(10) NULL,
  rota VARCHAR(500) NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (auditoria_id),
  INDEX idx_auditoria_registro (tabela, registro_id, dtcriacao),
  INDEX idx_auditoria_organizacao (organizacao_id, dtcriacao),
  INDEX idx_auditoria_loja (loja_id, dtcriacao),
  INDEX idx_auditoria_usuario (usuario_id, dtcriacao),
  INDEX idx_auditoria_operador (operador_id, dtcriacao),
  CONSTRAINT fk_auditoria_usuario FOREIGN KEY (usuario_id)
    REFERENCES usuario(usuario_id) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_auditoria_operador FOREIGN KEY (operador_id)
    REFERENCES operador(operador_id) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_auditoria_organizacao FOREIGN KEY (organizacao_id)
    REFERENCES organizacao(organizacao_id) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_auditoria_loja FOREIGN KEY (loja_id)
    REFERENCES loja(loja_id) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT chk_auditoria_acao
    CHECK (acao IN ('INCLUSAO', 'ALTERACAO', 'EXCLUSAO')),
  CONSTRAINT chk_auditoria_ator_tipo
    CHECK (ator_tipo IN ('USUARIO', 'OPERADOR', 'CLIENTE', 'LEAD', 'SISTEMA'))
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE usuariosenha (
  usuariosenha_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  usuario_id BIGINT NOT NULL,
  codigohash VARCHAR(255) NOT NULL,
  expiracao DATETIME NOT NULL,
  usado CHAR(1) NOT NULL DEFAULT 'N',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_usuariosenha_usuario (usuario_id),
  CONSTRAINT fk_usuariosenha_usuario
    FOREIGN KEY (usuario_id) REFERENCES usuario(usuario_id)
    ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE categoriapadrao (
  categoriapadrao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  nmcategoria VARCHAR(120) NOT NULL,
  nmcategoria_en VARCHAR(120) NULL,
  dsicone VARCHAR(50) NULL,
  sitcategoria VARCHAR(10) NOT NULL DEFAULT 'ATIVA',
  idordcategoria BIGINT NOT NULL DEFAULT 1,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_categoriapadrao_nome (nmcategoria),
  KEY idx_categoriapadrao_situacao_ordem (sitcategoria, idordcategoria)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE categoriaorg (
  categoria_id     BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id   BIGINT NOT NULL,
  categoriapadrao_id BIGINT NULL,
  nmcategoria      VARCHAR(120) NOT NULL,
  nmcategoria_en   VARCHAR(120) NULL,
  dsicone          VARCHAR(50) NULL,
  sitcategoria     ENUM('ATIVA','INATIVA') NOT NULL DEFAULT 'ATIVA',
  idordcategoria   BIGINT NOT NULL DEFAULT 1,
  dtcriacao        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu         DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_categoria_organizacao
    FOREIGN KEY (organizacao_id)
    REFERENCES organizacao(organizacao_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_categoria_padrao
    FOREIGN KEY (categoriapadrao_id)
    REFERENCES categoriapadrao(categoriapadrao_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_categoria_organizacao ON categoriaorg(organizacao_id);

ALTER TABLE categoriaorg
  ADD UNIQUE KEY uk_categoria_nome (organizacao_id, nmcategoria),
  ADD UNIQUE KEY uk_categoria_padrao_org (organizacao_id, categoriapadrao_id);

CREATE TABLE produto (
  produto_id       BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id   BIGINT NOT NULL,
  nmproduto        VARCHAR(100) NOT NULL,
  dsproduto        VARCHAR(255) NULL,
  vrprecoprod      DECIMAL(10,2) NOT NULL,
  sitproduto       ENUM('ATIVO','INATIVO') NOT NULL DEFAULT 'ATIVO',
  skuproduto       VARCHAR(100) NULL,
  dtcriacao        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu         DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  urlfotoproduto   VARCHAR(255) NULL,
  tipodesconto     ENUM('NENHUM','PERCENTUAL','VALOR') NOT NULL DEFAULT 'NENHUM',
  vrdesconto       DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  pccashback       DECIMAL(10,2) NULL,
  dtinidesconto    DATETIME NULL,
  dtfimdesconto    DATETIME NULL,

  CONSTRAINT chk_produto_preco
    CHECK (vrprecoprod >= 0),

  CONSTRAINT chk_produto_desconto
    CHECK (vrdesconto >= 0),
    CHECK (pccashback IS NULL OR (pccashback >= 0 AND pccashback <= 100))
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE produtocategoriaorg (
  produto_id BIGINT NOT NULL,
  categoria_id BIGINT NOT NULL,
  PRIMARY KEY (produto_id, categoria_id),
  CONSTRAINT fk_produtocategoriaorg_produto FOREIGN KEY (produto_id) REFERENCES produto(produto_id) ON DELETE CASCADE,
  CONSTRAINT fk_produtocategoriaorg_categoria FOREIGN KEY (categoria_id) REFERENCES categoriaorg(categoria_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_produto_org_sit
  ON produto(organizacao_id, sitproduto);

CREATE INDEX idx_produto_org_sit_nome
  ON produto(organizacao_id, sitproduto, nmproduto);

CREATE TABLE cardapio (
  cardapio_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  evento_id BIGINT NULL,
  organizacao_id BIGINT NOT NULL,
  nmcardapio VARCHAR(120) NOT NULL,
  tipocardapio ENUM('PRINCIPAL','ESPECIAL') NOT NULL DEFAULT 'PRINCIPAL',
  sitcardapio ENUM('ATIVO','INATIVO') NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioversao (
  cardapioversao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  cardapio_id BIGINT NOT NULL,
  nrversao INT NOT NULL,
  statusversao ENUM('RASCUNHO','PROGRAMADA','PUBLICADA','SUBSTITUIDA','CANCELADA') NOT NULL DEFAULT 'RASCUNHO',
  dtiniciovigencia DATETIME NULL,
  dtfimvigencia DATETIME NULL,
  dtpublicacao DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_cardapioversao_cardapio FOREIGN KEY (cardapio_id)
    REFERENCES cardapio(cardapio_id) ON DELETE CASCADE ON UPDATE CASCADE,
  UNIQUE KEY uk_cardapioversao_numero (cardapio_id, nrversao),
  KEY idx_cardapioversao_status_vigencia (statusversao, dtiniciovigencia, dtfimvigencia)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioversaocategoria (
  cardapioversaocategoria_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  cardapioversao_id BIGINT NOT NULL,
  categoria_id BIGINT NOT NULL,
  idordcategoria INT NOT NULL DEFAULT 1,
  CONSTRAINT fk_cardapioversaocategoria_versao FOREIGN KEY (cardapioversao_id)
    REFERENCES cardapioversao(cardapioversao_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_cardapioversaocategoria_categoria FOREIGN KEY (categoria_id)
    REFERENCES categoriaorg(categoria_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  UNIQUE KEY uk_cardapioversaocategoria (cardapioversao_id, categoria_id),
  KEY idx_cardapioversaocategoria_ordem (cardapioversao_id, idordcategoria)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioitem (
  cardapioitem_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  cardapioversao_id BIGINT NOT NULL,
  cardapioversaocategoria_id BIGINT NOT NULL,
  produto_id BIGINT NOT NULL,
  vrpreco DECIMAL(10,2) NOT NULL,
  qtcortesia INT NULL,
  dtinicortesia DATETIME NULL,
  dtfimcortesia DATETIME NULL,
  sititem ENUM('ATIVO','INATIVO') NOT NULL DEFAULT 'ATIVO',
  idorditem INT NOT NULL DEFAULT 1,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_cardapioitem_versao FOREIGN KEY (cardapioversao_id)
    REFERENCES cardapioversao(cardapioversao_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_cardapioitem_categoria FOREIGN KEY (cardapioversaocategoria_id)
    REFERENCES cardapioversaocategoria(cardapioversaocategoria_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_cardapioitem_produto FOREIGN KEY (produto_id)
    REFERENCES produto(produto_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  UNIQUE KEY uk_cardapioitem_categoria_produto (cardapioversaocategoria_id, produto_id),
  KEY idx_cardapioitem_versao (cardapioversao_id),
  KEY idx_cardapioitem_categoria_ordem (cardapioversaocategoria_id, idorditem),
  CHECK (vrpreco >= 0)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioprogramacao (
  cardapioprogramacao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  cardapio_id BIGINT NOT NULL,
  diasemana TINYINT NULL,
  dtinicio DATE NULL,
  dtfim DATE NULL,
  hrinicio TIME NULL,
  hrfim TIME NULL,
  sitprogramacao ENUM('ATIVA','INATIVA') NOT NULL DEFAULT 'ATIVA',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_cardapioprogramacao_cardapio FOREIGN KEY (cardapio_id)
    REFERENCES cardapio(cardapio_id) ON DELETE CASCADE ON UPDATE CASCADE,
  KEY idx_cardapioprogramacao_resolucao (cardapio_id, sitprogramacao, diasemana, dtinicio, dtfim),
  CHECK (diasemana IS NULL OR diasemana BETWEEN 1 AND 7),
  CHECK (dtfim IS NULL OR dtinicio IS NULL OR dtfim >= dtinicio)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioreajuste (
  cardapioreajuste_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  cardapioversao_id BIGINT NOT NULL,
  categoria_id BIGINT NULL,
  usuario_id BIGINT NOT NULL,
  tipoajuste ENUM('PERCENTUAL','VALOR') NOT NULL,
  operacao ENUM('AUMENTO','REDUCAO') NOT NULL,
  valorajuste DECIMAL(10,2) NOT NULL,
  arredondamento TINYINT NOT NULL DEFAULT 2,
  qtitensalterados INT NOT NULL DEFAULT 0,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_cardapioreajuste_versao FOREIGN KEY (cardapioversao_id)
    REFERENCES cardapioversao(cardapioversao_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_cardapioreajuste_categoria FOREIGN KEY (categoria_id)
    REFERENCES categoriaorg(categoria_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_cardapioreajuste_usuario FOREIGN KEY (usuario_id)
    REFERENCES usuario(usuario_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  KEY idx_cardapioreajuste_versao_data (cardapioversao_id, dtcriacao),
  CHECK (valorajuste > 0),
  CHECK (arredondamento BETWEEN 0 AND 2)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE carrinho (
  carrinho_id      BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id   BIGINT NOT NULL,
  loja_id          BIGINT NOT NULL,
  cliente_id       BIGINT NOT NULL,
  usuario_id       BIGINT NULL,
  sitcarrinho      ENUM('ABERTO','FECHADO') NOT NULL DEFAULT 'ABERTO',
  dtcriacao        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu         DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_carrinho_loja_org
    FOREIGN KEY (organizacao_id, loja_id)
    REFERENCES loja(organizacao_id, loja_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_carrinho_cliente
    FOREIGN KEY (cliente_id)
    REFERENCES cliente(cliente_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_carrinho_usuario
    FOREIGN KEY (usuario_id)
    REFERENCES usuario(usuario_id)
    ON DELETE SET NULL ON UPDATE CASCADE,

  UNIQUE KEY uk_carrinho_venda (
    carrinho_id,
    organizacao_id,
    loja_id,
    cliente_id
  ),

  UNIQUE KEY uk_carrinho_checkout (
    carrinho_id,
    cliente_id,
    loja_id
  )
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_carrinho_aberto_cliente_loja
  ON carrinho(organizacao_id, loja_id, cliente_id, sitcarrinho);

CREATE INDEX idx_carrinho_usuario
  ON carrinho(usuario_id);

CREATE TABLE itcarrinho (
  itcarrinho_id    BIGINT AUTO_INCREMENT PRIMARY KEY,
  carrinho_id      BIGINT NULL,
  reserva_ingresso_id BIGINT NULL,
  produto_id       BIGINT NOT NULL,
  cardapioitem_id  BIGINT NULL,
  beneficioprodutoresgate_id BIGINT NULL,
  vrunitario       DECIMAL(10,2) NOT NULL,
  lote_id          BIGINT NULL,
  qtitcarrinho     INT NOT NULL DEFAULT 1,
  dsobsitcar       VARCHAR(255) NULL,
  nmparticipante   VARCHAR(150) NULL,
  cpfparticipante  VARCHAR(14) NULL,
  dtcriacao        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu         DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_itcarrinho_carrinho
    FOREIGN KEY (carrinho_id)
    REFERENCES carrinho(carrinho_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_itcarrinho_produto
    FOREIGN KEY (produto_id)
    REFERENCES produto(produto_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_itcarrinho_cardapioitem
    FOREIGN KEY (cardapioitem_id)
    REFERENCES cardapioitem(cardapioitem_id)
    ON DELETE SET NULL ON UPDATE CASCADE,

  CONSTRAINT fk_itcarrinho_beneficio_resgate
    FOREIGN KEY (beneficioprodutoresgate_id)
    REFERENCES beneficioprodutoresgate(beneficioprodutoresgate_id),

  CONSTRAINT chk_itcarrinho_qt
    CHECK (qtitcarrinho = 1)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_itcarrinho_carrinho
  ON itcarrinho(carrinho_id);

CREATE INDEX idx_itcarrinho_carrinho_produto
  ON itcarrinho(carrinho_id, produto_id);

CREATE INDEX idx_itcarrinho_lote
  ON itcarrinho(lote_id);

CREATE INDEX idx_itcarrinho_beneficio_resgate
  ON itcarrinho(beneficioprodutoresgate_id);

CREATE INDEX idx_itcarrinho_carrinho_dt
  ON itcarrinho(carrinho_id, dtcriacao, itcarrinho_id);

CREATE TABLE venda (
  venda_id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id   BIGINT NOT NULL,
  loja_id          BIGINT NOT NULL,
  cliente_id       BIGINT NULL,
  usuario_id       BIGINT NULL,
  carrinho_id      BIGINT NULL,
  reserva_ingresso_id BIGINT NULL,
  tipovenda        ENUM('PRODUTO','INGRESSO') NOT NULL,
  dsplataforma     ENUM('ANDROID','TOTEM','IOS','WEB','OUTROS') NOT NULL DEFAULT 'OUTROS',
  sitvenda         ENUM('PENDENTE','PAGA','CANCELADA') NOT NULL DEFAULT 'PENDENTE',
  totalvenda       DECIMAL(10,2) NOT NULL DEFAULT 0,
  dtcriacao        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu         DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_venda_carrinho
    FOREIGN KEY (
      carrinho_id,
      organizacao_id,
      loja_id,
      cliente_id
    )
    REFERENCES carrinho(
      carrinho_id,
      organizacao_id,
      loja_id,
      cliente_id
    )
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  UNIQUE KEY uk_venda_carrinho (carrinho_id),
  UNIQUE KEY uk_venda_reserva_ingresso (reserva_ingresso_id),

  CONSTRAINT fk_venda_usuario
    FOREIGN KEY (usuario_id)
    REFERENCES usuario(usuario_id)
    ON DELETE SET NULL ON UPDATE CASCADE,

  CONSTRAINT chk_venda_total CHECK (totalvenda >= 0),
  CONSTRAINT chk_venda_origem CHECK ((carrinho_id IS NULL) <> (reserva_ingresso_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_venda_loja_cliente_data
  ON venda(organizacao_id, loja_id, cliente_id, dtcriacao);

CREATE INDEX idx_venda_cliente_data
  ON venda(cliente_id, dtcriacao);

CREATE INDEX idx_venda_usuario_data
  ON venda(usuario_id, dtcriacao);

CREATE TABLE itvenda (
  itvenda_id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  venda_id              BIGINT NOT NULL,
  tipoitem              ENUM('PRODUTO','INGRESSO') NOT NULL,
  produto_id            BIGINT NULL,
  beneficioprodutoresgate_id BIGINT NULL,
  beneficioprodutocampanha_id BIGINT NULL,
  lote_id               BIGINT NULL,
  lotepreco_id          BIGINT NULL,
  modalidade_id         BIGINT NULL,
  beneficio_id          BIGINT NULL,
  tipobeneficio         VARCHAR(30) NULL,
  nmmodalidadesnapshot  VARCHAR(100) NULL,
  nmbeneficiosnapshot   VARCHAR(100) NULL,
  qtitvenda             INT NOT NULL DEFAULT 1,
  vrunititvenda         DECIMAL(10,2) NOT NULL,
  identregaitvenda      ENUM('SIM','NAO') NOT NULL DEFAULT 'NAO',
  dtentregaitvenda      DATETIME NULL,
  idcontrolebar         ENUM('PENDENTE','EM_PRODUCAO','ENTREGUE') NOT NULL DEFAULT 'PENDENTE',
  nrmesa                VARCHAR(50) NULL,
  dtexpiraitvenda       DATE NULL,
  dtexpiraevento        DATETIME NULL,
  evento_produto_id     BIGINT NULL,
  userentregaitvenda    BIGINT NULL,
  nmuserentregaitvenda  VARCHAR(100) NULL,
  dsobsitvenda          VARCHAR(255) NULL,
  qrtokenitvenda        VARCHAR(120) NOT NULL,
  nmparticipante        VARCHAR(150) NULL,
  cpfparticipante       VARCHAR(14) NULL,
  pctaxaitvenda         DECIMAL(5,2) NOT NULL DEFAULT 5.00,
  vrtaxaitvenda         DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  sititvenda            ENUM('ATIVO','CANCELAMENTO_SOLICITADO','CANCELADO') NOT NULL DEFAULT 'ATIVO',
  dtcancelamento        DATETIME NULL,
  vrreembolso           DECIMAL(10,2) NULL,
  idreembolso           VARCHAR(120) NULL,
  dtcriacao             DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu              DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_itvenda_venda
    FOREIGN KEY (venda_id)
    REFERENCES venda(venda_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_itvenda_produto
    FOREIGN KEY (produto_id)
    REFERENCES produto(produto_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_itvenda_user_entrega
    FOREIGN KEY (userentregaitvenda)
    REFERENCES usuario(usuario_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT chk_itvenda_qt
    CHECK (qtitvenda = 1),

  CONSTRAINT chk_itvenda_taxa
    CHECK (
      pctaxaitvenda BETWEEN 0 AND 100
      AND vrtaxaitvenda >= 0
    ),

  CONSTRAINT chk_itvenda_origem
    CHECK (
      (tipoitem = 'PRODUTO' AND produto_id IS NOT NULL AND lote_id IS NULL)
      OR
      (tipoitem = 'INGRESSO' AND produto_id IS NULL AND lote_id IS NOT NULL)
    ),

  CONSTRAINT uq_itvenda_qrtoken
    UNIQUE (qrtokenitvenda)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_itvenda_venda
  ON itvenda(venda_id);

CREATE INDEX idx_itvenda_lote
  ON itvenda(lote_id);

CREATE INDEX idx_itvenda_beneficio_resgate
  ON itvenda(beneficioprodutoresgate_id);

CREATE INDEX idx_itvenda_beneficio_campanha
  ON itvenda(beneficioprodutocampanha_id);

CREATE INDEX idx_itvenda_entrega
  ON itvenda(identregaitvenda, dtentregaitvenda);

CREATE TABLE reserva_ingresso (
  reserva_ingresso_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  compra_evento_id BIGINT NULL,
  organizacao_id BIGINT NOT NULL, loja_id BIGINT NOT NULL, cliente_id BIGINT NOT NULL,
  evento_id BIGINT NOT NULL, lote_id BIGINT NOT NULL, lotepreco_id BIGINT NOT NULL,
  beneficio_id BIGINT NULL,
  tipobeneficio VARCHAR(30) NULL,
  nmbeneficiosnapshot VARCHAR(100) NULL,
  venda_id BIGINT NULL, qtreservada INT NOT NULL,
  vrunitario DECIMAL(10,2) NOT NULL, pctaxa DECIMAL(10,2) NOT NULL DEFAULT 0,
  vrtaxa DECIMAL(10,2) NOT NULL DEFAULT 0, vrtotal DECIMAL(10,2) NOT NULL,
  sitreserva ENUM('PREENCHENDO','AGUARDANDO_PAGAMENTO','CONFIRMADA','EXPIRADA','CANCELADA') NOT NULL DEFAULT 'PREENCHENDO',
  dtexpiracao DATETIME NOT NULL, dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_reserva_venda (venda_id),
  INDEX idx_reserva_lote_status_expiracao (lote_id, sitreserva, dtexpiracao),
  INDEX idx_reserva_cliente (cliente_id, dtcriacao),
  FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
  FOREIGN KEY (loja_id) REFERENCES loja(loja_id), FOREIGN KEY (cliente_id) REFERENCES cliente(cliente_id),
  FOREIGN KEY (venda_id) REFERENCES venda(venda_id),
  CHECK (qtreservada > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE reserva_ingresso_participante (
  reserva_ingresso_participante_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  reserva_ingresso_id BIGINT NOT NULL, ordem INT NOT NULL,
  nmparticipante VARCHAR(150) NOT NULL, cpfparticipante VARCHAR(11) NOT NULL,
  beneficio_id BIGINT NULL, tipobeneficio VARCHAR(30) NULL, nmbeneficiosnapshot VARCHAR(100) NULL,
  itvenda_id BIGINT NULL, dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_reserva_participante_ordem (reserva_ingresso_id, ordem),
  INDEX idx_reserva_participante_cpf (cpfparticipante),
  FOREIGN KEY (reserva_ingresso_id) REFERENCES reserva_ingresso(reserva_ingresso_id) ON DELETE CASCADE,
  FOREIGN KEY (itvenda_id) REFERENCES itvenda(itvenda_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE venda ADD CONSTRAINT fk_venda_reserva_ingresso
  FOREIGN KEY (reserva_ingresso_id) REFERENCES reserva_ingresso(reserva_ingresso_id);

CREATE TABLE pagvenda (
  pagvenda_id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  venda_id              BIGINT NOT NULL,
  lojamercadopago_id    BIGINT NULL,
  dsmetodopag           VARCHAR(40) NOT NULL,
  vrpagvenda            DECIMAL(10,2) NOT NULL,
  sitpagvenda           ENUM('PENDENTE','PAGO','CANCELADO') NOT NULL DEFAULT 'PENDENTE',
  idtransacaopagvenda   VARCHAR(120) NULL,
  dtconftranspagvenda   DATETIME NULL,
  dtcriacao             DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu              DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  KEY idx_pagvenda_lojamercadopago (lojamercadopago_id),
  CONSTRAINT fk_pagvenda_lojamercadopago FOREIGN KEY (lojamercadopago_id) REFERENCES lojamercadopago(lojamercadopago_id),
  CONSTRAINT fk_pagamento_venda
    FOREIGN KEY (venda_id) REFERENCES venda(venda_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

ALTER TABLE pagvenda
  ADD COLUMN provedor VARCHAR(40) NOT NULL DEFAULT 'ASAAS',
  ADD COLUMN reference_id VARCHAR(80) NULL,
  ADD COLUMN checkout_id VARCHAR(120) NULL,
  ADD COLUMN pay_url VARCHAR(255) NULL;

CREATE INDEX idx_pagvenda
  ON pagvenda(venda_id);

CREATE INDEX idx_sitpagvenda
  ON pagvenda(sitpagvenda, dtcriacao);

CREATE INDEX idx_pagvenda_reference
  ON pagvenda(reference_id);

CREATE TABLE estilomusical (
  estilomusical_id  BIGINT AUTO_INCREMENT PRIMARY KEY,
  nmestilomusical   VARCHAR(120) NOT NULL,
  sitestilomusical  VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  dtcriacao         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu          DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_estilomusical_nome (nmestilomusical),
  INDEX idx_estilomusical_situacao_nome (sitestilomusical, nmestilomusical)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE atracao (
  atracao_id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id      BIGINT NOT NULL,
  nmatracao           VARCHAR(120) NOT NULL,
  dsestilomusical     VARCHAR(255) NULL,
  dsatracao           TEXT NULL,
  urlbanneratracao    VARCHAR(255) NULL,
  dtcriacao           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu            DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_atracao_organizacao
    FOREIGN KEY (organizacao_id)
    REFERENCES organizacao(organizacao_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,

  INDEX idx_atracao_organizacao_nome (
    organizacao_id,
    nmatracao
  )
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE organizacaoestilomusical (
  organizacaoestilomusical_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  estilomusical_id BIGINT NULL,
  nmestilomusical VARCHAR(120) NOT NULL,
  sitestilomusical VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_orgestilo_organizacao FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_orgestilo_padrao FOREIGN KEY (estilomusical_id) REFERENCES estilomusical(estilomusical_id) ON DELETE SET NULL ON UPDATE CASCADE,
  UNIQUE KEY uk_orgestilo_nome (organizacao_id, nmestilomusical),
  UNIQUE KEY uk_orgestilo_padrao (organizacao_id, estilomusical_id),
  INDEX idx_orgestilo_situacao_nome (organizacao_id, sitestilomusical, nmestilomusical)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE atracaoorganizacaoestilomusical (
  atracao_id       BIGINT NOT NULL,
  organizacaoestilomusical_id BIGINT NOT NULL,
  dtcriacao        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (atracao_id, organizacaoestilomusical_id),
  CONSTRAINT fk_atracaoestilo_atracao FOREIGN KEY (atracao_id)
    REFERENCES atracao(atracao_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_atracaoorgestilo_estilo FOREIGN KEY (organizacaoestilomusical_id)
    REFERENCES organizacaoestilomusical(organizacaoestilomusical_id) ON DELETE CASCADE ON UPDATE CASCADE,
  INDEX idx_atracaoorgestilo_estilo (organizacaoestilomusical_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE lojaestilomusical (
  loja_id BIGINT NOT NULL,
  organizacaoestilomusical_id BIGINT NOT NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (loja_id, organizacaoestilomusical_id),
  CONSTRAINT fk_lojaestilo_loja FOREIGN KEY (loja_id)
    REFERENCES loja(loja_id) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_lojaestilo_estilo FOREIGN KEY (organizacaoestilomusical_id)
    REFERENCES organizacaoestilomusical(organizacaoestilomusical_id) ON DELETE CASCADE ON UPDATE CASCADE,
  INDEX idx_lojaestilo_estilo (organizacaoestilomusical_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE eventomodelo (
  eventomodelo_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  nmtituloevento VARCHAR(120) NOT NULL,
  dsdescevento TEXT NULL, dspoliticacancelamento TEXT NULL,
  emailcontatoevento VARCHAR(255) NULL, whatsappevento VARCHAR(30) NULL,
  tipolocalevento ENUM('ESTABELECIMENTO','OUTRO') NOT NULL DEFAULT 'ESTABELECIMENTO',
  nrceplocalevento VARCHAR(9) NULL,
  nmlocalevento VARCHAR(120) NULL, dsendlocevento VARCHAR(200) NULL,
  urlbannerevento VARCHAR(255) NULL, urlmapaingressos VARCHAR(255) NULL,
  dsmapaingressos VARCHAR(255) NULL,
  vrprecolote DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  statusevento ENUM('ATIVO','INATIVO') NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
  INDEX idx_eventomodelo_org_status (organizacao_id, statusevento)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE eventomodeloatracao (
  eventomodeloatracao_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  eventomodelo_id BIGINT NOT NULL,
  atracao_id BIGINT NOT NULL,
  ordem INT NOT NULL,
  nrminutoduracao INT NOT NULL DEFAULT 120,
  FOREIGN KEY (eventomodelo_id) REFERENCES eventomodelo(eventomodelo_id) ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (atracao_id) REFERENCES atracao(atracao_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  UNIQUE KEY uq_eventomodeloatracao_ordem (eventomodelo_id, ordem),
  INDEX idx_eventomodeloatracao_atracao (atracao_id),
  CHECK (nrminutoduracao > 0)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE agendamensal (
  agendamensal_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  ano SMALLINT NOT NULL,
  mes TINYINT NOT NULL,
  statusagenda ENUM('RASCUNHO','AGUARDANDO_ASAAS','PUBLICADA','INATIVA') NOT NULL DEFAULT 'RASCUNHO',
  publicaraposaprovacao CHAR(1) NOT NULL DEFAULT 'N',
  dtpublicacao DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_agendamensal_loja FOREIGN KEY (organizacao_id, loja_id)
    REFERENCES loja(organizacao_id, loja_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  UNIQUE KEY uk_agendamensal_loja_mes (loja_id, ano, mes),
  KEY idx_agendamensal_publicacao (statusagenda, publicaraposaprovacao),
  CHECK (mes BETWEEN 1 AND 12),
  CHECK (publicaraposaprovacao IN ('S','N'))
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE evento (
  evento_id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id         BIGINT NOT NULL,
  loja_id                BIGINT NOT NULL,
  agendamensal_id        BIGINT NOT NULL,
  eventomodelo_id        BIGINT NOT NULL,
  nmtituloevento         VARCHAR(120) NOT NULL,
  dtinicioevento         DATETIME NOT NULL,
  dtfimevento            DATETIME NULL,
  qtcapacidadeevento     INT NULL,
  qtreservainterna       INT NOT NULL DEFAULT 0,
  nmlocalevento          VARCHAR(120) NULL,
  dsendlocevento         VARCHAR(200) NULL,
  urlbannerevento        VARCHAR(255) NULL,
  urlmapaingressos       VARCHAR(255) NULL,
  dsmapaingressos        VARCHAR(255) NULL,
  statusevento           ENUM('RASCUNHO','ATIVO','INATIVO','ENCERRADO','CANCELADO') NOT NULL DEFAULT 'RASCUNHO',
  dtcriacao              DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu               DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  UNIQUE KEY uk_evento_org_loja_id (
    organizacao_id,
    loja_id,
    evento_id
  ),

  CONSTRAINT fk_evento_loja
    FOREIGN KEY (organizacao_id, loja_id)
    REFERENCES loja(organizacao_id, loja_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,

  CONSTRAINT fk_evento_agenda
    FOREIGN KEY (agendamensal_id)
    REFERENCES agendamensal(agendamensal_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,

  CONSTRAINT fk_evento_modelo
    FOREIGN KEY (eventomodelo_id)
    REFERENCES eventomodelo(eventomodelo_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,

  CHECK (qtcapacidadeevento IS NULL OR qtcapacidadeevento > 0),
  CHECK (qtreservainterna >= 0)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

ALTER TABLE cardapio ADD UNIQUE KEY uk_cardapio_evento (evento_id),
  ADD CONSTRAINT fk_cardapio_evento FOREIGN KEY (evento_id) REFERENCES evento(evento_id) ON DELETE RESTRICT;
ALTER TABLE itvenda ADD INDEX idx_itvenda_evento_produto (evento_produto_id),
  ADD CONSTRAINT fk_itvenda_evento_produto FOREIGN KEY (evento_produto_id) REFERENCES evento(evento_id) ON DELETE RESTRICT;

CREATE TABLE eventodescricao (
  evento_id                 BIGINT PRIMARY KEY,
  dsdescevento              TEXT NULL,
  dspoliticacancelamento    TEXT NULL,
  dtcriacao                 DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu                  DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_eventodescricao_evento
    FOREIGN KEY (evento_id) REFERENCES evento(evento_id)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE INDEX idx_evento_loja_status_dt
  ON evento(organizacao_id, loja_id, statusevento, dtinicioevento);

CREATE INDEX idx_evento_titulo
  ON evento(nmtituloevento);

CREATE TABLE eventoatracao (
  eventoatracao_id    BIGINT AUTO_INCREMENT PRIMARY KEY,
  evento_id           BIGINT NOT NULL,
  atracao_id          BIGINT NOT NULL,
  dtinicioatracao     DATETIME NOT NULL,
  dtfimatracao        DATETIME NOT NULL,
  nrminutoduracao     INT NOT NULL DEFAULT 120,
  dtcriacao           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu            DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_eventoatracao_evento
    FOREIGN KEY (evento_id)
    REFERENCES evento(evento_id)
    ON DELETE CASCADE ON UPDATE CASCADE,

  CONSTRAINT fk_eventoatracao_atracao
    FOREIGN KEY (atracao_id)
    REFERENCES atracao(atracao_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,

  CONSTRAINT chk_eventoatracao_periodo
    CHECK (dtfimatracao > dtinicioatracao),

  CONSTRAINT chk_eventoatracao_duracao
    CHECK (nrminutoduracao > 0),

  CONSTRAINT uq_eventoatracao_evento_atracao_inicio
    UNIQUE (evento_id, atracao_id, dtinicioatracao),

  INDEX idx_eventoatracao_periodo (
    dtinicioatracao,
    dtfimatracao
  )
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE eventosetor (
  eventosetor_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  evento_id BIGINT NOT NULL,
  nmsetor VARCHAR(100) NOT NULL,
  dssetor VARCHAR(255) NULL,
  qtcapacidade INT NOT NULL,
  nrordem INT NOT NULL DEFAULT 1,
  sitsetor VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_eventosetor_nome (evento_id, nmsetor),
  INDEX idx_eventosetor_evento (evento_id, sitsetor, nrordem),
  FOREIGN KEY (evento_id) REFERENCES evento(evento_id) ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CHECK (qtcapacidade > 0), CHECK (nrordem > 0)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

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
  FOREIGN KEY (evento_id) REFERENCES evento(evento_id) ON DELETE CASCADE ON UPDATE CASCADE,
  FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CHECK (dtfimvenda IS NULL OR dtiniciovenda IS NULL OR dtfimvenda > dtiniciovenda)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE eventolotesetor (
  lote_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  loteglobal_id BIGINT NOT NULL,
  eventosetor_id BIGINT NOT NULL,
  qtlimite INT NULL,
  qtvendidalote INT NOT NULL DEFAULT 0,
  situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_eventolotesetor_global_setor (loteglobal_id, eventosetor_id),
  INDEX idx_eventolotesetor_setor (eventosetor_id, situacao),
  FOREIGN KEY (loteglobal_id) REFERENCES eventoloteglobal(loteglobal_id) ON DELETE CASCADE,
  FOREIGN KEY (eventosetor_id) REFERENCES eventosetor(eventosetor_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CHECK (qtlimite > 0), CHECK (qtvendidalote >= 0), CHECK (qtvendidalote <= qtlimite)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE modalidadeingresso (
  modalidade_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NULL,
  cdmodalidade VARCHAR(40) NOT NULL,
  nmmodalidade VARCHAR(100) NOT NULL,
  tipomodalidade VARCHAR(20) NOT NULL DEFAULT 'COMERCIAL',
  aplicacotalegal BOOLEAN NOT NULL DEFAULT FALSE,
  exigebeneficio BOOLEAN NOT NULL DEFAULT FALSE,
  exigecomprovante BOOLEAN NOT NULL DEFAULT FALSE,
  permitepersonalizarnome BOOLEAN NOT NULL DEFAULT TRUE,
  situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  nrordem INT NOT NULL DEFAULT 1,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_modalidadeingresso_codigo (cdmodalidade),
  INDEX idx_modalidadeingresso_organizacao (organizacao_id, situacao, nrordem),
  FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id) ON DELETE RESTRICT,
  CHECK (tipomodalidade IN ('PADRAO','LEGAL','COMERCIAL')),
  CHECK (situacao IN ('ATIVO','INATIVO'))
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE beneficioingresso (
  beneficio_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  cdbeneficio VARCHAR(40) NOT NULL,
  nmbeneficio VARCHAR(100) NOT NULL,
  exigecomprovante BOOLEAN NOT NULL DEFAULT TRUE,
  situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  nrordem INT NOT NULL DEFAULT 1,
  dtiniciovigencia DATETIME NULL,
  dtfimvigencia DATETIME NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_beneficioingresso_codigo (cdbeneficio),
  CHECK (situacao IN ('ATIVO','INATIVO')),
  CHECK (dtfimvigencia IS NULL OR dtiniciovigencia IS NULL OR dtfimvigencia > dtiniciovigencia)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE modalidadebeneficio (
  modalidade_id BIGINT NOT NULL,
  beneficio_id BIGINT NOT NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (modalidade_id, beneficio_id),
  FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso(modalidade_id) ON DELETE CASCADE,
  FOREIGN KEY (beneficio_id) REFERENCES beneficioingresso(beneficio_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

INSERT INTO beneficioingresso (beneficio_id, cdbeneficio, nmbeneficio, exigecomprovante, nrordem) VALUES
  (1, 'ESTUDANTE', 'Estudante', TRUE, 1),
  (2, 'JOVEM_BAIXA_RENDA', 'Jovem de baixa renda', TRUE, 2),
  (3, 'PCD', 'Pessoa com deficiência', TRUE, 3),
  (4, 'ACOMPANHANTE_PCD', 'Acompanhante de PcD', TRUE, 4),
  (5, 'IDOSO', 'Meia-entrada (idosos, professores e outros)', TRUE, 5);

INSERT INTO modalidadeingresso (modalidade_id, cdmodalidade, nmmodalidade, tipomodalidade, aplicacotalegal, exigebeneficio, exigecomprovante, permitepersonalizarnome, nrordem) VALUES
  (1, 'INTEIRA', 'Inteira', 'PADRAO', FALSE, FALSE, FALSE, FALSE, 1),
  (2, 'MEIA_LEGAL', 'Meia-entrada (estudantes, PCD e jovens de baixa renda)', 'LEGAL', TRUE, TRUE, TRUE, FALSE, 2),
  (3, 'MEIA_IDOSO', 'Meia-entrada (idosos, professores e outros)', 'LEGAL', FALSE, TRUE, TRUE, FALSE, 3),
  (4, 'SOCIAL', 'Ingresso social', 'COMERCIAL', FALSE, FALSE, TRUE, TRUE, 4),
  (5, 'CORTESIA', 'Cortesia', 'COMERCIAL', FALSE, FALSE, FALSE, TRUE, 5),
  (6, 'OUTRO', 'Outra modalidade', 'COMERCIAL', FALSE, FALSE, FALSE, TRUE, 6);

INSERT INTO modalidadebeneficio (modalidade_id, beneficio_id) VALUES
  (2,1),(2,2),(2,3),(2,4),(3,5);

CREATE TABLE eventolotesetorpreco (
  lotepreco_id BIGINT AUTO_INCREMENT PRIMARY KEY,
  lote_id BIGINT NOT NULL,
  modalidade_id BIGINT NOT NULL,
  nmpreco VARCHAR(100) NOT NULL,
  tipopreco VARCHAR(30) NOT NULL,
  vrpreco DECIMAL(10,2) NOT NULL,
  qtlimitemodalidade BIGINT NULL,
  aplicacotalegal BOOLEAN NOT NULL DEFAULT FALSE,
  exigecomprovante BOOLEAN NOT NULL DEFAULT FALSE,
  situacao VARCHAR(10) NOT NULL DEFAULT 'ATIVO',
  nrordem INT NOT NULL DEFAULT 1,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_eventolotesetorpreco_tipo (lote_id, tipopreco),
  FOREIGN KEY (lote_id) REFERENCES eventolotesetor(lote_id) ON DELETE CASCADE,
  FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso(modalidade_id) ON DELETE RESTRICT,
  CHECK (vrpreco >= 0)
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

ALTER TABLE itvenda
  ADD CONSTRAINT fk_itvenda_lote
  FOREIGN KEY (lote_id) REFERENCES eventolotesetor(lote_id)
  ON DELETE RESTRICT ON UPDATE RESTRICT;

ALTER TABLE reserva_ingresso
  ADD CONSTRAINT fk_reserva_lote
  FOREIGN KEY (lote_id) REFERENCES eventolotesetor(lote_id)
  ON DELETE RESTRICT ON UPDATE CASCADE;

ALTER TABLE reserva_ingresso ADD CONSTRAINT fk_reserva_lotepreco
  FOREIGN KEY (lotepreco_id) REFERENCES eventolotesetorpreco(lotepreco_id);

ALTER TABLE itvenda ADD CONSTRAINT fk_itvenda_lotepreco
  FOREIGN KEY (lotepreco_id) REFERENCES eventolotesetorpreco(lotepreco_id);

ALTER TABLE itvenda ADD CONSTRAINT fk_itvenda_modalidade
  FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso(modalidade_id);
ALTER TABLE itvenda ADD CONSTRAINT fk_itvenda_beneficio
  FOREIGN KEY (beneficio_id) REFERENCES beneficioingresso(beneficio_id);
ALTER TABLE reserva_ingresso ADD CONSTRAINT fk_reserva_beneficio
  FOREIGN KEY (beneficio_id) REFERENCES beneficioingresso(beneficio_id);

ALTER TABLE reserva_ingresso
  ADD CONSTRAINT fk_reserva_evento
  FOREIGN KEY (evento_id) REFERENCES evento(evento_id)
  ON DELETE RESTRICT ON UPDATE CASCADE;


CREATE TABLE checkout_asaas (
  checkout_asaas_id BIGINT NOT NULL AUTO_INCREMENT,
  carrinho_id BIGINT NULL,
  reserva_ingresso_id BIGINT NULL,
  cliente_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  venda_id BIGINT NULL,

  checkout_id VARCHAR(100) NOT NULL,
  payment_id VARCHAR(100) NULL,
  pix_qr_code_id VARCHAR(100) NULL,
  pix_payload TEXT NULL,
  pix_encoded_image LONGTEXT NULL,
  pix_expiration_date DATETIME NULL,
  external_reference VARCHAR(100) NULL,
  status VARCHAR(30) NULL DEFAULT 'ACTIVE',
  dsorigemconfirmacao VARCHAR(20) NULL,
  dtconfirmacao DATETIME NULL,

  dtcriacao DATETIME NULL DEFAULT CURRENT_TIMESTAMP,
  checkout_url VARCHAR(500) NULL,
  valor DECIMAL(10,2) NULL,
  vrtaxaclubbar DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  vrcashbackusado DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  asaas_wallet_loja VARCHAR(100) NULL,
  asaas_wallet_clubbar VARCHAR(100) NULL,
  dadosentrega TEXT NULL,

  PRIMARY KEY (checkout_asaas_id),
  UNIQUE KEY uk_checkout_asaas_checkout_id (checkout_id),
  UNIQUE KEY uk_checkout_asaas_payment_id (payment_id),
  UNIQUE KEY uk_checkout_asaas_pix_qr_code_id (pix_qr_code_id),
  INDEX idx_checkout_asaas_venda_id (venda_id),
  INDEX idx_checkout_asaas_carrinho_id (carrinho_id),
  INDEX idx_checkout_asaas_reserva (reserva_ingresso_id),
  INDEX idx_checkout_asaas_cliente_id (cliente_id),
  INDEX idx_checkout_asaas_loja_id (loja_id),
  INDEX idx_checkout_asaas_status (status),
  INDEX idx_checkout_asaas_origem_confirmacao (dsorigemconfirmacao, dtconfirmacao),

  CONSTRAINT fk_checkout_asaas_carrinho
    FOREIGN KEY (carrinho_id, cliente_id, loja_id)
    REFERENCES carrinho(carrinho_id, cliente_id, loja_id)
    ON DELETE RESTRICT ON UPDATE RESTRICT,
  CONSTRAINT fk_checkout_asaas_venda
    FOREIGN KEY (venda_id) REFERENCES venda(venda_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_checkout_asaas_reserva
    FOREIGN KEY (reserva_ingresso_id) REFERENCES reserva_ingresso(reserva_ingresso_id),
  CONSTRAINT chk_checkout_asaas_origem
    CHECK ((carrinho_id IS NULL) <> (reserva_ingresso_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS checkout_asaas_item (
  checkout_asaas_item_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  checkout_asaas_id BIGINT NOT NULL,
  produto_id BIGINT NULL,
  beneficioprodutoresgate_id BIGINT NULL,
  lote_id BIGINT NULL,
  idtipoproduto VARCHAR(1) NOT NULL DEFAULT 'P',
  nmproduto VARCHAR(150) NOT NULL,
  quantidade INT NOT NULL,
  vrunitario DECIMAL(10,2) NOT NULL,
  subtotal DECIMAL(10,2) NOT NULL,
  total_com_taxa DECIMAL(10,2) NOT NULL,
  pctaxaitvenda DECIMAL(10,2) NOT NULL DEFAULT 0,
  vrtaxaitvenda DECIMAL(10,2) NOT NULL DEFAULT 0,
  dsobsitem VARCHAR(255) NULL,
  nmparticipante VARCHAR(150) NULL,
  cpfparticipante VARCHAR(11) NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_checkout_asaas_item_checkout (checkout_asaas_id),
  INDEX idx_checkout_asaas_item_produto (produto_id),
  CONSTRAINT fk_checkout_asaas_item_checkout
    FOREIGN KEY (checkout_asaas_id) REFERENCES checkout_asaas(checkout_asaas_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_checkout_asaas_item_produto
    FOREIGN KEY (produto_id) REFERENCES produto(produto_id)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_checkout_asaas_item_lote
    FOREIGN KEY (lote_id) REFERENCES eventolotesetor(lote_id)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS checkout_asaas_pagador (
  checkout_asaas_pagador_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  checkout_asaas_id BIGINT NOT NULL,
  venda_id BIGINT NULL,
  payment_id VARCHAR(100) NULL,
  asaas_customer_id VARCHAR(100) NULL,
  nome VARCHAR(150) NULL,
  cpf_cnpj VARCHAR(20) NULL,
  email VARCHAR(160) NULL,
  telefone VARCHAR(20) NULL,
  endereco VARCHAR(150) NULL,
  numero VARCHAR(20) NULL,
  complemento VARCHAR(80) NULL,
  bairro VARCHAR(80) NULL,
  cep VARCHAR(10) NULL,
  cidade VARCHAR(100) NULL,
  uf VARCHAR(2) NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_checkout_asaas_pagador_checkout (checkout_asaas_id),
  INDEX idx_checkout_asaas_pagador_venda (venda_id),
  INDEX idx_checkout_asaas_pagador_cpf_cnpj (cpf_cnpj),
  CONSTRAINT fk_checkout_asaas_pagador_checkout
    FOREIGN KEY (checkout_asaas_id) REFERENCES checkout_asaas(checkout_asaas_id)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_checkout_asaas_pagador_venda
    FOREIGN KEY (venda_id) REFERENCES venda(venda_id)
    ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE lojacontabancaria (
  lojacontabancaria_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  codigobanco VARCHAR(10) NOT NULL,
  nmbanco VARCHAR(100) NULL,
  agencia VARCHAR(20) NOT NULL,
  nrconta VARCHAR(30) NOT NULL,
  digitoconta VARCHAR(5) NULL,
  tipoconta VARCHAR(20) NOT NULL DEFAULT 'CORRENTE',
  nmtitular VARCHAR(150) NOT NULL,
  cpfcnpjtitular VARCHAR(20) NOT NULL,
  chavepix VARCHAR(150) NULL,
  tipochavepix VARCHAR(20) NULL,
  status VARCHAR(15) NOT NULL DEFAULT 'ATIVA',
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_lojacontabancaria_loja (loja_id),
  CONSTRAINT fk_lojacontabancaria_organizacao FOREIGN KEY (organizacao_id) REFERENCES organizacao (organizacao_id),
  CONSTRAINT fk_lojacontabancaria_loja FOREIGN KEY (loja_id) REFERENCES loja (loja_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE repassefinanceiro (
  repassefinanceiro_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  organizacao_id BIGINT NOT NULL,
  loja_id BIGINT NOT NULL,
  venda_id BIGINT NOT NULL,
  checkout_asaas_id BIGINT NULL,
  vrbruto DECIMAL(10,2) NOT NULL,
  vrtaxaclubbar DECIMAL(10,2) NOT NULL DEFAULT 0.00,
  vrrepasse DECIMAL(10,2) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'PENDENTE',
  dtprevista DATE NULL,
  dtpagamento DATETIME NULL,
  idtransferencia VARCHAR(100) NULL,
  urlcomprovante VARCHAR(500) NULL,
  observacao TEXT NULL,
  codigobanco VARCHAR(10) NULL,
  agencia VARCHAR(20) NULL,
  nrconta VARCHAR(30) NULL,
  digitoconta VARCHAR(5) NULL,
  tipoconta VARCHAR(20) NULL,
  nmtitular VARCHAR(150) NULL,
  cpfcnpjtitular VARCHAR(20) NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu DATETIME NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_repassefinanceiro_venda (venda_id),
  INDEX idx_repassefinanceiro_status_data (status, dtcriacao),
  INDEX idx_repassefinanceiro_loja (loja_id),
  CONSTRAINT fk_repassefinanceiro_organizacao FOREIGN KEY (organizacao_id) REFERENCES organizacao (organizacao_id),
  CONSTRAINT fk_repassefinanceiro_loja FOREIGN KEY (loja_id) REFERENCES loja (loja_id),
  CONSTRAINT fk_repassefinanceiro_venda FOREIGN KEY (venda_id) REFERENCES venda (venda_id),
  CONSTRAINT fk_repassefinanceiro_checkout FOREIGN KEY (checkout_asaas_id) REFERENCES checkout_asaas (checkout_asaas_id)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cashback_config (
    cashback_config_id BIGINT NOT NULL AUTO_INCREMENT,

    organizacao_id BIGINT NOT NULL,
    loja_id BIGINT NOT NULL,

    sitcashback VARCHAR(10)
        COLLATE utf8mb4_unicode_ci
        NOT NULL DEFAULT 'ATIVO',

    pccashback DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    vrmincompra DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    vrmaxcashback DECIMAL(10,2)
        DEFAULT NULL,

    nrdiapliberacao INT
        NOT NULL DEFAULT 7,

    nrdiavalidade INT
        NOT NULL DEFAULT 90,

    permiteusoparcial CHAR(1)
        COLLATE utf8mb4_unicode_ci
        NOT NULL DEFAULT 'S',

    pcmaxusocompra DECIMAL(10,2)
        NOT NULL DEFAULT 30.00,

    dtcriacao DATETIME
        NOT NULL DEFAULT CURRENT_TIMESTAMP,

    dtultatu DATETIME
        NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (cashback_config_id),

    UNIQUE KEY uk_cashback_config_loja (loja_id),

    KEY idx_cashback_config_organizacao (
        organizacao_id
    ),

    KEY idx_cashback_config_situacao (
        sitcashback
    ),

    CONSTRAINT fk_cashback_config_loja
        FOREIGN KEY (
            organizacao_id,
            loja_id
        )
        REFERENCES loja (
            organizacao_id,
            loja_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT chk_cashback_config_situacao
        CHECK (
            sitcashback IN ('ATIVO', 'INATIVO')
        ),

    CONSTRAINT chk_cashback_config_percentual
        CHECK (
            pccashback >= 0
            AND pccashback <= 100
        ),

    CONSTRAINT chk_cashback_config_valores
        CHECK (
            vrmincompra >= 0
            AND (
                vrmaxcashback IS NULL
                OR vrmaxcashback >= 0
            )
        ),

    CONSTRAINT chk_cashback_config_dias
        CHECK (
            nrdiapliberacao >= 0
            AND nrdiavalidade >= 0
        ),

    CONSTRAINT chk_cashback_config_uso_parcial
        CHECK (
            permiteusoparcial IN ('S', 'N')
        ),

    CONSTRAINT chk_cashback_config_max_uso
        CHECK (
            pcmaxusocompra IS NULL
            OR (
                pcmaxusocompra >= 0
                AND pcmaxusocompra <= 100
            )
        )
)
ENGINE = InnoDB
DEFAULT CHARSET = utf8mb4
COLLATE = utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS coraduvida (
    coraduvida_id BIGINT NOT NULL AUTO_INCREMENT,
    pergunta VARCHAR(255) NOT NULL,
    resposta TEXT NOT NULL,
    idordem INT NOT NULL DEFAULT 0,
    sitduvida VARCHAR(15) NOT NULL DEFAULT 'ATIVA',
    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dtultatu DATETIME NULL DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (coraduvida_id),
    UNIQUE KEY uq_coraduvida_pergunta (pergunta),
    KEY ix_coraduvida_sitduvida (sitduvida)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS coramensagem (
    coramensagem_id BIGINT NOT NULL AUTO_INCREMENT,
    cliente_id BIGINT NOT NULL,
    coraduvida_id BIGINT NULL,
    origem ENUM('CLIENTE', 'CORA') NOT NULL,
    mensagem TEXT NOT NULL,
    lida CHAR(1) NOT NULL DEFAULT 'N',
    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (coramensagem_id),
    KEY ix_coramensagem_cliente_id (cliente_id),
    KEY ix_coramensagem_dtcriacao (dtcriacao),
    KEY ix_coramensagem_coraduvida_id (coraduvida_id),
    CONSTRAINT fk_coramensagem_cliente FOREIGN KEY (cliente_id)
        REFERENCES cliente (cliente_id) ON DELETE CASCADE,
    CONSTRAINT fk_coramensagem_coraduvida FOREIGN KEY (coraduvida_id)
        REFERENCES coraduvida (coraduvida_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cashback_movimento (
    cashback_movimento_id BIGINT
        NOT NULL AUTO_INCREMENT,

    cliente_id BIGINT NOT NULL,
    organizacao_id BIGINT NOT NULL,
    loja_id BIGINT NOT NULL,

    venda_origem_id BIGINT DEFAULT NULL,
    venda_uso_id BIGINT DEFAULT NULL,
    checkout_asaas_id BIGINT DEFAULT NULL,
    checkout_mercadopago_id BIGINT DEFAULT NULL,
    cashback_movimento_origem_id BIGINT DEFAULT NULL,

    tipomovimento VARCHAR(15)
        COLLATE utf8mb4_unicode_ci
        NOT NULL,

    sitcashback VARCHAR(15)
        COLLATE utf8mb4_unicode_ci
        NOT NULL,

    pcaplicado DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    vrbase DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    vrcashback DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    descricao VARCHAR(255)
        COLLATE utf8mb4_unicode_ci
        DEFAULT NULL,

    observacao VARCHAR(500)
        COLLATE utf8mb4_unicode_ci
        DEFAULT NULL,

    dtmovimento DATETIME
        NOT NULL DEFAULT CURRENT_TIMESTAMP,

    dtliberacao DATETIME DEFAULT NULL,
    dtvalidade DATETIME DEFAULT NULL,
    dtutilizacao DATETIME DEFAULT NULL,

    PRIMARY KEY (
        cashback_movimento_id
    ),

    KEY idx_cashback_movimento_cliente_loja (
        cliente_id,
        loja_id
    ),

    KEY idx_cashback_movimento_status (
        sitcashback
    ),

    KEY idx_cashback_movimento_data (
        dtmovimento
    ),

    KEY idx_cashback_movimento_venda_origem (
        venda_origem_id
    ),

    KEY idx_cashback_movimento_venda_uso (
        venda_uso_id
    ),
    KEY idx_cashback_movimento_checkout (checkout_asaas_id),
    KEY idx_cashback_movimento_origem (cashback_movimento_origem_id),

    KEY idx_cashback_movimento_loja (
        organizacao_id,
        loja_id
    ),

    CONSTRAINT fk_cashback_movimento_cliente
        FOREIGN KEY (
            cliente_id
        )
        REFERENCES cliente (
            cliente_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT fk_cashback_movimento_loja
        FOREIGN KEY (
            organizacao_id,
            loja_id
        )
        REFERENCES loja (
            organizacao_id,
            loja_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT fk_cashback_movimento_venda_origem
        FOREIGN KEY (
            venda_origem_id
        )
        REFERENCES venda (
            venda_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT fk_cashback_movimento_venda_uso
        FOREIGN KEY (
            venda_uso_id
        )
        REFERENCES venda (
            venda_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,
    CONSTRAINT fk_cashback_movimento_checkout FOREIGN KEY (checkout_asaas_id) REFERENCES checkout_asaas(checkout_asaas_id),
    CONSTRAINT fk_cashback_movimento_origem FOREIGN KEY (cashback_movimento_origem_id) REFERENCES cashback_movimento(cashback_movimento_id),

    CONSTRAINT chk_cashback_movimento_percentual
        CHECK (
            pcaplicado >= 0
            AND pcaplicado <= 100
        ),

    CONSTRAINT chk_cashback_movimento_valores
        CHECK (
            vrbase >= 0
            AND vrcashback >= 0
        ),

    CONSTRAINT chk_cashback_movimento_datas
        CHECK (
            dtvalidade IS NULL
            OR dtliberacao IS NULL
            OR dtvalidade >= dtliberacao
        )
)
ENGINE = InnoDB
DEFAULT CHARSET = utf8mb4
COLLATE = utf8mb4_unicode_ci;

CREATE TABLE cashback_saldo (
    cashback_saldo_id BIGINT
        NOT NULL AUTO_INCREMENT,

    cliente_id BIGINT NOT NULL,
    organizacao_id BIGINT NOT NULL,
    loja_id BIGINT NOT NULL,

    vrdisponivel DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    vrpendente DECIMAL(10,2)
        NOT NULL DEFAULT 0.00,

    dtultatu DATETIME
        NOT NULL DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (
        cashback_saldo_id
    ),

    UNIQUE KEY uk_cashback_saldo_cliente_loja (
        cliente_id,
        loja_id
    ),

    KEY idx_cashback_saldo_loja (
        organizacao_id,
        loja_id
    ),

    KEY idx_cashback_saldo_cliente (
        cliente_id
    ),

    CONSTRAINT fk_cashback_saldo_cliente
        FOREIGN KEY (
            cliente_id
        )
        REFERENCES cliente (
            cliente_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT fk_cashback_saldo_loja
        FOREIGN KEY (
            organizacao_id,
            loja_id
        )
        REFERENCES loja (
            organizacao_id,
            loja_id
        )
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT chk_cashback_saldo_valores
        CHECK (
            vrdisponivel >= 0
            AND vrpendente >= 0
        )
)
ENGINE = InnoDB
DEFAULT CHARSET = utf8mb4
COLLATE = utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS manualguia (
    manual_id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    slug VARCHAR(60) NOT NULL,
    ordem INT NOT NULL DEFAULT 0,
    UNIQUE KEY uq_manual_slug (slug)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS manualversao (
    manualversao_id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    manual_id INT NOT NULL,
    versao INT NOT NULL,
    titulo VARCHAR(160) NOT NULL,
    descricao TEXT NOT NULL,
    etapas JSON NOT NULL,
    resumo_alteracao VARCHAR(500) NOT NULL,
    operador_id INT NULL,
    criado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_manual_versao UNIQUE (manual_id, versao),
    CONSTRAINT fk_manualversao_manual FOREIGN KEY (manual_id) REFERENCES manualguia(manual_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE beneficioprodutocampanha (
  beneficioprodutocampanha_id bigint NOT NULL AUTO_INCREMENT,
  organizacao_id bigint NOT NULL,
  loja_id bigint NOT NULL,
  produto_id bigint NOT NULL,
  tipo varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  nmcampanha varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  dthrinicio datetime NOT NULL,
  dthrfim datetime DEFAULT NULL,
  qtlimite int DEFAULT NULL,
  limite_cliente_dia int NOT NULL DEFAULT '1',
  permitir_novo_apos_retirada tinyint(1) NOT NULL DEFAULT '0',
  qtitenspacote int DEFAULT NULL,
  vrpacote decimal(10,2) DEFAULT NULL,
  percentual_desconto decimal(5,2) DEFAULT NULL,
  situacao varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'ATIVA',
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu datetime DEFAULT NULL,
  PRIMARY KEY (beneficioprodutocampanha_id),
  KEY ix_bpc_loja_produto (loja_id,produto_id),
  KEY fk_bpc_organizacao (organizacao_id),
  KEY fk_bpc_produto (produto_id),
  CONSTRAINT fk_bpc_loja FOREIGN KEY (loja_id) REFERENCES loja (loja_id),
  CONSTRAINT fk_bpc_organizacao FOREIGN KEY (organizacao_id) REFERENCES organizacao (organizacao_id),
  CONSTRAINT fk_bpc_produto FOREIGN KEY (produto_id) REFERENCES produto (produto_id)
) ENGINE=InnoDB AUTO_INCREMENT=19 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE beneficioprodutoresgate (
  beneficioprodutoresgate_id bigint NOT NULL AUTO_INCREMENT,
  campanha_id bigint NOT NULL,
  cliente_id bigint NOT NULL,
  produto_id bigint NOT NULL,
  carrinho_id bigint DEFAULT NULL,
  origem_giro varchar(20) DEFAULT NULL,
  percentual_desconto decimal(5,2) NOT NULL DEFAULT '0.00',
  situacao varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'DISPONIVEL',
  dtresgate datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtexpiracao datetime DEFAULT NULL,
  venda_id bigint DEFAULT NULL,
  PRIMARY KEY (beneficioprodutoresgate_id),
  UNIQUE KEY uk_roleta_carrinho_produto_origem (carrinho_id, produto_id, origem_giro),
  KEY ix_bpr_cliente_produto (cliente_id,produto_id),
  KEY fk_bpr_campanha (campanha_id),
  KEY fk_bpr_produto (produto_id),
  KEY fk_bpr_venda (venda_id),
  CONSTRAINT fk_bpr_campanha FOREIGN KEY (campanha_id) REFERENCES beneficioprodutocampanha (beneficioprodutocampanha_id),
  CONSTRAINT fk_bpr_cliente FOREIGN KEY (cliente_id) REFERENCES cliente (cliente_id),
  CONSTRAINT fk_bpr_produto FOREIGN KEY (produto_id) REFERENCES produto (produto_id),
  CONSTRAINT fk_bpr_venda FOREIGN KEY (venda_id) REFERENCES venda (venda_id)
) ENGINE=InnoDB AUTO_INCREMENT=41 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE itvenda
  ADD CONSTRAINT fk_itvenda_beneficio_resgate
    FOREIGN KEY (beneficioprodutoresgate_id)
    REFERENCES beneficioprodutoresgate (beneficioprodutoresgate_id),
  ADD CONSTRAINT fk_itvenda_beneficio_campanha
    FOREIGN KEY (beneficioprodutocampanha_id)
    REFERENCES beneficioprodutocampanha (beneficioprodutocampanha_id);

CREATE TABLE campanha_doacao (
  campanhadoacao_id bigint NOT NULL AUTO_INCREMENT,
  organizacao_id bigint NOT NULL,
  loja_id bigint NOT NULL,
  evento_id bigint DEFAULT NULL,
  nmcampanha varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  nmbeficiario varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  urllogocampanha varchar(500) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  dsmensagem text COLLATE utf8mb4_unicode_ci,
  chavepix varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  asaas_wallet_id varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  asaas_account_id varchar(100) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  asaas_api_key_criptografada text COLLATE utf8mb4_unicode_ci,
  status_asaas varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  onboarding_url varchar(1000) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  percentual_doacao decimal(7,4) NOT NULL,
  sitcampanha varchar(12) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'ATIVA',
  dtinicio datetime DEFAULT NULL,
  dtfim datetime DEFAULT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu datetime DEFAULT NULL,
  PRIMARY KEY (campanhadoacao_id),
  KEY ix_campanha_doacao_organizacao_id (organizacao_id),
  KEY ix_campanha_doacao_loja_id (loja_id),
  KEY ix_campanha_doacao_evento_id (evento_id),
  CONSTRAINT campanha_doacao_ibfk_1 FOREIGN KEY (organizacao_id) REFERENCES organizacao (organizacao_id),
  CONSTRAINT campanha_doacao_ibfk_2 FOREIGN KEY (loja_id) REFERENCES loja (loja_id),
  CONSTRAINT campanha_doacao_ibfk_3 FOREIGN KEY (evento_id) REFERENCES evento (evento_id)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioloja (
  cardapioloja_id bigint NOT NULL AUTO_INCREMENT,
  cardapio_id bigint NOT NULL,
  loja_id bigint NOT NULL,
  sitassociacao enum('ATIVA','INATIVA') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'ATIVA',
  vendas_habilitadas tinyint(1) NOT NULL DEFAULT '1',
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu datetime DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (cardapioloja_id),
  UNIQUE KEY uk_cardapioloja_cardapio_loja (cardapio_id,loja_id),
  KEY ix_cardapioloja_cardapio (cardapio_id),
  KEY ix_cardapioloja_loja (loja_id),
  CONSTRAINT fk_cardapioloja_cardapio FOREIGN KEY (cardapio_id) REFERENCES cardapio (cardapio_id) ON DELETE CASCADE,
  CONSTRAINT fk_cardapioloja_loja FOREIGN KEY (loja_id) REFERENCES loja (loja_id)
) ENGINE=InnoDB AUTO_INCREMENT=4 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE cardapioprecoloja (
  cardapioprecoloja_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  cardapioloja_id BIGINT NOT NULL,
  produto_id BIGINT NOT NULL,
  vrpreco DECIMAL(10,2) NOT NULL,
  UNIQUE KEY uk_cardapioprecoloja_produto (cardapioloja_id, produto_id),
  KEY ix_cardapioprecoloja_produto (produto_id),
  CONSTRAINT fk_cardapioprecoloja_associacao FOREIGN KEY (cardapioloja_id) REFERENCES cardapioloja (cardapioloja_id) ON DELETE CASCADE,
  CONSTRAINT fk_cardapioprecoloja_produto FOREIGN KEY (produto_id) REFERENCES produto (produto_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE checkout_asaas_doacao (
  checkoutasaasdoacao_id bigint NOT NULL AUTO_INCREMENT,
  checkout_asaas_id bigint NOT NULL,
  campanhadoacao_id bigint DEFAULT NULL,
  nmcampanha varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  nmbeficiario varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  dsmensagem text COLLATE utf8mb4_unicode_ci,
  chavepix varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  asaas_wallet_id varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  percentual_doacao decimal(7,4) NOT NULL,
  split_asaas_id varchar(100) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  situacaorepasse varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'VINCULADO',
  dtliquidacao datetime DEFAULT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (checkoutasaasdoacao_id),
  UNIQUE KEY ix_checkout_asaas_doacao_checkout_asaas_id (checkout_asaas_id),
  UNIQUE KEY split_asaas_id (split_asaas_id),
  KEY campanhadoacao_id (campanhadoacao_id),
  CONSTRAINT checkout_asaas_doacao_ibfk_1 FOREIGN KEY (checkout_asaas_id) REFERENCES checkout_asaas (checkout_asaas_id) ON DELETE CASCADE,
  CONSTRAINT checkout_asaas_doacao_ibfk_2 FOREIGN KEY (campanhadoacao_id) REFERENCES campanha_doacao (campanhadoacao_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE checkout_mercadopago (
  checkout_mercadopago_id bigint NOT NULL AUTO_INCREMENT,
  carrinho_id bigint DEFAULT NULL,
  reserva_ingresso_id bigint DEFAULT NULL,
  cliente_id bigint NOT NULL,
  loja_id bigint NOT NULL,
  lojamercadopago_id bigint DEFAULT NULL,
  venda_id bigint DEFAULT NULL,
  preference_id varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  payment_id varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  external_reference varchar(140) COLLATE utf8mb4_unicode_ci NOT NULL,
  status varchar(30) COLLATE utf8mb4_unicode_ci DEFAULT 'PENDING',
  checkout_url varchar(1000) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  metodo_solicitado varchar(30) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  valor decimal(10,2) NOT NULL,
  vrcashbackusado decimal(10,2) NOT NULL DEFAULT '0.00',
  vrtaxaclubbar decimal(10,2) NOT NULL DEFAULT '0.00',
  dadosentrega text COLLATE utf8mb4_unicode_ci,
  dsorigemconfirmacao varchar(20) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  dtconfirmacao datetime DEFAULT NULL,
  dtemailconfirmacao datetime DEFAULT NULL,
  dtcriacao datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (checkout_mercadopago_id),
  UNIQUE KEY preference_id (preference_id),
  UNIQUE KEY external_reference (external_reference),
  UNIQUE KEY payment_id (payment_id),
  KEY venda_id (venda_id),
  KEY ix_checkout_mercadopago_reserva_ingresso_id (reserva_ingresso_id),
  KEY ix_checkout_mercadopago_carrinho_id (carrinho_id),
  KEY ix_checkout_mercadopago_cliente_id (cliente_id),
  KEY ix_checkout_mercadopago_loja_id (loja_id),
  KEY idx_checkout_mp_lojamercadopago (lojamercadopago_id),
  CONSTRAINT fk_checkout_mp_lojamercadopago FOREIGN KEY (lojamercadopago_id) REFERENCES lojamercadopago (lojamercadopago_id),
  CONSTRAINT checkout_mercadopago_ibfk_1 FOREIGN KEY (reserva_ingresso_id) REFERENCES reserva_ingresso (reserva_ingresso_id),
  CONSTRAINT checkout_mercadopago_ibfk_2 FOREIGN KEY (venda_id) REFERENCES venda (venda_id)
) ENGINE=InnoDB AUTO_INCREMENT=39 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE cashback_movimento
  ADD INDEX idx_cashback_movimento_checkout_mp (checkout_mercadopago_id),
  ADD CONSTRAINT fk_cashback_movimento_checkout_mp FOREIGN KEY (checkout_mercadopago_id)
    REFERENCES checkout_mercadopago(checkout_mercadopago_id);

CREATE TABLE eventomodalidade (
  evento_id bigint NOT NULL,
  modalidade_id bigint NOT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (evento_id,modalidade_id),
  KEY fk_eventomodalidade_modalidade (modalidade_id),
  CONSTRAINT fk_eventomodalidade_evento FOREIGN KEY (evento_id) REFERENCES evento (evento_id) ON DELETE CASCADE,
  CONSTRAINT fk_eventomodalidade_modalidade FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso (modalidade_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE eventomodalidadebeneficio (
  evento_id bigint NOT NULL,
  modalidade_id bigint NOT NULL,
  beneficio_id bigint NOT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (evento_id,modalidade_id,beneficio_id),
  KEY fk_emb_modalidade (modalidade_id),
  KEY fk_emb_beneficio (beneficio_id),
  CONSTRAINT fk_emb_beneficio FOREIGN KEY (beneficio_id) REFERENCES beneficioingresso (beneficio_id) ON DELETE RESTRICT,
  CONSTRAINT fk_emb_evento FOREIGN KEY (evento_id) REFERENCES evento (evento_id) ON DELETE CASCADE,
  CONSTRAINT fk_emb_modalidade FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso (modalidade_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE eventomodelomodalidade (
  eventomodelo_id bigint NOT NULL,
  modalidade_id bigint NOT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (eventomodelo_id,modalidade_id),
  KEY fk_eventomodelomodalidade_modalidade (modalidade_id),
  CONSTRAINT fk_eventomodelomodalidade_modalidade FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso (modalidade_id) ON DELETE RESTRICT,
  CONSTRAINT fk_eventomodelomodalidade_modelo FOREIGN KEY (eventomodelo_id) REFERENCES eventomodelo (eventomodelo_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE eventomodelomodalidadebeneficio (
  eventomodelo_id bigint NOT NULL,
  modalidade_id bigint NOT NULL,
  beneficio_id bigint NOT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (eventomodelo_id,modalidade_id,beneficio_id),
  KEY fk_emmb_modalidade (modalidade_id),
  KEY fk_emmb_beneficio (beneficio_id),
  CONSTRAINT fk_emmb_beneficio FOREIGN KEY (beneficio_id) REFERENCES beneficioingresso (beneficio_id) ON DELETE RESTRICT,
  CONSTRAINT fk_emmb_modalidade FOREIGN KEY (modalidade_id) REFERENCES modalidadeingresso (modalidade_id) ON DELETE RESTRICT,
  CONSTRAINT fk_emmb_modelo FOREIGN KEY (eventomodelo_id) REFERENCES eventomodelo (eventomodelo_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE itvendaparticipantehistorico (
  historico_id bigint NOT NULL AUTO_INCREMENT,
  itvenda_id bigint NOT NULL,
  cliente_id bigint NOT NULL,
  nmparticipanteanterior varchar(150) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  cpfparticipanteanterior varchar(11) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  nmparticipantenovo varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  cpfparticipantenovo varchar(11) COLLATE utf8mb4_unicode_ci NOT NULL,
  tipopreco varchar(30) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  tipobeneficio varchar(30) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  confirmoumeiaentrada tinyint(1) NOT NULL DEFAULT '0',
  dttransferencia datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (historico_id),
  KEY ix_itvendaparticipantehistorico_itvenda (itvenda_id),
  KEY ix_itvendaparticipantehistorico_cliente (cliente_id),
  CONSTRAINT fk_itvendaparticipantehistorico_cliente FOREIGN KEY (cliente_id) REFERENCES cliente (cliente_id),
  CONSTRAINT fk_itvendaparticipantehistorico_itvenda FOREIGN KEY (itvenda_id) REFERENCES itvenda (itvenda_id)
) ENGINE=InnoDB AUTO_INCREMENT=7 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE pedidoentrega (
  pedidoentrega_id bigint NOT NULL AUTO_INCREMENT,
  venda_id bigint NOT NULL,
  situacaopedido enum('AGUARDANDO_ACEITE','ACEITO','EM_ROTA','ENTREGUE','RECUSADO','CANCELADO') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'AGUARDANDO_ACEITE',
  qrcode_token varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  cepentrega varchar(10) COLLATE utf8mb4_unicode_ci NOT NULL,
  enderecoentrega varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  numeroentrega varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL,
  complementoentrega varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  bairroentrega varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  cidade_id bigint NOT NULL,
  estado_id bigint NOT NULL,
  cidadeentrega varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL,
  ufentrega varchar(2) COLLATE utf8mb4_unicode_ci NOT NULL,
  observacaoentrega varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  dtaceite datetime DEFAULT NULL,
  dtdespacho datetime DEFAULT NULL,
  dtrecebimento datetime DEFAULT NULL,
  dtrecusa datetime DEFAULT NULL,
  motivorecusa varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  usuarioaceite_id bigint DEFAULT NULL,
  usuariodespacho_id bigint DEFAULT NULL,
  usuariorecebimento_id bigint DEFAULT NULL,
  dtcriacao datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtultatu datetime DEFAULT NULL ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (pedidoentrega_id),
  UNIQUE KEY uq_pedidoentrega_venda (venda_id),
  UNIQUE KEY uq_pedidoentrega_qrcode_token (qrcode_token),
  KEY idx_pedidoentrega_situacao (situacaopedido,dtcriacao),
  KEY fk_pedidoentrega_aceite (usuarioaceite_id),
  KEY fk_pedidoentrega_despacho (usuariodespacho_id),
  KEY fk_pedidoentrega_recebimento (usuariorecebimento_id),
  KEY fk_pedidoentrega_cidade (cidade_id),
  KEY fk_pedidoentrega_estado (estado_id),
  CONSTRAINT fk_pedidoentrega_aceite FOREIGN KEY (usuarioaceite_id) REFERENCES usuario (usuario_id) ON DELETE SET NULL,
  CONSTRAINT fk_pedidoentrega_cidade FOREIGN KEY (cidade_id) REFERENCES cidade (cidade_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_pedidoentrega_despacho FOREIGN KEY (usuariodespacho_id) REFERENCES usuario (usuario_id) ON DELETE SET NULL,
  CONSTRAINT fk_pedidoentrega_estado FOREIGN KEY (estado_id) REFERENCES estado (estado_id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_pedidoentrega_recebimento FOREIGN KEY (usuariorecebimento_id) REFERENCES usuario (usuario_id) ON DELETE SET NULL,
  CONSTRAINT fk_pedidoentrega_venda FOREIGN KEY (venda_id) REFERENCES venda (venda_id) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB AUTO_INCREMENT=2 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE politicacompra (
  politicacompra_id bigint NOT NULL AUTO_INCREMENT,
  versao varchar(30) COLLATE utf8mb4_unicode_ci NOT NULL,
  tipopolitica varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'INGRESSO',
  titulo varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  conteudo text COLLATE utf8mb4_unicode_ci NOT NULL,
  qtd_dias_cancelamento int DEFAULT NULL,
  qtd_horas_antecedencia_cancelamento int DEFAULT NULL,
  qtd_alteracoes_participante int DEFAULT NULL,
  qtd_horas_antecedencia_alteracao int DEFAULT NULL,
  sitpolitica varchar(20) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'VIGENTE',
  operador_id bigint DEFAULT NULL,
  dtiniciovigencia datetime DEFAULT NULL,
  dtfimvigencia datetime DEFAULT NULL,
  dtcriacao datetime NOT NULL DEFAULT (now()),
  PRIMARY KEY (politicacompra_id),
  UNIQUE KEY uq_politicacompra_tipo_versao (tipopolitica,versao),
  KEY operador_id (operador_id),
  CONSTRAINT politicacompra_ibfk_1 FOREIGN KEY (operador_id) REFERENCES operador (operador_id)
) ENGINE=InnoDB AUTO_INCREMENT=22 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;


-- Políticas iniciais equivalentes às versões vigentes revisadas.
INSERT INTO politicacompra (versao, tipopolitica, titulo, conteudo,
  qtd_dias_cancelamento, qtd_horas_antecedencia_cancelamento,
  qtd_alteracoes_participante, qtd_horas_antecedencia_alteracao,
  sitpolitica, dtiniciovigencia) VALUES
  ('1.0', 'INGRESSO', 'Política de compra de ingresso', 'Para ter direito ao cancelamento com reembolso, você precisa atender as duas condições seguintes cumulativamente:
1: solicitar o cancelamento até 7 dias corridos a partir da data da compra; e
2: solicitar o cancelamento com no mínimo 48 horas de antecedência do horário de início do evento.

O cancelamento é definitivo. Após confirmado, a compra não poderá ser reativada. Você precisará fazer uma nova compra caso mude de ideia.

O processo de reembolso é iniciado automaticamente a partir da efetivação do cancelamento. O reembolso será efetuado pelo mesmo meio de pagamento utilizado na compra. O prazo de reembolso depende da operadora do cartão e do banco em caso de pix.

Política do organizador: alguns eventos possuem política própria de cancelamento. Sempre verifique as regras específicas na página do evento.

Para cancelamento, acesse seu Perfil/Minhas compras/Ingressos.

Alteração de participante:

Você poderá alterar o participante de um ingresso apenas 1 vez. Esta opção ficará disponível até 24 horas antes do início do evento. Para ingressos de meia-entrada, o novo participante também deverá comprovar o direito ao benefício.', 7, 48, 1, 24, 'VIGENTE', CURRENT_TIMESTAMP),
  ('1.0', 'PRODUTO', 'Política de compra de produto', 'Para solicitar o cancelamento com reembolso, o produto não pode ter sido retirado, utilizado ou consumido, e a solicitação deve ser feita em até 7 dias corridos a partir da data da compra.

O processo de reembolso é iniciado automaticamente a partir da efetivação do cancelamento. O reembolso será efetuado pelo mesmo meio de pagamento utilizado na compra. O prazo de reembolso depende da operadora do cartão e do banco em caso de pix.

Para cancelamento, acesse seu Perfil/Minhas compras/Produtos.', 7, NULL, NULL, NULL, 'VIGENTE', CURRENT_TIMESTAMP);


CREATE TABLE IF NOT EXISTS cancelamentoparceria (
  cancelamentoparceria_id BIGINT NOT NULL AUTO_INCREMENT,
  loja_id BIGINT NOT NULL,
  justificativa TEXT NOT NULL,
  dtsolicitacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtavisoate DATETIME NOT NULL,
  sitcancelamento VARCHAR(20) NOT NULL DEFAULT 'SOLICITADO',
  PRIMARY KEY (cancelamentoparceria_id),
  UNIQUE KEY uq_cancelamento_parceria_loja (loja_id),
  CONSTRAINT fk_cancelamento_parceria_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE lojamercadopagopendente (
  loja_id BIGINT NOT NULL,
  ambiente VARCHAR(20) NOT NULL,
  confirmacao_id VARCHAR(64) NOT NULL,
  credenciais TEXT NOT NULL,
  expira_em DATETIME NOT NULL,
  PRIMARY KEY (loja_id, ambiente)
);

CREATE TABLE titularmercadopagopendente (
  titularfinanceiro_id BIGINT NOT NULL,
  ambiente VARCHAR(20) NOT NULL,
  confirmacao_id VARCHAR(64) NOT NULL,
  credenciais TEXT NOT NULL,
  expira_em DATETIME NOT NULL,
  PRIMARY KEY (titularfinanceiro_id, ambiente),
  CONSTRAINT fk_mp_pendente_titular FOREIGN KEY (titularfinanceiro_id)
    REFERENCES titularfinanceiro (titularfinanceiro_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE reembolso_produto (
  itvenda_id BIGINT NOT NULL,
  venda_id BIGINT NOT NULL,
  pagamento_id VARCHAR(120) NOT NULL,
  situacao VARCHAR(20) NOT NULL DEFAULT 'SOLICITADO',
  tentativa INT NOT NULL DEFAULT 1,
  valor_gateway DECIMAL(10,2) NOT NULL,
  valor_cashback_usado DECIMAL(10,2) NOT NULL DEFAULT 0,
  valor_cashback_gerado DECIMAL(10,2) NOT NULL DEFAULT 0,
  id_reembolso_gateway VARCHAR(120) NULL,
  dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  dtconclusao DATETIME NULL,
  PRIMARY KEY (itvenda_id),
  KEY idx_reembolso_produto_venda (venda_id),
  CONSTRAINT fk_reembolso_produto_item FOREIGN KEY (itvenda_id) REFERENCES itvenda(itvenda_id),
  CONSTRAINT fk_reembolso_produto_venda FOREIGN KEY (venda_id) REFERENCES venda(venda_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
