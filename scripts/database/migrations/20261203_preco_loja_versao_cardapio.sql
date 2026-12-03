CREATE TABLE IF NOT EXISTS cardapioversaoprecoloja (
    id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    cardapioversao_id BIGINT NOT NULL,
    cardapioloja_id BIGINT NOT NULL,
    produto_id BIGINT NOT NULL,
    vrpreco DECIMAL(10,2) NOT NULL,
    CONSTRAINT uk_versao_loja_produto UNIQUE (cardapioversao_id, cardapioloja_id, produto_id),
    CONSTRAINT fk_vpl_versao FOREIGN KEY (cardapioversao_id) REFERENCES cardapioversao(cardapioversao_id) ON DELETE CASCADE,
    CONSTRAINT fk_vpl_loja FOREIGN KEY (cardapioloja_id) REFERENCES cardapioloja(cardapioloja_id) ON DELETE CASCADE,
    CONSTRAINT fk_vpl_produto FOREIGN KEY (produto_id) REFERENCES produto(produto_id) ON DELETE CASCADE
);
