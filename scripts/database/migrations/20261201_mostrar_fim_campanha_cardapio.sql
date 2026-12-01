-- Exibir o término por padrão nas campanhas existentes e novas.
ALTER TABLE beneficioprodutocampanha
    ADD COLUMN mostrar_fim_cardapio BOOLEAN NOT NULL DEFAULT TRUE;
