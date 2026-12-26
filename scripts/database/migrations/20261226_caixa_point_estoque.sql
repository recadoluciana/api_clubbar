CREATE TABLE IF NOT EXISTS caixa_terminal_point (
    loja_id BIGINT NOT NULL PRIMARY KEY,
    lojamercadopago_id BIGINT NOT NULL,
    terminal_id VARCHAR(120) NOT NULL UNIQUE,
    mp_store_id VARCHAR(40) NOT NULL,
    mp_pos_id VARCHAR(40) NOT NULL,
    FOREIGN KEY (loja_id) REFERENCES loja (loja_id),
    FOREIGN KEY (lojamercadopago_id) REFERENCES lojamercadopago (lojamercadopago_id)
);

CREATE TABLE IF NOT EXISTS caixa_estoque (
    loja_id BIGINT NOT NULL,
    produto_id BIGINT NOT NULL,
    saldo INT NOT NULL,
    reservado INT NOT NULL DEFAULT 0,
    PRIMARY KEY (loja_id, produto_id),
    FOREIGN KEY (loja_id) REFERENCES loja (loja_id),
    FOREIGN KEY (produto_id) REFERENCES produto (produto_id)
);

CREATE TABLE IF NOT EXISTS caixa_pagamento_point (
    checkout_id BIGINT NOT NULL PRIMARY KEY,
    usuario_id BIGINT NOT NULL,
    terminal_id VARCHAR(120) NOT NULL,
    ultimo_envio DATETIME NOT NULL,
    itens JSON NOT NULL,
    INDEX ix_caixa_pagamento_point_usuario_id (usuario_id),
    FOREIGN KEY (checkout_id) REFERENCES checkout_mercadopago (checkout_mercadopago_id)
);
