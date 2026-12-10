-- Prazos nulos representam condição sem prazo determinado e dados anteriores são preservados.
ALTER TABLE leadestabelecimento
  ADD COLUMN prazo_anuidade_meses INT NULL,
  ADD COLUMN prazo_mensalidade_meses INT NULL,
  ADD COLUMN prazo_taxa_produtos_meses INT NULL;
ALTER TABLE leadestabelecimentocontrato
  ADD COLUMN prazo_anuidade_meses INT NULL,
  ADD COLUMN prazo_mensalidade_meses INT NULL,
  ADD COLUMN prazo_taxa_produtos_meses INT NULL,
  ADD COLUMN renova_taxa_produtos BOOLEAN NOT NULL DEFAULT 0,
  ADD COLUMN renova_anuidade BOOLEAN NOT NULL DEFAULT 0,
  ADD COLUMN renova_mensalidade BOOLEAN NOT NULL DEFAULT 0;
ALTER TABLE loja
  ADD COLUMN prazo_anuidade_meses INT NULL,
  ADD COLUMN prazo_mensalidade_meses INT NULL,
  ADD COLUMN prazo_taxa_produtos_meses INT NULL,
  ADD COLUMN dtinicio_anuidade DATETIME NULL,
  ADD COLUMN dtinicio_mensalidade DATETIME NULL,
  ADD COLUMN dtinicio_taxa_produtos DATETIME NULL;
