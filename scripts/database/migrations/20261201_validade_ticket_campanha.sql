-- Prazo opcional em dias; NULL mantém a regra do estabelecimento.
ALTER TABLE beneficioprodutocampanha
    ADD COLUMN validade_ticket_dias INT NULL;
