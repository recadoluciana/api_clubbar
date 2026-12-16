-- Prazo opcional para campanhas de produtos. NULL usa a regra da loja.
ALTER TABLE beneficioprodutogrupo ADD COLUMN validade_ticket_dias INT NULL;
