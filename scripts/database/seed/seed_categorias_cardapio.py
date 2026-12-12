from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import text

PROJECT_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_DIR))
load_dotenv(PROJECT_DIR / ".env", override=False)

from app.database import SessionLocal


# Nomes semânticos de Material Icons; cada interface faz o mapeamento visual.
CATEGORIAS = [
    ("Águas", "water_drop"), ("Refrigerantes", "local_drink"),
    ("Sucos", "local_cafe"), ("Energéticos", "bolt"),
    ("Isotônicos", "sports_bar"), ("Água de coco", "emoji_nature"),
    ("Bebidas sem álcool", "no_drinks"), ("Cervejas", "sports_bar"),
    ("Cervejas artesanais", "sports_bar"), ("Chopes", "sports_bar"),
    ("Drinks", "local_bar"), ("Coquetéis sem álcool", "local_bar"),
    ("Caipirinhas", "local_bar"), ("Doses", "liquor"),
    ("Destilados", "liquor"), ("Cachaças", "liquor"),
    ("Whiskies", "liquor"), ("Vodcas", "liquor"),
    ("Gins", "liquor"), ("Tequilas", "liquor"),
    ("Licores", "liquor"), ("Vinhos", "wine_bar"),
    ("Espumantes", "wine_bar"), ("Combos de bebidas", "inventory_2"),
    ("Baldes de cerveja", "icecream"), ("Garrafas", "liquor"),
    ("Cafés", "coffee"), ("Chás", "emoji_food_beverage"),
    ("Caldos", "soup_kitchen"), ("Sopas", "soup_kitchen"),
    ("Porções", "tapas"), ("Petiscos", "tapas"),
    ("Entradas", "restaurant"), ("Tábuas e frios", "lunch_dining"),
    ("Frituras", "skillet"), ("Espetinhos", "kebab_dining"),
    ("Churrasco", "outdoor_grill"), ("Lanches", "lunch_dining"),
    ("Hambúrgueres", "lunch_dining"), ("Hot dogs", "fastfood"),
    ("Sanduíches", "lunch_dining"), ("Pizzas", "local_pizza"),
    ("Massas", "dinner_dining"), ("Saladas", "eco"),
    ("Refeições", "restaurant"), ("Pratos executivos", "room_service"),
    ("Pratos individuais", "dinner_dining"),
    ("Pratos para compartilhar", "groups"),
    ("Pratos infantis", "child_care"),
    ("Comida brasileira", "restaurant_menu"),
    ("Comida mineira", "restaurant_menu"),
    ("Comida japonesa", "set_meal"),
    ("Comida mexicana", "dinner_dining"),
    ("Comida italiana", "dinner_dining"),
    ("Frutos do mar", "set_meal"), ("Vegetarianos", "eco"),
    ("Veganos", "grass"), ("Sobremesas", "cake"),
    ("Doces", "cookie"), ("Sorvetes", "icecream"),
    ("Açaí", "icecream"), ("Combos", "inventory_2"),
    ("Promoções", "sell"), ("Happy hour", "celebration"),
    ("Camarotes", "event_seat"),
    ("Mesas e reservas", "table_restaurant"),
    ("Pacotes para eventos", "event"),
    ("Kits para festas", "celebration"),
    ("Produtos do evento", "festival"),
    ("Merchandising", "checkroom"), ("Souvenires", "redeem"),
    ("Outros", "more_horiz"),
]


TRADUCOES = {'Águas': 'Water', 'Refrigerantes': 'Soft drinks', 'Sucos': 'Juices', 'Energéticos': 'Energy drinks', 'Isotônicos': 'Sports drinks', 'Água de coco': 'Coconut water', 'Bebidas sem álcool': 'Non-alcoholic drinks', 'Cervejas': 'Beers', 'Cervejas artesanais': 'Craft beers', 'Chopes': 'Draft beers', 'Drinks': 'Drinks', 'Coquetéis sem álcool': 'Non-alcoholic cocktails', 'Caipirinhas': 'Caipirinhas', 'Doses': 'Shots', 'Destilados': 'Spirits', 'Cachaças': 'Cachaças', 'Whiskies': 'Whiskies', 'Vodcas': 'Vodkas', 'Gins': 'Gins', 'Tequilas': 'Tequilas', 'Licores': 'Liqueurs', 'Vinhos': 'Wines', 'Espumantes': 'Sparkling wines', 'Combos de bebidas': 'Drink combos', 'Baldes de cerveja': 'Beer buckets', 'Garrafas': 'Bottles', 'Cafés': 'Coffee', 'Chás': 'Tea', 'Caldos': 'Broths', 'Sopas': 'Soups', 'Porções': 'Sharing plates', 'Petiscos': 'Snacks', 'Entradas': 'Starters', 'Tábuas e frios': 'Cold cuts and cheese boards', 'Frituras': 'Fried food', 'Espetinhos': 'Skewers', 'Churrasco': 'Barbecue', 'Lanches': 'Sandwiches and snacks', 'Hambúrgueres': 'Burgers', 'Hot dogs': 'Hot dogs', 'Sanduíches': 'Sandwiches', 'Pizzas': 'Pizzas', 'Massas': 'Pasta', 'Saladas': 'Salads', 'Refeições': 'Meals', 'Pratos executivos': 'Set meals', 'Pratos individuais': 'Individual dishes', 'Pratos para compartilhar': 'Sharing dishes', 'Pratos infantis': 'Kids meals', 'Comida brasileira': 'Brazilian food', 'Comida mineira': 'Minas Gerais cuisine', 'Comida japonesa': 'Japanese food', 'Comida mexicana': 'Mexican food', 'Comida italiana': 'Italian food', 'Frutos do mar': 'Seafood', 'Vegetarianos': 'Vegetarian', 'Veganos': 'Vegan', 'Sobremesas': 'Desserts', 'Doces': 'Sweets', 'Sorvetes': 'Ice cream', 'Açaí': 'Açaí', 'Combos': 'Combos', 'Promoções': 'Promotions', 'Happy hour': 'Happy hour', 'Camarotes': 'VIP areas', 'Mesas e reservas': 'Tables and reservations', 'Pacotes para eventos': 'Event packages', 'Kits para festas': 'Party kits', 'Produtos do evento': 'Event products', 'Merchandising': 'Merchandise', 'Souvenires': 'Souvenirs', 'Outros': 'Other'}


def main() -> None:
    db = SessionLocal()
    try:
        for ordem, (nome, icone) in enumerate(CATEGORIAS, start=1):
            db.execute(
                text(
                    """
                    INSERT INTO categoriapadrao
                        (nmcategoria, nmcategoria_en, dsicone, sitcategoria, idordcategoria)
                    VALUES (:nome, :nome_en, :icone, 'ATIVA', :ordem)
                    ON DUPLICATE KEY UPDATE
                        nmcategoria_en = COALESCE(nmcategoria_en, VALUES(nmcategoria_en)),
                        dsicone = VALUES(dsicone),
                        sitcategoria = 'ATIVA',
                        idordcategoria = VALUES(idordcategoria)
                    """
                ),
                {"nome": nome, "nome_en": TRADUCOES[nome], "icone": icone, "ordem": ordem},
            )
        db.commit()
        print(f"Categorias padrão carregadas: {len(CATEGORIAS)}")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
