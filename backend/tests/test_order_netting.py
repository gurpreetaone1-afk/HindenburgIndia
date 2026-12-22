"""An order that runs against an open position of another product type (a
carried MIS position is NRML the next day) closes it instead of opening a
second, hedged position.

    cd backend && .venv/bin/python -m pytest -q tests/test_order_netting.py
"""
from types import SimpleNamespace as P

from app.models._base import OrderAction, ProductType
from app.services.order_service import netting_product_type

MIS, NRML = ProductType.MIS, ProductType.NRML
BUY, SELL = OrderAction.BUY, OrderAction.SELL


def test_opposite_order_takes_the_carried_position_product():
    short_nrml = P(quantity=-10.0, product_type="NRML")  # CL55757464, SILVERM 22-Dec
    long_nrml = P(quantity=5.0, product_type="NRML")
    assert netting_product_type(MIS, BUY, short_nrml) == NRML
    assert netting_product_type(MIS, SELL, long_nrml) == NRML


def test_same_side_or_nothing_open_keeps_own_product():
    assert netting_product_type(MIS, SELL, P(quantity=-10.0, product_type="NRML")) == MIS
    assert netting_product_type(MIS, BUY, P(quantity=5.0, product_type="NRML")) == MIS
    assert netting_product_type(MIS, BUY, None) == MIS
    assert netting_product_type(NRML, SELL, P(quantity=0.0, product_type="MIS")) == NRML
