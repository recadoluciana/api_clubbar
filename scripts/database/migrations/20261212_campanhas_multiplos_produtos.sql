CREATE TABLE beneficioprodutogrupo (
    grupo_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    organizacao_id BIGINT NOT NULL,
    loja_id BIGINT NOT NULL,
    cardapio_id BIGINT NULL,
    nome VARCHAR(120) NOT NULL,
    urlimagem VARCHAR(255) NULL,
    inicio DATETIME NOT NULL,
    fim DATETIME NULL,
    situacao VARCHAR(20) NOT NULL DEFAULT 'ATIVA',
    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
    FOREIGN KEY (loja_id) REFERENCES loja(loja_id),
    FOREIGN KEY (cardapio_id) REFERENCES cardapio(cardapio_id),
    INDEX ix_beneficio_grupo_loja (loja_id, situacao)
);

CREATE TABLE beneficioprodutogrupoitem (
    grupoitem_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    grupo_id BIGINT NOT NULL,
    produto_id BIGINT NOT NULL,
    preco_promocional DECIMAL(10, 2) NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uk_beneficio_grupo_produto UNIQUE (grupo_id, produto_id),
    FOREIGN KEY (grupo_id) REFERENCES beneficioprodutogrupo(grupo_id) ON DELETE CASCADE,
    FOREIGN KEY (produto_id) REFERENCES produto(produto_id)
);

ALTER TABLE beneficioprodutocampanha ADD COLUMN urlimagem VARCHAR(255) NULL;

ALTER TABLE itcarrinho ADD COLUMN grupoitem_id BIGINT NULL,
    ADD CONSTRAINT fk_carrinho_grupoitem FOREIGN KEY (grupoitem_id) REFERENCES beneficioprodutogrupoitem(grupoitem_id);
ALTER TABLE checkout_asaas_item ADD COLUMN grupoitem_id BIGINT NULL,
    ADD CONSTRAINT fk_checkout_grupoitem FOREIGN KEY (grupoitem_id) REFERENCES beneficioprodutogrupoitem(grupoitem_id);
ALTER TABLE itvenda ADD COLUMN grupoitem_id BIGINT NULL,
    ADD CONSTRAINT fk_venda_grupoitem FOREIGN KEY (grupoitem_id) REFERENCES beneficioprodutogrupoitem(grupoitem_id);
