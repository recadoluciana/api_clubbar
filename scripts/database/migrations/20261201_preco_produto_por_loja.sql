CREATE TABLE IF NOT EXISTS cardapioprecoloja (
  cardapioprecoloja_id BIGINT NOT NULL AUTO_INCREMENT,
  cardapioloja_id BIGINT NOT NULL,
  produto_id BIGINT NOT NULL,
  vrpreco DECIMAL(10,2) NOT NULL,
  PRIMARY KEY (cardapioprecoloja_id),
  UNIQUE KEY uk_cardapioprecoloja_produto (cardapioloja_id, produto_id),
  KEY ix_cardapioprecoloja_produto (produto_id),
  CONSTRAINT fk_cardapioprecoloja_associacao FOREIGN KEY (cardapioloja_id)
    REFERENCES cardapioloja (cardapioloja_id) ON DELETE CASCADE,
  CONSTRAINT fk_cardapioprecoloja_produto FOREIGN KEY (produto_id)
    REFERENCES produto (produto_id) ON DELETE CASCADE
) ENGINE=InnoDB;
