CREATE TABLE IF NOT EXISTS reembolso_produto (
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
