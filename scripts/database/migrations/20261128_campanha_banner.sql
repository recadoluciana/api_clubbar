-- Aplicar antes da publicação da API que usa o banner de campanhas.
ALTER TABLE campanha_promocional ADD COLUMN url_banner VARCHAR(255) NULL;
