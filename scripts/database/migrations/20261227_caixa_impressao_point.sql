CREATE TABLE IF NOT EXISTS caixa_impressao_point (
    itvenda_id BIGINT NOT NULL PRIMARY KEY,
    checkout_id BIGINT NOT NULL,
    nome_produto VARCHAR(100) NOT NULL,
    tentar_em DATETIME NULL,
    tentativas INT NOT NULL,
    acao_id VARCHAR(120) NULL,
    INDEX ix_caixa_impressao_point_tentar_em (tentar_em),
    FOREIGN KEY (itvenda_id) REFERENCES itvenda (itvenda_id),
    FOREIGN KEY (checkout_id) REFERENCES caixa_pagamento_point (checkout_id)
) ENGINE=InnoDB;
