-- Altera somente o padrão de novos estabelecimentos; preserva as escolhas existentes.
ALTER TABLE loja ALTER COLUMN provedor_pagamento SET DEFAULT 'MERCADO_PAGO';
