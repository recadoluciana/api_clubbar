ALTER TABLE evento
  ADD COLUMN urlnarracaoevento VARCHAR(255) NULL,
  ADD COLUMN hashnarracaoevento VARCHAR(64) NULL,
  ADD COLUMN dttentativanarracao DATETIME NULL;
