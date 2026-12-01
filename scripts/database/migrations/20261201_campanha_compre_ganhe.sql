-- Cadastro de campanhas Compre e ganhe; campanhas existentes permanecem inalteradas.
ALTER TABLE beneficioprodutocampanha
    ADD COLUMN produto_brinde_id BIGINT NULL,
    ADD CONSTRAINT fk_bpc_produto_brinde FOREIGN KEY (produto_brinde_id)
        REFERENCES produto(produto_id);
