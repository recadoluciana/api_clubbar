-- Vínculo ao cofre do Clubbar, sem número, validade ou código de segurança.
CREATE TABLE IF NOT EXISTS cliente_mercadopago_global (
    cliente_id BIGINT NOT NULL,
    conta_mp_id VARCHAR(100) NOT NULL,
    customer_id VARCHAR(128) NOT NULL,
    dtcriacao DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (cliente_id, conta_mp_id),
    UNIQUE KEY uq_cliente_mp_global_customer (conta_mp_id, customer_id),
    CONSTRAINT fk_cliente_mp_global_cliente FOREIGN KEY (cliente_id) REFERENCES cliente (cliente_id)
);
