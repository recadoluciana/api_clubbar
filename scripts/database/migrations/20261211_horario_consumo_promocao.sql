-- A condição é copiada para cada ficha, preservando o que foi oferecido.
ALTER TABLE beneficioprodutocampanha
    ADD COLUMN consumo_inicio TIME NULL,
    ADD COLUMN consumo_fim TIME NULL;

ALTER TABLE itvenda
    ADD COLUMN consumo_inicio TIME NULL,
    ADD COLUMN consumo_fim TIME NULL;
