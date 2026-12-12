ALTER TABLE beneficioprodutocampanha
  ADD COLUMN exibir_apenas_dias_consumo BOOLEAN NOT NULL DEFAULT FALSE;

-- Promoção existente da caipirinha do Oh! Madalena: quinta-feira, o dia todo.
-- Os demais dados da campanha devem coincidir para evitar alterar outra oferta.
UPDATE beneficioprodutocampanha
SET exibir_apenas_dias_consumo = TRUE
WHERE beneficioprodutocampanha_id = 48 AND loja_id = 10 AND produto_id = 520
  AND cardapio_id = 10 AND tipo = 'PERCENTUAL' AND consumo_dias = '4'
  AND consumo_inicio = '17:00:00' AND consumo_fim = '20:00:00';
