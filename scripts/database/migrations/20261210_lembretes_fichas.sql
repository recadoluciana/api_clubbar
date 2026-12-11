CREATE TABLE IF NOT EXISTS lembrete_ficha_config (
  loja_id BIGINT NOT NULL PRIMARY KEY,
  email BOOLEAN NOT NULL DEFAULT FALSE,
  push BOOLEAN NOT NULL DEFAULT FALSE,
  ativado_em DATETIME NULL,
  CONSTRAINT fk_lembrete_config_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS lembrete_ficha_tentativa (
  loja_id BIGINT NOT NULL,
  cliente_id BIGINT NOT NULL,
  canal VARCHAR(10) NOT NULL,
  tentado_em DATETIME NOT NULL,
  situacao VARCHAR(20) NOT NULL,
  PRIMARY KEY (loja_id, cliente_id, canal),
  CONSTRAINT fk_lembrete_tentativa_loja FOREIGN KEY (loja_id) REFERENCES loja(loja_id),
  CONSTRAINT fk_lembrete_tentativa_cliente FOREIGN KEY (cliente_id) REFERENCES cliente(cliente_id)
) ENGINE=InnoDB;
