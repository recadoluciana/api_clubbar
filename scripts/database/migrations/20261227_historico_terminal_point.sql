CREATE TABLE IF NOT EXISTS caixa_terminal_point_historico (
    historico_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    loja_id BIGINT NOT NULL,
    lojamercadopago_id BIGINT NOT NULL,
    terminal_id VARCHAR(120) NOT NULL,
    mp_store_id VARCHAR(40) NOT NULL,
    mp_pos_id VARCHAR(40) NOT NULL,
    dtinicio DATETIME(6) NULL,
    dtfim DATETIME(6) NULL,
    INDEX ix_point_historico_loja_fim (loja_id, dtfim),
    INDEX ix_point_historico_conta_fim (lojamercadopago_id, dtfim),
    FOREIGN KEY (loja_id) REFERENCES loja (loja_id),
    FOREIGN KEY (lojamercadopago_id) REFERENCES lojamercadopago (lojamercadopago_id)
) ENGINE=InnoDB;
