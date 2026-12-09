-- Executar antes de instalar a API que usa receitas.
ALTER TABLE produto ADD COLUMN produto_venda BOOLEAN NOT NULL DEFAULT TRUE;

CREATE TABLE receita (
    receita_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    organizacao_id BIGINT NOT NULL,
    pai_id BIGINT NULL,
    nome VARCHAR(120) NOT NULL,
    tipo VARCHAR(10) NOT NULL,
    INDEX ix_receita_organizacao_id (organizacao_id),
    INDEX ix_receita_pai_id (pai_id),
    CONSTRAINT fk_receita_org FOREIGN KEY (organizacao_id) REFERENCES organizacao(organizacao_id),
    CONSTRAINT fk_receita_pai FOREIGN KEY (pai_id) REFERENCES receita(receita_id)
);

CREATE TABLE receita_ingrediente (
    ingrediente_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    receita_id BIGINT NOT NULL,
    produto_id BIGINT NULL,
    subreceita_id BIGINT NULL,
    quantidade DECIMAL(14,4) NOT NULL,
    unidade VARCHAR(30) NOT NULL,
    INDEX ix_receita_ingrediente_receita_id (receita_id),
    CONSTRAINT fk_ingrediente_receita FOREIGN KEY (receita_id) REFERENCES receita(receita_id),
    CONSTRAINT fk_ingrediente_produto FOREIGN KEY (produto_id) REFERENCES produto(produto_id),
    CONSTRAINT fk_ingrediente_subreceita FOREIGN KEY (subreceita_id) REFERENCES receita(receita_id),
    CONSTRAINT ck_receita_ingrediente_tipo CHECK ((produto_id IS NULL) <> (subreceita_id IS NULL)),
    CONSTRAINT ck_receita_ingrediente_quantidade CHECK (quantidade > 0)
);
