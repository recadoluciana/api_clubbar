ALTER TABLE itvenda ADD COLUMN dtexpiraevento DATETIME NULL;
ALTER TABLE itvenda ADD COLUMN evento_produto_id BIGINT NULL;
ALTER TABLE itvenda ADD INDEX idx_itvenda_evento_produto (evento_produto_id);
ALTER TABLE itvenda ADD CONSTRAINT fk_itvenda_evento_produto FOREIGN KEY (evento_produto_id) REFERENCES evento(evento_id) ON DELETE RESTRICT;
