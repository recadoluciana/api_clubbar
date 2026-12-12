-- Campanhas existentes permanecem disponíveis para todos os cardápios.
ALTER TABLE beneficioprodutocampanha ADD COLUMN cardapio_id BIGINT NULL;
CREATE INDEX ix_beneficioprodutocampanha_cardapio_id ON beneficioprodutocampanha (cardapio_id);
