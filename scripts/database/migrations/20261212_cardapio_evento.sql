ALTER TABLE cardapio ADD COLUMN evento_id BIGINT NULL;
ALTER TABLE cardapio ADD UNIQUE KEY uk_cardapio_evento (evento_id);
ALTER TABLE cardapio ADD CONSTRAINT fk_cardapio_evento FOREIGN KEY (evento_id) REFERENCES evento(evento_id) ON DELETE RESTRICT;
