-- Versões existentes permanecem isentas até que seja criada uma nova versão.
ALTER TABLE taxapadrao
  ADD COLUMN vranuidade DECIMAL(10,2) NOT NULL DEFAULT 0,
  ADD COLUMN vrmensalidade DECIMAL(10,2) NOT NULL DEFAULT 0;

-- NULL preserva o significado desconhecido dos acordos anteriores.
ALTER TABLE leadestabelecimento
  ADD COLUMN vranuidade DECIMAL(10,2) NULL,
  ADD COLUMN vrmensalidade DECIMAL(10,2) NULL;
ALTER TABLE leadestabelecimentocontrato
  ADD COLUMN vranuidade DECIMAL(10,2) NULL,
  ADD COLUMN vrmensalidade DECIMAL(10,2) NULL;
ALTER TABLE loja
  ADD COLUMN vranuidade DECIMAL(10,2) NULL,
  ADD COLUMN vrmensalidade DECIMAL(10,2) NULL;
