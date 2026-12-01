"""A QTY-mode order books exactly the quantity typed (users could not buy
30 or 50: the ticket's rounded lots came back as 29.995 / 49.985)."""
from app.services.order_service import resolve_lots_quantity as r


def test_typed_quantity_is_booked_exactly():
    lots, qty = r(0.769, 65, user_quantity=50)          # ticket sent rounded lots
    assert qty == 50 and abs(lots * 65 - 50) < 1e-9
    assert r(0.857, 35, user_quantity=30)[1] == 30
    assert r(0.5, 65, user_quantity=32.5)[1] == 32.5


def test_lots_path_drops_float_noise():
    assert r(30 / 65, 65)[1] == 30                       # 29.999999999… before
    assert r(0.5, 65) == (0.5, 32.5)
    assert r(2, 100) == (2, 200)


def test_squareoff_force_quantity_still_wins():
    assert r(1, 65, force_quantity=97.5, user_quantity=30) == (1.5, 97.5)
