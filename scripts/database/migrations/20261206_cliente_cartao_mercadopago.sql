-- Vincula o comprador Clubbar ao customer na conta de um vendedor específico.
-- Não armazena número de cartão, data de validade ou código de segurança.
CREATE TABLE IF NOT EXISTS cliente_mercadopago (
    cliente_id BIGINT NOT NULL,
    lojamercadopago_id BIGINT NOT NULL,
    customer_id VARCHAR(128) NOT NULL,
    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (cliente_id, lojamercadopago_id),
    UNIQUE KEY uq_cliente_mp_customer (lojamercadopago_id, customer_id),
    CONSTRAINT fk_cliente_mp_cliente FOREIGN KEY (cliente_id) REFERENCES cliente (cliente_id),
    CONSTRAINT fk_cliente_mp_conta FOREIGN KEY (lojamercadopago_id) REFERENCES lojamercadopago (lojamercadopago_id)
);
