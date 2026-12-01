-- Preserva o brinde escolhido no carrinho e no checkout, e vincula as fichas emitidas.
ALTER TABLE itcarrinho ADD COLUMN produto_brinde_id BIGINT NULL,
    ADD CONSTRAINT fk_itcarrinho_produto_brinde FOREIGN KEY (produto_brinde_id) REFERENCES produto(produto_id);
ALTER TABLE checkout_asaas_item ADD COLUMN produto_brinde_id BIGINT NULL,
    ADD CONSTRAINT fk_checkout_item_produto_brinde FOREIGN KEY (produto_brinde_id) REFERENCES produto(produto_id);
ALTER TABLE itvenda ADD COLUMN grupo_compre_ganhe VARCHAR(36) NULL,
    ADD INDEX ix_itvenda_grupo_compre_ganhe (grupo_compre_ganhe);

CREATE TABLE reserva_compre_ganhe (
    reserva_compre_ganhe_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    campanha_id BIGINT NOT NULL,
    carrinho_id BIGINT NOT NULL,
    referencia VARCHAR(140) NOT NULL,
    quantidade INT NOT NULL,
    situacao VARCHAR(20) NOT NULL,
    venda_id BIGINT NULL,
    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_reserva_cg_referencia_campanha (referencia, campanha_id),
    KEY ix_reserva_cg_campanha (campanha_id),
    KEY ix_reserva_cg_carrinho (carrinho_id),
    CONSTRAINT fk_reserva_cg_campanha FOREIGN KEY (campanha_id) REFERENCES beneficioprodutocampanha(beneficioprodutocampanha_id),
    CONSTRAINT fk_reserva_cg_venda FOREIGN KEY (venda_id) REFERENCES venda(venda_id)
);
