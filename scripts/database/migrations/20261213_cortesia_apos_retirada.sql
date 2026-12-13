-- Campanhas existentes mantêm o limite de um resgate por cliente.
SET @sql_cortesia = IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'beneficioprodutocampanha'
     AND COLUMN_NAME = 'permitir_novo_apos_retirada') = 0,
  'ALTER TABLE beneficioprodutocampanha ADD COLUMN permitir_novo_apos_retirada BOOLEAN NOT NULL DEFAULT FALSE',
  'SELECT 1'
);
PREPARE cortesia_stmt FROM @sql_cortesia;
EXECUTE cortesia_stmt;
DEALLOCATE PREPARE cortesia_stmt;
