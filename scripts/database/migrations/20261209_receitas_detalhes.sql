-- Aplicar antes da versão da API que usa os detalhes das receitas.
ALTER TABLE produto ADD COLUMN unidade_medida VARCHAR(30) NULL;
ALTER TABLE receita ADD COLUMN modo_preparo TEXT NULL;
ALTER TABLE receita ADD COLUMN fotos_json TEXT NULL;
