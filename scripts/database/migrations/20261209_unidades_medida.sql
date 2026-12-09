-- Catálogo compartilhado; não altera as unidades já gravadas nos produtos.
CREATE TABLE IF NOT EXISTS unidade_medida (
    codigo VARCHAR(30) NOT NULL PRIMARY KEY,
    nome VARCHAR(80) NOT NULL,
    grandeza VARCHAR(40) NOT NULL
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

INSERT IGNORE INTO unidade_medida (codigo, nome, grandeza) VALUES
('kg', 'Quilograma', 'Massa'),
('g', 'Grama', 'Massa'),
('mg', 'Miligrama', 'Massa'),
('t', 'Tonelada', 'Massa'),
('lb', 'Libra', 'Massa'),
('oz', 'Onça', 'Massa'),
('l', 'Litro', 'Volume'),
('ml', 'Mililitro', 'Volume'),
('m3', 'Metro cúbico', 'Volume'),
('un', 'Unidade', 'Contagem'),
('dz', 'Dúzia', 'Contagem'),
('cx', 'Caixa', 'Contagem'),
('pct', 'Pacote', 'Contagem'),
('par', 'Par', 'Contagem'),
('porcao', 'Porção', 'Contagem'),
('m', 'Metro', 'Comprimento'),
('cm', 'Centímetro', 'Comprimento'),
('mm', 'Milímetro', 'Comprimento'),
('km', 'Quilômetro', 'Comprimento'),
('m2', 'Metro quadrado', 'Área');
