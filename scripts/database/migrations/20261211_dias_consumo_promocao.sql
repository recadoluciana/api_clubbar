-- Dias ISO da semana. NULL mantém a utilização em qualquer dia.
ALTER TABLE beneficioprodutocampanha ADD COLUMN consumo_dias VARCHAR(13) NULL;
ALTER TABLE itvenda ADD COLUMN consumo_dias VARCHAR(13) NULL;
